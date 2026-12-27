import asyncio
import json
import re
from collections.abc import Coroutine
from functools import lru_cache
from typing import Any

from pydantic import SecretStr
from urlextract import URLExtract

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36"


def run_sync[T](coro: Coroutine[Any, Any, T]) -> T:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    coro.close()
    raise RuntimeError("sync API cannot be called from a running event loop; use async API instead")


_url_extractor = URLExtract()
# 单次扫描的最大长度。主机名连同协议最长 261 个字符, 窗口必须比它大
_URL_SCAN_WINDOW = 320
# 优先在空白处切分, 但不能把左括号或引号和它后面的链接切开, 否则无法去掉链接末尾成对的右括号
_URL_GAP = re.compile(r"""[^\s(\[{"'`\\]\s""", re.ASCII)
# 没有空白时在非 ASCII 字符后切分, URLExtract 识别主机名时不会越过这类字符
_NON_ASCII = re.compile(r"[^\x00-\x7f]")
_URL_STOP = re.compile(r"""[\s"<>;]""", re.ASCII)


def _scan_end(text: str, start: int) -> int:
    end = start + _URL_SCAN_WINDOW
    if end >= len(text):
        return len(text)
    for boundary in (_URL_GAP, _NON_ASCII):
        if cuts := [m.end() for m in boundary.finditer(text, start, end)]:
            return cuts[-1]
    return end


def _first_url(text: str) -> str:
    return next(_url_extractor.gen_urls(text), "")


@lru_cache(maxsize=256)
def match_url(text: str) -> str:
    """从文本中提取第一个 url

    URLExtract 会为每个疑似域名扫描整段连续文本, 耗时随长度平方增长, 几 KB 的输入就能卡住事件循环,
    所以这里按小窗口分段提取, 找到第一个就停。一次解析会对同一段文本调用本函数几十次, 所以缓存结果。
    """
    if not text:
        return ""
    text = re.sub(r"(https?://)", r" \1", text)  # 协议前面增加空格, 方便提取
    start = 0
    while start < len(text):
        end = _scan_end(text, start)
        if url := _first_url(text[start:end]):
            # 链接可能被窗口截断, 带上剩余部分重新提取
            stop = _URL_STOP.search(text, end - 1)
            return _first_url(text[start : stop.start() if stop else None]) or url
        start = end
    return ""


class SecretCookie:
    def __init__(self, cookie: str | dict[str, Any] | None = None) -> None:
        self._cookie = self.normalize_cookie(cookie)

    def __bool__(self) -> bool:
        return bool(self._cookie)

    def __str__(self) -> str:
        if self._cookie is None:
            return ""
        return "; ".join([f"{k}={v}" for k, v in self._cookie.items()])

    def get_value(self) -> dict[str, str] | None:
        if self._cookie is None:
            return None
        return {key: value.get_secret_value() for key, value in self._cookie.items()}

    @staticmethod
    def normalize_cookie(v: str | dict[str, Any] | None) -> dict[str, SecretStr] | None:
        if v is None:
            return v
        if isinstance(v, dict):
            return {str(k).strip(): SecretStr("" if v is None else str(v).strip()) for k, v in v.items()}
        if isinstance(v, str):
            s = v.strip()
            if not s:
                return None

            if s.startswith("{") and s.endswith("}"):
                try:
                    data = json.loads(s)
                except Exception as e:
                    raise ValueError(f"cookie JSON解析失败: {e}") from e
                if not isinstance(data, dict):
                    raise ValueError("cookie JSON必须是对象类型")
                return {str(k).strip(): SecretStr("" if v is None else str(v).strip()) for k, v in data.items()}

            # Netscape cookies.txt format (as exported by "Get cookies.txt LOCALLY",
            # yt-dlp, etc.): tab-separated lines
            #   domain  include_subdomains  path  secure  expiry  name  value
            # Comment lines start with "#", except the "#HttpOnly_" prefix which marks
            # a real HttpOnly cookie. If we extract at least one pair, use it; otherwise
            # fall through to the header-string parser below.
            if "\t" in s:
                netscape: dict[str, SecretStr] = {}
                for line in s.splitlines():
                    raw = line.strip()
                    if not raw:
                        continue
                    if raw.startswith("#HttpOnly_"):
                        raw = raw[len("#HttpOnly_") :]
                    elif raw.startswith("#"):
                        continue
                    fields = raw.split("\t")
                    if len(fields) >= 7:
                        name = fields[5].strip()
                        if name:
                            netscape[name] = SecretStr(fields[6].strip())
                if netscape:
                    return netscape

            if s.lower().startswith("cookie:"):
                s = s[7:].strip()

            parts = [p.strip() for p in s.split(";") if p.strip()]
            result: dict[str, SecretStr] = {}
            for p in parts:
                if "=" not in p:
                    key = p.strip()
                    if key:
                        result[key] = SecretStr("")
                    continue
                k, val = p.split("=", 1)
                result[k.strip()] = SecretStr(val.strip())
            return result or None

        raise ValueError("cookie 必须是字符串、字典、JSON 或 None")
