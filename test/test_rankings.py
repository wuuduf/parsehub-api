"""Unit tests for the hot-list ranking parsers (pure JSON -> RankItem), using
payload shapes captured from the live platform endpoints."""

import asyncio
import unittest

from parsehub_api.rankings import FetchContext, bilibili, weibo, youtube, zhihu


class BilibiliParseTest(unittest.TestCase):
    def test_parse(self):
        payload = {
            "data": {
                "list": [
                    {
                        "bvid": "BV1LR336sEFX",
                        "title": "极客湾续航横评",
                        "pic": "http://i0.hdslb.com/x.jpg",
                        "owner": {"name": "极客湾", "face": "http://i1.hdslb.com/f.jpg"},
                    },
                    {"title": "no bvid dropped"},
                ]
            }
        }
        items = bilibili.parse(payload, 10)
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual(it.url, "https://www.bilibili.com/video/BV1LR336sEFX")
        self.assertEqual(it.cover_url, "https://i0.hdslb.com/x.jpg")
        self.assertEqual(it.author_name, "极客湾")
        self.assertEqual(it.author_avatar_url, "https://i1.hdslb.com/f.jpg")
        self.assertEqual(it.media_headers.get("Referer"), "https://www.bilibili.com/")

    def test_limit(self):
        payload = {"data": {"list": [{"bvid": f"BV{i}", "title": str(i)} for i in range(30)]}}
        self.assertEqual(len(bilibili.parse(payload, 5)), 5)


class ZhihuParseTest(unittest.TestCase):
    def test_parse_converts_api_url_and_picks_child_thumbnail(self):
        payload = {
            "data": [
                {
                    "target": {
                        "id": 2064578743788745259,
                        "title": "如何看待续航横评",
                        "url": "https://api.zhihu.com/questions/2064578743788745259",
                        "author": {"name": "张三", "avatar_url": "https://pic.zhimg.com/a.jpg"},
                    },
                    "children": [{"type": "answer", "thumbnail": "https://pic1.zhimg.com/v2.png"}],
                },
                {"target": {}},
            ]
        }
        items = zhihu.parse(payload, 10)
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual(it.url, "https://www.zhihu.com/question/2064578743788745259")
        self.assertEqual(it.cover_url, "https://pic1.zhimg.com/v2.png")
        self.assertEqual(it.author_name, "张三")


class WeiboParseTest(unittest.TestCase):
    def test_parse_filters_ads_and_has_no_cover(self):
        payload = {
            "data": {
                "realtime": [
                    {"word": "杭州已经发展成这样了吗", "word_scheme": "#杭州#"},
                    {"word": "广告", "is_ad": 1},
                ]
            }
        }
        items = weibo.parse(payload, 10)
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual(it.title, "杭州已经发展成这样了吗")
        self.assertTrue(it.url.startswith("https://s.weibo.com/weibo?q="))
        self.assertIsNone(it.cover_url)
        self.assertIsNone(it.author_avatar_url)


class YouTubeParseTest(unittest.TestCase):
    def test_parse(self):
        payload = {
            "items": [
                {
                    "id": "abc123",
                    "snippet": {
                        "title": "Trending video",
                        "channelTitle": "Some Channel",
                        "thumbnails": {"medium": {"url": "https://i.ytimg.com/vi/abc123/mq.jpg"}},
                    },
                }
            ]
        }
        items = youtube.parse(payload, 10)
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual(it.url, "https://www.youtube.com/watch?v=abc123")
        self.assertEqual(it.cover_url, "https://i.ytimg.com/vi/abc123/mq.jpg")
        self.assertEqual(it.author_name, "Some Channel")

    def test_fetch_without_key_raises(self):
        with self.assertRaises(youtube.YouTubeNotConfigured):
            asyncio.run(youtube.fetch(FetchContext(platform="youtube", limit=5)))


if __name__ == "__main__":
    unittest.main()
