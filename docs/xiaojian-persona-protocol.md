# “小健”服务端 · 人设切换协议（设备端消息格式）

适用版本：`main/xiaozhi-server`（上游小智 v0.9.8），第一批服务端开发交付。

设备通过原有 WebSocket 通道发送一条普通文本 JSON 帧即可切换人设，不需要新端口、
不需要改动 hello 报文，也不要求设备端先升级协议版本。

---

## 1. 传输与兼容性

- 通道：与 `hello` / `listen` / `abort` 相同的 WebSocket 文本帧（`ws://<IP>:8000/xiaozhi/v1/`）。
- 帧格式：UTF-8 编码的 JSON 对象，字段 `type` 为 `"persona"`。
- 旧小智客户端：不发送 `persona` 消息时行为完全不变；服务端只是多注册了一个消息类型，
  `hello`、`listen`、音频帧、`abort` 等旧消息的格式与语义均未改动。
- 服务端不会主动下发 `persona` 消息（只有设备请求后才有应答），因此旧客户端不会收到未知新消息。

## 2. 请求

```json
{"type": "persona", "state": "set", "preset_id": "english_teacher"}
```

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `type` | string | 是 | 固定 `"persona"` |
| `state` | string | 否 | 目前仅支持 `"set"`；缺省按 `"set"` 处理 |
| `preset_id` | string | 是 | 人设白名单 ID，去掉首尾空白后与配置精确匹配（区分大小写） |

## 3. 成功应答

```json
{
  "type": "persona",
  "state": "set",
  "status": "success",
  "preset_id": "english_teacher",
  "name": "英语老师",
  "current_preset_id": "english_teacher",
  "applied": "next_turn",
  "session_id": "6f0c1d2e-..."
}
```

| 字段 | 说明 |
| --- | --- |
| `status` | `"success"` |
| `preset_id` | 已生效的人设 ID |
| `name` | 人设展示名，可直接显示在设备屏幕上 |
| `current_preset_id` | 当前生效的人设 ID（成功后与 `preset_id` 相同） |
| `applied` | 固定 `"next_turn"`：表示从下一轮对话开始生效 |
| `session_id` | 当前 WebSocket 会话 ID，便于设备端按会话过滤 |

## 4. 失败应答

```json
{
  "type": "persona",
  "state": "set",
  "status": "error",
  "code": "unknown_preset",
  "message": "未知的人设 ID，未切换，保留原人设",
  "preset_id": "no_such_persona",
  "current_preset_id": "english_teacher",
  "session_id": "6f0c1d2e-..."
}
```

| `code` | 触发条件 | 结果 |
| --- | --- | --- |
| `unknown_preset` | `preset_id` 不在服务端白名单中 | 拒绝，保留原人设 |
| `invalid_request` | `state` 非 `set`，或 `preset_id` 缺失/非字符串/全空白 | 拒绝，保留原人设 |
| `persona_disabled` | 服务端 `persona.enabled: false` | 拒绝，保留原人设 |
| `internal_error` | 服务端应用人设时出现内部异常 | 拒绝，保留原人设 |

失败时 `current_preset_id` 表示仍然生效的旧人设，方便设备把屏幕状态回滚。

## 5. 生效语义

1. **白名单**：只接受 `config.yaml`（或 `data/.config.yaml`）中
   `persona.presets` 下配置且 `prompt` 非空的人设 ID。
2. **下一轮生效**：切换只替换对话的 system 提示词，不重建连接、不打断当前正在生成或正在
   播报的回复。当前轮的 LLM 请求已经带走了旧提示词，下一轮（下一次大模型调用）才使用新提示词。
3. **拒绝保留原人设**：校验失败时不会修改任何提示词；设备可继续用旧人设对话。
4. **连接级作用域**：人设是每个 WebSocket 连接独立的；重连后回到服务端默认人设
   （`persona.default`）。如果设备需要记住上次选择，请由设备端在重连后重新发送一次。

## 6. 服务端配置

默认配置位于 `main/xiaozhi-server/config.yaml` 的 `persona` 段：

```yaml
persona:
  enabled: true          # false 时所有切换请求返回 persona_disabled
  default: xiaojian      # 连接建立时使用的默认人设
  presets:
    xiaojian:            # 白名单 ID
      name: 小健
      prompt: |
        ……（提示词正文）
    english_teacher:
      name: 英语老师
      prompt: |
        我是{{assistant_name}}，……
```

- 新增人设：在 `presets` 下增加 `<id>:`，填写 `name` 与 `prompt`，重启服务端后生效。
- `prompt` 中的 `{{assistant_name}}` 会被替换为 `name`。
- 默认配置中已内置三个可切换人设：`xiaojian`（小健，默认）、`english_teacher`（英语老师）、
  `curious_boy`（好奇小男孩）。
- 单人设部署可把 `enabled` 设为 `false`，旧客户端完全不受影响。

## 7. 设备端接入示例（伪代码）

```c
// 假设 NFC 卡 UID 已在设备端维护成“卡 -> 人设 ID”的映射
static const char *persona_id_for_card(uint8_t *uid) {
    if (uid_matches(uid, CARD_UID_XIAOJIAN))       return "xiaojian";
    if (uid_matches(uid, CARD_UID_ENGLISH_TEACHER))return "english_teacher";
    return NULL;                       // 未知卡：不发送，屏幕提示未知
}

void on_card_tapped(uint8_t *uid) {
    const char *id = persona_id_for_card(uid);
    if (id == NULL) { ui_show_unknown_card(); return; }

    cJSON *root = cJSON_CreateObject();
    cJSON_AddStringToObject(root, "type", "persona");
    cJSON_AddStringToObject(root, "state", "set");
    cJSON_AddStringToObject(root, "preset_id", id);
    send_text_frame(cJSON_PrintUnformatted(root));   // 走现有小智 WebSocket 文本帧
    cJSON_Delete(root);
}

// 收到 type == "persona" 的文本帧时：
void on_persona_ack(cJSON *msg) {
    if (strcmp(cJSON_GetStringValue(cJSON_GetObjectItem(msg, "status")), "success") == 0) {
        ui_show_persona(cJSON_GetStringValue(cJSON_GetObjectItem(msg, "name")));
        // applied == "next_turn"：设备无需等待本轮回复结束，下一轮自动使用新人设
    } else {
        // code = unknown_preset / invalid_request / persona_disabled / internal_error
        ui_show_persona_unchanged();  // 可读取 current_preset_id 回滚屏幕状态
    }
}
```

- 设备端建议为应答设置 2~3 秒超时；超时按“未确认”处理，屏幕保持原人设。
- 本轮验证不依赖 PN532：服务端协议可直接用模拟客户端（见下节）验证；
  读卡与三张卡模拟属于下一批设备端工作。

## 8. 验证结果（本轮）

`main/xiaozhi-server/tools/xiaojian_mock_verify.py` 使用真实服务端 WebSocket 代码路径 +
假 VAD/ASR/LLM/TTS/Intent 模拟设备，已验证：

- hello 握手与旧客户端对话不受影响；
- 默认人设 `xiaojian` 生效；
- 回复进行中发送合法切换：收到 `status=success, applied=next_turn`，当前轮仍用旧人设；
- 下一轮 LLM system 提示词切换为新的人设；
- 未知 ID 返回 `unknown_preset`，原人设保留且下一轮仍生效；
- 缺少 `preset_id` 返回 `invalid_request`；
- 未知消息类型不影响连接后续对话。

运行方式见 `docs/xiaojian-server-local-setup.md` 第 4 节。

## 9. 待实测项

- 真实设备（ESP32-S3 原型）发送 `persona` 帧、解析应答、刷新屏幕的完整链路；
- 三张 NFC 卡（含未知卡、重复贴卡、贴卡打断播报）的实际交互；
- PN532 硬件接入后 UID -> 人设 ID 映射与防抖策略；
- 真实火山引擎 ASR/LLM/TTS 链路上的切换时机与音色表现（是否随人设切换音色另行确认）。
