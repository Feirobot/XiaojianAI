"""人设切换消息处理器。

设备（含改造前的旧小智客户端）通过普通文本帧发送：

    {"type": "persona", "state": "set", "preset_id": "xiaojian"}

服务端只接受 config.persona.presets 白名单内的人设，并明确应答：

成功：
    {"type": "persona", "state": "set", "status": "success",
     "preset_id": "xiaojian", "name": "小健", "current_preset_id": "xiaojian",
     "applied": "next_turn", "session_id": "..."}

失败：
    {"type": "persona", "state": "set", "status": "error",
     "code": "unknown_preset", "message": "...", "preset_id": "...",
     "current_preset_id": "xiaojian", "session_id": "..."}

切换只更新对话的 system 提示词，不打断正在进行的回复；新提示词从下一轮
对话（下一次调用大模型）开始生效。旧客户端不发送此消息，行为保持不变。
"""

import json
from typing import TYPE_CHECKING, Any, Dict

if TYPE_CHECKING:
    from core.connection import ConnectionHandler

from core.handle.textMessageHandler import TextMessageHandler
from core.handle.textMessageType import TextMessageType
from core.utils import persona as persona_utils

TAG = __name__

_PERSONA_STATES = ("set",)


class PersonaTextMessageHandler(TextMessageHandler):
    """人设切换消息处理器（type = persona）"""

    @property
    def message_type(self) -> TextMessageType:
        return TextMessageType.PERSONA

    async def handle(self, conn: "ConnectionHandler", msg_json: Dict[str, Any]) -> None:
        await handle_persona_message(conn, msg_json)


async def _send_persona_response(conn: "ConnectionHandler", payload: Dict[str, Any]) -> None:
    payload.setdefault("type", "persona")
    payload.setdefault("session_id", getattr(conn, "session_id", None))
    await conn.websocket.send(json.dumps(payload, ensure_ascii=False))


async def handle_persona_message(
    conn: "ConnectionHandler", msg_json: Dict[str, Any]
) -> None:
    from core import cards
    state = msg_json.get("state", "set")
    if cards.enabled and state=="scan":
        result=await cards.scan(conn,msg_json.get("uid"))
        await _send_persona_response(conn,dict(state=state,dynamic=True,**result))
        return
    preset_id = persona_utils.normalize_preset_id(msg_json.get("preset_id"))
    current_preset_id = getattr(conn, "persona_id", None)

    # 1) 消息结构校验（未知 state / 缺少合法 preset_id 均明确拒绝）
    if state not in _PERSONA_STATES:
        conn.logger.bind(tag=TAG).warning(f"人设消息 state 非法: {state!r}")
        await _send_persona_response(
            conn,
            {
                "state": state,
                "status": "error",
                "code": "invalid_request",
                "message": "不支持的人设消息 state，应为 set",
                "preset_id": msg_json.get("preset_id"),
                "current_preset_id": current_preset_id,
            },
        )
        return
    if preset_id is None:
        conn.logger.bind(tag=TAG).warning("人设消息缺少有效的 preset_id")
        await _send_persona_response(
            conn,
            {
                "state": state,
                "status": "error",
                "code": "invalid_request",
                "message": "缺少有效的 preset_id（非空字符串）",
                "preset_id": msg_json.get("preset_id"),
                "current_preset_id": current_preset_id,
            },
        )
        return

    # 2) 功能开关
    if not persona_utils.is_persona_enabled(conn.config):
        conn.logger.bind(tag=TAG).warning("收到人设切换请求，但当前配置未启用 persona")
        await _send_persona_response(
            conn,
            {
                "state": state,
                "status": "error",
                "code": "persona_disabled",
                "message": "服务器未启用可切换人设",
                "preset_id": preset_id,
                "current_preset_id": current_preset_id,
            },
        )
        return

    # 3) 白名单校验：只允许 config.persona.presets 中的 ID
    resolved = persona_utils.resolve_preset(conn.config, preset_id)
    if resolved is None:
        conn.logger.bind(tag=TAG).info(
            f"拒绝未知人设 ID: {preset_id}，当前人设: {current_preset_id}"
        )
        await _send_persona_response(
            conn,
            {
                "state": state,
                "status": "error",
                "code": "unknown_preset",
                "message": "未知的人设 ID，未切换，保留原人设",
                "preset_id": preset_id,
                "current_preset_id": current_preset_id,
            },
        )
        return

    # 4) 应用白名单人设：只改 system 提示词，下一轮对话生效
    resolved_id, preset = resolved
    try:
        if cards.enabled:
            async with cards.locks.setdefault(conn, cards.asyncio.Lock()):
                await cards.change(conn,resolved_id)
        else:
            conn.apply_persona(resolved_id, preset)
    except Exception as e:
        conn.logger.bind(tag=TAG).error(f"应用人设失败: {e}")
        await _send_persona_response(
            conn,
            {
                "state": state,
                "status": "error",
                "code": "internal_error",
                "message": "应用人设失败，保留原人设",
                "preset_id": preset_id,
                "current_preset_id": current_preset_id,
            },
        )
        return

    name = persona_utils.get_preset_name(resolved_id, preset)
    conn.logger.bind(tag=TAG).info(f"人设切换成功: {resolved_id}（{name}），下一轮对话生效")
    await _send_persona_response(
        conn,
        {
            "state": state,
            "status": "success",
            "preset_id": resolved_id,
            "name": name,
            "current_preset_id": resolved_id,
            "applied": "next_turn",
        },
    )
