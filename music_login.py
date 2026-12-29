"""Open an official music login page and capture its cookies via Edge CDP."""

from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import aiohttp

EDGE_PATHS = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    shutil.which("msedge") or "",
)

LOGIN_SPECS = {
    "qq": {
        "label": "QQ音乐",
        "url": "https://y.qq.com/",
        "domain": "qq.com",
        "success": ("qqmusic_key", "qm_keyst"),
    },
    "netease": {
        "label": "网易云音乐",
        "url": "https://music.163.com/",
        "domain": "163.com",
        "success": ("MUSIC_U",),
    },
}


class MusicLoginError(RuntimeError):
    pass


@dataclass
class MusicLoginResult:
    cookie: str
    uin: str = ""


def find_edge() -> Optional[str]:
    for path in EDGE_PATHS:
        if path and Path(path).is_file():
            return str(path)
    return None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _cookie_header(cookies: List[Dict[str, Any]], domain_suffix: str) -> str:
    parts: List[str] = []
    for cookie in cookies:
        domain = str(cookie.get("domain") or "").lower()
        name = str(cookie.get("name") or "")
        value = cookie.get("value")
        if not name or value is None or not domain.endswith(domain_suffix):
            continue
        parts.append(f"{name}={value}")
    return "; ".join(parts)


def _cookie_uin(cookies: List[Dict[str, Any]]) -> str:
    for name in ("qqmusic_uin", "uin", "p_uin"):
        for cookie in cookies:
            if str(cookie.get("name") or "") != name:
                continue
            digits = "".join(ch for ch in str(cookie.get("value") or "") if ch.isdigit())
            if digits:
                return digits
    return ""


def _has_login_cookie(kind: str, cookies: List[Dict[str, Any]]) -> bool:
    names = {str(item.get("name") or "") for item in cookies}
    return any(name in names for name in LOGIN_SPECS[kind]["success"])


async def _page_target(
    session: aiohttp.ClientSession, port: int, timeout: float
) -> Dict[str, Any]:
    deadline = time.monotonic() + timeout
    last_error = "浏览器启动超时"
    while time.monotonic() < deadline:
        try:
            async with session.get(
                f"http://127.0.0.1:{port}/json/list"
            ) as response:
                targets = await response.json()
            for target in targets or []:
                if (
                    target.get("type") == "page"
                    and target.get("webSocketDebuggerUrl")
                ):
                    return target
        except Exception as exc:
            last_error = str(exc)
        await asyncio.sleep(0.4)
    raise MusicLoginError(f"浏览器启动失败：{last_error}")


async def _cdp_command(
    ws: aiohttp.ClientWebSocketResponse,
    request_id: int,
    method: str,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    await ws.send_json(
        {"id": request_id, "method": method, "params": params or {}}
    )
    while True:
        message = await asyncio.wait_for(ws.receive_json(), timeout=10)
        if message.get("id") == request_id:
            if "error" in message:
                raise MusicLoginError(
                    f"浏览器通信失败：{message['error']}"
                )
            return message


def _close_edge(process: subprocess.Popen) -> None:
    try:
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            capture_output=True,
            timeout=10,
        )
    except Exception:
        pass


async def login_with_edge(
    kind: str,
    *,
    stop_event: Any = None,
    status: Optional[Callable[[str], None]] = None,
    timeout: float = 300.0,
) -> MusicLoginResult:
    """Open Edge; wait for the user to scan; return the browser cookie."""

    if kind not in LOGIN_SPECS:
        raise MusicLoginError("未知的音乐平台")
    edge = find_edge()
    if not edge:
        raise MusicLoginError("没有找到 Microsoft Edge")
    spec = LOGIN_SPECS[kind]
    port = _free_port()
    profile = Path(tempfile.mkdtemp(prefix="kookbot-music-login-"))
    process = subprocess.Popen(
        [
            edge,
            f"--remote-debugging-port={port}",
            "--remote-debugging-address=127.0.0.1",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=msEdgeFirstRunExperience",
            "--new-window",
            spec["url"],
        ]
    )
    if status:
        status(
            f"{spec['label']}登录页已打开。请在浏览器中点击登录，"
            "然后用手机扫码；成功后自动保存。"
        )
    try:
        async with aiohttp.ClientSession() as session:
            target = await _page_target(session, port, 20)
            async with session.ws_connect(
                target["webSocketDebuggerUrl"],
                max_msg_size=0,
            ) as ws:
                await _cdp_command(ws, 1, "Network.enable")
                await _cdp_command(ws, 2, "Page.bringToFront")
                deadline = time.monotonic() + timeout
                request_id = 3
                while time.monotonic() < deadline:
                    if stop_event is not None and stop_event.is_set():
                        raise MusicLoginError("已取消登录")
                    response = await _cdp_command(
                        ws, request_id, "Network.getAllCookies"
                    )
                    request_id += 1
                    cookies = (response.get("result") or {}).get("cookies") or []
                    if _has_login_cookie(kind, cookies):
                        header = _cookie_header(cookies, spec["domain"])
                        if not header:
                            raise MusicLoginError("浏览器登录成功，但读取 Cookie 失败")
                        return MusicLoginResult(
                            cookie=header,
                            uin=_cookie_uin(cookies) if kind == "qq" else "",
                        )
                    await asyncio.sleep(2)
                raise MusicLoginError("等待扫码超时，请重试")
    except MusicLoginError:
        raise
    except Exception as exc:
        if stop_event is not None and stop_event.is_set():
            raise MusicLoginError("已取消登录") from exc
        raise MusicLoginError(f"读取登录 Cookie 失败：{exc}") from exc
    finally:
        _close_edge(process)
        try:
            process.wait(timeout=5)
        except Exception:
            pass
        for _ in range(3):
            shutil.rmtree(profile, ignore_errors=True)
            if not profile.exists():
                break
            await asyncio.sleep(0.3)
