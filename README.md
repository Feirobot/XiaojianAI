# 小健AI

基于 ESP32-S3 与 NFC 的便携式语音交互终端。设备通过 Wi-Fi 连接 OpenWrt 上的自建 Python 服务，由服务端接入豆包实时语音模型。

## 开发进度

已完成基础语音链路和三种人设的服务端回执验证。计划由 PN532 读取两张实体卡，分别切换到英语老师和好奇小男孩，默认角色为小健。设备固件、实体卡切换和主动结束对话的实机验收仍在计划中。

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
