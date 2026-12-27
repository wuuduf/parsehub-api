"""进程级共享的 TLS 客户端配置。"""

import ssl
from functools import lru_cache

import httpx


@lru_cache(maxsize=1)
def shared_ssl_context() -> ssl.SSLContext:
    """返回全进程共用的 SSLContext, 所有 httpx client 都应通过 ``verify=`` 传入它。

    httpx 默认会为每个 client 重新解析一遍 CA 证书包, 这是约 10ms 的同步 CPU 开销, 会直接卡住事件循环。
    这里只共享证书配置, 不共享连接池和 cookie, 所以不同请求之间不会互相影响。
    """
    return httpx.create_ssl_context()
