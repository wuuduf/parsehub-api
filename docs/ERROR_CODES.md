# API 错误码

所有错误响应统一为以下结构（HTTP 状态码与 `error.code` 对应）：

```json
{
  "ok": false,
  "request_id": "req_...",
  "error": {
    "code": "MEDIA_TOKEN_EXPIRED",
    "message": "媒体链接已失效",
    "retryable": false,
    "details": null
  }
}
```

- `retryable=true` 表示同样的请求稍后重试可能成功（限流、上游超时、熔断等）。
- `details` 在部分错误里携带结构化信息（如限流的 `retry_after`、Cookie 校验的 `missing`）。
- `request_id` 与响应头 `X-Request-ID` 一致，便于排查日志。

## 鉴权与限流

| HTTP | code | 含义 | retryable |
|-----:|------|------|:---------:|
| 401 | `UNAUTHORIZED` | 缺少有效的 Bearer API Key | 否 |
| 401 | `ADMIN_UNAUTHORIZED` | 管理员 `X-Admin-Token` 认证失败 | 否 |
| 401 | `METRICS_UNAUTHORIZED` | `/metrics` 缺少有效的管理员密钥或指标密钥 | 否 |
| 403 | `METRICS_FORBIDDEN` | 用户 API Key 无权读取 `/metrics` | 否 |
| 429 | `AUTH_LOCKED` | 同一来源认证失败过多，已临时锁定（`details.retry_after` 秒） | 是 |
| 429 | `RATE_LIMITED` | 请求过于频繁（API Key 限流或媒体网关按 IP 限流，`details.retry_after` 秒） | 是 |
| 429 | `DAILY_QUOTA_EXCEEDED` | 当日请求额度已用完 | 否 |
| 503 | `AUTH_NOT_CONFIGURED` | 服务端未配置任何 API Key | 否 |
| 503 | `ADMIN_NOT_CONFIGURED` | 服务端未配置 `PARSEHUB_ADMIN_TOKEN` | 否 |
| 503 | `METRICS_NOT_CONFIGURED` | 未配置 `PARSEHUB_ADMIN_TOKEN` 或 `PARSEHUB_METRICS_TOKEN`，`/metrics` 关闭 | 否 |

## 解析

| HTTP | code | 含义 | retryable |
|-----:|------|------|:---------:|
| 422 | `INVALID_INPUT` | 输入为空或超过 `max_input_length` | 否 |
| 422 | `MEDIA_FORMAT_UNAVAILABLE` | 视频缺少可直接交付的音视频合一格式 | 否 |
| 422 | `PLATFORM_UNSUPPORTED` | 无法识别或暂不支持该链接 | 否 |
| 502 | `UPSTREAM_PARSE_FAILED` | 上游解析失败（消息已脱敏，去除 Cookie/代理凭据） | 是 |
| 503 | `PARSE_QUEUE_TIMEOUT` | 等待平台或全局执行席位超时 | 是 |
| 503 | `PLATFORM_CIRCUIT_OPEN` | 该平台连续失败已触发熔断，冷却中 | 是 |
| 503 | `PLATFORM_PROXY_UNREADABLE` | 该平台保存的代理无法解密（通常是更换了 `PARSEHUB_TOKEN_SECRET`），需管理员在后台重新保存代理 | 否 |
| 504 | `UPSTREAM_TIMEOUT` | 上游解析超时 | 是 |

## 媒体网关

| HTTP | code | 含义 | retryable |
|-----:|------|------|:---------:|
| 400 | `MEDIA_URL_REJECTED` | 目标地址不符合安全策略（非 http(s)、含凭据、或解析到私网/回环地址） | 否 |
| 404 | `MEDIA_TOKEN_INVALID` | 媒体令牌无效或对应目标已不存在 | 否 |
| 410 | `MEDIA_TOKEN_EXPIRED` | 媒体令牌签名不匹配或已过期 | 否 |
| 413 | `MEDIA_TOO_LARGE` | 媒体大小超过 `media_max_bytes` | 否 |
| 502 | `MEDIA_DNS_FAILED` | 媒体域名解析失败 | 是 |
| 502 | `MEDIA_REDIRECT_LIMIT` | 媒体重定向次数超过上限（6 跳） | 否 |
| 502 | `MEDIA_UPSTREAM_FAILED` | 媒体服务器请求失败或返回 4xx/5xx | 视上游而定 |
| 504 | `MEDIA_UPSTREAM_TIMEOUT` | 媒体服务器响应超时 | 是 |

## 打包下载任务

| HTTP | code | 含义 | retryable |
|-----:|------|------|:---------:|
| 503 | `JOB_QUEUE_FULL` | 运行与排队任务已达容量 | 是 |
| 404 | `JOB_NOT_FOUND` | 任务不存在或不属于当前身份 | 否 |
| 409 | `JOB_NOT_READY` | 任务尚未完成，暂不可下载 | 是 |
| 410 | `JOB_ARTIFACT_EXPIRED` | 任务产物已失效或被清理 | 否 |
| 413 | `JOB_SIZE_LIMIT` | 任务下载总大小超过 `job_max_bytes` | 否 |
| 422 | `JOB_FILE_LIMIT` | 任务媒体数量不在 1 ~ `job_max_files` 之间 | 否 |

## 管理台（凭据 / API Key）

| HTTP | code | 含义 | retryable |
|-----:|------|------|:---------:|
| 404 | `API_KEY_NOT_FOUND` | 指定 API Key 不存在 | 否 |
| 404 | `PLATFORM_NOT_FOUND` | 指定平台不存在 | 否 |
| 422 | `COOKIE_NOT_SUPPORTED` | 当前解析器不读取该平台 Cookie | 否 |
| 422 | `COOKIE_FORMAT_INVALID` | Cookie 格式无法解析 | 否 |
| 422 | `COOKIE_FIELDS_MISSING` | Cookie 缺少必需字段（`details.missing` 列出字段） | 否 |

## 通用

| HTTP | code | 含义 | retryable |
|-----:|------|------|:---------:|
| 422 | `INVALID_INPUT` | 请求体校验失败（`details` 为字段级错误列表） | 否 |
| 503 | `DEPENDENCY_UNAVAILABLE` | 配置的 Redis 暂不可用 | 是 |
| 500 | `INTERNAL_ERROR` | 未预期的服务端错误（细节仅记录在服务端日志） | 是 |
