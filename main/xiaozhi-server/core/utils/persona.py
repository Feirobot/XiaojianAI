"""人设（persona）配置解析与提示词构建。

服务端配置示例（config.yaml，可由 data/.config.yaml 覆盖）：

persona:
  enabled: true          # false 时不接受人设切换消息
  default: xiaojian      # 连接建立时默认使用的人设 ID；留空则沿用 prompt
  presets:
    xiaojian:
      name: 小健
      prompt: |
        你是“小健”……

约束：
- 只有存在于 presets 中且 prompt 非空的 ID 才能被设备切换（白名单校验）。
- 提示词会被 agent-base-prompt.txt 模板包装后写入对话 system 消息。
- 本模块不读取网络、不接触密钥，可在测试中独立使用。
"""

from typing import Any, Dict, Optional, Tuple

TAG = __name__

PERSONA_CONFIG_KEY = "persona"


def get_persona_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """返回 persona 配置段（不存在或类型错误时返回空 dict）。"""
    section = config.get(PERSONA_CONFIG_KEY) if isinstance(config, dict) else None
    return section if isinstance(section, dict) else {}


def is_persona_enabled(config: Dict[str, Any]) -> bool:
    """人设切换是否启用。

    未配置 persona 段时视为未启用；配置了则默认启用（可用 enabled: false 关闭）。
    """
    section = get_persona_config(config)
    if not section:
        return False
    return bool(section.get("enabled", True))


def get_presets(config: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """返回合法人设映射：{preset_id: preset}，过滤掉结构不合法的条目。"""
    presets = get_persona_config(config).get("presets")
    if not isinstance(presets, dict):
        return {}
    valid: Dict[str, Dict[str, Any]] = {}
    for preset_id, preset in presets.items():
        if not isinstance(preset_id, str) or not preset_id.strip():
            continue
        if not isinstance(preset, dict):
            continue
        if not isinstance(preset.get("prompt"), str) or not preset["prompt"].strip():
            continue
        valid[preset_id.strip()] = preset
    return valid


def normalize_preset_id(raw: Any) -> Optional[str]:
    """把设备上送的人设 ID 归一化为字符串；非法输入返回 None。"""
    if not isinstance(raw, str):
        return None
    preset_id = raw.strip()
    return preset_id or None


def resolve_preset(
    config: Dict[str, Any], preset_id: str
) -> Optional[Tuple[str, Dict[str, Any]]]:
    """按 ID 精确查找白名单内的人设，未命中返回 None。"""
    if not preset_id:
        return None
    preset = get_presets(config).get(preset_id)
    if preset is None:
        return None
    return preset_id, preset


def resolve_default_preset(
    config: Dict[str, Any],
) -> Optional[Tuple[str, Dict[str, Any]]]:
    """解析默认人设；未配置 default 或 default 不在白名单内时返回 None。"""
    if not is_persona_enabled(config):
        return None
    default_id = normalize_preset_id(get_persona_config(config).get("default"))
    if default_id is None:
        return None
    return resolve_preset(config, default_id)


def get_preset_name(preset_id: str, preset: Dict[str, Any]) -> str:
    """人设展示名；未配置 name 时回退为 ID。"""
    name = preset.get("name")
    if isinstance(name, str) and name.strip():
        return name.strip()
    return preset_id


def build_persona_prompt(preset: Dict[str, Any]) -> str:
    """把预设渲染成提示词正文（只做白名单内预设的本地文本替换）。"""
    prompt = preset.get("prompt")
    if not isinstance(prompt, str):
        return ""
    prompt = prompt.strip()
    name = preset.get("name")
    if isinstance(name, str) and name.strip():
        prompt = prompt.replace("{{assistant_name}}", name.strip())
    return prompt
