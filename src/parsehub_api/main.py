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
    redis = Redis.from_url(settings.redis_url, decode_responses=True) if settings.redis_url else None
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
    )

    @asynccontextmanager
    async def lifespan(app_: FastAPI) -> AsyncIterator[None]:
        if redis is not None:
            await redis.ping()
        if settings.showcase_enabled:
            app_.state.showcase.start()
        yield
        if settings.showcase_enabled:
            await app_.state.showcase.close()
        await jobs.close()
        admin_store.close()
        if redis is not None:
            await redis.aclose()

    app = FastAPI(
        title=settings.app_name,
        version=_package_version(),
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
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
        allow_private=settings.allow_private_media,
    )
    app.state.jobs = jobs
    app.state.resolver = ResolverService(
        parsehub,
        cache=cache,
        timeout=settings.parse_timeout,
        max_concurrent=settings.max_concurrent_parse,
        circuit=app.state.circuit,
        metrics=app.state.metrics,
        admin_store=admin_store,
    )
    app.state.showcase = ShowcaseService(settings=settings, admin_store=admin_store, circuit=app.state.circuit)

    @app.middleware("http")
    async def request_context(request: Request, call_next: Any) -> Any:
        supplied_id = _REQUEST_ID_PATTERN.sub("", request.headers.get("X-Request-ID", ""))[:64]
        request.state.request_id = supplied_id or f"req_{uuid.uuid4().hex}"
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        # Static assets change on deploy; force ETag revalidation so browsers never
        # serve a stale bundle. HTML pages are dynamic and must not be cached either.
        if request.url.path.startswith("/static/") or response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Cache-Control"] = "no-cache"
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers.setdefault("Content-Security-Policy", _PAGE_CSP)
            response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response

    @app.exception_handler(APIError)
    async def api_error_handler(request: Request, exc: APIError) -> JSONResponse:
        return _error_response(request, exc.status_code, exc.code, exc.message, exc.retryable, exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [{"location": list(item["loc"]), "message": item["msg"]} for item in exc.errors()]
        return _error_response(request, 422, "INVALID_INPUT", "请求参数格式错误", False, details)

    @app.exception_handler(Exception)
    async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled API error request_id=%s", request.state.request_id)
        return _error_response(request, 500, "INTERNAL_ERROR", "服务端内部错误", True, None)

    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.include_router(router)
    app.include_router(admin_router)
    app.include_router(web_router)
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
