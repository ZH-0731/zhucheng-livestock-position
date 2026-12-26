from __future__ import annotations

import time
from typing import Any

import requests

USER_AGENT = (
    "ZhuchengLivestockPosition/1.0 "
    "(public-interest dashboard; directly reads public pages; no login)"
)


class FetchError(RuntimeError):
    """A public source could not be read safely; callers turn this into data waiting."""


def _request(
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    data: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 30,
    retries: int = 2,
) -> requests.Response:
    merged = {
        "User-Agent": USER_AGENT,
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if headers:
        merged.update(headers)
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            response = requests.request(
                method,
                url,
                params=params,
                data=data,
                headers=merged,
                timeout=timeout,
                allow_redirects=True,
            )
            if response.status_code >= 500:
                raise FetchError(f"HTTP {response.status_code} from {url}")
            if response.status_code >= 400:
                raise FetchError(f"HTTP {response.status_code} from {url}")
            return response
        except (requests.RequestException, FetchError) as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(0.8 * (attempt + 1))
    raise FetchError(str(last_exc) or f"could not fetch {url}")


def get_text(
    url: str,
    *,
    encoding: str | None = None,
    referer: str | None = None,
    timeout: int = 30,
    retries: int = 2,
) -> str:
    headers = {"Referer": referer} if referer else None
    response = _request("GET", url, headers=headers, timeout=timeout, retries=retries)
    if encoding:
        return response.content.decode(encoding, errors="replace")
    if response.encoding and response.encoding.lower() not in {"iso-8859-1", "latin-1"}:
        return response.text
    guessed = response.apparent_encoding or "utf-8"
    return response.content.decode(guessed, errors="replace")


def post_text(
    url: str,
    data: dict[str, Any] | None = None,
    *,
    params: dict[str, Any] | None = None,
    encoding: str | None = None,
    referer: str | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 30,
    retries: int = 2,
) -> str:
    merged = {"Referer": referer} if referer else {}
    if headers:
        merged.update(headers)
    response = _request(
        "POST", url, params=params, data=data, headers=merged, timeout=timeout, retries=retries
    )
    if encoding:
        return response.content.decode(encoding, errors="replace")
    if response.encoding and response.encoding.lower() not in {"iso-8859-1", "latin-1"}:
        return response.text
    guessed = response.apparent_encoding or "utf-8"
    return response.content.decode(guessed, errors="replace")


def fetch_json(
    method: str,
    url: str,
    *,
    data: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    encoding: str = "utf-8",
    timeout: int = 30,
    retries: int = 2,
) -> Any:
    import json

    response = _request(method, url, data=data, headers=headers, timeout=timeout, retries=retries)
    text = response.content.decode(encoding, errors="replace")
    return json.loads(text)
