# 部署与运维

## 单机部署与更新

从 `.env.example` 创建 `.env`，设置独立的 `PARSEHUB_TOKEN_SECRET`、`PARSEHUB_ADMIN_TOKEN` 和用户 Key。开发 Compose 使用 `docker compose up -d --build`，生产镜像使用 `docker compose -f compose.prod.yaml up -d --wait`。两个配置都将管理数据库和 Job 工作目录挂在本机持久卷 `/data` 下。

首次从旧版升级前，使用 `scripts/migrate-backup.sh` 保存管理数据库快照和原 `.env`。旧版正在执行的 Job 应先完成。停止所有使用该管理库的旧进程，再启动新版本。启动时会把已保存的明文代理加密，后续编辑可留空保留或显式移除。回退到仅支持明文代理的版本时，需要同时恢复升级前的快照和密钥。恢复快照会回到备份时的数据状态。

## 打包任务与磁盘

每份作品的主文件使用默认可播放清晰度，Live Photo 同时保存静态照片和配对视频。网页的「下载所选」按勾选项目和当前画质下载，「整部作品 ZIP」按默认画质打包整份作品。

- `PARSEHUB_JOB_DIR` 保存 SQLite 目录索引、worker 锁和各任务的工作目录。Compose 使用 `/data/jobs`。源码运行默认使用管理数据库同级的 `jobs/`。使用内存管理库且未指定此项时，任务目录仅供本次运行使用。
- 默认每个 Job 最多 50 个文件、下载总量 2 GiB。暂存预算默认 10 GiB，最多并发 2 项，额外排队 32 项。达到准入容量时，创建接口返回 `503 JOB_QUEUE_FULL`。
- 调度器在下载前为每个执行槽预留两份最大下载量及 ZIP 元数据空间，并计入保留的本地 ZIP、并发任务、尚待删除的文件和实际磁盘可用空间。回收后能放下的任务保持排队，清理完成后重新调度。没有任务可释放足够空间时，Job 会进入失败状态。本地文件和远端对象由不同的回收任务处理。按所需并发、`PARSEHUB_JOB_MAX_BYTES` 和历史产物保留量设置 `PARSEHUB_JOB_DISK_BUDGET`。
- 同一主机上的进程可以共享本地 Job 卷和密钥。每个目录只有一个 worker 负责编排下载与回收。进程中断后，新 worker 会从头重试执行中的任务。需要保留原卷和密钥，上游媒体地址也须仍有效。任务完成后删除源文件；失败、取消和到期的产物由 worker 后台回收，无需新请求触发。
- `PARSEHUB_JOB_TTL`（默认 3600 秒）限制任务执行时长，也是终态记录与产物的保留时间。S3 上传和打包发生取消时，要先等正在操作文件的线程收尾。Redis 中的媒体令牌、缓存和日额度使用独立的生存期。

## 多副本

同机副本共享管理库和 Job 工作卷，同时使用同一 Redis 与 `PARSEHUB_TOKEN_SECRET`。Redis 共享缓存、媒体令牌、速率计数、日额度和热榜快照。定时刷新使用 Redis 锁，同一周期只有一个刷新者。解析并发、同链接请求合并、熔断和耗时指标按 API 进程统计。

多主机部署时，将全部 `/api/v1/jobs` 及其子路径路由到同一持久 Job 节点。SQLite WAL 要求同一主机上的文件锁与共享内存语义，不适用于跨主机网络文件系统。动态 Key、平台凭据和后台配置也存于本地管理数据库，使用这些功能时应将相关请求集中在共享该库的节点。仅部署 Redis 或 S3 不会同步管理库或任务目录。媒体请求可由共享 Redis 和密钥的副本处理。

反向代理应保留 `Range`、`If-Range`、`X-Request-ID`，关闭响应缓冲，并正确传递 HTTPS 协议。浏览器使用短期 HttpOnly Cookie 下载 ZIP，前端和下载接口应保持同源。

## 用户与额度

静态 Key 通过摘要识别，管理台创建的动态 Key 使用持久身份 ID。UTC 日额度按每次通过鉴权并进入解析、快捷指令解析或创建任务的请求计算，包括缓存命中。查询平台、轮询进度、取消、申请下载凭据和抓取指标只受对应的鉴权与频率限制。同一任务可在多个客户端换取凭据，每张票独立有效两分钟；取消或过期的任务立即停止提供下载。

## 探针与指标

`/health/live` 检查进程，`/health/ready` 返回平台注册数与熔断状态；配置 Redis 后，就绪检查还会在一秒内探活 Redis。Redis 离线返回 503，恢复后自动恢复服务。Compose 更新脚本等待就绪检查通过。

`/metrics` 只对运维开放：带管理员 `X-Admin-Token`，或以 `Authorization: Bearer <PARSEHUB_METRICS_TOKEN>` 读取（适合 Prometheus 的 `authorization.credentials`）。用户 API Key 会得到 403 `METRICS_FORBIDDEN`，且不计入认证失败锁定；两个密钥都未配置时返回 503。分平台的 `parsehub_resolve_queue_seconds` 和 `parsehub_parse_seconds` 直方图区分排队和解析耗时。结合缓存命中与错误计数、媒体流中断原因、`parsehub_jobs_queued`、`parsehub_job_downloaded_bytes`（运行中任务已下载的字节数）、`parsehub_job_staged_bytes`（采样时任务目录内所有文件的实际长度之和，含源文件、打包中的 ZIP、待清理文件及保留 ZIP）和 `parsehub_job_artifact_bytes`（已登记的本地保留 ZIP，属于暂存占用的一部分）定位瓶颈。多个进程共享同一目录时，任务指标描述同一个队列。

## S3 与备份

配置 `PARSEHUB_S3_BUCKET`、`PARSEHUB_S3_REGION` 和可选的 `PARSEHUB_S3_ENDPOINT` 后，打包完成时上传 ZIP 并删除本地副本。下载接口重定向至十分钟有效的预签名地址，endpoint 须能从用户浏览器访问。源码安装需要 `uv sync --extra api --extra object-storage`。任务到期由持有目录的 worker 删除对象，可在桶内给 `parsehub-jobs/` 设置更长的保留期作为容灾兜底。

迁移归档包含源码、Compose、密钥配置和经过完整性校验的管理数据库快照。备份支持停止的服务和已有 WAL。Job 目录、S3 产物和 Redis 不在迁移归档中。需要跨主机保留现有 Job 时，先停止使用该目录的进程，另外复制整个 Job 目录并保留对象存储配置。具体迁移命令见 [VPS 部署指南](VPS_DEPLOY.md)。
