# Changelog

本文件记录 ParseHub API 服务层（`parsehub_api`）与部署相关的显著变更。
格式参考 [Keep a Changelog](https://keepachangelog.com/)，版本遵循语义化版本。

## [Unreleased]

### 新增

- **换机迁移脚本**：`scripts/migrate-backup.sh`（旧机打包源码/.env/compose/数据库快照为自包含归档）+ `scripts/migrate-deploy.sh`（新机一键恢复，含端口冲突检查与改 docker 端口、按 nginx/caddy 现状给出反代与域名冲突提示）。见 `docs/MIGRATION.md`。
- **发现页热榜 `/discover`（公开只读）**：定时抓取各平台热榜并以"封面+标题超链接+作者"卡片展示，封面按 帖子封面 → 作者头像 → 平台图标 回退；封面/头像统一走媒体网关代理。Provider：Bilibili、YouTube（需 Data API Key，可多地区）、知乎、微博、抖音（X-Bogus 签名热搜）、X/Twitter（trends，需 ct0 cookie）。抖音/微博/X 为热搜词条 → 平台图标封面。管理台可选择展示哪些平台、每平台条数并一键刷新。（小红书热榜需 x-s 签名，暂不支持。）
- **白天/夜间主题切换**：用户页与管理台顶部新增日夜切换按钮，默认跟随系统偏好并记忆到 localStorage；背景（Canvas 氛围）与全部组件均有亮色配色。
- **支持 Netscape `cookies.txt` 格式**：`SecretCookie` 现可解析浏览器扩展（如「Get cookies.txt LOCALLY」）与 yt-dlp 导出的 Tab 分隔 cookie（含 `#HttpOnly_` 行），可直接粘进管理台，无需手动转换成 `name=value` 头。

### 修复

- **更换 `PARSEHUB_TOKEN_SECRET` 后，存有代理的平台解析报 500**：旧密钥加密的代理无法解密时，此前抛出未处理异常，该平台每次解析都返回 `INTERNAL_ERROR`。现在返回 503 `PLATFORM_PROXY_UNREADABLE` 并提示在后台重新保存代理（不会悄悄改为直连），管理台代理一栏显示「无法解密，请重新保存」。Cookie 的处理不变（无法解密时视为未配置）。
- **YouTube「Requested format is not available」/ 只返回 storyboard**：新版 YouTube 需要执行 JS 解 n-challenge（nsig）才能拿到可下载的流地址。镜像现内置 **Deno** 运行时并加入 **yt-dlp-ejs** 求解脚本，否则容器内无 JS 运行时会导致所有视频只返回 storyboard。
- **只读根文件系统下的启动崩溃**：`compose.prod.yaml` 的 `read_only: true` 会让 `urlextract`（导入时写 TLD 缓存）和 yt-dlp 无法写 `~/.cache` 而崩溃。Dockerfile 现将 `HOME`/`XDG_CACHE_HOME` 指向可写的 `/data` 卷，生产/开发/自建部署统一生效。

### 文档

- `docs/COOKIE_GUIDE.md` 顶部新增各平台必需/推荐 Cookie 字段速查表，并说明用浏览器扩展抓取 + 直接粘贴 cookies.txt 的方法。

### 安全

- **`/metrics` 改为仅运维可读**：此前任何用户 API Key 都能读取运营指标。现在需要管理员 `X-Admin-Token`，
  或新增的 `PARSEHUB_METRICS_TOKEN`（`Authorization: Bearer`，供 Prometheus 等抓取器使用）。用户 Key 返回 403
  `METRICS_FORBIDDEN` 且不计入认证失败锁定。**升级注意**：若有抓取器用用户 Key 读 `/metrics`，请改用上述密钥。
- **修复 SSRF DNS rebinding**：媒体网关与打包任务不再「校验主机名后按主机名重新连接」。
  新增 `netguard.open_stream`，解析一次并把连接锁定到已校验的公网 IP（连接 IP + 保留
  Host 头与 TLS SNI），重定向每一跳同样校验并锁定 IP。
- **认证失败锁定**：同一来源连续认证失败达到阈值后临时锁定（`AUTH_LOCKED`），认证成功即清零；
  失败来源映射有硬上限，防止突发大量来源撑爆内存。
- **媒体端点按来源 IP 限流**（`PARSEHUB_MEDIA_RATE_LIMIT_*`），避免无鉴权端点被滥用放大出站流量。
- **错误信息脱敏**：解析失败消息在返回前剥离 Cookie 片段与 `scheme://user:pass@host` 形式的代理凭据。
- **打包任务文件名清洗**：上游返回的扩展名/文件名统一去除路径分隔符与 `..`，防止写入逃逸临时目录。
- **响应安全头**：全站 `X-Content-Type-Options`/`X-Frame-Options`/`Referrer-Policy`，HTML 页面附加严格 CSP。
- **入站 `X-Request-ID` 清洗**，防止头注入/日志污染。

### 稳定性

- **AdminStore 异步化**：所有 SQLite 调用改由 `asyncio.to_thread` 执行，不再阻塞事件循环；
  `last_used_at` 写入按分钟级节流，去掉热认证路径上的每请求 fsync。
- **内存上限**：`TTLCache`、`DailyQuota`、限流器、`MediaTokenStore` 全部加入硬上限与淘汰，杜绝无界增长。
- **Redis 原子化**：限流与配额的 `INCR`+`EXPIRE` 改用 Lua 脚本原子执行，避免进程中断留下永不过期的键。
- **配置健壮性**：空字符串环境变量回退默认值，不再导致启动崩溃。

### 性能

- **链接提取不再卡死服务**：`match_url` 改为按小窗口分段扫描、命中即停并缓存结果。此前一条 8 KB 的特殊输入就能占满事件循环
  两分钟以上，解析超时也无法打断；缓存命中的请求同样会重复提取几十次。提取结果与原来一致。
- **所有出站 HTTP client 共享一份 TLS 配置**（`parsehub.utils.tls.shared_ssl_context`），不再为每个 client 同步重读 CA 证书包。
  连接池与 Cookie 仍各自独立。**注意**：更换 `SSL_CERT_FILE` 指向的证书后需要重启进程。
- **热榜封面链接在 15 分钟内保持不变**，浏览器缓存得以生效，重复访问也不再把其他人的下载链接挤出内存存储。
  热榜链接的有效期相应变为 `PARSEHUB_MEDIA_TOKEN_TTL` 至其加 900 秒；用户自己的媒体链接不变。
- **B 站热榜封面改用 640×400 缩略图**，不再代理下载最大 2560px 的原图。
- **首页与解析页预加载脚本模块和热榜数据**，去掉逐级发现依赖的等待。
- **贴吧图集并发探测图片类型**（最多 4 个），不再逐张串行。
- **DNS 查询使用独立线程池并限时 5 秒**，DNS 故障不再拖住 API Key 校验；连接阶段的 DNS 失败改为返回可重试的上游错误，
  不再误报为 `MEDIA_URL_REJECTED`。

### 供应链

- Dockerfile 改用 `uv sync --locked` 从锁文件哈希校验安装，构建可复现；基础镜像与 uv 版本可 pin。
- GitHub Actions 全部 pin 到 commit SHA；CI 增加 `ruff format --check`。
- 生产 Compose 提示 pin 镜像版本/digest；开发 Compose 端口绑定改为 `127.0.0.1`。
- 为 `requests`、`yt-dlp` 补充版本下限。
- **锁文件安全更新**：升级 `uv.lock` 中带已知漏洞的依赖：Pillow 12.3.0 → 13.0.0（解析下载的图片时用到）、
  cryptography 49.0.0 → 50.0.2、urllib3 2.7.0 → 2.8.1、soupsieve 2.8.4 → 4.1.6、filelock 3.29.5 → 4.7.0、
  anyio 4.14.1 → 4.16.0、brotli 1.2.0 → 1.2.1、certifi 2026.6.17 → 2026.11.20；
  charset-normalizer 3.4.8 已被上游撤回（yanked），一并升到 3.5.3。`pyproject.toml` 不变。

### 前端

- 用户页面与管理台全部重写为独立静态资源（`src/parsehub_api/static/`），液态玻璃视觉，
  WebGL（[ybouane/liquidglass](https://github.com/ybouane/liquidglass)）+ CSS 毛玻璃降级双路径。
  详见 `static/VENDORED.md`。

### 代码质量

- 抽出共享模块：`netguard`（SSRF/重定向）、`signing`（媒体令牌 HMAC），消除 `media.py`/`distributed.py`/`jobs.py` 的重复实现。
- 删除 `schemas.py` 中未使用的响应模型；版本号从包元数据读取；`PlatformCredential.version` 更正为 `updated_at`。
- 新增 `test/test_reliability.py`：认证锁定、缓存/配额上限、熔断、SSRF 校验、令牌签名等此前无覆盖的可靠性组件。

### 文档

- 新增 `docs/ERROR_CODES.md`（完整错误码表）、`static/VENDORED.md`（前端资源与第三方依赖说明）、本 CHANGELOG。
- `.env.example` 补全全部环境变量；README 端点清单补全；`docs/API_ARCHITECTURE.md` 与实际实现对齐。

## [2.1.1]

- 社交媒体聚合解析库、HTTP API、管理后台与用户下载页面的既有版本（基线）。
