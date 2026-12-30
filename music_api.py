"""Music search and stream URL resolvers for QQ Music and NetEase Cloud Music.

These use the public web endpoints that QQ Music / NetEase web players use.
They are unofficial web APIs and can change or rate-limit; errors are surfaced
as ``MusicError`` so the bot can tell the user and try the next candidate.
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import aiohttp

logger = logging.getLogger(__name__)

QQ_SEARCH_URL = "https://u.y.qq.com/cgi-bin/musicu.fcg"
QQ_SMARTBOX_URL = "https://c.y.qq.com/splcloud/fcgi-bin/smartbox_new.fcg"
QQ_PLAYLIST_URL = "https://c.y.qq.com/qzone/fcg-bin/fcg_ucc_getcdinfo_byids_cp.fcg"
QQ_VKEY_URL = "https://u.y.qq.com/cgi-bin/musicu.fcg"
NETEASE_SEARCH_URL = "https://music.163.com/api/cloudsearch/pc"
NETEASE_PLAYLIST_URL = "https://music.163.com/api/v6/playlist/detail"
NETEASE_SONG_DETAIL_URL = "https://music.163.com/api/song/detail"
NETEASE_STREAM_URL = "https://music.163.com/api/song/enhance/player/url"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class MusicError(RuntimeError):
    """A search/provider error that can be shown to a chat user."""


@dataclass
class Track:
    source: str  # qq / netease
    source_id: str
    title: str
    artist: str = ""
    album: str = ""
    cover_url: str = ""
    duration: int = 0
    vip: bool = False
    requester_id: str = ""
    requester_name: str = ""

    @property
    def source_label(self) -> str:
        return "QQ音乐" if self.source == "qq" else "网易云"

    @property
    def display(self) -> str:
        suffix = f" - {self.artist}" if self.artist else ""
        return f"{self.title}{suffix}"

    @property
    def web_url(self) -> str:
        if self.source == "qq":
            return f"https://y.qq.com/n/ryqq/songDetail/{self.source_id}"
        return f"https://music.163.com/song?id={self.source_id}"

    def assign_requester(self, user_id: str, user_name: str) -> "Track":
        self.requester_id = user_id
        self.requester_name = user_name
        return self

    def to_status(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "source_label": self.source_label,
            "title": self.title,
            "artist": self.artist,
            "duration": self.duration,
            "requester": self.requester_name,
        }


def _join_names(values: Any) -> str:
    if not isinstance(values, list):
        return ""
    names = []
    for item in values:
        if isinstance(item, dict) and item.get("name"):
            names.append(str(item["name"]))
    return " / ".join(names)


def _parse_qq_uin(cookie: str) -> str:
    if not cookie:
        return ""
    for name in ("uin", "qqmusic_uin", "p_uin"):
        match = re.search(rf"(?:^|;\s*){re.escape(name)}=([^;]+)", cookie)
        if not match:
            continue
        digits = re.sub(r"\D", "", match.group(1))
        if digits:
            return digits
    return ""


class MusicAPI:
    """Low-level provider client with a reusable aiohttp session."""

    def __init__(
        self,
        *,
        qq_cookie: str = "",
        qq_uin: str = "",
        netease_cookie: str = "",
        timeout: float = 15.0,
    ) -> None:
        self.qq_cookie = (qq_cookie or "").strip()
        self.qq_uin = re.sub(r"\D", "", (qq_uin or "").strip()) or _parse_qq_uin(
            self.qq_cookie
        )
        self.netease_cookie = (netease_cookie or "").strip()
        self.timeout = timeout
        self._session: Optional[aiohttp.ClientSession] = None

    async def __aenter__(self) -> "MusicAPI":
        await self.open()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def open(self) -> None:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout),
                headers={"User-Agent": UA},
            )

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    def _qq_headers(self) -> Dict[str, str]:
        headers = {"Referer": "https://y.qq.com/"}
        if self.qq_cookie:
            headers["Cookie"] = self.qq_cookie
        return headers

    def _netease_headers(self) -> Dict[str, str]:
        headers = {"Referer": "https://music.163.com/"}
        if self.netease_cookie:
            headers["Cookie"] = self.netease_cookie
        return headers

    async def _json(
        self,
        method: str,
        url: str,
        *,
        headers: Optional[Dict[str, str]] = None,
        **kwargs: Any,
    ) -> Any:
        await self.open()
        assert self._session is not None
        try:
            async with self._session.request(
                method, url, headers=headers, **kwargs
            ) as response:
                raw = await response.text()
        except (aiohttp.ClientError, OSError) as exc:
            raise MusicError(f"网络请求失败：{exc}") from exc
        try:
            import json

            return json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise MusicError(f"音乐接口返回异常（HTTP {response.status}）") from exc

    async def _qq_search_musicu(self, query: str, limit: int) -> List[Track]:
        body = {
            "comm": {
                "ct": "19",
                "cv": "1859",
                "uin": self.qq_uin or "0",
            },
            "req": {
                "method": "DoSearchForQQMusicDesktop",
                "module": "music.search.SearchCgiService",
                "param": {
                    "num_per_page": max(1, min(limit, 30)),
                    "page_num": 1,
                    "query": query,
                    "search_type": 0,
                },
            },
        }
        data = await self._json(
            "POST", QQ_SEARCH_URL, headers=self._qq_headers(), json=body
        )
        request = data.get("req") if isinstance(data, dict) else None
        code = request.get("code") if isinstance(request, dict) else None
        if code not in (0, None):
            logger.warning("QQ Music search code=%s", code)
        raw_songs = (
            (((request or {}).get("data") or {}).get("body") or {})
            .get("song", {})
            .get("list", [])
        )
        return self._parse_qq_songs(raw_songs)

    async def _qq_search_smartbox(self, query: str) -> List[Track]:
        params = {
            "format": "json",
            "key": query,
            "g_tk": "5381",
            "uin": "0",
            "inCharset": "utf8",
            "outCharset": "utf-8",
            "notice": "0",
            "platform": "yqq.json",
            "needNewCode": "0",
        }
        data = await self._json(
            "GET",
            QQ_SMARTBOX_URL,
            headers=self._qq_headers(),
            params=params,
        )
        raw_songs = (
            ((data.get("data") or {}).get("song") or {}).get("itemlist", [])
            if isinstance(data, dict)
            else []
        )
        result: List[Track] = []
        for song in raw_songs:
            if not isinstance(song, dict):
                continue
            mid = str(song.get("mid") or "")
            if not mid:
                continue
            result.append(
                Track(
                    source="qq",
                    source_id=mid,
                    title=html.unescape(str(song.get("name") or "（未知）")),
                    artist=str(song.get("singer") or ""),
                )
            )
        return result

    @staticmethod
    def _parse_qq_songs(raw_songs: Sequence[Any]) -> List[Track]:
        result: List[Track] = []
        for song in raw_songs:
            if not isinstance(song, dict):
                continue
            mid = str(song.get("mid") or song.get("songmid") or "")
            if not mid:
                continue
            album_raw = song.get("album")
            album = album_raw if isinstance(album_raw, dict) else {}
            album_mid = str(album.get("mid") or song.get("albummid") or "")
            cover = (
                f"https://y.qq.com/music/photo_new/T002R300x300M000{album_mid}.jpg"
                if album_mid
                else ""
            )
            pay = song.get("pay") or {}
            try:
                interval = int(song.get("interval") or 0)
            except (TypeError, ValueError):
                interval = 0
            title = song.get("name") or song.get("songname") or "（未知）"
            album_name = album.get("name") or song.get("albumname") or ""
            result.append(
                Track(
                    source="qq",
                    source_id=mid,
                    title=html.unescape(str(title)),
                    artist=_join_names(song.get("singer")),
                    album=html.unescape(str(album_name)),
                    cover_url=cover,
                    duration=interval,
                    vip=bool(int(pay.get("pay_play") or 0))
                    if isinstance(pay.get("pay_play"), (int, str, float))
                    else False,
                )
            )
        return result

    async def fetch_qq_playlist(
        self, playlist_id: str
    ) -> Tuple[str, List[Track]]:
        """Fetch a public QQ Music playlist and its songs in order."""

        playlist_id = str(playlist_id).strip()
        data = await self._json(
            "GET",
            QQ_PLAYLIST_URL,
            headers=self._qq_headers(),
            params={
                "type": "1",
                "json": "1",
                "utf8": "1",
                "onlysong": "0",
                "disstid": playlist_id,
                "format": "json",
                "g_tk": "5381",
            },
        )
        cdlist = data.get("cdlist") if isinstance(data, dict) else None
        if not isinstance(cdlist, list) or not cdlist:
            raise MusicError("没有找到这个 QQ 音乐歌单（可能是私密歌单）")
        playlist = cdlist[0] if isinstance(cdlist[0], dict) else {}
        name = str(playlist.get("dissname") or f"歌单 {playlist_id}")
        tracks = self._parse_qq_songs(playlist.get("songlist") or [])
        if not tracks:
            raise MusicError("这个歌单里没有可播放的歌曲")
        return name, tracks

    async def search_qq(self, query: str, limit: int = 10) -> List[Track]:
        query = query.strip()
        if not query:
            return []
        try:
            tracks = await self._qq_search_musicu(query, limit)
        except MusicError as exc:
            logger.warning("QQ search musicu failed: %s", exc)
            tracks = []
        if tracks:
            return tracks[:limit]
        # musicu occasionally returns 2001 / an empty list for a public IP.
        try:
            return (await self._qq_search_smartbox(query))[:limit]
        except MusicError as exc:
            logger.warning("QQ search smartbox failed: %s", exc)
            if tracks:
                return tracks[:limit]
            raise MusicError(f"QQ音乐搜索失败：{exc}") from exc

    async def search_netease(self, query: str, limit: int = 10) -> List[Track]:
        params = {
            "s": query.strip(),
            "type": "1",
            "limit": str(max(1, min(limit, 30))),
            "offset": "0",
        }
        data = await self._json(
            "GET",
            NETEASE_SEARCH_URL,
            headers=self._netease_headers(),
            params=params,
        )
        if isinstance(data, dict):
            code = data.get("code")
            if code is not None and code not in (200, 0):
                raise MusicError(f"网易云搜索失败（code={code}）")
        raw_songs = (
            ((data or {}).get("result") or {}).get("songs", [])
            if isinstance(data, dict)
            else []
        )
        return self._parse_netease_songs(raw_songs)[:limit]

    @staticmethod
    def _parse_netease_songs(raw_songs: Sequence[Any]) -> List[Track]:
        result: List[Track] = []
        for song in raw_songs:
            if not isinstance(song, dict):
                continue
            song_id = song.get("id")
            if song_id is None:
                continue
            album = song.get("al") or song.get("album") or {}
            artists = song.get("ar") or song.get("artists")
            fee = song.get("fee")
            try:
                duration = int(song.get("dt") or song.get("duration") or 0) // 1000
            except (TypeError, ValueError):
                duration = 0
            result.append(
                Track(
                    source="netease",
                    source_id=str(song_id),
                    title=html.unescape(str(song.get("name") or "（未知）")),
                    artist=_join_names(artists),
                    album=html.unescape(str(album.get("name") or "")),
                    cover_url=str(album.get("picUrl") or ""),
                    duration=duration,
                    vip=fee in (1, 4),
                )
            )
        return result

    async def fetch_netease_playlist(
        self, playlist_id: str
    ) -> Tuple[str, List[Track]]:
        """Fetch a NetEase playlist in order, expanding trackIds in batches."""

        playlist_id = str(playlist_id).strip()
        data = await self._json(
            "GET",
            NETEASE_PLAYLIST_URL,
            headers=self._netease_headers(),
            params={"id": playlist_id},
        )
        playlist = data.get("playlist") if isinstance(data, dict) else None
        if not isinstance(playlist, dict):
            raise MusicError("没有找到这个网易云歌单（可能是私密歌单）")
        name = str(playlist.get("name") or f"歌单 {playlist_id}")
        track_ids: List[str] = []
        for item in playlist.get("trackIds") or []:
            if isinstance(item, dict) and item.get("id") is not None:
                track_ids.append(str(item["id"]))
            elif isinstance(item, (str, int)):
                track_ids.append(str(item))
        tracks: List[Track] = []
        if track_ids:
            for start in range(0, len(track_ids), 100):
                chunk = track_ids[start : start + 100]
                ids = [int(item) for item in chunk if str(item).isdigit()]
                if not ids:
                    continue
                detail = await self._json(
                    "GET",
                    NETEASE_SONG_DETAIL_URL,
                    headers=self._netease_headers(),
                    params={"ids": json.dumps(ids, separators=(",", ":"))},
                )
                tracks.extend(
                    self._parse_netease_songs(
                        detail.get("songs") if isinstance(detail, dict) else []
                    )
                )
        else:
            tracks = self._parse_netease_songs(playlist.get("tracks") or [])
        if not tracks:
            raise MusicError("这个歌单里没有可播放的歌曲")
        return name, tracks

    async def search(
        self, query: str, source: str = "all", limit: int = 10
    ) -> Tuple[List[Track], List[str]]:
        """Search QQ and/or NetEase; returns (tracks, errors).

        ``all`` interleaves QQ and NetEase results, with QQ first.
        """

        query = query.strip()
        if not query:
            return [], []
        source = (source or "all").strip().lower()
        want_qq = source in {"all", "qq", "qq_music", "qqmusic"}
        want_netease = source in {"all", "netease", "ne", "wyy", "wy"}
        if not want_qq and not want_netease:
            want_qq = want_netease = True

        tasks = []
        names = []
        if want_qq:
            tasks.append(self.search_qq(query, limit))
            names.append("QQ音乐")
        if want_netease:
            tasks.append(self.search_netease(query, limit))
            names.append("网易云")
        results = await asyncio.gather(*tasks, return_exceptions=True)

        tracks_per_source: List[List[Track]] = []
        errors: List[str] = []
        for name, result in zip(names, results):
            if isinstance(result, Exception):
                errors.append(f"{name}：{result}")
                tracks_per_source.append([])
            else:
                tracks_per_source.append(result)

        merged: List[Track] = []
        if want_qq and want_netease:
            qq_tracks = tracks_per_source[0]
            ne_tracks = tracks_per_source[1]
            for index in range(max(len(qq_tracks), len(ne_tracks))):
                if index < len(qq_tracks):
                    merged.append(qq_tracks[index])
                if index < len(ne_tracks):
                    merged.append(ne_tracks[index])
        elif tracks_per_source:
            merged.extend(tracks_per_source[0])
        return merged[: max(1, limit)], errors

    async def stream_url(self, track: Track) -> Tuple[str, Dict[str, str]]:
        if track.source == "qq":
            return await self._qq_stream_url(track.source_id)
        if track.source == "netease":
            return await self._netease_stream_url(track.source_id)
        raise MusicError("不支持的音源")

    async def _qq_stream_url(self, mid: str) -> Tuple[str, Dict[str, str]]:
        uin = self.qq_uin
        body = {
            "req_0": {
                "module": "vkey.GetVkeyServer",
                "method": "CgiGetVkey",
                "param": {
                    "guid": "10000",
                    "songmid": [mid],
                    "songtype": [0],
                    "uin": uin or "0",
                    "loginflag": 1,
                    "platform": "20",
                },
            },
            "comm": {
                "uin": int(uin) if uin else 0,
                "format": "json",
                "ct": 24,
                "cv": 0,
            },
        }
        data = await self._json(
            "POST", QQ_VKEY_URL, headers=self._qq_headers(), json=body
        )
        try:
            payload = data["req_0"]["data"]
            info = payload["midurlinfo"][0]
            purl = str(info.get("purl") or "")
            sip = str((payload.get("sip") or [""])[0] or "")
        except (KeyError, IndexError, TypeError) as exc:
            raise MusicError("QQ音乐取流响应异常") from exc
        if not purl or not sip:
            tip = info.get("result") if isinstance(info, dict) else None
            if tip == 104003:
                raise MusicError("QQ音乐该版本需要会员或无版权")
            raise MusicError(f"QQ音乐无法播放该歌曲（result={tip}）")
        return f"{sip}{purl}", self._qq_headers()

    async def _netease_stream_url(self, song_id: str) -> Tuple[str, Dict[str, str]]:
        params = {"ids": f"[{song_id}]", "br": "128000"}
        data = await self._json(
            "GET",
            NETEASE_STREAM_URL,
            headers=self._netease_headers(),
            params=params,
        )
        try:
            item = (data.get("data") or [])[0]
        except (IndexError, TypeError, AttributeError) as exc:
            raise MusicError("网易云取流响应异常") from exc
        url = str(item.get("url") or "")
        if not url:
            code = item.get("code")
            raise MusicError(f"网易云该歌曲无版权或需要会员（code={code}）")
        return url, self._netease_headers()
