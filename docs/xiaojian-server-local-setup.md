# “小健”服务端 · Windows 本地启动说明

本文只覆盖第一批服务端开发：在 Windows 上启动 `main/xiaozhi-server`（小智 v0.9.8 服务端），
复用仓库已有的火山引擎语音识别、火山方舟大模型、豆包语音合成适配器，并验证人设切换协议。

**本轮边界**：不修改 Windows 防火墙、不部署公网、不烧录/操作硬件、不接入 PN532；
PN532 与屏幕联调属于下一批设备端工作。

---

## 1. 目录与环境现状

| 项目 | 位置 / 说明 |
| --- | --- |
| 服务端检出 | `main/xiaozhi-server`（上游 xiaozhi-esp32-server v0.9.8） |
| Python | 3.10.22，虚拟环境 `main/xiaozhi-server/.venv`（由 uv 创建） |
| ffmpeg | 本机已通过 winget 安装（`ffmpeg -version` 可用） |
| libopus | **本机尚未安装**；真实音频链路启动前需补齐（见第 6 节） |
| 真实密钥 | 只放本地 `main/xiaozhi-server/data/.config.yaml`（已被 `.gitignore` 忽略） |

如果以后需要重建虚拟环境（当前已有可跳过）：

```powershell
cd main\xiaozhi-server
uv venv --python 3.10 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

## 2. 准备本地配置（不含真实密钥）

1. 复制无密钥样例：

   ```powershell
   cd main\xiaozhi-server
   Copy-Item config.xiaojian.example.yaml data\.config.yaml
   ```

2. 打开 `data/.config.yaml`，把 `<...>` 占位替换成自己的火山引擎信息：

   - `ASR.DoubaoStreamASR`：火山引擎语音服务 `appid` / `access_token`
   - `LLM.DoubaoLLM`：火山方舟 `api_key`、`model_name`（模型名或推理接入点 ID）
   - `TTS.DoubaoTTS`：火山引擎语音服务 `appid` / `access_token` / `voice`（音色 ID）

3. 注意事项：

   - `data/.config.yaml` 必须是合法 YAML 映射；**空文件会导致启动失败**，最小内容为 `{}`。
   - 不要把 `data/.config.yaml`、密钥、截图提交到仓库或贴到聊天里。
   - 仓库中的 `config.xiaojian.example.yaml` 只含占位符，可以安全复制/提交。
   - 保持 `server.websocket` 为 `config.yaml` 的默认占位值即可：OTA 接口会按设备请求来源 IP
     自动生成局域网 WebSocket 地址，不需要写死本机 IP。

## 3. 启动服务端

```powershell
cd main\xiaozhi-server
.\.venv\Scripts\python.exe app.py
```

启动成功后日志中应出现：

```text
OTA接口是        http://<本机局域网IP>:8003/xiaozhi/ota/
Websocket地址是  ws://<本机局域网IP>:8000/xiaozhi/v1/
```

- 设备端（下一批）在配网/OTA 时填写上面的 OTA 地址即可拿到 WebSocket 地址。
- 按 `Ctrl+C` 停止服务；服务会尝试正常关闭任务。
- **不要**为了让设备连上而修改 Windows 防火墙；如果局域网访问受限，由使用者自行决定如何处理。

## 4. 无密钥、无联网模型、无 PN532 的验证

仓库内提供了模拟设备客户端脚本，用真实 WebSocket 服务端代码路径验证人设切换协议，
但把 VAD / ASR / LLM / TTS / Intent 全部替换为进程内假实现：

- 不调用火山引擎/方舟等任何付费 API，也不需要真实密钥；
- 需要联网模型、屏幕与 PN532 才能做的内容不在该验证范围；
- 脚本会给 `opuslib_next` 打桩，因此本机即使没有 libopus 也能跑（音频链路不参与验证）。

运行：

```powershell
cd main\xiaozhi-server
.\.venv\Scripts\python.exe tools\xiaojian_mock_verify.py
```

期望结果（退出码 0，节选）：

```text
[1] 握手：旧小智客户端 hello 流程
  [PASS] hello 应答包含 session_id
[2] 默认人设：第一轮对话使用 config.persona.default = xiaojian
  [PASS] 第一轮 system 提示词包含默认人设“小健”
[3] 回复进行中切换人设：明确应答，且当前轮不被打断
  [PASS] 合法人设返回 status=success
  [PASS] 正在进行的当前轮仍使用旧人设（未被打断）
[4] 下一轮生效：第二轮对话使用新提示词
  [PASS] 第二轮 system 提示词已切换为“英语老师”
[5] 未知人设 ID：拒绝并保留原人设
  [PASS] 拒绝后下一轮仍保留原人设
[6] 非法请求：缺少 preset_id 明确拒绝
[7] 兼容性：未知消息类型不影响连接与后续对话
全部用例通过。
```

> 说明：服务端导入链要求 `data/.config.yaml` 存在；脚本缺失时会自动创建只含 `{}` 的空白配置。
> 该文件在 `data/` 下，已被 `.gitignore` 忽略。

## 5. 真实火山引擎链路联调清单（待实测）

在填好密钥、补齐 libopus 后，按顺序验证：

1. **启动**：`python app.py` 无异常，OTA 与 WebSocket 地址正常打印。
2. **语音识别**：设备说“你好”，服务端日志出现 ASR 识别文本（`DoubaoStreamASR`）。
3. **大模型**：识别文本进入 `DoubaoLLM`，回复开始流式返回。
4. **语音合成**：`DoubaoTTS` 返回音频，设备端有声音。
5. **默认人设**：首轮回复体现“小健”的自我介绍（问“你是谁”）。
6. **人设切换**：设备发送 `persona` 消息，收到 `status=success` 应答，下一轮回答体现新提示词；
   发送未知 ID 收到 `status=error, code=unknown_preset` 且原人设保留。
7. **旧客户端**：不做任何改造的小智客户端仍可正常 hello/listen/对话。

## 6. 已知前置条件与常见问题

### libopus 缺失

现象：

```text
Exception: Could not find Opus library. Make sure it is installed.
```

原因：`opuslib_next` 依赖本机 libopus。Windows 可选处理方式：

- 已装 conda 的环境：`conda install -c conda-forge libopus`；
- 或获取 Windows x64 的 `opus.dll`，放到 PATH 能找到的目录（或与 Python 进程同目录），
  用以下命令确认能被找到：

  ```powershell
  .\.venv\Scripts\python.exe -c "from ctypes.util import find_library; print(find_library('opus'))"
  ```

> 当前这台机器没有 libopus，因此“真实音频链路”属于待实测项；模拟客户端验证不受影响。

### 启动报 `找不到 data/.config.yaml`

按第 2 节复制样例，或创建内容为 `{}` 的文件即可。

### 密钥安全

- 密钥只写在 `data/.config.yaml`；`.gitignore` 已忽略该路径、`*.config.yaml` 与 `.secrets.yaml`。
- 本仓库新增的样例、文档、测试脚本都不含真实密钥，也不会打印密钥。

## 7. 相关文档

- 人设切换协议与设备端消息格式：`docs/xiaojian-persona-protocol.md`
- 无密钥配置样例：`main/xiaozhi-server/config.xiaojian.example.yaml`
- 模拟验证脚本：`main/xiaozhi-server/tools/xiaojian_mock_verify.py`
