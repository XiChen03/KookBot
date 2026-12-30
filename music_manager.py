"""Voice-channel music queue and streaming engine.

One persistent FFmpeg process encodes raw PCM to Opus and sends RTP to the
endpoint returned by KOOK's ``voice/join``. A second FFmpeg process decodes the
current track to PCM. This allows seamless song changes without rejoining the
voice channel.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
import secrets
import subprocess
import time
from collections import deque
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

from app_config import (
    ASSETS_DIR,
    BASE_DIR,
    RESOURCE_DIR,
    env_bool,
    env_int,
    env_str,
    update_env_file,
)
from kook_rest import KookAPIError, KookREST
from music_api import MusicAPI, MusicError, Track

logger = logging.getLogger(__name__)

SAMPLE_RATE = 48000
CHANNELS = 2
BYTES_PER_FRAME = 3840  # 20ms signed 16-bit stereo
PCM_BYTES_PER_SECOND = SAMPLE_RATE * CHANNELS * 2
SILENCE_FRAME = b"\x00" * BYTES_PER_FRAME
FFMPEG_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class MusicCommandError(RuntimeError):
    """User-facing music command error."""


@dataclass
class SearchSession:
    sid: str
    query: str
    source: str
    tracks: List[Track]
    user_id: str
    user_name: str
    channel_id: str
    created_at: float


class MusicManager:
    def __init__(
        self,
        rest: KookREST,
        api: MusicAPI,
        *,
        ffmpeg_path: Optional[str] = None,
        bot_id: str = "",
    ) -> None:
        self.rest = rest
        self.api = api
        self._bot_id = str(bot_id or "")
        self.ffmpeg_path = ffmpeg_path or find_ffmpeg()
        self.queue: Deque[Track] = deque()
        self.current: Optional[Track] = None
        self.paused = False
        self.loop_mode = self._configured_loop_mode()
        self.volume = self._configured_volume()
        self.voice_channel_id: Optional[str] = None
        self.voice_channel_name = ""
        self.guild_id: Optional[str] = None
        self.text_channel_id: Optional[str] = None
        self._session_task: Optional[asyncio.Task] = None
        self._keepalive_task: Optional[asyncio.Task] = None
        self._encoder: Optional[asyncio.subprocess.Process] = None
        self._encoder_stdin: Optional[asyncio.StreamWriter] = None
        self._stderr_tasks: List[asyncio.Task] = []
        self._decoder: Optional[asyncio.subprocess.Process] = None
        self._stop_requested = False
        self._skip_requested = False
        self._restart_requested = False
        self._position = 0.0
        self._notified_current = False
        self._idle_since: Optional[float] = None
        self._alone_since: Optional[float] = None
        self._occupancy_task: Optional[asyncio.Task] = None
        self._last_leave = 0.0
        self._search_sessions: Dict[str, SearchSession] = {}
        self._history: Deque[Track] = deque(maxlen=30)
        self._lock = asyncio.Lock()
        self._last_error = ""
        self._started_at = 0.0
        self._current_url: Optional[str] = None
        self._current_headers: Dict[str, str] = {}
        self._session_failed = False
        self._session_epoch = 0
        self._retry_decoder = False

    # ------------------------------------------------------------------ config

    @staticmethod
    def _configured_volume() -> int:
        return env_int("KOOK_MUSIC_VOLUME", 60, 0, 100)

    @staticmethod
    def _enabled() -> bool:
        return env_bool("KOOK_MUSIC_ENABLED", True)

    @staticmethod
    def _configured_source() -> str:
        return env_str("KOOK_MUSIC_SOURCE", "all").lower() or "all"

    @staticmethod
    def _idle_timeout() -> int:
        return env_int("KOOK_MUSIC_IDLE_LEAVE", 360, 0, 3600)

    @staticmethod
    def _configured_loop_mode() -> str:
        mode = env_str("KOOK_MUSIC_LOOP_MODE", "one").strip().lower()
        return mode if mode in {"off", "one", "all"} else "one"

    @staticmethod
    def _max_queue() -> int:
        return env_int("KOOK_MUSIC_MAX_QUEUE", 30, 1, 100)

    # ---------------------------------------------------------------- public

    async def search(
        self,
        query: str,
        *,
        source: Optional[str] = None,
        user_id: str = "",
        user_name: str = "",
        channel_id: str = "",
        limit: int = 10,
    ) -> Tuple[List[Track], List[str], str]:
        if not self._enabled():
            raise MusicCommandError("点歌系统当前已关闭")
        src = (source or self._configured_source()).lower() or "all"
        tracks, errors = await self.api.search(query, src, limit=limit)
        self._prune_search_sessions()
        sid = secrets.token_urlsafe(6)
        self._search_sessions[sid] = SearchSession(
            sid=sid,
            query=query,
            source=src,
            tracks=tracks[: max(1, limit)],
            user_id=user_id,
            user_name=user_name,
            channel_id=channel_id,
            created_at=time.time(),
        )
        return tracks, errors, sid

    async def point(
        self,
        query: str,
        *,
        source: Optional[str],
        user_id: str,
        user_name: str,
        channel_id: str,
        guild_id: str,
        voice_channel_id: str,
        voice_channel_name: str,
        limit: int = 10,
    ) -> Track:
        """Search and enqueue the first playable result matching the query."""

        if not self._enabled():
            raise MusicCommandError("点歌系统当前已关闭")
        tracks, errors, sid = await self.search(
            query,
            source=source,
            user_id=user_id,
            user_name=user_name,
            channel_id=channel_id,
            limit=limit,
        )
        self._search_sessions.pop(sid, None)
        if not tracks:
            detail = "；".join(errors) if errors else "没有搜索结果"
            raise MusicCommandError(f"没有搜到「{query}」（{detail}）")

        ordered = self._rank_query_candidates(tracks, query)
        last_error = ""
        for track in ordered:
            try:
                await self.api.stream_url(track)
            except MusicError as exc:
                last_error = str(exc)
                logger.info("candidate skipped: %s - %s (%s)", track.title, track.artist, exc)
                continue
            chosen = replace(
                track,
                requester_id=user_id,
                requester_name=user_name,
            )
            await self.add_track(
                chosen,
                guild_id=guild_id,
                voice_channel_id=voice_channel_id,
                voice_channel_name=voice_channel_name,
                text_channel_id=channel_id,
            )
            return chosen
        raise MusicCommandError(
            "找到的版本都无法直接播放"
            + (f"（{last_error}）" if last_error else "")
            + "。可以发送 `搜歌` 选择其他版本，或使用 QQ音乐/网易云 单独搜索。"
        )

    async def search_menu(
        self,
        query: str,
        *,
        source: Optional[str],
        user_id: str,
        user_name: str,
        channel_id: str,
        limit: int = 6,
    ) -> Tuple[List[Track], List[str], str]:
        tracks, errors, sid = await self.search(
            query,
            source=source,
            user_id=user_id,
            user_name=user_name,
            channel_id=channel_id,
            limit=limit,
        )
        return tracks[:6], errors, sid

    async def pick_search(
        self,
        sid: str,
        index: int,
        *,
        user_id: str,
        user_name: str,
        channel_id: str,
        guild_id: str,
        voice_channel_id: str,
        voice_channel_name: str,
    ) -> Track:
        self._prune_search_sessions()
        session = self._search_sessions.get(sid)
        if session is None:
            raise MusicCommandError("这次搜索已过期，请重新发送 `搜歌 歌名`")
        if index < 0 or index >= len(session.tracks):
            raise MusicCommandError("歌曲序号无效")
        track = session.tracks[index]
        try:
            await self.api.stream_url(track)
        except MusicError as exc:
            raise MusicCommandError(f"这首歌暂时无法播放：{exc}") from exc
        chosen = replace(track, requester_id=user_id, requester_name=user_name)
        await self.add_track(
            chosen,
            guild_id=guild_id,
            voice_channel_id=voice_channel_id,
            voice_channel_name=voice_channel_name,
            text_channel_id=channel_id,
        )
        return chosen

    async def add_track(
        self,
        track: Track,
        *,
        guild_id: str,
        voice_channel_id: str,
        voice_channel_name: str,
        text_channel_id: str,
        enforce_limit: bool = True,
    ) -> int:
        if not self._enabled():
            raise MusicCommandError("点歌系统当前已关闭")
        if enforce_limit and len(self.queue) >= self._max_queue():
            raise MusicCommandError(
                f"队列已满（最多 {self._max_queue()} 首），请等待播放或让管理员清空队列"
            )

        async with self._lock:
            session_running = self._session_task is not None and not self._session_task.done()
            if session_running and self.voice_channel_id != voice_channel_id:
                if self.current is None and not self.queue:
                    await self._stop_session_locked()
                    session_running = False
                else:
                    channel = self.voice_channel_name or self.voice_channel_id
                    raise MusicCommandError(
                        f"机器人正在语音频道「{channel}」播放，请先停止点歌或回到该频道"
                    )
            if not session_running:
                await self._start_session_locked(
                    guild_id=guild_id,
                    voice_channel_id=voice_channel_id,
                    voice_channel_name=voice_channel_name,
                    text_channel_id=text_channel_id,
                )
            self.queue.append(track)
            self._idle_since = None
            self.text_channel_id = text_channel_id or self.text_channel_id
            return len(self.queue)

    async def join_voice(
        self,
        *,
        guild_id: str,
        voice_channel_id: str,
        voice_channel_name: str,
        text_channel_id: str,
    ) -> bool:
        """Join the user's voice channel without queuing a song."""

        if not self._enabled():
            raise MusicCommandError("点歌系统当前已关闭")
        async with self._lock:
            session_running = self._session_task is not None and not self._session_task.done()
            if session_running:
                if self.voice_channel_id == voice_channel_id:
                    return False
                if self.current is None and not self.queue:
                    await self._stop_session_locked()
                    session_running = False
                else:
                    channel = self.voice_channel_name or self.voice_channel_id
                    raise MusicCommandError(
                        f"机器人正在语音频道「{channel}」播放，请先停止点歌"
                    )
            if not session_running:
                await self._start_session_locked(
                    guild_id=guild_id,
                    voice_channel_id=voice_channel_id,
                    voice_channel_name=voice_channel_name,
                    text_channel_id=text_channel_id,
                )
            return True

    async def pause(self) -> bool:
        if self.current is None or self._session_task is None:
            raise MusicCommandError("当前没有正在播放的歌曲")
        if self.paused:
            return False
        self.paused = True
        return True

    async def resume(self) -> bool:
        if self.current is None or self._session_task is None:
            raise MusicCommandError("当前没有已暂停的歌曲")
        if not self.paused:
            return False
        self.paused = False
        self._idle_since = None
        return True

    async def skip(self) -> Optional[Track]:
        if self._session_task is None or (self.current is None and not self.queue):
            raise MusicCommandError("当前没有可切歌的歌曲")
        if self.paused:
            self._paused_move_next()
            return self.current
        self._skip_requested = True
        return None

    async def stop(self) -> bool:
        task = self._session_task
        if task is None:
            self.queue.clear()
            self.current = None
            self.paused = False
            return False
        self._stop_requested = True
        self._skip_requested = False
        self.paused = False
        self.queue.clear()
        if not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=4.0)
            except asyncio.TimeoutError:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        return True

    async def clear_queue(self) -> int:
        count = len(self.queue)
        self.queue.clear()
        self._idle_since = None
        return count

    async def set_volume(self, volume: int) -> int:
        volume = max(0, min(100, int(volume)))
        self.volume = volume
        update_env_file({"KOOK_MUSIC_VOLUME": volume})
        self._restart_requested = True
        return volume

    async def set_loop(self, mode: str) -> str:
        mode = mode.lower()
        if mode not in {"off", "one", "all"}:
            raise MusicCommandError("循环模式只能是：关闭 / 单曲 / 列表")
        self.loop_mode = mode
        update_env_file({"KOOK_MUSIC_LOOP_MODE": mode})
        return mode

    async def leave(self) -> bool:
        return await self.stop()

    async def shutdown(self) -> None:
        await self.stop()
        task = self._session_task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    def snapshot(self) -> Dict[str, Any]:
        return {
            "enabled": self._enabled(),
            "voice_channel_id": self.voice_channel_id,
            "voice_channel_name": self.voice_channel_name,
            "current": self.current.to_status() if self.current else None,
            "paused": self.paused,
            "queue_len": len(self.queue),
            "queue": [track.to_status() for track in list(self.queue)[:8]],
            "loop_mode": self.loop_mode,
            "volume": self.volume,
            "last_error": self._last_error,
            "started_at": self._started_at,
        }

    # ------------------------------------------------------------- internals

    @staticmethod
    def _rank_query_candidates(tracks: List[Track], query: str) -> List[Track]:
        tokens = [part.casefold() for part in query.replace("　", " ").split() if part.strip()]
        if len(tokens) > 1:
            matched = [
                track
                for track in tracks
                if all(
                    token in f"{track.title} {track.artist} {track.album}".casefold()
                    for token in tokens
                )
            ]
            if matched:
                return matched
        return list(tracks)

    def _prune_search_sessions(self) -> None:
        cutoff = time.time() - 15 * 60
        expired = [
            sid for sid, session in self._search_sessions.items() if session.created_at < cutoff
        ]
        for sid in expired:
            self._search_sessions.pop(sid, None)
        while len(self._search_sessions) > 100:
            self._search_sessions.pop(next(iter(self._search_sessions)))

    def _paused_move_next(self) -> None:
        if self.current is not None:
            self._history.append(self.current)
        self.current = None
        self.paused = False
        self._position = 0.0
        self._notified_current = False
        self._current_url = None
        self._current_headers = {}

    async def _start_session_locked(
        self,
        *,
        guild_id: str,
        voice_channel_id: str,
        voice_channel_name: str,
        text_channel_id: str,
    ) -> None:
        if not self.ffmpeg_path:
            raise MusicCommandError("找不到 ffmpeg，无法播放音乐")
        wait = 2.7 - (time.time() - self._last_leave)
        if self._last_leave and wait > 0:
            await asyncio.sleep(wait)
        try:
            join_data = await self.rest.voice_join(voice_channel_id)
        except KookAPIError as exc:
            raise MusicCommandError(f"加入语音频道失败：{exc}") from exc
        try:
            encoder, stdin = await self._spawn_encoder(join_data)
        except Exception:
            with contextlib.suppress(KookAPIError):
                await self.rest.voice_leave(voice_channel_id)
            raise

        self.voice_channel_id = voice_channel_id
        self.voice_channel_name = voice_channel_name
        self._alone_since = None
        self.guild_id = guild_id
        self.text_channel_id = text_channel_id
        self._encoder = encoder
        self._encoder_stdin = stdin
        self._stop_requested = False
        self._skip_requested = False
        self._restart_requested = False
        self._session_failed = False
        self._last_error = ""
        self._position = 0.0
        self._idle_since = None
        self._started_at = time.time()
        self._session_epoch += 1
        self._session_task = asyncio.create_task(
            self._session_loop(self._session_epoch), name="music-session"
        )
        self._keepalive_task = asyncio.create_task(
            self._keepalive_loop(), name="music-keepalive"
        )
        self._occupancy_task = asyncio.create_task(
            self._occupancy_loop(self._session_epoch),
            name="music-occupancy",
        )

    async def _spawn_encoder(
        self, join_data: Dict[str, Any]
    ) -> Tuple[asyncio.subprocess.Process, asyncio.StreamWriter]:
        assert self.ffmpeg_path is not None
        ip = str(join_data.get("ip") or "")
        port = str(join_data.get("port") or "")
        if not ip or not port:
            raise MusicCommandError("voice/join 返回缺少推流地址")
        rtcp_mux = bool(join_data.get("rtcp_mux", True))
        rtp_url = f"rtp://{ip}:{port}"
        if not rtcp_mux:
            rtp_url += f"?rtcpport={join_data.get('rtcp_port')}"
        bitrate = max(8000, int(join_data.get("bitrate") or 64000))
        kbps = max(8, int(bitrate / 1000 * 0.9))
        ssrc = str(join_data.get("audio_ssrc") or "1111")
        payload_type = str(join_data.get("audio_pt") or "111")
        tee = f"[select=a:f=rtp:ssrc={ssrc}:payload_type={payload_type}]{rtp_url}"
        args = [
            self.ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "warning",
            "-nostats",
            "-re",
            "-f",
            "s16le",
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            str(CHANNELS),
            "-i",
            "pipe:0",
            "-map",
            "0:a:0",
            "-acodec",
            "libopus",
            "-ab",
            f"{kbps}k",
            "-vbr",
            "off",
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            str(CHANNELS),
            "-f",
            "tee",
            tee,
        ]
        process = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if process.stdin is None:
            raise MusicCommandError("无法打开 ffmpeg 输入管道")
        self._start_stderr_drain(process.stderr, "encoder")
        logger.info(
            "music voice joined: channel=%s endpoint=%s:%s bitrate=%s ssrc=%s",
            self.voice_channel_id,
            ip,
            port,
            bitrate,
            ssrc,
        )
        return process, process.stdin

    async def _spawn_decoder(
        self,
        track: Track,
        url: str,
        headers: Dict[str, str],
        start_position: float,
    ) -> asyncio.subprocess.Process:
        assert self.ffmpeg_path is not None
        args = [
            self.ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostats",
        ]
        if start_position > 0.2:
            args += ["-ss", f"{start_position:.3f}"]
        args += ["-user_agent", FFMPEG_UA]
        header_lines = [f"{key}: {value}" for key, value in headers.items() if value]
        if header_lines:
            args += ["-headers", "\r\n".join(header_lines) + "\r\n"]
        args += [
            "-i",
            url,
            "-vn",
            "-af",
            f"volume={max(0.0, min(1.0, self.volume / 100)):.2f}",
            "-f",
            "s16le",
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            str(CHANNELS),
            "pipe:1",
        ]
        process = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if process.stdout is None:
            raise MusicCommandError("无法打开 ffmpeg 解码输出")
        self._decoder = process
        self._start_stderr_drain(process.stderr, f"decoder:{track.title[:20]}")
        return process

    def _start_stderr_drain(
        self, stream: Optional[asyncio.StreamReader], label: str
    ) -> None:
        if stream is None:
            return

        async def _drain() -> None:
            while True:
                line = await stream.readline()
                if not line:
                    break
                text = line.decode("utf-8", "replace").strip()
                if text:
                    logger.warning("[ffmpeg %s] %s", label, text[:500])

        self._stderr_tasks.append(asyncio.create_task(_drain(), name=f"ffmpeg-stderr-{label}"))

    async def _session_loop(self, epoch: int) -> None:
        try:
            while not self._stop_requested:
                if not self._enabled():
                    await self._notify("🎵 点歌系统已关闭，正在停止播放并离开语音频道。")
                    break
                self.volume = self._configured_volume()
                if self.paused:
                    await self._feed_silence()
                    continue
                if self.current is None:
                    if self.queue:
                        self.current = self.queue.popleft()
                        self._position = 0.0
                        self._notified_current = False
                        self._current_url = None
                        self._current_headers = {}
                        self._retry_decoder = False
                        self._idle_since = None
                        continue
                    await self._feed_silence()
                    continue
                await self._play_current()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._last_error = str(exc)
            self._session_failed = True
            logger.exception("music session failed")
            await self._notify(f"⚠️ 点歌播放出错：{exc}")
            self._stop_requested = True
        finally:
            await self._cleanup_session(epoch)

    async def _feed_silence(self) -> None:
        stdin = self._encoder_stdin
        if stdin is None:
            raise MusicCommandError("语音推流尚未就绪")
        while not self._stop_requested:
            if not self._enabled():
                self._stop_requested = True
                return
            if not self.paused:
                if self.current is not None or self.queue:
                    return
            try:
                stdin.write(SILENCE_FRAME)
                await stdin.drain()
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                raise MusicCommandError("语音推流连接已断开") from exc
            await asyncio.sleep(0)

    async def _play_current(self) -> None:
        track = self.current
        if track is None:
            return
        if self._current_url is None:
            try:
                url, headers = await self.api.stream_url(track)
            except MusicError as exc:
                self._last_error = str(exc)
                await self._notify(f"⚠️ 无法播放「{track.display}」：{exc}")
                self._current_url = None
                self._current_headers = {}
                self._drop_current()
                return
            self._current_url = url
            self._current_headers = headers
        url, headers = self._current_url, self._current_headers
        decoder: Optional[asyncio.subprocess.Process] = None
        try:
            decoder = await self._spawn_decoder(track, url, headers, self._position)
            if not self._notified_current:
                await self._notify_playing(track)
                self._notified_current = True
            while True:
                if self._stop_requested:
                    return
                if not self._enabled():
                    self._stop_requested = True
                    return
                if self._restart_requested:
                    self._restart_requested = False
                    return
                if self._skip_requested:
                    self._skip_requested = False
                    self._paused_move_next()
                    await self._notify(
                        f"⏭ 已切歌：{track.title} - {track.artist or '未知歌手'}"
                    )
                    return
                if self.paused:
                    return
                assert decoder.stdout is not None
                chunk = await decoder.stdout.read(BYTES_PER_FRAME)
                if not chunk:
                    # Let the decoder exit cleanly so we can distinguish a
                    # normal end-of-track from an actual decode failure.
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(decoder.wait(), timeout=2)
                    break
                stdin = self._encoder_stdin
                if stdin is None:
                    raise MusicCommandError("语音推流已断开")
                try:
                    stdin.write(chunk)
                    await stdin.drain()
                except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                    raise MusicCommandError("语音推流连接已断开") from exc
                self._position += len(chunk) / PCM_BYTES_PER_SECOND
        finally:
            await self._kill_decoder(decoder)

        if self._stop_requested or self._skip_requested or self._restart_requested:
            self._skip_requested = False
            self._restart_requested = False
            return
        if self.paused:
            return
        if decoder is not None and decoder.returncode not in (None, 0):
            if not self._retry_decoder:
                self._retry_decoder = True
                self._current_url = None
                self._current_headers = {}
                self._position = 0.0
                logger.warning(
                    "解码器退出 %s（%s），重新获取播放地址后重试",
                    decoder.returncode,
                    track.display,
                )
                await self._notify(
                    f"⚠️ 播放地址可能已过期，正在重新获取并重试「{track.display}」…"
                )
                return
            await self._notify(
                f"⚠️ 「{track.display}」解码失败（ffmpeg 退出码 {decoder.returncode}）"
            )
            self._drop_current()
            return
        await self._track_finished()

    def _drop_current(self) -> None:
        self.current = None
        self._position = 0.0
        self._notified_current = False
        self._current_url = None
        self._current_headers = {}
        self._retry_decoder = False

    async def _track_finished(self) -> None:
        track = self.current
        if track is not None:
            self._history.append(track)
        mode = self.loop_mode
        if mode == "one" and track is not None:
            self._position = 0.0
            self._notified_current = True
            # QQ/NetEase stream URLs carry a limited-lifetime vkey. Do not
            # reuse the old URL when a single track loops.
            self._current_url = None
            self._current_headers = {}
            self._retry_decoder = False
            return
        if mode == "all" and track is not None:
            self.queue.append(track)
        self._drop_current()
        if not self.queue:
            self._idle_since = time.time()
            await self._notify("✅ 队列已播放完毕，发送 `点歌 歌名` 继续点歌。")

    async def _notify_playing(self, track: Track) -> None:
        requester = track.requester_name or "未知"
        await self._notify(
            f"▶ **正在播放**：{track.title} - {track.artist or '未知歌手'}\n"
            f"来源：{track.source_label} · 点歌人：{requester}"
        )

    async def _notify_idle_leave(self) -> None:
        await self._notify("⏸ 语音频道只有我自己了，已退出。")

    def _channel_has_human(self, users: List[Dict[str, Any]]) -> bool:
        return any(
            str(user.get("id") or "") != self._bot_id
            and not bool(user.get("bot"))
            for user in users
        )

    async def _occupancy_loop(self, epoch: int) -> None:
        try:
            while not self._stop_requested:
                await asyncio.sleep(5)
                if self._session_epoch != epoch or self._stop_requested:
                    return
                channel_id = self.voice_channel_id
                if not channel_id:
                    return
                timeout = self._idle_timeout()
                if timeout <= 0:
                    self._alone_since = None
                    continue
                try:
                    users = await self.rest.fetch_voice_channel_users(channel_id)
                except Exception as exc:
                    logger.warning("检查语音频道成员失败，暂不自动退出：%s", exc)
                    self._alone_since = None
                    continue
                if self._channel_has_human(users):
                    self._alone_since = None
                    continue
                now = time.time()
                if self._alone_since is None:
                    self._alone_since = now
                    continue
                if now - self._alone_since >= timeout:
                    self._stop_requested = True
                    await self._notify_idle_leave()
                    return
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("语音频道占用检查异常：%s", exc)

    async def _notify(self, text: str) -> None:
        channel_id = self.text_channel_id
        if not channel_id:
            return
        try:
            await self.rest.send_message(channel_id, text, msg_type=9)
        except Exception as exc:  # never let notifications kill playback
            logger.warning("music notification failed: %s", exc)

    async def _keepalive_loop(self) -> None:
        try:
            while not self._stop_requested:
                await asyncio.sleep(45)
                channel_id = self.voice_channel_id
                if channel_id and self._session_task is not None:
                    try:
                        await self.rest.voice_keep_alive(channel_id)
                    except Exception as exc:
                        logger.warning("voice keep-alive failed: %s", exc)
        except asyncio.CancelledError:
            raise

    async def _kill_decoder(self, decoder: Optional[asyncio.subprocess.Process]) -> None:
        if decoder is not None and decoder.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                decoder.kill()
            with contextlib.suppress(asyncio.TimeoutError, ProcessLookupError):
                await asyncio.wait_for(decoder.wait(), timeout=3)
        if self._decoder is decoder:
            self._decoder = None

    async def _stop_session_locked(self) -> None:
        task = self._session_task
        self._stop_requested = True
        self._skip_requested = False
        self.queue.clear()
        if task is not None and not task.done():
            for _ in range(30):
                if task.done():
                    break
                await asyncio.sleep(0.1)
            if not task.done():
                task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _wait_session_exit(self, task: asyncio.Task) -> None:
        for _ in range(50):
            if task.done():
                break
            await asyncio.sleep(0.1)
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _cleanup_session(self, epoch: int) -> None:
        occupancy = self._occupancy_task
        if occupancy is not None and not occupancy.done():
            occupancy.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await occupancy
        self._occupancy_task = None
        keepalive = self._keepalive_task
        if keepalive is not None and not keepalive.done():
            keepalive.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await keepalive
        self._keepalive_task = None

        for task in self._stderr_tasks:
            if not task.done():
                task.cancel()
        self._stderr_tasks.clear()

        await self._kill_decoder(self._decoder)
        encoder = self._encoder
        stdin = self._encoder_stdin
        if stdin is not None:
            with contextlib.suppress(Exception):
                stdin.close()
        if encoder is not None and encoder.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                encoder.kill()
            with contextlib.suppress(asyncio.TimeoutError, ProcessLookupError):
                await asyncio.wait_for(encoder.wait(), timeout=3)

        channel_id = self.voice_channel_id
        if channel_id:
            with contextlib.suppress(Exception):
                await self.rest.voice_leave(channel_id)
            self._last_leave = time.time()

        self._encoder = None
        self._encoder_stdin = None
        self.voice_channel_id = None
        self.voice_channel_name = ""
        self.guild_id = None
        self.paused = False
        self._position = 0.0
        self._notified_current = False
        self._current_url = None
        self._current_headers = {}
        self._idle_since = None
        self._alone_since = None
        self._stop_requested = False
        self._skip_requested = False
        self._restart_requested = False
        self.current = None
        self.queue.clear()
        self._session_task = None
        logger.info("music session ended (epoch=%s failed=%s)", epoch, self._session_failed)


def find_ffmpeg() -> Optional[str]:
    configured = env_str("KOOK_MUSIC_FFMPEG")
    candidates: List[Path] = []
    if configured:
        candidates.append(Path(configured))
    candidates.extend(
        [
            BASE_DIR / "ffmpeg.exe",
            BASE_DIR / "bin" / "ffmpeg.exe",
            BASE_DIR / "assets" / "bin" / "ffmpeg.exe",
            ASSETS_DIR / "bin" / "ffmpeg.exe",
            RESOURCE_DIR / "ffmpeg.exe",
            RESOURCE_DIR / "assets" / "bin" / "ffmpeg.exe",
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return shutil.which("ffmpeg")
