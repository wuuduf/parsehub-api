# 迁移到新 VPS

两个脚本配合，把整套部署（源码 + `.env` 密钥 + compose + 加密数据库）从旧机搬到新机。
数据库里的 Cookie 用 `PARSEHUB_TOKEN_SECRET` 加密，脚本会把 `.env` 一并打包，所以新机能正常解密——**归档是机密，只走安全渠道传输**。

## 1. 旧机：生成迁移包

```bash
cd /opt/parsehub-api
sh scripts/migrate-backup.sh              # 输出 parsehub-migrate-<时间>.tar.gz 到当前目录
# 可选：APP_DIR=/opt/parsehub-api OUT_DIR=/root sh scripts/migrate-backup.sh
```

归档内容（自包含）：项目源码、`.env`、`compose.deploy.yaml`、数据库一致性快照、以及 `migrate-deploy.sh` 本身。

## 2. 传到新机

```bash
scp -P <端口> /opt/parsehub-api/parsehub-migrate-*.tar.gz root@<新机IP>:/root/
```

## 3. 新机：一键恢复

前提：已装 Docker + compose 插件（`curl -fsSL https://get.docker.com | sh`）。

```bash
cd /root
tar xzf parsehub-migrate-*.tar.gz migrate-deploy.sh
sh migrate-deploy.sh --archive parsehub-migrate-*.tar.gz --domain parse.example.com
```

脚本会：解包到 `/opt/parsehub-api` → **检查端口冲突** → 构建镜像 → 恢复数据库 → 启动 → 健康检查 → 按新机现状打印反代配置提示。

### 端口冲突

应用只绑 `127.0.0.1:8000`。若该端口被占用，脚本会中止并提示换端口：

```bash
sh migrate-deploy.sh --archive parsehub-migrate-*.tar.gz --port 8090 --domain parse.example.com
```

`--port` 会自动改写 compose 的 docker 映射端口（并同步 `.env` 的 `PARSEHUB_PORT`）。

### 反向代理 / 域名冲突

脚本会探测新机 80/443 上的 nginx / caddy，并给出对应提示：

- **nginx，且该域名尚无 vhost** → 打印一段可直接粘贴的 `server` 块 + `certbot --nginx -d <域名>`。
- **nginx，且已有该域名的 server 块**（冲突）→ 提示把其中的 `proxy_pass` 改成 `http://127.0.0.1:<端口>`，或删除旧块再用新块。
- **caddy** → 打印一段 Caddyfile（自动 HTTPS）；已存在则提示去重。
- **80/443 空闲** → 建议装 Caddy 或 nginx，并给出配置片段。
- **80/443 被其它程序占用** → 提示让它反代到 `127.0.0.1:<端口>`。

最后把域名 DNS A/AAAA 指向新机公网 IP（灰云/仅解析），证书才能签发。

## 4. 收尾

新机验证 `https://<域名>/` 正常后，在旧机停用，避免两边同时抓取：

```bash
cd /opt/parsehub-api && docker compose -f compose.deploy.yaml down
```
