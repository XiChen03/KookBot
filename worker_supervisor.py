"""Supervise the background worker process launched by the GUI."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from typing import Any, Dict, Optional

from app_config import (
    BASE_DIR,
    LOG_DIR,
    WORKER_STOP_FILE,
    read_worker_status,
)
from win_utils import is_process_alive, kill_process_tree

logger = logging.getLogger("kook-game.gui")


class WorkerSupervisor:
    def __init__(self) -> None:
        self.proc: Optional[subprocess.Popen] = None
        self.should_run = True
        self._last_start = 0.0
        self._stop_requested_at = 0.0
        self._started_once = False

    def read_status(self) -> Optional[Dict[str, Any]]:
        return read_worker_status()

    def live_pid(self, status: Optional[Dict[str, Any]] = None) -> Optional[int]:
        status = status if status is not None else self.read_status()
        if status:
            try:
                pid = int(status.get("pid") or 0)
            except (TypeError, ValueError):
                pid = 0
            if pid and is_process_alive(pid):
                return pid
            # A worker launched a moment ago may still be extracting in a
            # one-file exe and has not rewritten the old status file yet.
            if (
                self.proc is not None
                and self.proc.poll() is None
                and float(status.get("updated_at") or 0) < self._last_start - 1
            ):
                return self.proc.pid
            # Once a status file exists, trust its PID. The Popen handle may
            # be a PyInstaller/venv launcher that lingers after the worker exits.
            return None
        if self.proc is not None and self.proc.poll() is None:
            return self.proc.pid
        return None

    def _command(self) -> list[str]:
        if getattr(sys, "frozen", False):
            return [sys.executable, "--worker"]
        return [sys.executable, str(BASE_DIR / "main.py"), "--worker"]

    def start_worker(self) -> bool:
        if self.live_pid() is not None:
            return False
        try:
            WORKER_STOP_FILE.unlink(missing_ok=True)
        except OSError:
            pass
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        console_log = LOG_DIR / "worker-console.log"
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            with open(console_log, "ab") as stream:
                self.proc = subprocess.Popen(
                    self._command(),
                    cwd=str(BASE_DIR),
                    stdin=subprocess.DEVNULL,
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    creationflags=flags,
                    env=env,
                )
        except OSError as exc:
            logger.error("start worker failed: %s", exc)
            self.proc = None
            return False
        self._last_start = time.time()
        self._started_once = True
        self._stop_requested_at = 0.0
        logger.info("worker started pid=%s command=%s", self.proc.pid, self._command())
        return True

    def request_restart(self) -> None:
        self.should_run = True
        self._stop_requested_at = time.time()
        try:
            WORKER_STOP_FILE.write_text(str(time.time()), encoding="utf-8")
        except OSError as exc:
            logger.warning("write stop request failed: %s", exc)

    def request_stop(self) -> None:
        self.should_run = False
        self._stop_requested_at = time.time()
        try:
            WORKER_STOP_FILE.write_text(str(time.time()), encoding="utf-8")
        except OSError as exc:
            logger.warning("write stop request failed: %s", exc)

    def poll(self) -> Optional[Dict[str, Any]]:
        """Called periodically from the GUI; keeps the worker alive."""

        status = self.read_status()
        pid = self.live_pid(status)
        if pid is not None:
            if self._stop_requested_at and time.time() - self._stop_requested_at > 12:
                logger.warning("worker did not stop in time, killing pid=%s", pid)
                kill_process_tree(pid)
                self._stop_requested_at = 0.0
            return status

        # No live worker.
        if self.proc is not None and self.proc.poll() is not None:
            logger.info("worker exited with code %s", self.proc.returncode)
            self.proc = None
        if not self.should_run:
            return status
        if self._started_once and time.time() - self._last_start < 3.0:
            return status
        self.start_worker()
        return self.read_status()

    def shutdown(self, timeout: float = 6.0) -> None:
        self.should_run = False
        status = self.read_status()
        worker_pid = self.live_pid(status)
        proc = self.proc
        try:
            WORKER_STOP_FILE.write_text(str(time.time()), encoding="utf-8")
        except OSError:
            pass
        deadline = time.time() + timeout
        while time.time() < deadline:
            worker_alive = bool(worker_pid and is_process_alive(worker_pid))
            # Calling poll() also reaps the launcher. A stale process handle can
            # otherwise look alive for a short while on Windows.
            proc_alive = proc is not None and proc.poll() is None
            if not worker_alive and not proc_alive:
                break
            time.sleep(0.1)
        if worker_pid and is_process_alive(worker_pid):
            logger.warning("worker shutdown timed out; killing pid=%s", worker_pid)
            kill_process_tree(worker_pid)
        if proc is not None and proc.poll() is None:
            logger.warning("worker launcher still alive; killing pid=%s", proc.pid)
            kill_process_tree(proc.pid)
        self.proc = None
        try:
            WORKER_STOP_FILE.unlink(missing_ok=True)
        except OSError:
            pass
