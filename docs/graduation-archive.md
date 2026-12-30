# 小健 AI｜毕业设计代码归档

归档日期：2026-12-18（北京时间）。当时的独立快照保留在 archive/graduation-2026-12，后续更新见 main，临时副本的敏感值已替为配置或占位。

- main/xiaozhi-server/：Python 实时语音、设备协议、人设切换、NFC 卡片和管理控制台。
- main/xiaozhi-server/core/chat_history.py：SQLite 文字历史；不存语音音频。
- main/xiaozhi-server/core/wakewords.py：保存唤醒词、打包和下发资源，不自动重启设备。
- ops/hangzhou-login/：独立登录网关与 HTML 登录页。
- firmware/：固定上游基准的固件差异包、六段中文提示音和本地样例。

启动前请自行设置语音服务凭据、设备认证、TLS 和回环入口。配置唤醒资源下发还需要 XJ_ASSET_ORIGIN（自己的设备下载入口 HTTPS origin）、受保护的资源路由、自己的 base-assets.bin 和 mn5q8_cn 模型数据。模型、生成产物、生产配置、卡片 UID、私钥、对话数据库、原始聊天和个人照片不在归档。

项目核验过 HTTPS OTA、WSS 握手、管理登录和资源下载。域名路径的连接重置成因未证实；PN532 曾无 I²C ACK，刷卡切换仍需完成整机验收；首次真实对话落库和自定义词实机识别仍待确认。
