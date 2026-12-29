"""Daily game-display schedule helpers.

The schedule is stored outside .env as small JSON data next to the exe:
{
  "version": 1,
  "fallback": true,
  "schedules": [
    {"game_id": 1748969, "game_name": "七日世界",
     "start": "20:00", "end": "23:00", "enabled": true}
  ]
}
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from app_config import GAME_SCHEDULE_FILE, _write_atomic

logger = logging.getLogger(__name__)

MINUTES_PER_DAY = 24 * 60


def parse_time(value: str) -> int:
    text = (value or "").strip().replace("：", ":")
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError("时间格式应为 HH:MM")
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except ValueError as exc:
        raise ValueError("时间格式应为 HH:MM") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("时间超出范围")
    return hour * 60 + minute


def format_time(minutes: int) -> str:
    minutes %= MINUTES_PER_DAY
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _entry_intervals(start: int, end: int) -> List[tuple[int, int]]:
    if start == end:
        return []
    if start < end:
        return [(start, end)]
    return [(start, MINUTES_PER_DAY), (0, end)]


def intervals_overlap(start_a: int, end_a: int, start_b: int, end_b: int) -> bool:
    for a_start, a_end in _entry_intervals(start_a, end_a):
        for b_start, b_end in _entry_intervals(start_b, end_b):
            if a_start < b_end and b_start < a_end:
                return True
    return False


def schedule_entry_overlaps(
    entry: Dict[str, Any],
    schedules: List[Dict[str, Any]],
    *,
    exclude_index: Optional[int] = None,
) -> Optional[int]:
    """Return the index of another enabled schedule that overlaps, if any."""

    if not bool(entry.get("enabled", True)):
        return None
    try:
        start = parse_time(str(entry.get("start") or ""))
        end = parse_time(str(entry.get("end") or ""))
    except ValueError:
        return None
    for index, other in enumerate(schedules):
        if index == exclude_index or not bool(other.get("enabled", True)):
            continue
        try:
            other_start = parse_time(str(other.get("start") or ""))
            other_end = parse_time(str(other.get("end") or ""))
        except ValueError:
            continue
        if intervals_overlap(start, end, other_start, other_end):
            return index
    return None


def _normalize_entry(entry: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(entry, dict):
        return None
    try:
        game_id = int(entry.get("game_id"))
    except (TypeError, ValueError):
        return None
    game_name = str(entry.get("game_name") or "").strip()
    if not game_name:
        return None
    try:
        start = parse_time(str(entry.get("start") or ""))
        end = parse_time(str(entry.get("end") or ""))
    except ValueError:
        return None
    return {
        "game_id": game_id,
        "game_name": game_name,
        "start": format_time(start),
        "end": format_time(end),
        "enabled": bool(entry.get("enabled", True)),
    }


def default_schedule() -> Dict[str, Any]:
    return {"version": 1, "fallback": True, "schedules": []}


def normalize_schedule(data: Any) -> Dict[str, Any]:
    if not isinstance(data, dict):
        return default_schedule()
    entries: List[Dict[str, Any]] = []
    raw_schedules = data.get("schedules")
    if isinstance(raw_schedules, list):
        for raw in raw_schedules:
            entry = _normalize_entry(raw)
            if entry is not None:
                entries.append(entry)
    return {
        "version": 1,
        "fallback": bool(data.get("fallback", True)),
        "schedules": entries,
    }


def load_game_schedule() -> Dict[str, Any]:
    try:
        raw = GAME_SCHEDULE_FILE.read_text(encoding="utf-8")
    except OSError:
        return default_schedule()
    try:
        return normalize_schedule(json.loads(raw))
    except (TypeError, ValueError):
        logger.warning("game_schedule.json 格式异常，已忽略")
        return default_schedule()


def save_game_schedule(data: Dict[str, Any]) -> Path:
    normalized = normalize_schedule(data)
    text = json.dumps(normalized, ensure_ascii=False, indent=2)
    for attempt in range(5):
        try:
            _write_atomic(GAME_SCHEDULE_FILE, text + "\n")
            return GAME_SCHEDULE_FILE
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05)
    return GAME_SCHEDULE_FILE


def active_schedule(
    data: Dict[str, Any], *, now: Optional[datetime] = None
) -> Optional[Dict[str, Any]]:
    current = now or datetime.now()
    minute = current.hour * 60 + current.minute
    schedules = data.get("schedules") or []
    for entry in schedules:
        if not bool(entry.get("enabled", True)):
            continue
        try:
            start = parse_time(str(entry.get("start") or ""))
            end = parse_time(str(entry.get("end") or ""))
        except ValueError:
            continue
        if start == end:
            continue
        if start < end:
            matched = start <= minute < end
        else:
            matched = minute >= start or minute < end
        if matched:
            return entry
    return None
