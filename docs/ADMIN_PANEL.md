# 管理员面板

## 启用

在 `.env` 中设置三个独立值：

```dotenv
PARSEHUB_ADMIN_TOKEN=管理员登录密钥
PARSEHUB_TOKEN_SECRET=Cookie加密和媒体签名密钥
PARSEHUB_ADMIN_DB_PATH=./data/parsehub-admin.db
```

启动后访问 `https://你的域名/admin`。管理接口使用 `X-Admin-Token`，不要把管理面板暴露在没有 HTTPS 的公网入口。

各平台所需字段和浏览器获取步骤见 [`COOKIE_GUIDE.md`](COOKIE_GUIDE.md)。

## 导航与重试

- 登录后可通过“密钥”“平台配置”“热榜”快速跳转。某个分区加载失败时，在该分区点击“重试”，其他分区仍可使用。
- 管理员密钥保存在当前标签页的 `sessionStorage`。恢复登录时遇到网络或服务故障，可点击“重试上次登录”。退出或服务器确认管理员密钥无效后需要重新登录。

## 平台凭据

- 缺少必需 Cookie 的平台优先显示。可按“缺少必需 Cookie”“已配置 Cookie”或“已配置代理”筛选，点击对应行的“编辑”修改配置。
- 支持为每个平台保存 Cookie 和解析代理。
- Cookie 和代理均使用由 `PARSEHUB_TOKEN_SECRET` 派生的 Fernet 密钥加密后存入 SQLite。
- 列表显示 Cookie 配置状态和代理的协议、主机与端口。代理口令和 Cookie 内容只写入。
- 编辑时将 Cookie 或代理留空会保留该项。勾选“移除已保存的代理”可单独删除代理。“清除配置”同时删除 Cookie 和代理。
- 解析请求会在运行时读取对应平台配置，不需要重启 API。
- 更换 `PARSEHUB_TOKEN_SECRET` 后旧 Cookie 无法解密，已生成的动态 API Key 摘要也无法再匹配；应重新录入 Cookie 并重新生成 Key。

## API Key

- 创建时可以设置名称和独立每日额度。
- API Key 明文只在创建响应中返回一次，数据库只保存 HMAC 摘要和前缀。
- 可随时启用、停用或永久删除 Key。
- 列表显示创建时间、最后使用时间和日额度。
- `PARSEHUB_API_KEYS` 中的静态 Key 仍然有效，便于故障恢复，但不会出现在面板列表中。

## 数据持久化

Compose 使用 `admin-data` 卷挂载 `/data`。用迁移脚本保存管理数据库一致性快照与原密钥。具体命令见 [VPS 部署指南](VPS_DEPLOY.md)。
