from __future__ import annotations

import asyncio
from typing import cast

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, Response
from redis.exceptions import RedisError

from .dependencies import authorize, authorize_metrics, authorize_work
from .errors import APIError
from .media import MediaFiles, MediaTarget
from .schemas import JobCreateRequest, ResolveRequest

router = APIRouter()


def _success(request: Request, data: object) -> dict:
    return {"ok": True, "request_id": request.state.request_id, "data": data}


@router.get("/health/live", tags=["health"])
async def liveness(request: Request) -> dict:
    return _success(request, {"status": "ok"})


@router.get("/health/ready", tags=["health"])
async def readiness(request: Request) -> dict:
    if request.app.state.redis is not None:
        try:
            async with asyncio.timeout(1):
                await request.app.state.redis.ping()
        except (TimeoutError, RedisError) as exc:
            raise APIError(503, "DEPENDENCY_UNAVAILABLE", "Redis 暂不可用", retryable=True) from exc
    platforms = request.app.state.parsehub.get_platforms()
    circuits = await request.app.state.circuit.snapshot()
    return _success(
        request,
        {
            "status": "ready",
            "platform_count": len(platforms),
            "token_secret_configured": request.app.state.settings.token_secret != "development-only-change-me",
            "circuits": circuits,
        },
    )


@router.get("/api/v1/platforms", tags=["parse"], dependencies=[Depends(authorize)])
async def platforms(request: Request) -> dict:
    return _success(request, request.app.state.parsehub.get_platforms())


@router.post("/api/v1/resolve", tags=["parse"], dependencies=[Depends(authorize_work)])
async def resolve(payload: ResolveRequest, request: Request) -> dict:
    if len(payload.input) > request.app.state.settings.max_input_length:
        raise APIError(422, "INVALID_INPUT", "输入内容过长")
    data, cache_hit = await request.app.state.resolver.resolve(
        payload.input,
        include_content=payload.include_content,
    )
    if payload.delivery in {"proxy", "auto"}:
        data = await _proxy_media(request, data)
    else:
        data = _public_media(data)
    data = {**data, **_shortcut_payload(data)}
    data = {**data, "cache": {"hit": cache_hit, "ttl": request.app.state.settings.cache_ttl}}
    return _success(request, data)


@router.post("/api/v1/shortcut/resolve", tags=["parse"], dependencies=[Depends(authorize_work)])
async def shortcut_resolve(payload: ResolveRequest, request: Request) -> dict:
    """Return a deliberately simple shape that Apple Shortcuts handles reliably."""
    if len(payload.input) > request.app.state.settings.max_input_length:
        raise APIError(422, "INVALID_INPUT", "输入内容过长")
    data, _ = await request.app.state.resolver.resolve(payload.input, include_content=True)
    data = await _proxy_media(request, data)
    return _success(request, _shortcut_payload(data))


@router.head("/api/v1/media/{token}", name="media_head", tags=["media"])
@router.get("/api/v1/media/{token}", name="media", tags=["media"])
async def media(token: str, request: Request) -> Response:
    client_ip = request.client.host if request.client else "unknown"
    allowed, retry_after = await request.app.state.media_rate_limiter.allow(f"media:{client_ip}")
    if not allowed:
        raise APIError(
            429,
            "RATE_LIMITED",
            "媒体请求过于频繁，请稍后重试",
            retryable=True,
            details={"retry_after": retry_after},
        )
    target = await request.app.state.media_tokens.resolve(token)
    await request.app.state.metrics.increment("media_total", method=request.method, result="requested")
    return cast(Response, await request.app.state.media_gateway.proxy(request, target))


@router.get("/api/v1/showcase", tags=["showcase"])
async def showcase(request: Request, yt_region: str | None = None) -> dict:
    client_ip = request.client.host if request.client else "unknown"
    allowed, retry_after = await request.app.state.media_rate_limiter.allow(f"showcase:{client_ip}")
    if not allowed:
        raise APIError(
            429, "RATE_LIMITED", "请求过于频繁，请稍后重试", retryable=True, details={"retry_after": retry_after}
        )
    snap = await request.app.state.showcase.snapshot(yt_region)
    covers = list(
        dict.fromkeys(
            (url, tuple(sorted(item.media_headers.items())))
            for section in snap.sections
            for item in section.items
            for url in (item.cover_url, item.author_avatar_url)
            if url
        )
    )
    targets = [MediaTarget(url=url, filename="cover", headers=dict(headers)) for url, headers in covers]
    tokens = await request.app.state.media_tokens.issue_many(targets)
    links = {key: str(request.url_for("media", token=token)) for key, token in zip(covers, tokens, strict=True)}
    result = []
    for section in snap.sections:
        items = []
        for item in section.items:
            items.append(
                {
                    "rank": item.rank,
                    "title": item.title,
                    "url": item.url,
                    "cover": links.get((item.cover_url, tuple(sorted(item.media_headers.items())))),
                    "avatar": links.get((item.author_avatar_url, tuple(sorted(item.media_headers.items())))),
                    "author": item.author_name,
                }
            )
        result.append(
            {
                "platform": section.platform,
                "label": section.label,
                "ok": section.ok,
                "fetched_at": section.fetched_at,
                "items": items,
            }
        )
    return _success(
        request,
        {
            "sections": result,
            "youtube_regions": snap.youtube_regions,
            "youtube_selected": snap.youtube_selected,
        },
    )


@router.post("/api/v1/jobs", tags=["jobs"], dependencies=[Depends(authorize_work)], status_code=202)
async def create_job(payload: JobCreateRequest, request: Request) -> dict:
    if len(payload.input) > request.app.state.settings.max_input_length:
        raise APIError(422, "INVALID_INPUT", "输入内容过长")
    data, _ = await request.app.state.resolver.resolve(payload.input, include_content=False)
    targets = [target for item in data["media"] for target in MediaFiles.from_item(item).downloads()]
    job = await request.app.state.jobs.create(request.state.identity, targets)
    return _success(request, job.public())


@router.get("/api/v1/jobs/{job_id}", tags=["jobs"], dependencies=[Depends(authorize)])
async def get_job(job_id: str, request: Request) -> dict:
    job = await request.app.state.jobs.get(job_id, request.state.identity)
    return _success(request, job.public())


@router.delete("/api/v1/jobs/{job_id}", tags=["jobs"], dependencies=[Depends(authorize)])
async def cancel_job(job_id: str, request: Request) -> dict:
    job = await request.app.state.jobs.cancel(job_id, request.state.identity)
    return _success(request, job.public())


@router.post("/api/v1/jobs/{job_id}/download-ticket", tags=["jobs"], dependencies=[Depends(authorize)])
async def download_ticket(job_id: str, request: Request, response: Response) -> dict:
    token = await request.app.state.jobs.store.ticket(job_id, request.state.identity)
    path = request.url_for("download_job", job_id=job_id).path
    response.set_cookie(
        "parsehub_download",
        token,
        max_age=120,
        path=path,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
    )
    response.headers["Cache-Control"] = "no-store"
    return _success(request, {"url": path})


@router.get("/api/v1/jobs/{job_id}/download", tags=["jobs"])
async def download_job(job_id: str, request: Request) -> Response:
    cookie = request.cookies.get("parsehub_download")
    if cookie and not request.headers.get("Authorization"):
        owner = await request.app.state.jobs.store.ticket_owner(job_id, cookie)
    else:
        owner = await authorize(request)
    job = await request.app.state.jobs.get(job_id, owner)
    if job.status != "succeeded":
        raise APIError(409, "JOB_NOT_READY", "任务尚未完成", retryable=True)
    if url := await request.app.state.jobs.download_url(job):
        return RedirectResponse(url, status_code=307)
    if job.output_path is None or not job.output_path.is_file():
        raise APIError(410, "JOB_ARTIFACT_EXPIRED", "任务产物已失效")
    return FileResponse(job.output_path, media_type="application/zip", filename=f"{job.id}.zip")


@router.get("/metrics", tags=["operations"], dependencies=[Depends(authorize_metrics)])
async def metrics(request: Request) -> PlainTextResponse:
    gauges = "".join(f"parsehub_{name} {value}\n" for name, value in (await request.app.state.jobs.gauges()).items())
    return PlainTextResponse(await request.app.state.metrics.render() + gauges, media_type="text/plain; version=0.0.4")


async def _proxy_media(request: Request, data: dict) -> dict:
    media_items = []
    for item in data["media"]:
        files = MediaFiles.from_item(item)
        token, expires = await request.app.state.media_tokens.issue(files.primary)
        item = {
            **item,
            "url": str(request.url_for("media", token=token)),
            "expires_at": expires,
        }
        proxied_qualities = []
        for quality, target in zip(item.get("qualities", []), files.qualities, strict=True):
            quality_token, quality_expires = await request.app.state.media_tokens.issue(target)
            proxied_qualities.append(
                {
                    **{key: value for key, value in quality.items() if not key.startswith("_")},
                    "url": str(request.url_for("media", token=quality_token)),
                    "expires_at": quality_expires,
                }
            )
        item["qualities"] = proxied_qualities
        if files.paired:
            paired_token, _ = await request.app.state.media_tokens.issue(files.paired)
            item["paired_video_url"] = str(request.url_for("media", token=paired_token))
        media_items.append(item)
    return _public_media({**data, "media": media_items})


def _public_media(data: dict) -> dict:
    return {
        **data,
        "media": [
            {
                **{key: value for key, value in item.items() if not key.startswith("_")},
                "qualities": [
                    {key: value for key, value in quality.items() if not key.startswith("_")}
                    for quality in item.get("qualities", [])
                ],
            }
            for item in data["media"]
        ],
    }


def _shortcut_payload(data: dict) -> dict:
    images: list[str] = []
    videos: list[str] = []
    for item in data["media"]:
        if item["kind"] in {"image", "animation", "live_photo"}:
            images.append(item["url"])
        if item["kind"] == "video":
            videos.append(item["url"])
        if item["kind"] == "live_photo" and item.get("paired_video_url"):
            videos.append(item["paired_video_url"])
    return {
        "caption": data["post"]["content"] or data["post"]["title"],
        "images": images,
        "videos": videos,
        "image_count": len(images),
        "video_count": len(videos),
    }
