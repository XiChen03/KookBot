"""Delta Force daily password room codes with cached multi-source fetching."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, List, Optional
from zoneinfo import ZoneInfo

import aiohttp

from app_config import RUNTIME_DIR, _write_atomic
from web_search import UA

logger = logging.getLogger(__name__)
TZ = ZoneInfo("Asia/Shanghai")
CACHE_FILE = RUNTIME_DIR / "delta_passwords.json"
CACHE_TTL = 600
MAP_ORDER = ["零号大坝", "长弓溪谷", "巴克什", "航天基地", "潮汐监狱", "AZ3"]
MAP_ALIASES = {
    "大坝": "零号大坝",
    "零号": "零号大坝",
    "长弓": "长弓溪谷",
    "巴克": "巴克什",
    "航天": "航天基地",
    "监狱": "潮汐监狱",
    "az3核电站": "AZ3",
}


class DeltaPasswordError(RuntimeError):
    pass


@dataclass
class DeltaPasswordEntry:
    map_name: str
    password: str
    location: str = ""
    images: List[str] = field(default_factory=list)


@dataclass
class DeltaPasswordData:
    date: str
    entries: List[DeltaPasswordEntry]
    updated_at: str
    source: str
    fetched_at: float = field(default_factory=time.time)
    stale: bool = False


def normalize_map_name(name: str) -> str:
    value = str(name or "").strip()
    if value in MAP_ORDER:
        return value
    if value.upper().startswith("AZ3"):
        return "AZ3"
    return MAP_ALIASES.get(value.lower(), MAP_ALIASES.get(value, value))


def _ordered_entries(entries: List[DeltaPasswordEntry]) -> List[DeltaPasswordEntry]:
    order = {name: index for index, name in enumerate(MAP_ORDER)}
    return sorted(
        entries,
        key=lambda item: order.get(item.map_name, len(order)),
    )


def _date_now() -> str:
    return datetime.now(TZ).date().isoformat()


def _date_matches(message: str, now: datetime) -> bool:
    match = re.search(r"(\d{1,2})月(\d{1,2})日", message or "")
    if not match:
        return True
    return (int(match.group(1)), int(match.group(2))) == (now.month, now.day)


def _updated_18183(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.astimezone(TZ).strftime("%H:%M")
    except (TypeError, ValueError):
        return str(value or "")


class DeltaPasswordService:
    def __init__(self) -> None:
        self._cache: Optional[DeltaPasswordData] = None
        self._loaded_file = False

    def _load_cache(self) -> Optional[DeltaPasswordData]:
        if self._cache is not None:
            return self._cache
        if self._loaded_file:
            return None
        self._loaded_file = True
        try:
            raw = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        try:
            entries = [
                DeltaPasswordEntry(
                    map_name=str(item.get("map_name") or ""),
                    password=str(item.get("password") or ""),
                    location=str(item.get("location") or ""),
                    images=list(item.get("images") or []),
                )
                for item in raw.get("entries") or []
                if isinstance(item, dict)
            ]
            self._cache = DeltaPasswordData(
                date=str(raw.get("date") or ""),
                entries=entries,
                updated_at=str(raw.get("updated_at") or ""),
                source=str(raw.get("source") or ""),
                fetched_at=float(raw.get("fetched_at") or 0),
                stale=bool(raw.get("stale", False)),
            )
        except (TypeError, ValueError):
            return None
        return self._cache

    def _save_cache(self, data: DeltaPasswordData) -> None:
        self._cache = data
        payload = {
            "date": data.date,
            "updated_at": data.updated_at,
            "source": data.source,
            "fetched_at": data.fetched_at,
            "stale": data.stale,
            "entries": [
                {
                    "map_name": entry.map_name,
                    "password": entry.password,
                    "location": entry.location,
                    "images": entry.images,
                }
                for entry in data.entries
            ],
        }
        try:
            _write_atomic(
                CACHE_FILE, json.dumps(payload, ensure_ascii=False, indent=2)
            )
        except OSError as exc:
            logger.warning("save delta password cache failed: %s", exc)

    async def _get_json(self, url: str) -> Any:
        headers = {"User-Agent": UA, "Accept": "application/json"}
        try:
            async with aiohttp.ClientSession(headers=headers) as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as response:
                    if response.status >= 400:
                        raise DeltaPasswordError(f"HTTP {response.status}")
                    return await response.json()
        except (aiohttp.ClientError, OSError, ValueError) as exc:
            raise DeltaPasswordError(f"网络请求失败：{exc}") from exc

    async def _fetch_18183(self, today: str) -> Optional[DeltaPasswordData]:
        url = f"https://db.18183.com/sjzmm/data/daily/{today}.json"
        try:
            data = await self._get_json(url)
        except DeltaPasswordError as exc:
            logger.warning("18183 delta password failed: %s", exc)
            return None
        if not isinstance(data, dict) or str(data.get("date") or "") != today:
            return None
        entries = [
            DeltaPasswordEntry(
                map_name=normalize_map_name(str(name)),
                password=str(password),
            )
            for name, password in (data.get("entries") or {}).items()
            if name and password
        ]
        if not entries:
            return None
        return DeltaPasswordData(
            date=today,
            entries=_ordered_entries(entries),
            updated_at=_updated_18183(str(data.get("updatedAt") or "")),
            source="18183",
        )

    async def _fetch_structured(self, today: str) -> Optional[DeltaPasswordData]:
        now = datetime.now(TZ)
        sources = [
            (
                "Tmini",
                "https://tmini.net/api/sjzmm?type=json",
                lambda payload: (
                    payload.get("data")
                    if isinstance(payload, dict) and payload.get("status") == "success"
                    else None
                ),
            ),
            (
                "烽枢社区",
                "https://sjz.yunshuhq.com/api/game/daily-passwords",
                lambda payload: (
                    payload.get("data")
                    if isinstance(payload, dict) and payload.get("code") == 200
                    else None
                ),
            ),
        ]
        for source, url, extract in sources:
            try:
                payload = await self._get_json(url)
            except DeltaPasswordError as exc:
                logger.warning("%s delta password failed: %s", source, exc)
                continue
            data = extract(payload)
            if not isinstance(data, dict):
                continue
            if not _date_matches(str(data.get("update_date") or ""), now):
                continue
            entries: List[DeltaPasswordEntry] = []
            for item in data.get("passwords") or []:
                if not isinstance(item, dict):
                    continue
                name = normalize_map_name(str(item.get("map_name") or ""))
                password = str(item.get("password") or "")
                if not name or not password:
                    continue
                location_info = item.get("location_info") or {}
                entries.append(
                    DeltaPasswordEntry(
                        map_name=name,
                        password=password,
                        location=str(location_info.get("description") or ""),
                        images=list(location_info.get("images") or []),
                    )
                )
            if entries:
                return DeltaPasswordData(
                    date=today,
                    entries=_ordered_entries(entries),
                    updated_at=str(data.get("update_date") or ""),
                    source=source,
                )
        return None

    async def today(
        self, *, force: bool = False, include_locations: bool = False
    ) -> DeltaPasswordData:
        today = _date_now()
        cached = self._load_cache()
        now = time.time()
        cached_locations = bool(
            cached and all(entry.location for entry in cached.entries)
        )
        if (
            not force
            and cached is not None
            and cached.date == today
            and now - cached.fetched_at < CACHE_TTL
            and (not include_locations or cached_locations)
        ):
            return cached

        primary = await self._fetch_18183(today)
        secondary = None
        if primary is None or include_locations:
            secondary = await self._fetch_structured(today)

        if primary is not None:
            if secondary is not None:
                locations = {
                    entry.map_name: entry for entry in secondary.entries
                }
                merged = [
                    replace(
                        entry,
                        location=locations.get(entry.map_name, entry).location,
                        images=locations.get(entry.map_name, entry).images,
                    )
                    for entry in primary.entries
                ]
                data = replace(
                    primary,
                    entries=merged,
                    source=f"{primary.source} + {secondary.source}",
                )
            elif include_locations:
                data = primary
            else:
                data = primary
        elif secondary is not None:
            data = secondary
        else:
            if cached is not None and cached.entries:
                return replace(cached, stale=True)
            raise DeltaPasswordError("暂时获取不到三角洲今日密码")
        self._save_cache(data)
        return data
