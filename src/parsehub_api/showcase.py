"""Showcase service: periodically refreshes each enabled platform's hot list and
serves it from an in-memory cache. Per-platform failures are isolated and the
last good result is kept. YouTube is cached per admin-enabled region so the
homepage can offer a region picker without extra API calls per request."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable
from dataclasses import dataclass, field

from parsehub.utils.helpers import SecretCookie

from .admin_store import AdminStore
from .circuit import CircuitBreaker
from .rankings import PLATFORM_LABELS, PROVIDERS, FetchContext, RankItem
from .rankings.youtube import DEFAULT_REGIONS, REGIONS
from .settings import Settings

logger = logging.getLogger("parsehub_api")

FETCH_TIMEOUT = 20
_YT_REGIONS_KEY = "youtube_regions"


@dataclass(slots=True)
class PlatformSection:
    platform: str
    label: str
    items: list[RankItem] = field(default_factory=list)
    fetched_at: float | None = None
    ok: bool = False
    error: str | None = None


@dataclass(slots=True)
class ShowcaseSnapshot:
    sections: list[PlatformSection]
    youtube_regions: list[dict[str, str]]
    youtube_selected: str | None


class ShowcaseService:
    def __init__(
        self,
        *,
        settings: Settings,
        admin_store: AdminStore,
        circuit: CircuitBreaker,
    ) -> None:
        self.settings = settings
        self.admin_store = admin_store
        self.circuit = circuit
        self._sections: dict[str, PlatformSection] = {}
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None

    @staticmethod
    def _key(platform: str, region: str | None) -> str:
        return f"youtube:{region}" if platform == "youtube" and region else platform

    def enabled_regions(self) -> list[str]:
        raw = self.admin_store.get_setting(_YT_REGIONS_KEY, "")
        picked = [r.strip().upper() for r in raw.split(",") if r.strip()]
        valid = [r for r in picked if r in REGIONS]
        return valid or list(DEFAULT_REGIONS)

    async def _refresh_one(self, platform: str, item_limit: int, region: str | None = None) -> None:
        provider = PROVIDERS.get(platform)
        if provider is None:
            return
        label = PLATFORM_LABELS.get(platform, platform)
        key = self._key(platform, region)
        circuit_key = f"showcase:{key}"
        if not await self.circuit.allow(circuit_key):
            return
        try:
            credential = await asyncio.to_thread(self.admin_store.get_credential, platform)
            cookie = None
            if credential.cookie:
                values = SecretCookie(credential.cookie).get_value() or {}
                cookie = "; ".join(f"{k}={v}" for k, v in values.items()) or None
            ctx = FetchContext(
                platform=platform,
                cookie=cookie,
                proxy=credential.proxy,
                limit=item_limit,
                youtube_api_key=self.settings.youtube_api_key,
                youtube_region=region or self.settings.youtube_region,
            )
            items = await asyncio.wait_for(provider(ctx), timeout=FETCH_TIMEOUT)
        except Exception as exc:  # noqa: BLE001 - isolate per-platform failures
            await self.circuit.failure(circuit_key)
            async with self._lock:
                section = self._sections.get(key) or PlatformSection(platform, label)
                section.ok = False
                section.error = type(exc).__name__
                self._sections[key] = section
            logger.warning("showcase refresh failed key=%s error=%s", key, exc)
            return
        await self.circuit.success(circuit_key)
        async with self._lock:
            self._sections[key] = PlatformSection(
                platform=platform, label=label, items=items, fetched_at=time.time(), ok=True, error=None
            )

    async def refresh_all(self) -> None:
        config = await asyncio.to_thread(self.admin_store.get_showcase_config, list(PLATFORM_LABELS))
        tasks: list[Awaitable[None]] = []
        for platform, cfg in config.items():
            if not cfg["enabled"] or platform not in PROVIDERS:
                continue
            if platform == "youtube":
                tasks += [self._refresh_one(platform, cfg["item_limit"], r) for r in self.enabled_regions()]
            else:
                tasks.append(self._refresh_one(platform, cfg["item_limit"]))
        await asyncio.gather(*tasks)

    async def snapshot(self, yt_region: str | None = None) -> ShowcaseSnapshot:
        config = await asyncio.to_thread(self.admin_store.get_showcase_config, list(PLATFORM_LABELS))
        ordered = sorted(
            (p for p, c in config.items() if c["enabled"] and p in PROVIDERS),
            key=lambda p: config[p]["position"],
        )
        regions = self.enabled_regions()
        want = yt_region.upper() if yt_region else ""
        selected = want if want in regions else (regions[0] if regions else None)
        sections: list[PlatformSection] = []
        async with self._lock:
            for platform in ordered:
                key = self._key(platform, selected) if platform == "youtube" else platform
                if key in self._sections:
                    sections.append(self._sections[key])
        return ShowcaseSnapshot(
            sections=sections,
            youtube_regions=[{"code": r, "label": REGIONS.get(r, r)} for r in regions],
            youtube_selected=selected,
        )

    async def run(self) -> None:
        try:
            await self.refresh_all()
        except Exception:  # noqa: BLE001
            logger.exception("initial showcase refresh failed")
        while True:
            await asyncio.sleep(self.settings.showcase_refresh_interval)
            try:
                await self.refresh_all()
            except Exception:  # noqa: BLE001
                logger.exception("scheduled showcase refresh failed")

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self.run())

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None
