from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response

from .cookie_policies import get_cookie_policy, validate_cookie
from .dependencies import authorize_admin
from .errors import APIError
from .rankings import PLATFORM_LABELS
from .rankings.youtube import REGIONS as YT_REGIONS
from .schemas import (
    APIKeyCreateRequest,
    APIKeyUpdateRequest,
    CredentialUpdateRequest,
    ShowcaseConfigRequest,
    YouTubeRegionsRequest,
)

router = APIRouter()


def _success(request: Request, data: object) -> dict:
    return {"ok": True, "request_id": request.state.request_id, "data": data}


@router.get("/admin", response_class=HTMLResponse, include_in_schema=False)
async def admin_panel() -> str:
    return ADMIN_HTML


@router.get("/favicon.ico", include_in_schema=False)
async def favicon() -> Response:
    return Response(status_code=204)


@router.get("/api/admin/status", tags=["admin"], dependencies=[Depends(authorize_admin)])
async def admin_status(request: Request) -> dict:
    return _success(
        request,
        {
            "platform_count": len(request.app.state.parsehub.get_platforms()),
            "api_key_count": len(await asyncio.to_thread(request.app.state.admin_store.list_api_keys)),
            "redis": request.app.state.redis is not None,
        },
    )


@router.get("/api/admin/showcase", tags=["admin"], dependencies=[Depends(authorize_admin)])
async def get_showcase(request: Request) -> dict:
    labels = PLATFORM_LABELS
    config = await asyncio.to_thread(
        request.app.state.admin_store.get_showcase_config, list(labels), request.app.state.settings.showcase_item_limit
    )
    snap = await request.app.state.showcase.snapshot()
    sections = {s.platform: s for s in snap.sections}
    platforms = [
        {
            "platform": platform,
            "label": label,
            "enabled": config[platform]["enabled"],
            "item_limit": config[platform]["item_limit"],
            "ok": (sections[platform].ok if platform in sections else None),
            "count": (len(sections[platform].items) if platform in sections else 0),
            "fetched_at": (sections[platform].fetched_at if platform in sections else None),
        }
        for platform, label in labels.items()
    ]
    enabled_regions = await asyncio.to_thread(request.app.state.showcase.enabled_regions)
    return _success(
        request,
        {
            "platforms": platforms,
            "youtube_configured": bool(request.app.state.settings.youtube_api_key),
            "youtube_regions_available": [{"code": c, "label": v} for c, v in YT_REGIONS.items()],
            "youtube_regions_enabled": enabled_regions,
            "refresh_interval": request.app.state.settings.showcase_refresh_interval,
        },
    )


@router.put("/api/admin/showcase/youtube-regions", tags=["admin"], dependencies=[Depends(authorize_admin)])
async def set_youtube_regions(payload: YouTubeRegionsRequest, request: Request) -> dict:
    valid = [r.upper() for r in payload.regions if r.upper() in YT_REGIONS]
    await asyncio.to_thread(
        request.app.state.admin_store.set_setting, "youtube_regions", ",".join(dict.fromkeys(valid))
    )
    return _success(request, {"saved": True, "regions": list(dict.fromkeys(valid))})


@router.put("/api/admin/showcase/{platform}", tags=["admin"], dependencies=[Depends(authorize_admin)])
async def set_showcase(platform: str, payload: ShowcaseConfigRequest, request: Request) -> dict:
    if platform not in PLATFORM_LABELS:
        raise APIError(404, "PLATFORM_NOT_FOUND", "平台不存在")
    await asyncio.to_thread(
        request.app.state.admin_store.set_showcase_config,
        platform,
        enabled=payload.enabled,
        item_limit=payload.item_limit,
    )
    return _success(request, {"saved": True})


@router.post("/api/admin/showcase/refresh", tags=["admin"], dependencies=[Depends(authorize_admin)])
async def refresh_showcase(request: Request) -> dict:
    refreshed = await request.app.state.showcase.refresh_all()
    return _success(request, {"refreshed": refreshed})


@router.get("/api/admin/keys", tags=["admin"], dependencies=[Depends(authorize_admin)])
async def list_keys(request: Request) -> dict:
    return _success(request, await asyncio.to_thread(request.app.state.admin_store.list_api_keys))


@router.post("/api/admin/keys", tags=["admin"], dependencies=[Depends(authorize_admin)], status_code=201)
async def create_key(payload: APIKeyCreateRequest, request: Request) -> dict:
    record, raw_key = await asyncio.to_thread(
        request.app.state.admin_store.create_api_key, payload.name, payload.daily_quota
    )
    return _success(request, {**record, "api_key": raw_key})


@router.patch("/api/admin/keys/{key_id}", tags=["admin"], dependencies=[Depends(authorize_admin)])
async def update_key(key_id: str, payload: APIKeyUpdateRequest, request: Request) -> dict:
    try:
        record = await asyncio.to_thread(
            request.app.state.admin_store.update_api_key,
            key_id,
            name=payload.name,
            enabled=payload.enabled,
            daily_quota=payload.daily_quota,
            set_quota=payload.daily_quota is not None or payload.clear_daily_quota,
        )
    except KeyError as exc:
        raise APIError(404, "API_KEY_NOT_FOUND", "API Key 不存在") from exc
    return _success(request, record)


@router.delete("/api/admin/keys/{key_id}", tags=["admin"], dependencies=[Depends(authorize_admin)])
async def delete_key(key_id: str, request: Request) -> dict:
    if not await asyncio.to_thread(request.app.state.admin_store.delete_api_key, key_id):
        raise APIError(404, "API_KEY_NOT_FOUND", "API Key 不存在")
    return _success(request, {"deleted": True})


@router.get("/api/admin/credentials", tags=["admin"], dependencies=[Depends(authorize_admin)])
async def list_credentials(request: Request) -> dict:
    platforms = request.app.state.parsehub.get_platforms()
    credentials = await asyncio.to_thread(request.app.state.admin_store.list_credentials, platforms)
    return _success(request, credentials)


@router.put("/api/admin/credentials/{platform}", tags=["admin"], dependencies=[Depends(authorize_admin)])
async def set_credential(platform: str, payload: CredentialUpdateRequest, request: Request) -> dict:
    supported = {item["id"] for item in request.app.state.parsehub.get_platforms()}
    if platform not in supported:
        raise APIError(404, "PLATFORM_NOT_FOUND", "平台不存在")
    policy = get_cookie_policy(platform)
    warnings: list[str] = []
    if payload.cookie:
        if not policy.supported:
            raise APIError(422, "COOKIE_NOT_SUPPORTED", "当前解析器不会读取该平台 Cookie，可只配置代理")
        try:
            missing_required, missing_recommended = validate_cookie(platform, payload.cookie)
        except ValueError as exc:
            raise APIError(422, "COOKIE_FORMAT_INVALID", "Cookie 格式无法解析") from exc
        if missing_required:
            raise APIError(
                422,
                "COOKIE_FIELDS_MISSING",
                f"Cookie 缺少必需字段：{', '.join(missing_required)}",
                details={"missing": missing_required},
            )
        if missing_recommended:
            warnings.append(f"未检测到推荐字段：{', '.join(missing_recommended)}")
    await asyncio.to_thread(
        request.app.state.admin_store.set_credential,
        platform,
        payload.cookie,
        payload.proxy,
        preserve_proxy="proxy" not in payload.model_fields_set,
    )
    return _success(request, {"saved": True, "warnings": warnings})


@router.delete("/api/admin/credentials/{platform}", tags=["admin"], dependencies=[Depends(authorize_admin)])
async def clear_credential(platform: str, request: Request) -> dict:
    await asyncio.to_thread(request.app.state.admin_store.clear_credential, platform)
    return _success(request, {"deleted": True})


ADMIN_HTML = (Path(__file__).parent / "static" / "admin.html").read_text(encoding="utf-8")
