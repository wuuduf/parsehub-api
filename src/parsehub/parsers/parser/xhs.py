import asyncio
import re
from pathlib import PurePosixPath
from typing import Union
from urllib.parse import urlsplit

import httpx

from ...provider_api.xhs import XHSAPI, XHSMedia, XHSMediaType, XHSPostType
from ...types import (
    ImageParseResult,
    ImageRef,
    LivePhotoRef,
    MultimediaParseResult,
    ParseError,
    Platform,
    VideoParseResult,
    VideoRef,
)
from ...utils.tls import shared_ssl_context
from ..base import BaseParser


class XHSParser(BaseParser):
    __platform__ = Platform.XHS
    __supported_type__ = ["视频", "图文"]
    __hosts__ = ("xiaohongshu.com", "xhslink.com")
    __match__ = r"^(http(s)?://)?.+(xiaohongshu|xhslink).com/.+"
    __redirect_keywords__ = ["xhslink", "item"]
    __after_clean_parameters__ = ["xsec_token"]

    async def _do_parse(self, raw_url: str) -> Union["VideoParseResult", "ImageParseResult", "MultimediaParseResult"]:
        xhs = XHSAPI(proxy=self.proxy, cookie=self.cookie.get_value())
        result = await xhs.extract(raw_url)

        desc = self.hashtag_handler(result.desc)
        match result.type:
            case XHSPostType.VIDEO:
                if not result.media:
                    raise ParseError("未获取到视频")
                v: XHSMedia = result.media[0]
                return VideoParseResult(
                    video=VideoRef(
                        url=v.url, thumb_url=v.thumb_url, duration=v.duration, height=v.height, width=v.width
                    ),
                    title=result.title,
                    content=desc,
                )
            case XHSPostType.IMAGE:
                media_list = result.media or []
                async with httpx.AsyncClient(proxy=self.proxy, verify=shared_ssl_context()) as client:
                    slots = asyncio.Semaphore(4)
                    photos = await asyncio.gather(*(self._photo(item, client, slots) for item in media_list))

                return ImageParseResult(
                    photo=photos,
                    title=result.title,
                    content=desc,
                )
            case _:
                raise ParseError("不支持的类型")

    async def _photo(
        self, item: XHSMedia, client: httpx.AsyncClient, slots: asyncio.Semaphore
    ) -> ImageRef | LivePhotoRef:
        if item.type == XHSMediaType.LIVE_PHOTO:
            return LivePhotoRef(url=item.thumb_url or "", video_url=item.url, width=item.width, height=item.height)
        known = {"png", "webp", "jpeg", "jpg", "heic", "avif"}
        ext = PurePosixPath(urlsplit(item.url).path).suffix.lower().lstrip(".")
        if ext not in known:
            async with slots:
                try:
                    response = await client.head(item.url, follow_redirects=True)
                    ext = response.headers.get("content-type", "").split(";")[0].removeprefix("image/")
                except httpx.HTTPError:
                    ext = ""
        return ImageRef(
            url=item.url,
            ext=ext if ext in known else "jpeg",
            thumb_url=item.thumb_url,
            width=item.width,
            height=item.height,
        )

    @staticmethod
    def hashtag_handler(desc: str | None) -> str:
        if not desc:
            return ""
        hashtags = re.findall(r" ?#[^#\[\]]+\[话题]# ?", desc)
        for hashtag in hashtags:
            desc = desc.replace(hashtag, f"{hashtag.strip().replace('[话题]#', '')} ")
        return desc.strip()


__all__ = ["XHSParser"]
