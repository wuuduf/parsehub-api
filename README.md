<div align="center">

# 🔗 ParseHub

**社交媒体聚合解析器 · HTTP API · 液态玻璃前端**

[![CI](https://github.com/wuuduf/parsehub-api/actions/workflows/ci.yml/badge.svg)](https://github.com/wuuduf/parsehub-api/actions/workflows/ci.yml)
[![Docker](https://github.com/wuuduf/parsehub-api/actions/workflows/docker-publish.yml/badge.svg)](https://github.com/wuuduf/parsehub-api/actions/workflows/docker-publish.yml)
[![Python](https://img.shields.io/badge/python-3.12+-blue?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

轻量、异步、开箱即用的社交媒体解析与媒体下载服务，支持 17+ 平台。
自带 HTTP API、加密管理后台与液态玻璃用户页面，推荐用 **Docker Compose** 一键部署。

[Docker 部署](#-docker-compose-部署) · [使用教程](#-使用教程) · [API 端点](#-api-端点一览) · [CLI](#-cli) · [Python API](#-python-api)

</div>

---

## ✨ 特性

- 🌍 **广泛的平台支持** — 覆盖国内外 17+ 主流社交媒体平台
- 🧹 **链接清理** — 自动提取分享文案中的链接，并清除可移除的跟踪参数
- 🎬 **多媒体解析** — 支持视频、图文、动图、Live Photo 和富文本文章
- 🔒 **安全网关** — 签名媒体代理、SSRF 防护（连接锁定已校验公网 IP）、认证失败锁定、按 Key/IP 限流与日额度
- 🖥️ **开箱即用的前端** — 液态玻璃用户解析页 + 加密管理后台，无需另建站点
- 🐳 **Docker Compose 部署** — 生产镜像多架构（amd64/arm64），一条命令拉起 API + Redis
- 🐚 **CLI 与 Python 库** — 命令行与 `async`/`*_sync` 双接口
- 🤖 **iOS 快捷指令** — 专用精简接口，可直接导入 `shortcut/ParseHub.shortcut`

## 🌐 支持平台

| 平台              | 视频 | 图文 | 其他            |
|-----------------|:--:|:--:|---------------|
| **Twitter / X** | ✅  | ✅  | 📝 文章         |
| **Instagram**   | ✅  | ✅  |               |
| **YouTube**     | ✅  |    | 🎵 音乐         |
| **Facebook**    | ✅  |    |               |
| **Threads**     | ✅  | ✅  |               |
| **Bilibili**    | ✅  |    | 📝 动态         |
| **抖音**          | ✅  | ✅  | ☀️日常          |
| **TikTok**      | ✅  | ✅  |               |
| **微博**          | ✅  | ✅  |               |
| **小红书**         | ✅  | ✅  |               |
| **贴吧**          | ✅  | ✅  |               |
| **微信公众号**       |    | ✅  |               |
| **快手**          | ✅  |    |               |
| **酷安**          |    | ✅  |               |
| **皮皮虾**         | ✅  | ✅  |               |
| **最右**          | ✅  | ✅  |               |
| **小黑盒**         | ✅  | ✅  |               |
| **Snapchat**    | ✅  |    |               |
| **知乎**          | ✅  | ✅  | 🐶 问答, 专栏, 圈子 |

---

## 🐳 Docker Compose 部署

仓库提供两个 Compose 文件，按用途选择：

| 文件 | 用途 | 镜像来源 | 端口 | Redis |
|------|------|----------|------|:-----:|
| `compose.prod.yaml` | **生产推荐** | 拉取 GHCR 预构建镜像 | 仅 `127.0.0.1` | ✅ 内置 |
| `compose.yaml` | 开发 / 自建镜像 | 从源码 `build` | 仅 `127.0.0.1` | ✅ 内置 |

两者都**只监听 `127.0.0.1`**，不会把未加密 API 直接暴露公网——生产环境请在前面加一层反向代理做 HTTPS（见 [下方 HTTPS 章节](#配置-https反向代理caddy)）。

### 前置条件

- 一台 64 位 Linux（amd64 或 arm64；32 位 ARM 不支持），2 核 2GB 起步，建议 4GB。
- 已安装 **Docker Engine** 与 **Docker Compose 插件**（`docker compose version` 能正常输出，中间无连字符）。
  未安装可用官方脚本：`curl -fsSL https://get.docker.com | sudo sh`，然后 `sudo usermod -aG docker "$USER"` 并重新登录。
- 拉取项目：

  ```bash
  git clone https://github.com/wuuduf/parsehub-api.git
  cd parsehub-api
  ```

### 方式 A：一键脚本（VPS 最省事）

脚本会自动生成随机密钥、写好 `.env`、拉取当前架构镜像并启动，最后等待健康检查。

```bash
chmod +x scripts/*.sh
./scripts/bootstrap-vps.sh
```

成功后会打印**管理员密钥**和**初始 API Key**，请立即保存（只显示一次）：

```text
管理员密钥: 8f...
初始 API Key: ph_4a...
```

`.env` 权限会被设为 `600`。跳到 [使用教程](#-使用教程) 即可。
VPS 从零到 HTTPS 的完整流程另见 [`docs/VPS_DEPLOY.md`](docs/VPS_DEPLOY.md)；换机迁移见 [`docs/MIGRATION.md`](docs/MIGRATION.md)。

### 方式 B：手动部署生产镜像（compose.prod.yaml）

**1. 生成 `.env`：**

```bash
cp .env.example .env
```

**2. 填入三个必填密钥**（其余保持默认即可）。可用 `openssl rand -hex 32` 生成：

```dotenv
# 至少一个用户 API Key（逗号分隔可多个）
PARSEHUB_API_KEYS=ph_请替换为随机字符串
# 媒体令牌/Cookie 加密的主密钥，务必随机且妥善保管
PARSEHUB_TOKEN_SECRET=请替换为至少32字节随机值
# 管理后台密钥，与用户 Key 相互独立
PARSEHUB_ADMIN_TOKEN=请替换为独立的管理员密码
```

> ⚠️ `PARSEHUB_TOKEN_SECRET` 一旦丢失，已加密的平台 Cookie 无法解密、已签发的动态 API Key 也会全部失效——请与备份一起妥善保存。完整变量说明见 [`.env.example`](.env.example)。

**3. 拉起服务**（API + Redis）：

```bash
docker compose -f compose.prod.yaml pull
docker compose -f compose.prod.yaml up -d
docker compose -f compose.prod.yaml ps
```

**4. 本机验证：**

```bash
curl http://127.0.0.1:8000/health/live
# {"ok":true,"request_id":"req_...","data":{"status":"ok"}}
```

自定义端口：在 `.env` 里设 `PARSEHUB_PORT=8080` 即可（仍只绑定到 `127.0.0.1`）。

### 方式 C：从源码构建（compose.yaml）

想自行修改代码或不使用 GHCR 镜像时：

```bash
cp .env.example .env      # 同样填入上面三个密钥
docker compose up -d --build
docker compose ps
```

### 配置 HTTPS（反向代理，Caddy）

生产环境用反向代理终结 TLS，并把流量转给本机 `127.0.0.1:8000`。以 Caddy 为例（自动申请/续期 Let's Encrypt 证书），仓库已带示例 [`deploy/Caddyfile.example`](deploy/Caddyfile.example)：

```caddy
parse.example.com {
    encode zstd gzip
    reverse_proxy 127.0.0.1:8000 {
        flush_interval -1    # 媒体流式代理需要关闭缓冲
    }
    header {
        Strict-Transport-Security "max-age=31536000; includeSubDomains"
    }
}
```

```bash
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

防火墙只放行 `22/80/443`；**不要**对公网开放 `8000`（仅供反代）和 `6379`（Redis 仅容器内网）。

> 💡 Compose 默认让 API 信任反代传来的 `X-Forwarded-For`（`PARSEHUB_FORWARDED_ALLOW_IPS=*`），这样认证失败锁定和按 IP 限流针对的是真实访客，而不是所有人共用的 Docker 网关地址。这依赖两个前提：端口只绑定 `127.0.0.1`，且反代会覆盖客户端自带的 `X-Forwarded-For`（Caddy 默认如此；Nginx 请用 `proxy_set_header X-Forwarded-For $remote_addr;`）。若端口对外暴露，请把该值改为反代的具体 IP。

### 更新与回滚

```bash
# 更新到最新镜像（脚本会 pull + 重建并等待健康检查）
./scripts/update-vps.sh
```

生产建议 pin 到具体版本而非始终跟随 `latest`：

```dotenv
# .env
PARSEHUB_IMAGE=ghcr.io/wuuduf/parsehub-api:v2.1.1
```

```bash
./scripts/update-vps.sh      # 应用新版本
# 回滚：把 PARSEHUB_IMAGE 改回旧版本号再执行一次
```

### 备份

从项目根目录将管理数据库的一致性快照、源码及原 `.env` 一并归档。脚本通过 Compose 服务定位本项目的数据卷，支持停机备份。

```bash
mkdir -p backups
APP_DIR="$PWD" OUT_DIR="$PWD/backups" sh scripts/migrate-backup.sh
```

旧版升级时先备份，再停止共用管理库的旧进程。首次启动会加密原有代理；如需回退旧版，同时恢复升级前的管理库和密钥。Job 与 S3 产物的保留范围见 [运维说明](docs/OPERATIONS.md)。

### 常用运维命令

```bash
docker compose -f compose.prod.yaml logs -f --tail=200 parsehub-api   # 看日志
docker compose -f compose.prod.yaml restart parsehub-api              # 重启
curl -fsS http://127.0.0.1:8000/health/ready                          # 就绪状态
```

更多排错见 [`docs/VPS_DEPLOY.md`](docs/VPS_DEPLOY.md) 与 [`docs/OPERATIONS.md`](docs/OPERATIONS.md)。

---

## 📖 使用教程

部署完成后按下面顺序上手：**管理台生成 Key → （按需）配置平台 Cookie → 用户页或 API 解析**。

### 第 1 步：登录管理台，生成用户 API Key

1. 浏览器打开 `https://你的域名/admin`（本机测试为 `http://127.0.0.1:8000/admin`）。
2. 输入 `.env` 里的 `PARSEHUB_ADMIN_TOKEN` 登录。
3. 在「生成 API Key」填名称（如「我的 iPhone」）和可选日额度，点击生成。
4. **弹出的明文密钥只显示一次**，立即复制。服务端只保存不可逆摘要。
5. 可随时停用或删除某个 Key；给每台设备/每个人单独发一个便于管理和吊销。

> 管理员密钥只保存在浏览器会话（sessionStorage），关闭标签即失效。

### 第 2 步（可选）：配置平台 Cookie 与代理

需要登录态的平台（如小红书、B 站、抖音等）在管理台「平台 Cookie 与代理」里配置：

1. 在「平台配置」中找到对应平台，点击「编辑」。
2. 粘贴 Cookie（支持 Header 字符串、JSON 或 `key=value; ...`），可选填代理。
3. Cookie 用服务端密钥（`TOKEN_SECRET`）加密存储，列表不会回显明文。

各平台 Cookie 获取方法见 [`docs/COOKIE_GUIDE.md`](docs/COOKIE_GUIDE.md)。

### 第 3 步：用网页解析

1. 打开 `https://你的域名/parse`。
2. 右上角「API Key」填入第 1 步生成的用户 Key（勾选「保存在此设备」会写入 localStorage）。
3. 粘贴作品链接或整段分享文案，点「开始解析」（`⌘/Ctrl + Enter` 快捷键）。
4. 单张图片或单个视频可直接下载。多项媒体可勾选后点击「下载所选」，也可用「整部作品 ZIP」按默认画质打包全部媒体。

页面细节见 [`docs/USER_PAGE.md`](docs/USER_PAGE.md)。

### 第 4 步：用 HTTP API 解析

所有业务接口用 `Authorization: Bearer <API Key>`。

**解析链接**（`delivery=auto` 时媒体走短期签名代理链接）：

```bash
curl https://你的域名/api/v1/resolve \
  -H 'Authorization: Bearer ph_你的Key' \
  -H 'Content-Type: application/json' \
  -d '{"input":"复制的分享文案 https://example.com/post/1","delivery":"auto"}'
```

响应（节选）：

```json
{
  "ok": true,
  "request_id": "req_...",
  "data": {
    "platform": {"id": "xhs", "name": "小红书"},
    "post": {"type": "multimedia", "title": "...", "content": "...", "canonical_url": "https://..."},
    "media": [
      {"id": "m_1", "kind": "image", "url": "https://你的域名/api/v1/media/<token>", "extension": "jpg", "expires_at": 1752230400}
    ],
    "images": ["https://你的域名/api/v1/media/<token>"],
    "videos": [],
    "cache": {"hit": false, "ttl": 300}
  }
}
```

**下载媒体**：直接 GET 上面 `media[].url`（支持 `Range`，`HEAD` 可探测大小）。

**打包下载**（异步任务 → 轮询 → 下载 ZIP）：

```bash
# 1. 创建任务
curl -X POST https://你的域名/api/v1/jobs \
  -H 'Authorization: Bearer ph_你的Key' -H 'Content-Type: application/json' \
  -d '{"input":"https://example.com/post/1"}'
# 2. 轮询状态直到 succeeded
curl https://你的域名/api/v1/jobs/<job_id> -H 'Authorization: Bearer ph_你的Key'
# 3. 下载产物
curl -L -o media.zip https://你的域名/api/v1/jobs/<job_id>/download -H 'Authorization: Bearer ph_你的Key'
```

完整错误码见 [`docs/ERROR_CODES.md`](docs/ERROR_CODES.md)。开启 `PARSEHUB_DOCS_ENABLED=true` 时可访问 `/docs` 交互式 OpenAPI（生产建议关闭）。

### 第 5 步（可选）：iOS 快捷指令

`POST /api/v1/shortcut/resolve` 返回快捷指令易处理的精简结构（`caption/images/videos/...`）。
可直接导入 [`shortcut/ParseHub.shortcut`](shortcut/ParseHub.shortcut)，接入说明见 [`docs/IOS_SHORTCUT.md`](docs/IOS_SHORTCUT.md)。

---

## 🔌 API 端点一览

| 方法 | 路径 | 鉴权 | 说明 |
|------|------|------|------|
| POST | `/api/v1/resolve` | Bearer | 解析链接，返回统一 JSON（含扁平的 `caption/images/videos`） |
| POST | `/api/v1/shortcut/resolve` | Bearer | 快捷指令专用精简响应 |
| GET | `/api/v1/platforms` | Bearer | 支持的平台列表 |
| GET | `/api/v1/showcase` | 无（按 IP 限流） | 各平台热榜（封面走媒体网关代理） |
| GET/HEAD | `/api/v1/media/{token}` | 签名令牌 | 支持 Range 的媒体流（按来源 IP 限流） |
| POST | `/api/v1/jobs` | Bearer | 创建打包下载任务 |
| GET/DELETE | `/api/v1/jobs/{id}` | Bearer | 查询 / 取消任务 |
| POST | `/api/v1/jobs/{id}/download-ticket` | Bearer | 换取仅对该任务有效的两分钟下载 Cookie |
| GET | `/api/v1/jobs/{id}/download` | Bearer 或下载 Cookie | 下载 ZIP 或重定向到 S3 预签名地址 |
| GET | `/metrics` | `X-Admin-Token` 或指标密钥 | Prometheus 文本指标（用户 Key 返回 403） |
| GET | `/health/live`、`/health/ready` | 无 | 存活 / 就绪探针 |
| GET | `/`、`/discover` | 无 | 发现页（各平台热榜，公开只读） |
| GET | `/parse`、`/admin` | 页面内鉴权 | 用户解析页 / 管理后台 |
| \* | `/api/admin/*` | `X-Admin-Token` | Key 与平台凭据管理 |

详细设计见 [`docs/API_ARCHITECTURE.md`](docs/API_ARCHITECTURE.md)。

---

## 📦 不用 Docker：本地运行 API

```bash
uv sync --extra api
export PARSEHUB_API_KEYS="replace-with-a-long-random-key"
export PARSEHUB_ADMIN_TOKEN="replace-with-an-admin-password"
export PARSEHUB_TOKEN_SECRET="replace-with-at-least-32-random-bytes"
uv run parsehub-api            # 默认 http://127.0.0.1:8000
```

## 🐚 CLI

```bash
uv tool install "parsehub[cli]"
ph -v
```

```bash
ph "https://example.com/post/1"          # 解析
ph d "https://example.com/post/1"        # 下载媒体
```

| 命令 | 说明 |
|------|------|
| `ph ls` | 查看支持的平台 |
| `ph set proxy <platform> <proxy>` | 设置解析与下载代理 |
| `ph set proxy <platform> <proxy> --for download` | 只设置下载代理 |
| `ph set cookie <platform>` | 保存平台 Cookie（隐藏输入） |
| `ph set list` | 查看配置列表 |
| `ph set show <platform>` | 查看平台配置 |

临时覆盖：

```bash
ph "https://example.com/post/1" --proxy http://127.0.0.1:7890
ph d "https://example.com/post/1" --parse-proxy http://127.0.0.1:7890 --cookie "key=value"
```

## 🐍 Python API

```bash
uv add parsehub
```

```python
import asyncio
from parsehub import ParseHub


async def main():
    ph = ParseHub()
    result = await ph.parse("https://tieba.baidu.com/p/9939510114")
    print(result)
    dr = await result.download()
    print(dr)


asyncio.run(main())
```

同步版本用 `parse_sync` / `download_sync`。

### Cookie 登录与代理

需要登录态的平台可传 Cookie。解析入口用 `cookie` / `proxy`，下载入口用 `parse_cookie` / `parse_proxy` 作为解析阶段参数。当前支持 Cookie 的平台：`Twitter/X`、`Instagram`、`YouTube`、`Bilibili`、`抖音`、`TikTok`、`快手`、`小红书`、`知乎`。

```python
from parsehub import ParseHub

ph = ParseHub()
result = ph.parse_sync(
    "https://example.com",
    cookie="key1=value1; key2=value2",   # 也支持 JSON 字符串或 dict
    proxy="http://127.0.0.1:7890",
)
```

### 下载进度回调

```python
from parsehub import ParseHub
from parsehub.types import ProgressUnit


class ProgressTracker:
    async def __call__(self, current, total, unit: ProgressUnit, *args, task_name="", **kwargs):
        print(f"[{task_name}] {current}/{total} ({unit})")


ParseHub().download_sync(
    "https://example.com",
    path="./downloads",
    callback=ProgressTracker(),
    callback_kwargs={"task_name": "demo"},
)
```

`unit` 取值：`bytes`（单文件字节进度）/ `count`（多文件数量进度）。

### 其他

```python
# 保存 metadata.json
ParseHub().download_sync("https://example.com", path="./downloads", save_metadata=True)

# 全局默认下载目录
from pathlib import Path
from parsehub.config import GlobalConfig
GlobalConfig.default_save_dir = Path("./downloads")
```

### 错误处理

```python
from parsehub import ParseHub
from parsehub.errors import ParseError, UnknownPlatform

try:
    result = ParseHub().parse_sync("https://example.com")
except UnknownPlatform:
    print("暂不支持该平台")
except ParseError as exc:
    print(f"解析失败: {exc}")
```

---

## 🤝 参与贡献

欢迎提交 Pull Request 或 Issue（Bug 请附相关 URL 和日志）。提交前请执行：

```bash
uv run ruff format && uv run ruff check --fix && uv run mypy .
uv run --extra api pytest
```

## 🙏 参考项目

- [Evil0ctal/Douyin_TikTok_Download_API](https://github.com/Evil0ctal/Douyin_TikTok_Download_API)
- [yt-dlp/yt-dlp](https://github.com/yt-dlp/yt-dlp)
- [instaloader/instaloader](https://github.com/instaloader/instaloader)
- [SocialSisterYi/bilibili-API-collect](https://github.com/SocialSisterYi/bilibili-API-collect)
- [Nemo2011/bilibili-api](https://github.com/Nemo2011/bilibili-api)
- [cv-cat/ZhihuApis](https://github.com/cv-cat/ZhihuApis)
- [ybouane/liquidglass](https://github.com/ybouane/liquidglass)（前端液态玻璃效果）

## 📜 开源协议

本项目基于 [MIT License](LICENSE) 开源。

---

<div align="center">

**如果这个项目对你有帮助，欢迎点个 ⭐ Star！**

</div>
