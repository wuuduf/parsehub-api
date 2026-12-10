from __future__ import annotations

import logging
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib import metadata
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from parsehub import ParseHub

from .admin import router as admin_router
from .admin_store import AdminStore
from .artifacts import S3ArtifactStore
from .cache import TTLCache
from .circuit import CircuitBreaker
from .distributed import RedisDailyQuota, RedisMediaTokenStore, RedisRateLimiter, RedisTTLCache
from .errors import APIError
from .jobs import JobManager
from .media import MediaGateway, MediaTokenStore
from .metrics import DailyQuota, Metrics
from .rate_limit import AuthFailureGuard, InMemoryRateLimiter
from .routers import router
from .services import ResolverService
from .settings import Settings
from .showcase import ShowcaseService
from .web import router as web_router

logger = logging.getLogger("parsehub_api")


class PageGZipMiddleware(GZipMiddleware):
    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["path"].startswith(("/api/v1/media/", "/api/v1/jobs/")):
            await self.app(scope, receive, send)
        else:
            await super().__call__(scope, receive, send)


def _package_version() -> str:
    try:
        return metadata.version("parsehub")
    except metadata.PackageNotFoundError:
        return "0.0.0+dev"


STATIC_DIR = Path(__file__).parent / "static"
_REQUEST_ID_PATTERN = re.compile(r"[^A-Za-z0-9_.\-]")

_PAGE_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' https: data: blob:; "
    "media-src 'self' https: blob:; "
    "connect-src 'self'; "
    "font-src 'self' data:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)


class RequestContextMiddleware:
    """Set response headers at ASGI start without buffering or terminating the body stream."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        supplied_id = _REQUEST_ID_PATTERN.sub("", Headers(scope=scope).get("X-Request-ID", ""))[:64]
        request_id = supplied_id or f"req_{uuid.uuid4().hex}"
        scope.setdefault("state", {})["request_id"] = request_id

        async def send_response(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
                headers.setdefault("X-Frame-Options", "DENY")
                is_html = headers.get("content-type", "").startswith("text/html")
                if scope["path"].startswith("/static/") or is_html:
                    headers["Cache-Control"] = "no-cache"
                if is_html:
                    headers.setdefault("Content-Security-Policy", _PAGE_CSP)
                    headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            await send(message)

        await self.app(scope, receive, send_response)


def _warn_insecure_defaults(settings: Settings) -> None:
    if settings.token_secret == "development-only-change-me":
        logger.warning("PARSEHUB_TOKEN_SECRET 仍是默认值，生产环境请务必设置强随机密钥")
    if not settings.admin_token:
        logger.info("未配置 PARSEHUB_ADMIN_TOKEN，管理台接口将保持禁用")
    elif len(settings.admin_token) < 16:
        logger.warning("PARSEHUB_ADMIN_TOKEN 长度过短（<16），建议使用更长的随机密钥")


def create_app(*, settings: Settings | None = None, parser: ParseHub | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    _warn_insecure_defaults(settings)
    redis = (
        Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
            retry=Retry(NoBackoff(), 0),
        )
        if settings.redis_url
        else None
    )
    admin_store = AdminStore(settings.admin_db_path, settings.token_secret)
    artifact_store = (
        S3ArtifactStore(bucket=settings.s3_bucket, endpoint=settings.s3_endpoint, region=settings.s3_region)
        if settings.s3_bucket
        else None
    )
    jobs = JobManager(
        ttl=settings.job_ttl,
        max_files=settings.job_max_files,
        max_bytes=settings.job_max_bytes,
        max_concurrent=settings.job_max_concurrent,
        allow_private=settings.allow_private_media,
        timeout=settings.media_timeout,
        artifact_store=artifact_store,
        directory=settings.job_dir
        or (str(Path(settings.admin_db_path).parent / "jobs") if settings.admin_db_path != ":memory:" else None),
        secret=settings.token_secret,
        disk_budget=settings.job_disk_budget,
        max_pending=settings.job_max_pending,
    )

    @asynccontextmanager
    async def lifespan(app_: FastAPI) -> AsyncIterator[None]:
        jobs.start()
        if settings.showcase_enabled:
            app_.state.showcase.start()
        yield
        if settings.showcase_enabled:
            await app_.state.showcase.close()
        await app_.state.resolver.close()
        await jobs.close()
        admin_store.close()
        if redis is not None:
            await redis.aclose()

    app = FastAPI(
        title=settings.app_name,
        version=_package_version(),
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    parsehub = parser or ParseHub()
    cache = RedisTTLCache(redis, settings.cache_ttl) if redis is not None else TTLCache(settings.cache_ttl)
    app.state.settings = settings
    app.state.admin_store = admin_store
    app.state.parsehub = parsehub
    app.state.rate_limiter = (
        RedisRateLimiter(redis, settings.rate_limit_requests, settings.rate_limit_window)
        if redis is not None
        else InMemoryRateLimiter(settings.rate_limit_requests, settings.rate_limit_window)
    )
    app.state.daily_quota = (
        RedisDailyQuota(redis, settings.daily_quota) if redis is not None else DailyQuota(settings.daily_quota)
    )
    app.state.media_rate_limiter = (
        RedisRateLimiter(redis, settings.media_rate_limit_requests, settings.media_rate_limit_window)
        if redis is not None
        else InMemoryRateLimiter(settings.media_rate_limit_requests, settings.media_rate_limit_window)
    )
    app.state.metrics = Metrics()
    app.state.auth_guard = AuthFailureGuard()
    app.state.circuit = CircuitBreaker(settings.circuit_failures, settings.circuit_cooldown)
    app.state.media_tokens = (
        RedisMediaTokenStore(redis, settings.token_secret, settings.media_token_ttl)
        if redis is not None
        else MediaTokenStore(settings.token_secret, settings.media_token_ttl)
    )
    app.state.redis = redis
    app.state.media_gateway = MediaGateway(
        timeout=settings.media_timeout,
        max_bytes=settings.media_max_bytes,
        metrics=app.state.metrics,
        allow_private=settings.allow_private_media,
    )
    app.state.jobs = jobs
    app.state.resolver = ResolverService(
        parsehub,
        cache=cache,
        timeout=settings.parse_timeout,
        max_concurrent=settings.max_concurrent_parse,
        platform_concurrency=settings.platform_concurrency,
        queue_timeout=settings.queue_timeout,
        circuit=app.state.circuit,
        metrics=app.state.metrics,
        admin_store=admin_store,
    )
    app.state.showcase = ShowcaseService(
        settings=settings, admin_store=admin_store, circuit=app.state.circuit, redis=redis
    )

    @app.exception_handler(APIError)
    async def api_error_handler(request: Request, exc: APIError) -> JSONResponse:
        return _error_response(request, exc.status_code, exc.code, exc.message, exc.retryable, exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [{"location": list(item["loc"]), "message": item["msg"]} for item in exc.errors()]
        return _error_response(request, 422, "INVALID_INPUT", "请求参数格式错误", False, details)

    @app.exception_handler(RedisError)
    async def dependency_error_handler(request: Request, exc: RedisError) -> JSONResponse:
        await request.app.state.metrics.increment("dependency_errors_total", dependency="redis")
        return _error_response(request, 503, "DEPENDENCY_UNAVAILABLE", "共享存储暂不可用", True, None)

    @app.exception_handler(Exception)
    async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unhandled API error request_id=%s type=%s", request.state.request_id, type(exc).__name__)
        return _error_response(request, 500, "INTERNAL_ERROR", "服务端内部错误", True, None)

    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(PageGZipMiddleware, minimum_size=1024)
    app.include_router(router)
    app.include_router(admin_router)
    app.include_router(web_router)
    if settings.docs_enabled:
        from .web import docs_router

        app.include_router(docs_router)
    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


def _error_response(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    retryable: bool,
    details: Any,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "ok": False,
            "request_id": getattr(request.state, "request_id", "unknown"),
            "error": {"code": code, "message": message, "retryable": retryable, "details": details},
        },
    )


app = create_app()
