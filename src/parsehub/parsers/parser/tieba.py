import asyncio
from typing import Union

import httpx

from ...provider_api.tieba import TieBa, TieBaError, TieBaPhoto, TieBaPostType, TieBaVideo
from ...types import AniRef, ImageParseResult, ImageRef, ParseError, Platform, VideoParseResult, VideoRef
from ...utils.tls import shared_ssl_context
from ..base.base import BaseParser


class TieBaParser(BaseParser):
    __platform__ = Platform.TIEBA
    __supported_type__ = ["视频", "图文"]
    __hosts__ = ("tieba.baidu.com",)
    __match__ = r"^(http(s)?://)?.+tieba.baidu.com/p/\d+"

    async def _do_parse(self, raw_url: str) -> Union["ImageParseResult", "VideoParseResult"]:
        try:
            tb = await TieBa(self.proxy).parse(raw_url)
        except TieBaError as e:
            raise ParseError(e.msg if e.msg else "贴吧解析失败: 未知错误") from e
        except Exception as e:
            raise ParseError("贴吧解析失败: 未知错误") from e

        match tb.type:
            case TieBaPostType.VIDEO:
                if not isinstance(tb.media, TieBaVideo):
                    raise ParseError("贴吧解析失败: 未获取到视频")
                return VideoParseResult(
                    title=tb.title,
                    video=VideoRef(
                        url=tb.media.url,
                        thumb_url=tb.media.thumb_url,
                        width=tb.media.width,
                        height=tb.media.height,
                        duration=tb.media.duration,
                    ),
                    content=tb.content,
                )

            case TieBaPostType.PHOTO:
                photos = tb.media if isinstance(tb.media, list) else []
                async with httpx.AsyncClient(proxy=self.proxy, verify=shared_ssl_context()) as client:
                    slots = asyncio.Semaphore(4)
                    images = await asyncio.gather(*(self._photo(item, client, slots) for item in photos))

                return ImageParseResult(title=tb.title, content=tb.content, photo=images)

    @staticmethod
    async def _photo(item: TieBaPhoto, client: httpx.AsyncClient, slots: asyncio.Semaphore) -> ImageRef | AniRef:
        """贴吧不返回图片格式, 只能逐张用 HEAD 判断是否为动图, 请求失败时按静态图处理"""
        async with slots:
            try:
                response = await client.head(item.url)
                response.raise_for_status()
                is_gif = "gif" in response.headers.get("content-type", "")
            except Exception:
                is_gif = False
        ref = AniRef if is_gif else ImageRef
        return ref(url=item.url, thumb_url=item.thumb_url, width=item.width, height=item.height)


__all__ = ["TieBaParser"]
