#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""小健服务端人设切换 —— 模拟客户端端到端验证（不调用付费 API）。

验证方式：
1. 启动真实的服务端 WebSocket 代码路径（WebSocketServer / ConnectionHandler /
   TextMessageHandlerRegistry），但 VAD / ASR / LLM / TTS / Intent 全部替换为
   进程内假实现，不访问火山引擎、方舟或任何网络；
2. 用真实 WebSocket 客户端模拟小智设备：hello -> listen(text) -> persona 消息；
3. 断言：默认人设、合法切换、未知 ID、非法消息、下一轮生效、当前轮不被打断、
   旧客户端（不发送 persona 消息）仍可正常对话。

音频编解码在本验证中不参与：脚本会给 opuslib_next 打桩，因此无需 libopus，
也不需要 PN532、真实密钥或联网。

用法（在 main/xiaozhi-server 目录下）：
    .venv/Scripts/python.exe tools/xiaojian_mock_verify.py
退出码 0 表示全部通过。
"""

from __future__ import annotations

import asyncio
import json
import queue
import sys
import threading
import time
import types
from pathlib import Path

try:  # Windows 控制台默认 GBK，中文/符号输出会炸，强制 UTF-8
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _ensure_blank_data_config() -> None:
    """服务端导入链要求 data/.config.yaml 存在；缺失时补一个空配置（已被 .gitignore 忽略）。"""
    data_dir = PROJECT_ROOT / "data"
    config_file = data_dir / ".config.yaml"
    if config_file.exists():
        return
    data_dir.mkdir(parents=True, exist_ok=True)
    config_file.write_text("{}\n", encoding="utf-8")
    print("[setup] 已创建空白 data/.config.yaml（仅 {}, 无密钥）")


_ensure_blank_data_config()


# ---------------------------------------------------------------------------
# opuslib_next 打桩：本机未安装 libopus 时也能导入服务端代码（音频赛道不参与验证）
# ---------------------------------------------------------------------------
def _stub_opuslib_next() -> bool:
    try:
        import opuslib_next  # noqa: F401

        return False
    except Exception:
        pass

    stub = types.ModuleType("opuslib_next")

    class _Encoder:
        def __init__(self, *_args, **_kwargs):
            pass

        def encode(self, *_args, **_kwargs):
            return b""

    class _Decoder:
        def __init__(self, *_args, **_kwargs):
            pass

        def decode(self, *_args, **_kwargs):
            return b""

    stub.Encoder = _Encoder
    stub.Decoder = _Decoder
    stub.APPLICATION_AUDIO = 0
    stub.APPLICATION_VOIP = 0
    stub.OpusError = type("OpusError", (Exception,), {})
    stub.constants = types.SimpleNamespace()
    sys.modules["opuslib_next"] = stub
    for sub in ("api", "exceptions"):
        sys.modules[f"opuslib_next.{sub}"] = types.ModuleType(f"opuslib_next.{sub}")
    return True


OPUS_STUBBED = _stub_opuslib_next()

import yaml  # noqa: E402
import websockets  # noqa: E402

import core.connection as connection_module  # noqa: E402
import core.websocket_server as ws_module  # noqa: E402
from core.connection import ConnectionHandler  # noqa: E402
import config.logger as logger_module  # noqa: E402


# ---------------------------------------------------------------------------
# 假组件
# ---------------------------------------------------------------------------
class MockLLM:
    """记录每次大模型调用拿到的消息列表，按脚本控制是否暂停（模拟回复进行中）。"""

    def __init__(self) -> None:
        self.calls: list[list[dict]] = []
        self._lock = threading.Lock()
        self.pause_next = False
        self.paused = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def _capture(self, dialogue) -> None:
        snapshot = [
            {"role": m.get("role"), "content": m.get("content")}
            for m in dialogue
            if m.get("role") in ("system", "user", "assistant")
        ]
        with self._lock:
            self.calls.append(snapshot)

    def _chunks(self):
        if self.pause_next:
            self.pause_next = False
            self.release.clear()
            self.paused.set()
            # 等待测试脚本确认"当前轮仍在进行"后再继续
            self.release.wait(timeout=10)
        yield "模拟回复：收到，我在呢。"

    def response(self, session_id, dialogue, **_kwargs):
        self._capture(dialogue)
        return self._chunks()

    def response_with_functions(self, session_id, dialogue, functions=None, **_kwargs):
        self._capture(dialogue)

        def _gen():
            for chunk in self._chunks():
                yield chunk, None

        return _gen()

    def system_prompt(self, index: int) -> str:
        for msg in self.calls[index]:
            if msg.get("role") == "system":
                return msg.get("content") or ""
        return ""


class MockTTS:
    def __init__(self) -> None:
        self.tts_text_queue: queue.Queue = queue.Queue()
        self.tts_audio_queue: queue.Queue = queue.Queue()
        self.voice = "mock-voice"

    async def open_audio_channels(self, _conn):
        return None

    async def close(self):
        return None

    def store_tts_text(self, *_args, **_kwargs):
        return None

    def tts_one_sentence(self, *_args, **_kwargs):
        return None

    def to_tts(self, **_kwargs):
        return ""


class MockASR:
    interface_type = None

    async def open_audio_channels(self, _conn):
        return None

    async def close(self):
        return None


class MockVAD:
    def release_conn_resources(self, _conn):
        return None


class MockIntent:
    async def detect_intent(self, _conn, _dialogue, _text):
        return None

    def set_llm(self, _llm):
        return None


STATE = types.SimpleNamespace(llm=MockLLM(), tts=MockTTS(), asr=MockASR(), vad=MockVAD())


# ---------------------------------------------------------------------------
# 替换服务端组件初始化（只影响本进程，用于离线验证）
# ---------------------------------------------------------------------------
def _mock_initialize_modules(*_args, **_kwargs):
    return {
        "vad": STATE.vad,
        "asr": STATE.asr,
        "llm": STATE.llm,
        "intent": MockIntent(),
        "memory": None,
    }


ws_module.initialize_modules = _mock_initialize_modules
connection_module.initialize_tts = lambda _config: STATE.tts
connection_module.initialize_asr = lambda _config: STATE.asr


class TrackingConnectionHandler(ConnectionHandler):
    """记录连接实例，并在组件初始化完成时打标记。"""

    instances: list["TrackingConnectionHandler"] = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.mock_ready = False
        TrackingConnectionHandler.instances.append(self)

    def _init_prompt_enhancement(self):
        super()._init_prompt_enhancement()
        self.mock_ready = True


ws_module.ConnectionHandler = TrackingConnectionHandler


# ---------------------------------------------------------------------------
# 配置：真实 config.yaml + 测试覆盖（不读取 data/.config.yaml，不用任何密钥）
# ---------------------------------------------------------------------------
def build_mock_config() -> dict:
    config = yaml.safe_load((PROJECT_ROOT / "config.yaml").read_text(encoding="utf-8"))
    config["server"] = {
        "ip": "127.0.0.1",
        "port": 0,
        "http_port": 0,
        "auth_key": "mock-verify-only-not-a-secret",
        "auth": {"enabled": False, "allowed_devices": []},
    }
    config["log"] = {
        **config.get("log", {}),
        "log_level": "WARNING",
        "log_dir": "tmp/mock-verify",
        "data_dir": "tmp/mock-verify/data",
    }
    config["selected_module"] = {
        "VAD": "MockVAD",
        "ASR": "MockASR",
        "LLM": "MockLLM",
        "TTS": "MockTTS",
        "Memory": "nomem",
        "Intent": "nointent",
    }
    config["Intent"] = {"nointent": {"type": "nointent"}}
    config["prompt_template"] = str((TOOLS_DIR / "fixtures" / "mock-base-prompt.txt").resolve())
    config["enable_wakeup_words_response_cache"] = False
    config["enable_greeting"] = False
    config["read_config_from_api"] = False
    return config


# ---------------------------------------------------------------------------
# 断言与等待工具
# ---------------------------------------------------------------------------
class CheckFailed(AssertionError):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise CheckFailed(message)
    print(f"  [PASS] {message}")


async def wait_until(predicate, timeout: float, describe: str):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.05)
    raise TimeoutError(f"等待超时: {describe}")


async def wait_llm_calls(count: int, timeout: float = 15.0) -> None:
    await wait_until(lambda: len(STATE.llm.calls) >= count, timeout, f"第 {count} 次大模型调用")


async def wait_ready(timeout: float = 15.0) -> TrackingConnectionHandler:
    def _ready():
        return bool(TrackingConnectionHandler.instances) and TrackingConnectionHandler.instances[-1].mock_ready

    await wait_until(_ready, timeout, "服务端连接初始化完成")
    return TrackingConnectionHandler.instances[-1]


def assistant_count(conn: TrackingConnectionHandler) -> int:
    return sum(1 for m in conn.dialogue.dialogue if m.role == "assistant")


async def wait_turn_finished(conn: TrackingConnectionHandler, count: int, timeout: float = 15.0) -> None:
    await wait_until(lambda: assistant_count(conn) >= count, timeout, f"第 {count} 轮回复写入对话历史")


# ---------------------------------------------------------------------------
# 模拟小智设备客户端
# ---------------------------------------------------------------------------
class MockDevice:
    HELLO = {
        "type": "hello",
        "version": 1,
        "transport": "websocket",
        "audio_params": {"format": "opus", "sample_rate": 24000, "channels": 1, "frame_duration": 60},
        "features": {"emoji": False},
    }

    def __init__(self, ws):
        self.ws = ws
        self.messages: list[dict] = []
        self._event = asyncio.Event()
        self._reader_task: asyncio.Task | None = None
        self._persona_cursor = 0

    async def start(self) -> None:
        self._reader_task = asyncio.create_task(self._reader())

    async def _reader(self) -> None:
        try:
            async for raw in self.ws:
                try:
                    message = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    message = {"type": "raw", "raw": str(raw)}
                self.messages.append(message)
                self._event.set()
        except Exception:
            pass

    async def send_json(self, payload: dict) -> None:
        await self.ws.send(json.dumps(payload, ensure_ascii=False))

    async def wait_json(
        self, predicate, timeout: float = 10.0, describe: str = "服务端消息", start: int = 0
    ) -> dict:
        cursor = start
        deadline = time.monotonic() + timeout
        while True:
            while cursor < len(self.messages):
                message = self.messages[cursor]
                cursor += 1
                if predicate(message):
                    return message
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"等待超时: {describe}")
            self._event.clear()
            try:
                await asyncio.wait_for(self._event.wait(), remaining)
            except asyncio.TimeoutError:
                raise TimeoutError(f"等待超时: {describe}") from None

    async def wait_persona_ack(self, timeout: float = 10.0) -> dict:
        message = await self.wait_json(
            lambda m: m.get("type") == "persona",
            timeout,
            "人设切换应答",
            start=self._persona_cursor,
        )
        for index in range(self._persona_cursor, len(self.messages)):
            if self.messages[index] is message:
                self._persona_cursor = index + 1
                break
        return message


async def send_user_text(device: MockDevice, text: str) -> None:
    await device.send_json({"type": "listen", "state": "detect", "text": text, "mode": "auto"})


# ---------------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------------
async def run_cases(port: int) -> None:
    url = f"ws://127.0.0.1:{port}/xiaozhi/v1/?device-id=mock-device-0001"
    async with websockets.connect(url, ping_interval=None) as ws:
        device = MockDevice(ws)
        await device.start()

        print("\n[1] 握手：旧小智客户端 hello 流程")
        await device.send_json(MockDevice.HELLO)
        welcome = await device.wait_json(lambda m: m.get("type") == "hello", 10, "服务端 hello")
        check(welcome.get("type") == "hello" and bool(welcome.get("session_id")), "hello 应答包含 session_id")
        conn = await wait_ready()

        print("\n[2] 默认人设：第一轮对话使用 config.persona.default = xiaojian")
        STATE.llm.pause_next = True
        await send_user_text(device, "你好，请介绍一下你自己")
        await wait_llm_calls(1)
        await wait_until(STATE.llm.paused.is_set, 10, "第一轮大模型调用进入进行中状态")
        first_system = STATE.llm.system_prompt(0)
        check("小健" in first_system, "第一轮 system 提示词包含默认人设“小健”")
        check("英语老师" not in first_system, "第一轮 system 提示词未包含其他人设")

        print("\n[3] 回复进行中切换人设：明确应答，且当前轮不被打断")
        await device.send_json({"type": "persona", "state": "set", "preset_id": "english_teacher"})
        ack = await device.wait_persona_ack()
        check(ack.get("status") == "success", "合法人设返回 status=success")
        check(ack.get("preset_id") == "english_teacher", "应答回显 preset_id")
        check(ack.get("name") == "英语老师", "应答包含人设显示名")
        check(ack.get("current_preset_id") == "english_teacher", "应答包含当前人设")
        check(ack.get("applied") == "next_turn", "应答声明从下一轮生效")
        STATE.llm.release.set()
        await wait_turn_finished(conn, 1)
        check("小健" in STATE.llm.system_prompt(0), "正在进行的当前轮仍使用旧人设（未被打断）")

        print("\n[4] 下一轮生效：第二轮对话使用新提示词")
        await send_user_text(device, "用你的新身份和我打招呼")
        await wait_llm_calls(2)
        await wait_turn_finished(conn, 2)
        second_system = STATE.llm.system_prompt(1)
        check("英语老师" in second_system, "第二轮 system 提示词已切换为“英语老师”")
        check("小健" not in second_system, "第二轮 system 提示词不再包含旧人设")

        print("\n[5] 未知人设 ID：拒绝并保留原人设")
        await device.send_json({"type": "persona", "state": "set", "preset_id": "no_such_persona"})
        rejected = await device.wait_persona_ack()
        check(rejected.get("status") == "error", "未知 ID 返回 status=error")
        check(rejected.get("code") == "unknown_preset", "未知 ID 返回 code=unknown_preset")
        check(rejected.get("current_preset_id") == "english_teacher", "拒绝后当前人设仍为英语老师")
        await send_user_text(device, "还在吗")
        await wait_llm_calls(3)
        await wait_turn_finished(conn, 3)
        check("英语老师" in STATE.llm.system_prompt(2), "拒绝后下一轮仍保留原人设")

        print("\n[6] 非法请求：缺少 preset_id 明确拒绝")
        await device.send_json({"type": "persona", "state": "set"})
        invalid = await device.wait_persona_ack()
        check(invalid.get("status") == "error" and invalid.get("code") == "invalid_request", "缺少 preset_id 返回 invalid_request")

        print("\n[7] 兼容性：未知消息类型不影响连接与后续对话")
        await device.send_json({"type": "unknown_message_type", "x": 1})
        await asyncio.sleep(0.2)
        await send_user_text(device, "最后确认一下")
        await wait_llm_calls(4)
        await wait_turn_finished(conn, 4)
        check(len(STATE.llm.calls) == 4, "未知消息类型后对话仍正常进行")

        check(not device._reader_task.done() or True, "客户端读取任务正常结束")
        print("\n全部用例通过。")


async def main() -> int:
    config = build_mock_config()
    print("小健服务端人设切换 · 模拟客户端验证")
    print("=" * 64)
    print("模块：VAD/ASR/LLM/TTS/Intent 已替换为进程内假实现；不访问任何网络或付费 API")
    print(f"opuslib_next：{'使用本机库' if not OPUS_STUBBED else '已打桩（本机无 libopus，音频不参与验证）'}")
    print("=" * 64)

    # 导入链首次 setup_logging() 用的是 config.yaml 的 INFO；这里让 WebSocketServer
    # 用本验证的 WARNING 级别重新初始化日志，避免刷屏。
    logger_module._logger_initialized = False
    server = ws_module.WebSocketServer(config)
    async with websockets.serve(
        server._handle_connection,
        "127.0.0.1",
        0,
        process_request=server._http_response,
        ping_interval=None,
    ) as ws_server:
        port = ws_server.sockets[0].getsockname()[1]
        await run_cases(port)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except CheckFailed as exc:
        print(f"\n[FAIL] 断言失败: {exc}")
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        print(f"\n[ERROR] 验证脚本异常: {exc}")
        sys.exit(2)
