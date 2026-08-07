"""infra/http_fetcher — 统一 HTTP GET 封装。

domain 层禁止直连 requests/httpx/urllib，一切网络出口走这里。

设计要点:
- 只提供 GET（雷达/爬取够用了；如果以后要 POST 再加）
- 默认 15s 超时，可覆盖
- 统一 UA + Accept 头，可覆盖
- 失败抛 HttpFetchError，调用方自己决定要不要降级

底层实现用 stdlib urllib（避免引入 requests 依赖）；如果以后想切 httpx，
只需把 _do_get 换掉，接口不变。
"""
from __future__ import annotations

import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Optional


DEFAULT_TIMEOUT = 15
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)
DEFAULT_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


class HttpFetchError(Exception):
    """HTTP 获取失败——网络、超时、非 2xx 状态、解码错误一律走这个。"""

    def __init__(self, message: str, *, status: Optional[int] = None, url: str = ""):
        super().__init__(message)
        self.status = status
        self.url = url


@dataclass
class HttpResponse:
    url: str
    status: int
    text: str


def fetch(
    url: str,
    *,
    timeout: int = DEFAULT_TIMEOUT,
    headers: Optional[dict] = None,
    encoding: str = "utf-8",
) -> HttpResponse:
    """发送 HTTP GET。

    Args:
        url: 目标 URL
        timeout: 秒
        headers: 覆盖/追加请求头
        encoding: 响应解码（decode errors=replace）

    Returns:
        HttpResponse(url, status, text)

    Raises:
        HttpFetchError: 一切异常统一封装
    """
    merged_headers = dict(DEFAULT_HEADERS)
    if headers:
        merged_headers.update(headers)
    try:
        req = urllib.request.Request(url, headers=merged_headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            body = resp.read()
            status = getattr(resp, "status", None) or resp.getcode() or 200
            text = body.decode(encoding, errors="replace")
            return HttpResponse(url=url, status=int(status), text=text)
    except urllib.error.HTTPError as e:
        raise HttpFetchError(
            f"HTTP {e.code} {e.reason}", status=e.code, url=url
        ) from e
    except urllib.error.URLError as e:
        raise HttpFetchError(f"URLError: {e.reason}", url=url) from e
    except TimeoutError as e:
        raise HttpFetchError(f"timeout after {timeout}s", url=url) from e
    except Exception as e:  # 网络其他异常
        raise HttpFetchError(f"{type(e).__name__}: {e}", url=url) from e


__all__ = ["fetch", "HttpFetchError", "HttpResponse", "DEFAULT_TIMEOUT"]
