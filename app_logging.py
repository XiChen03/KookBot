"""Logging setup shared by the launcher, worker and GUI processes."""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import List, Optional

from app_config import BASE_DIR, env_str


def setup_logging(
    verbose: bool = False,
    *,
    log_env: str = "KOOK_LOG_FILE",
    default_file: str = "logs/kook-game.log",
    include_console: Optional[bool] = None,
) -> None:
    env_level = (os.getenv("KOOK_LOG_LEVEL") or "INFO").strip().upper()
    level = logging.DEBUG if verbose else getattr(logging, env_level, logging.INFO)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    handlers: List[logging.Handler] = []

    if include_console is None:
        include_console = sys.stderr is not None
    if include_console and sys.stderr is not None:
        console = logging.StreamHandler()
        console.setFormatter(formatter)
        handlers.append(console)

    log_file = os.getenv(log_env)
    if log_file is None:
        log_file = default_file
    log_file = log_file.strip()
    if log_file:
        log_path = Path(log_file)
        if not log_path.is_absolute():
            log_path = BASE_DIR / log_path
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                log_path,
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
            handlers.append(file_handler)
        except OSError as exc:
            if sys.stderr is not None:
                print(f"WARNING: 无法写入日志文件 {log_path}：{exc}", file=sys.stderr)

    logging.basicConfig(level=level, handlers=handlers, force=True)
    if not verbose:
        logging.getLogger("aiosqlite").setLevel(logging.WARNING)
        logging.getLogger("apscheduler").setLevel(logging.WARNING)


def worker_log_path() -> Path:
    configured = env_str("KOOK_LOG_FILE", "logs/kook-game.log")
    path = Path(configured)
    if not path.is_absolute():
        path = BASE_DIR / path
    return path
