"""Small Windows helpers: single-instance mutex, tray show event, registry autostart."""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
from typing import Optional

logger = logging.getLogger(__name__)

IS_WINDOWS = os.name == "nt"

if IS_WINDOWS:
    import winreg

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    _kernel32.CreateMutexW.restype = ctypes.c_void_p
    _kernel32.OpenMutexW.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_wchar_p]
    _kernel32.OpenMutexW.restype = ctypes.c_void_p
    _kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    _kernel32.CreateEventW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_bool,
        ctypes.c_bool,
        ctypes.c_wchar_p,
    ]
    _kernel32.CreateEventW.restype = ctypes.c_void_p
    _kernel32.OpenEventW.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_wchar_p]
    _kernel32.OpenEventW.restype = ctypes.c_void_p
    _kernel32.SetEvent.argtypes = [ctypes.c_void_p]
    _kernel32.SetEvent.restype = ctypes.c_bool
    _kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    _kernel32.WaitForSingleObject.restype = ctypes.c_uint32
    _kernel32.ResetEvent.argtypes = [ctypes.c_void_p]
    _kernel32.ResetEvent.restype = ctypes.c_bool

ERROR_ALREADY_EXISTS = 183
WAIT_OBJECT_0 = 0
SYNCHRONIZE = 0x00100000
EVENT_MODIFY_STATE = 0x0002


def acquire_mutex(name: str) -> Optional[int]:
    """Return a handle if this is the first process using the named mutex."""

    if not IS_WINDOWS:
        return 1
    handle = _kernel32.CreateMutexW(None, False, name)
    if not handle:
        return None
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        _kernel32.CloseHandle(handle)
        return None
    return int(handle)


def release_mutex(handle: Optional[int]) -> None:
    if IS_WINDOWS and handle and handle != 1:
        _kernel32.CloseHandle(handle)


def close_handle(handle: Optional[int]) -> None:
    if IS_WINDOWS and handle:
        _kernel32.CloseHandle(handle)


def create_show_event(name: str) -> Optional[int]:
    if not IS_WINDOWS:
        return None
    handle = _kernel32.CreateEventW(None, False, False, name)
    return int(handle) if handle else None


def signal_show_event(name: str) -> bool:
    if not IS_WINDOWS:
        return False
    handle = _kernel32.OpenEventW(EVENT_MODIFY_STATE, False, name)
    if not handle:
        return False
    try:
        return bool(_kernel32.SetEvent(handle))
    finally:
        _kernel32.CloseHandle(handle)


def consume_show_event(handle: Optional[int]) -> bool:
    if not IS_WINDOWS or not handle:
        return False
    result = _kernel32.WaitForSingleObject(handle, 0)
    if result == WAIT_OBJECT_0:
        _kernel32.ResetEvent(handle)
        return True
    return False


def is_process_alive(pid: Optional[int]) -> bool:
    if not pid:
        return False
    try:
        import psutil

        process = psutil.Process(int(pid))
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    except Exception:
        try:
            os.kill(int(pid), 0)
            return True
        except Exception:
            return False


def kill_process_tree(pid: int) -> None:
    if not pid:
        return
    if IS_WINDOWS:
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            pass


_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE = "KookBot"


def get_autostart_command() -> str:
    if not IS_WINDOWS:
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, _RUN_VALUE)
            return str(value)
    except OSError:
        return ""


def set_autostart_command(command: str) -> None:
    if not IS_WINDOWS:
        return
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
        winreg.SetValueEx(key, _RUN_VALUE, 0, winreg.REG_SZ, command)


def remove_autostart() -> None:
    if not IS_WINDOWS:
        return
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.DeleteValue(key, _RUN_VALUE)
    except OSError:
        pass


def launch_command(*, minimized: bool) -> str:
    """Command stored in HKCU Run for this installation."""

    if getattr(sys, "frozen", False):
        command = f'"{sys.executable}"'
    else:
        python = sys.executable
        pythonw = os.path.join(os.path.dirname(python), "pythonw.exe")
        if os.path.exists(pythonw):
            python = pythonw
        command = f'"{python}" "{os.path.abspath(sys.argv[0])}"'
    if minimized:
        command += " --minimized"
    return command
