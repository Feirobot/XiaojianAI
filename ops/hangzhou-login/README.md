# 管理员登录网关

gateway.py 的 create_app() 是 WSGI 入口；login.html 是独立登录页。通过 HTTPS 安全 Cookie、SQLite 会话及本机已有的认证服务隔离管理访问。回环上游和管理端不应与设备 OTA/WSS 公网端口混用。

通过 XJ_ADMIN_ORIGIN 设置本机部署对外的 HTTPS origin，不带路径；XJ_SESSION_DB 可覆盖会话库位置。认证账户、证书、反代及服务配置由部署者单独提供；归档没有生产地址、凭据或现有会话。这不是一份无需本地配置即可上线的部署包。
