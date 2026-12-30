# 小健 AI

ESP32-S3 通过 Wi-Fi 和加密 WebSocket 连接杭州阿里云 ECS 上的 Docker 语音服务。服务端调用豆包实时语音 API，设备播放返回的音频。OpenWrt 用于早期局域网联调。

## 代码入口

- [设备固件与 PN532 读卡测试](firmware/README.md) · [超时后唤醒实测](docs/wakeup-tests.md)
- [网页管理后台](main/xiaozhi-server/core/console.html) · [卡片绑定与音色](main/xiaozhi-server/core/cards.py) · [对话记录](main/xiaozhi-server/core/chat_history.py)
- [设备连接与超时释放](main/xiaozhi-server/core/connection.py) · [豆包实时语音](main/xiaozhi-server/core/providers/doubao_realtime.py) · [登录网关](ops/hangzhou-login/)

在网页里配置角色、音色和语速，绑定 NFC 卡。设备读卡后由服务端匹配角色，未绑定卡不覆盖当前角色。服务器配置提供 22 个音色选项，实际可用性取决于语音服务授权。

部署时请自行配置 XJ_ADMIN_ORIGIN 和 XJ_ASSET_ORIGIN、设备认证、TLS 及语音服务凭据。仓库保留下列早期设计和测试材料，实际部署以杭州版本为准。

- [开发计划与系统架构](小健-执行计划.md)
- [本地服务配置](docs/xiaojian-server-local-setup.md)
- [人设切换协议](docs/xiaojian-persona-protocol.md)
- [局域网回执记录](小健联调/回执记录.txt)

## 验证

按本地服务配置准备 Python 环境，在 main/xiaozhi-server 下运行：

~~~sh
python tools/xiaojian_mock_verify.py
~~~

局域网复测脚本位于小健联调目录，运行前请核对测试服务器地址。真实凭证仅在部署环境配置。

## 来源

服务端基于 [xiaozhi-esp32-server](https://github.com/xinnan-tech/xiaozhi-esp32-server/tree/8f2dda0) v0.9.8，保留 [MIT 许可证](LICENSE)。本仓库收录语音服务相关代码及小健定制，不包含上游管理网站、示例音乐和实际部署数据。

## 毕业设计归档

[代码与验证说明](docs/graduation-archive.md) · [ESP32-S3 固件](firmware/README.md)
