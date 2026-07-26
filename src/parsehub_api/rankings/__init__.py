from __future__ import annotations

from collections.abc import Awaitable, Callable

from . import bilibili, douyin, twitter, weibo, youtube, zhihu
from .base import FetchContext, RankItem

# platform id -> async fetch(ctx) -> list[RankItem]
PROVIDERS: dict[str, Callable[[FetchContext], Awaitable[list[RankItem]]]] = {
    "bilibili": bilibili.fetch,
    "youtube": youtube.fetch,
    "zhihu": zhihu.fetch,
    "weibo": weibo.fetch,
    "douyin": douyin.fetch,
    "twitter": twitter.fetch,
}

# Display order + labels for the showcase.
PLATFORM_LABELS: dict[str, str] = {
    "bilibili": "Bilibili",
    "youtube": "YouTube",
    "zhihu": "知乎",
    "weibo": "微博",
    "douyin": "抖音",
    "twitter": "X",
}

__all__ = ["PROVIDERS", "PLATFORM_LABELS", "FetchContext", "RankItem"]
