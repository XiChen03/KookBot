"""Shared paths, environment loading/saving and small config helpers.

The application is distributed as a Windows exe with a bundled .env fallback.
An external .env next to the exe always wins, so users can change settings
without rebuilding the exe.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Mapping, Optional

from dotenv import load_dotenv


def _runtime_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE_DIR = _runtime_dir()
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
ENV_FILE = BASE_DIR / ".env"
BUNDLED_ENV_FILE = RESOURCE_DIR / ".env"
RUNTIME_DIR = BASE_DIR / "runtime"
LOG_DIR = BASE_DIR / "logs"
ASSETS_DIR = BASE_DIR / "assets"
WORKER_STATUS_FILE = RUNTIME_DIR / "worker_status.json"
WORKER_STOP_FILE = RUNTIME_DIR / "stop.request"
REFRESH_REQUEST_FILE = RUNTIME_DIR / "refresh.request"
FIRST_RUN_FILE = RUNTIME_DIR / "gui_seen"
GAME_SCHEDULE_FILE = BASE_DIR / "game_schedule.json"
GUI_SHOW_EVENT_NAME = "Local\\KookBotShowSettings"
GUI_MUTEX_NAME = "Local\\KookBotSettingsGui"
WORKER_MUTEX_NAME = "Local\\KookBotWorker"

RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)

if ENV_FILE.is_file():
    load_dotenv(ENV_FILE)
elif BUNDLED_ENV_FILE.is_file():
    load_dotenv(BUNDLED_ENV_FILE)


def env_str(name: str, default: str = "") -> str:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip()


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def env_int(name: str, default: int, minimum: Optional[int] = None, maximum: Optional[int] = None) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        value = default
    else:
        try:
            value = int(raw)
        except ValueError:
            value = default
    if minimum is not None:
        value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return value


def env_list(name: str) -> list[str]:
    raw = env_str(name)
    if not raw:
        return []
    return [part.strip() for part in re.split(r"[,;\s]+", raw) if part.strip()]


def _format_env_value(value: Any) -> str:
    text = "" if value is None else str(value)
    if text == "":
        return ""
    if any(ch in text for ch in ' \t\r\n#\'"\\$'):
        escaped = (
            text.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\r", "\\r")
        )
        return f'"{escaped}"'
    return text


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _seed_external_env() -> str:
    if BUNDLED_ENV_FILE.is_file() and BUNDLED_ENV_FILE != ENV_FILE:
        try:
            return BUNDLED_ENV_FILE.read_text(encoding="utf-8")
        except OSError:
            pass
    # Fallback for source mode where the external .env was removed.
    lines = [
        "# KookBot 配置文件",
        "# 修改后保存，机器人会自动重新读取（部分连接配置需要重启机器人进程）。",
        "",
    ]
    for key in (
        "KOOK_BOT_TOKEN",
        "KOOK_GAME_NAME",
        "KOOK_GAME_ID",
        "KOOK_ACTIVITY_ENABLED",
        "KOOK_ACTIVITY_INTERVAL",
        "KOOK_MUSIC_ENABLED",
        "KOOK_MUSIC_SOURCE",
        "KOOK_MUSIC_VOLUME",
        "KOOK_MUSIC_IDLE_LEAVE",
        "KOOK_MUSIC_MAX_QUEUE",
        "KOOK_ADMIN_IDS",
    ):
        lines.append(f"{key}={_format_env_value(os.getenv(key, ''))}")
    return "\n".join(lines) + "\n"


def update_env_file(updates: Mapping[str, Any]) -> Path:
    """Update keys in the external .env, preserving comments and other keys."""

    if not ENV_FILE.is_file():
        text = _seed_external_env()
    else:
        text = ENV_FILE.read_text(encoding="utf-8")

    for key, raw_value in updates.items():
        value = _format_env_value(raw_value)
        line = f"{key}={value}"
        pattern = re.compile(rf"(?m)^{re.escape(key)}=.*$")
        if pattern.search(text):
            text = pattern.sub(lambda _match: line, text, count=1)
        else:
            if text and not text.endswith("\n"):
                text += "\n"
            text += line + "\n"
        os.environ[key] = "" if raw_value is None else str(raw_value)

    _write_atomic(ENV_FILE, text)
    return ENV_FILE


_last_mtime: Optional[float] = None


def reload_external_env() -> bool:
    """Reload external .env if it changed. Used by the worker process."""

    global _last_mtime
    try:
        stat = ENV_FILE.stat()
    except OSError:
        return False
    mtime = stat.st_mtime
    if _last_mtime is None:
        _last_mtime = mtime
        return False
    if mtime == _last_mtime:
        return False
    _last_mtime = mtime
    try:
        load_dotenv(ENV_FILE, override=True)
    except Exception:
        return False
    return True


def read_worker_status() -> Optional[dict]:
    import json

    try:
        return json.loads(WORKER_STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_worker_status(payload: Mapping[str, Any]) -> None:
    import json

    text = json.dumps(dict(payload), ensure_ascii=False, indent=2)
    # The GUI polls this file. On Windows a simultaneous read can briefly make
    # os.replace fail with a sharing violation, so retry a few times.
    for attempt in range(5):
        try:
            _write_atomic(WORKER_STATUS_FILE, text)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05)
