"""Bilibili and Bing web search helpers (3 results per page)."""

from __future__ import annotations

import hashlib
import html
import contextlib
import re
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import aiohttp

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MIXIN_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
]


class WebSearchError(RuntimeError):
    pass


@dataclass
class WebResult:
    title: str
    url: str
    snippet: str = ""
    meta: str = ""


@dataclass
class WebSearchPage:
    results: List[WebResult]
    page: int
    total_pages: Optional[int] = None
    has_more: bool = False


@dataclass
class BiliVideo:
    bvid: str
    title: str
    url: str
    owner: str = ""
    cover: str = ""


def _strip_tags(text: object) -> str:
    value = re.sub(r"<[^>]+>", "", str(text or ""))
    return html.unescape(value).strip()


def _wbi_sign(params: dict, img_key: str, sub_key: str) -> dict:
    orig = img_key + sub_key
    mixin_key = "".join(orig[index] for index in MIXIN_TAB)[:32]
    filtered = {
        key: "".join(ch for ch in str(value) if ch not in "!'()*")
        for key, value in params.items()
    }
    filtered["wts"] = str(int(time.time()))
    query = urllib.parse.urlencode(sorted(filtered.items()))
    filtered["w_rid"] = hashlib.md5((query + mixin_key).encode()).hexdigest()
    return filtered


async def search_bilibili(
    query: str, page: int = 1, page_size: int = 3
) -> WebSearchPage:
    page = max(1, int(page))
    headers = {"User-Agent": UA, "Referer": "https://search.bilibili.com/"}
    async with aiohttp.ClientSession(headers=headers) as session:
        async with session.get(
            "https://api.bilibili.com/x/web-interface/nav"
        ) as response:
            nav = await response.json()
        wbi = (nav.get("data") or {}).get("wbi_img") or {}
        img_key = str(wbi.get("img_url") or "").rsplit("/", 1)[-1].split(".")[0]
        sub_key = str(wbi.get("sub_url") or "").rsplit("/", 1)[-1].split(".")[0]
        if not img_key or not sub_key:
            raise WebSearchError("B站搜索初始化失败")
        params = _wbi_sign(
            {
                "search_type": "video",
                "keyword": query,
                "page": page,
                "page_size": page_size,
            },
            img_key,
            sub_key,
        )
        async with session.get(
            "https://api.bilibili.com/x/web-interface/wbi/search/type",
            params=params,
        ) as response:
            data = await response.json()
    if not isinstance(data, dict) or data.get("code") != 0:
        message = data.get("message") if isinstance(data, dict) else "B站搜索失败"
        raise WebSearchError(f"B站搜索失败：{message}")
    body = data.get("data") or {}
    total_pages = int(body.get("numPages") or 0) or None
    results: List[WebResult] = []
    for item in (body.get("result") or [])[:page_size]:
        if not isinstance(item, dict):
            continue
        bvid = str(item.get("bvid") or "")
        url = (
            f"https://www.bilibili.com/video/{bvid}"
            if bvid
            else str(item.get("arcurl") or "")
        )
        text = _strip_tags(item.get("title"))
        description = _strip_tags(item.get("description"))
        if description == "-":
            description = ""
        meta = " · ".join(
            part
            for part in (
                str(item.get("author") or ""),
                f"{item.get('duration')}" if item.get("duration") else "",
                f"{item.get('play')} 播放" if item.get("play") is not None else "",
            )
            if part
        )
        results.append(WebResult(text or "（无标题）", url, description, meta))
    return WebSearchPage(
        results=results,
        page=page,
        total_pages=total_pages,
        has_more=bool(total_pages and page < total_pages)
        or (not total_pages and len(results) >= page_size),
    )


async def search_bing(
    query: str, page: int = 1, page_size: int = 3
) -> WebSearchPage:
    page = max(1, int(page))
    page_size = max(1, int(page_size))
    global_start = (page - 1) * page_size
    block_start = (global_start // 10) * 10
    results: List[WebResult] = []
    total_count: Optional[int] = None
    block = block_start
    async with aiohttp.ClientSession(
        headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"}
    ) as session:
        while len(results) < page_size:
            async with session.get(
                "https://www.bing.com/search",
                params={
                    "q": query,
                    "first": block + 1,
                    "setlang": "zh-CN",
                    "cc": "CN",
                },
            ) as response:
                html_text = await response.text()
            parsed, count = _parse_bing_html(html_text)
            if count:
                total_count = count
            if not parsed:
                break
            offset = max(0, global_start - block)
            chunk = parsed[offset : offset + (page_size - len(results))]
            results.extend(chunk)
            if len(parsed) < 10:
                break
            block += 10
    has_more = (
        total_count is not None
        and global_start + len(results) < total_count
    ) or (total_count is None and len(results) >= page_size)
    total_pages = (
        (total_count + page_size - 1) // page_size
        if total_count
        else None
    )
    return WebSearchPage(
        results=results,
        page=page,
        total_pages=total_pages,
        has_more=bool(has_more),
    )


def _parse_bing_html(text: str) -> tuple[List[WebResult], Optional[int]]:
    count: Optional[int] = None
    match = re.search(r"([\d,]+)\s*条结果", text or "")
    if match:
        with contextlib.suppress(ValueError):
            count = int(match.group(1).replace(",", ""))
    parts = re.split(r'(?=<li class="b_algo")', text or "")[1:]
    results: List[WebResult] = []
    for part in parts:
        h2 = re.search(r"<h2[^>]*>(.*?)</h2>", part, re.S)
        if not h2:
            continue
        link_match = re.search(r'<a[^>]+href="([^"]+)"', h2.group(1), re.S)
        if not link_match:
            continue
        link = html.unescape(link_match.group(1))
        title = _strip_tags(h2.group(1)) or "（无标题）"
        snippet_match = re.search(r"<p[^>]*>(.*?)</p>", part, re.S)
        snippet = (
            _strip_tags(snippet_match.group(1)) if snippet_match else ""
        )
        host = urllib.parse.urlparse(link).netloc
        results.append(WebResult(title, link, snippet, host))
    return results, count


def extract_bvid(text: str) -> Optional[str]:
    match = re.search(r"BV[0-9A-Za-z]{10}", text or "")
    return match.group(0) if match else None


async def resolve_bvid_text(text: str) -> Optional[str]:
    """Extract BV from text, resolving b23.tv short links when needed."""

    bvid = extract_bvid(text or "")
    if bvid:
        return bvid
    match = re.search(r"https?://\S+", text or "")
    if not match:
        return None
    url = match.group(0)
    if "b23.tv" not in urllib.parse.urlparse(url).netloc.lower():
        return None
    try:
        async with aiohttp.ClientSession(
            headers={"User-Agent": UA}
        ) as session:
            async with session.get(url, allow_redirects=True) as response:
                final_url = str(response.url)
    except aiohttp.ClientError:
        return None
    return extract_bvid(final_url)


async def _bili_wbi_keys(session: aiohttp.ClientSession) -> tuple[str, str]:
    async with session.get(
        "https://api.bilibili.com/x/web-interface/nav"
    ) as response:
        nav = await response.json()
    wbi = (nav.get("data") or {}).get("wbi_img") or {}
    img_key = str(wbi.get("img_url") or "").rsplit("/", 1)[-1].split(".")[0]
    sub_key = str(wbi.get("sub_url") or "").rsplit("/", 1)[-1].split(".")[0]
    if not img_key or not sub_key:
        raise WebSearchError("B站视频解析初始化失败")
    return img_key, sub_key


async def resolve_bilibili_video(bvid: str) -> BiliVideo:
    bvid = (bvid or "").strip()
    if not re.fullmatch(r"BV[0-9A-Za-z]{10}", bvid):
        raise WebSearchError("B站视频需要 BV 号")
    headers = {"User-Agent": UA, "Referer": "https://www.bilibili.com/"}
    async with aiohttp.ClientSession(headers=headers) as session:
        async with session.get(
            "https://api.bilibili.com/x/frontend/finger/spi"
        ) as response:
            spi = await response.json()
        finger = spi.get("data") or {}
        if finger.get("b_3"):
            session.cookie_jar.update_cookies({"buvid3": finger["b_3"]})
        if finger.get("b_4"):
            session.cookie_jar.update_cookies({"buvid4": finger["b_4"]})
        img_key, sub_key = await _bili_wbi_keys(session)
        async with session.get(
            "https://api.bilibili.com/x/web-interface/view",
            params=_wbi_sign({"bvid": bvid}, img_key, sub_key),
        ) as response:
            view = await response.json()
        if not isinstance(view, dict) or view.get("code") != 0:
            message = view.get("message") if isinstance(view, dict) else "解析失败"
            raise WebSearchError(f"B站视频解析失败：{message}")
        info = view.get("data") or {}
        cid = info.get("cid")
        if not cid:
            raise WebSearchError("B站视频缺少 cid")
        async with session.get(
            "https://api.bilibili.com/x/player/playurl",
            params=_wbi_sign(
                {
                    "bvid": bvid,
                    "cid": cid,
                    "qn": 64,
                    "fnval": 0,
                    "fnver": 0,
                    "fourk": 1,
                },
                img_key,
                sub_key,
            ),
        ) as response:
            play = await response.json()
    if not isinstance(play, dict) or play.get("code") != 0:
        message = play.get("message") if isinstance(play, dict) else "解析失败"
        raise WebSearchError(f"B站播放地址解析失败：{message}")
    durl = (play.get("data") or {}).get("durl") or []
    video_url = str((durl[0] if durl else {}).get("url") or "")
    if not video_url:
        raise WebSearchError("没有拿到 B站视频直链（可能是会员/付费视频）")
    return BiliVideo(
        bvid=bvid,
        title=str(info.get("title") or bvid),
        url=video_url,
        owner=str((info.get("owner") or {}).get("name") or ""),
        cover=str(info.get("pic") or ""),
    )


async def fetch_bilibili_info(bvid: str) -> BiliVideo:
    """Fetch title/cover/page link without resolving or downloading media."""

    bvid = (bvid or "").strip()
    if not re.fullmatch(r"BV[0-9A-Za-z]{10}", bvid):
        raise WebSearchError("B站视频需要 BV 号")
    headers = {"User-Agent": UA, "Referer": "https://www.bilibili.com/"}
    async with aiohttp.ClientSession(headers=headers) as session:
        async with session.get(
            "https://api.bilibili.com/x/frontend/finger/spi"
        ) as response:
            spi = await response.json()
        finger = spi.get("data") or {}
        if finger.get("b_3"):
            session.cookie_jar.update_cookies({"buvid3": finger["b_3"]})
        if finger.get("b_4"):
            session.cookie_jar.update_cookies({"buvid4": finger["b_4"]})
        img_key, sub_key = await _bili_wbi_keys(session)
        async with session.get(
            "https://api.bilibili.com/x/web-interface/view",
            params=_wbi_sign({"bvid": bvid}, img_key, sub_key),
        ) as response:
            view = await response.json()
    if not isinstance(view, dict) or view.get("code") != 0:
        message = view.get("message") if isinstance(view, dict) else "解析失败"
        raise WebSearchError(f"B站视频解析失败：{message}")
    info = view.get("data") or {}
    return BiliVideo(
        bvid=bvid,
        title=str(info.get("title") or bvid),
        url=f"https://www.bilibili.com/video/{bvid}",
        owner=str((info.get("owner") or {}).get("name") or ""),
        cover=str(info.get("pic") or ""),
    )


async def download_bilibili_video(
    video: BiliVideo,
    destination: Path,
    max_bytes: int = 300 * 1024 * 1024,
) -> Path:
    """Download a Bilibili durl with the Referer header KOOK cannot set."""

    headers = {
        "User-Agent": UA,
        "Referer": "https://www.bilibili.com/",
    }
    try:
        async with aiohttp.ClientSession(headers=headers) as session:
            async with session.get(video.url) as response:
                if response.status >= 400:
                    raise WebSearchError(f"B站视频下载失败（HTTP {response.status}）")
                length = int(response.headers.get("Content-Length") or 0)
                if length and length > max_bytes:
                    raise WebSearchError("B站视频太大，无法转存")
                written = 0
                with destination.open("wb") as handle:
                    async for chunk in response.content.iter_chunked(256 * 1024):
                        written += len(chunk)
                        if written > max_bytes:
                            raise WebSearchError("B站视频太大，无法转存")
                        handle.write(chunk)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return destination
