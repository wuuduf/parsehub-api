from __future__ import annotations

import os
from dataclasses import dataclass, field

_TRUTHY = {"1", "true", "yes", "on"}


def _csv(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(",") if item.strip())


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in _TRUTHY


def _positive_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc
    if value <= 0:
        raise ValueError(f"{name} must be greater than 0")
    return value


@dataclass(frozen=True, slots=True)
class Settings:
    app_name: str = "ParseHub API"
    api_keys: tuple[str, ...] = field(default_factory=tuple)
    parse_timeout: int = 35
    cache_ttl: int = 300
    max_input_length: int = 8192
    max_concurrent_parse: int = 8
    rate_limit_requests: int = 60
    rate_limit_window: int = 60
    media_rate_limit_requests: int = 240
    media_rate_limit_window: int = 60
    docs_enabled: bool = True
    token_secret: str = "development-only-change-me"
    media_token_ttl: int = 600
    media_timeout: int = 60
    media_max_bytes: int = 1024 * 1024 * 1024
    allow_private_media: bool = False
    job_ttl: int = 3600
    job_max_files: int = 50
    job_max_bytes: int = 2 * 1024 * 1024 * 1024
    job_max_concurrent: int = 2
    job_dir: str | None = None
    job_disk_budget: int = 10 * 1024**3
    job_max_pending: int = 32
    platform_concurrency: int = 2
    queue_timeout: int = 10
    daily_quota: int = 1000
    circuit_failures: int = 5
    circuit_cooldown: int = 60
    showcase_enabled: bool = True
    showcase_refresh_interval: int = 900
    showcase_item_limit: int = 12
    youtube_api_key: str | None = None
    youtube_region: str = ""
    redis_url: str | None = None
    s3_bucket: str | None = None
    s3_endpoint: str | None = None
    s3_region: str = "us-east-1"
    admin_token: str = ""
    metrics_token: str = ""
    admin_db_path: str = "./data/parsehub-admin.db"

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            app_name=os.getenv("PARSEHUB_APP_NAME", "ParseHub API"),
            api_keys=_csv(os.getenv("PARSEHUB_API_KEYS", "")),
            parse_timeout=_positive_int("PARSEHUB_PARSE_TIMEOUT", 35),
            cache_ttl=_positive_int("PARSEHUB_CACHE_TTL", 300),
            max_input_length=_positive_int("PARSEHUB_MAX_INPUT_LENGTH", 8192),
            max_concurrent_parse=_positive_int("PARSEHUB_MAX_CONCURRENT_PARSE", 8),
            rate_limit_requests=_positive_int("PARSEHUB_RATE_LIMIT_REQUESTS", 60),
            rate_limit_window=_positive_int("PARSEHUB_RATE_LIMIT_WINDOW", 60),
            media_rate_limit_requests=_positive_int("PARSEHUB_MEDIA_RATE_LIMIT_REQUESTS", 240),
            media_rate_limit_window=_positive_int("PARSEHUB_MEDIA_RATE_LIMIT_WINDOW", 60),
            docs_enabled=_bool("PARSEHUB_DOCS_ENABLED", True),
            token_secret=os.getenv("PARSEHUB_TOKEN_SECRET", "development-only-change-me"),
            media_token_ttl=_positive_int("PARSEHUB_MEDIA_TOKEN_TTL", 600),
            media_timeout=_positive_int("PARSEHUB_MEDIA_TIMEOUT", 60),
            media_max_bytes=_positive_int("PARSEHUB_MEDIA_MAX_BYTES", 1024 * 1024 * 1024),
            allow_private_media=_bool("PARSEHUB_ALLOW_PRIVATE_MEDIA", False),
            job_ttl=_positive_int("PARSEHUB_JOB_TTL", 3600),
            job_max_files=_positive_int("PARSEHUB_JOB_MAX_FILES", 50),
            job_max_bytes=_positive_int("PARSEHUB_JOB_MAX_BYTES", 2 * 1024 * 1024 * 1024),
            job_max_concurrent=_positive_int("PARSEHUB_JOB_MAX_CONCURRENT", 2),
            job_dir=os.getenv("PARSEHUB_JOB_DIR") or None,
            job_disk_budget=_positive_int("PARSEHUB_JOB_DISK_BUDGET", 10 * 1024**3),
            job_max_pending=_positive_int("PARSEHUB_JOB_MAX_PENDING", 32),
            platform_concurrency=_positive_int("PARSEHUB_PLATFORM_CONCURRENCY", 2),
            queue_timeout=_positive_int("PARSEHUB_QUEUE_TIMEOUT", 10),
            daily_quota=_positive_int("PARSEHUB_DAILY_QUOTA", 1000),
            circuit_failures=_positive_int("PARSEHUB_CIRCUIT_FAILURES", 5),
            circuit_cooldown=_positive_int("PARSEHUB_CIRCUIT_COOLDOWN", 60),
            showcase_enabled=_bool("PARSEHUB_SHOWCASE_ENABLED", True),
            showcase_refresh_interval=_positive_int("PARSEHUB_SHOWCASE_REFRESH_INTERVAL", 900),
            showcase_item_limit=_positive_int("PARSEHUB_SHOWCASE_ITEM_LIMIT", 12),
            youtube_api_key=os.getenv("PARSEHUB_YOUTUBE_API_KEY") or None,
            youtube_region=os.getenv("PARSEHUB_YOUTUBE_REGION", ""),
            redis_url=os.getenv("PARSEHUB_REDIS_URL") or None,
            s3_bucket=os.getenv("PARSEHUB_S3_BUCKET") or None,
            s3_endpoint=os.getenv("PARSEHUB_S3_ENDPOINT") or None,
            s3_region=os.getenv("PARSEHUB_S3_REGION", "us-east-1"),
            admin_token=os.getenv("PARSEHUB_ADMIN_TOKEN", ""),
            metrics_token=os.getenv("PARSEHUB_METRICS_TOKEN", ""),
            admin_db_path=os.getenv("PARSEHUB_ADMIN_DB_PATH", "./data/parsehub-admin.db"),
        )
