"""User-defined exact-match commands stored in custom_commands.json."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List

from app_config import BASE_DIR, _write_atomic

logger = logging.getLogger(__name__)
CUSTOM_COMMANDS_FILE = BASE_DIR / "custom_commands.json"


def load_custom_commands() -> List[Dict[str, str]]:
    try:
        raw = CUSTOM_COMMANDS_FILE.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return []
    entries = data.get("commands") if isinstance(data, dict) else None
    result: List[Dict[str, str]] = []
    seen: set[str] = set()
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        command = str(entry.get("command") or "").strip()
        reply = str(entry.get("reply") or "")
        if not command or command in seen:
            continue
        seen.add(command)
        result.append({"command": command, "reply": reply})
    return result


def save_custom_commands(commands: List[Dict[str, Any]]) -> Path:
    normalized: List[Dict[str, str]] = []
    seen: set[str] = set()
    for entry in commands:
        if not isinstance(entry, dict):
            continue
        command = str(entry.get("command") or "").strip()
        if not command or command in seen:
            continue
        seen.add(command)
        normalized.append(
            {"command": command, "reply": str(entry.get("reply") or "")}
        )
    payload = {"version": 1, "commands": normalized}
    _write_atomic(
        CUSTOM_COMMANDS_FILE,
        json.dumps(payload, ensure_ascii=False, indent=2),
    )
    return CUSTOM_COMMANDS_FILE
