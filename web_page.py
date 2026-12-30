"""Fetch a web page's title, description, and preview image."""

from __future__ import annotations

import html
import ipaddress
import logging
import urllib.parse
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Dict, Optional

import aiohttp

from web_search import UA

logger = logging.getLogger(__name__)


class WebPageError(RuntimeError):
    pass


@dataclass
class WebPageInfo:
    url: str
    title: str
    description: str = ""
    image: str = ""
    site: str = ""


class _MetaParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.title = ""
        self._in_title = False
        self._title_parts: list[str] = []
        self.meta: Dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs) -> None:
        values = {str(key).lower(): str(value or "") for key, value in attrs}
        if tag.lower() == "title":
            self._in_title = True
        elif tag.lower() == "meta":
            key = (
                values.get("property")
                or values.get("name")
                or values.get("itemprop")
                or ""
            ).lower()
            content = values.get("content") or values.get("value") or ""
            if key and content and key not in self.meta:
                self.meta[key] = content

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)

    def result(self) -> tuple[str, Dict[str, str]]:
        if self._title_parts and not self.title:
            self.title = "".join(self._title_parts).strip()
        return self.title, self.meta


def _clean(value: object) -> str:
    return " ".join(html.unescape(str(value or "")).split())


async def fetch_web_page(url: str) -> WebPageInfo:
    url = url.strip()
    if not url.lower().startswith(("http://", "https://")):
        raise WebPageError("只支持 http:// 或 https:// 链接")
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise WebPageError("不支持读取本机或内网地址")
    try:
        if not ipaddress.ip_address(host).is_global:
            raise WebPageError("不支持读取本机或内网地址")
    except ValueError:
        pass
    headers = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml"}
    try:
        async with aiohttp.ClientSession(headers=headers) as session:
            async with session.get(url, allow_redirects=True) as response:
                if response.status >= 400:
                    raise WebPageError(f"网页返回 HTTP {response.status}")
                content_type = response.headers.get("Content-Type", "").lower()
                if "html" not in content_type and "xml" not in content_type:
                    raise WebPageError("这个链接不是网页")
                raw = await response.content.read(1_500_000)
                charset = response.charset or "utf-8"
                final_url = str(response.url)
    except aiohttp.ClientError as exc:
        raise WebPageError(f"打开网页失败：{exc}") from exc
    except UnicodeError as exc:
        raise WebPageError("网页编码无法识别") from exc
    text = raw.decode(charset, errors="replace")
    parser = _MetaParser()
    try:
        parser.feed(text)
    except Exception:
        logger.debug("html parse failed", exc_info=True)
    title, meta = parser.result()
    title = _clean(meta.get("og:title") or title) or urllib.parse.urlparse(final_url).netloc
    description = _clean(
        meta.get("og:description")
        or meta.get("description")
        or meta.get("twitter:description")
    )
    image = str(meta.get("og:image") or meta.get("twitter:image") or "").strip()
    if image:
        image = urllib.parse.urljoin(final_url, image)
    site = _clean(meta.get("og:site_name")) or urllib.parse.urlparse(final_url).netloc
    return WebPageInfo(
        url=final_url,
        title=title,
        description=description,
        image=image,
        site=site,
    )
