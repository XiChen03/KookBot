"""Chat commands and menu buttons for the KOOK bot."""

from __future__ import annotations

import json
import logging
import re
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import parse_qs, urlparse

from khl import Event, PublicMessage

from app_config import env_bool, env_list, env_str, update_env_file
from cards import (
    admin_card,
    bili_link_card,
    delta_password_card,
    help_card,
    queue_card,
    search_card,
    status_card,
    video_card,
    web_page_card,
    web_search_card,
)
from custom_commands import load_custom_commands
from delta_password import (
    DeltaPasswordError,
    DeltaPasswordService,
    normalize_map_name,
)
from kook_rest import KookAPIError, KookREST
from music_manager import MusicCommandError, MusicManager
from web_page import fetch_web_page
from web_search import (
    download_bilibili_video,
    fetch_bilibili_info,
    resolve_bvid_text,
    resolve_bilibili_video,
    search_bilibili,
    search_bing,
)

logger = logging.getLogger(__name__)

MENTION_RE = re.compile(r"\(met\)\d+\(met\)")
ROLE_RE = re.compile(r"\(rol\)\d+\(rol\)")
CHANNEL_RE = re.compile(r"\(chn\)\d+\(chn\)")


def parse_qq_playlist_id(text: str) -> Optional[str]:
    """Extract the id/disstid from a QQ Music playlist link or bare id."""

    raw = (text or "").strip()
    if raw.isdigit():
        return raw
    match = re.search(r"https?://\S+", raw)
    if not match:
        return None
    parsed = urlparse(match.group(0))
    if "qq.com" not in parsed.netloc.lower():
        return None
    params = parse_qs(parsed.query)
    for key in ("id", "disstid"):
        values = params.get(key) or []
        if values and str(values[0]).isdigit():
            return str(values[0])
    path_match = re.search(r"/playlist/(\d+)", parsed.path)
    if path_match:
        return path_match.group(1)
    return None


def parse_playlist_link(text: str) -> Tuple[Optional[str], Optional[str]]:
    """Return (source, id) for a QQ Music or NetEase playlist link."""

    raw = (text or "").strip()
    if raw.isdigit():
        return "qq", raw
    match = re.search(r"https?://\S+", raw)
    if not match:
        return None, None
    link = match.group(0)
    host = urlparse(link).netloc.lower()
    if "music.163.com" in host or host.endswith("163.com"):
        id_match = re.search(r"[?&#]id=(\d+)", link)
        if id_match:
            return "netease", id_match.group(1)
        return None, None
    if "qq.com" in host:
        playlist_id = parse_qq_playlist_id(link)
        return ("qq", playlist_id) if playlist_id else (None, None)
    return None, None

ADMIN_ADD_COMMANDS = {
    "添加管理员",
    "添加管理",
    "新增管理员",
    "添加",
}
ADMIN_REMOVE_COMMANDS = {
    "移除管理员",
    "移除管理",
    "删除管理员",
    "取消管理员",
    "移除",
}


def strip_kook_markup(text: str) -> str:
    text = MENTION_RE.sub("", text or "")
    text = ROLE_RE.sub("", text)
    text = CHANNEL_RE.sub("", text)
    return text.replace("\u200b", "").strip()


def parse_music_request(text: str, action: str) -> Tuple[Optional[str], str]:
    """Parse "点歌 ..." / "QQ点歌 ..." / "网易点歌 ..." forms.

    Returns (source, query), source is qq / netease / None (use default).
    """

    raw = text.strip()
    if raw and raw[0] in "/!！.":
        raw = raw[1:].lstrip()
    source_aliases = {
        "qq": "qq",
        "qq音乐": "qq",
        "qqmusic": "qq",
        "网易": "netease",
        "网易云": "netease",
        "网易云音乐": "netease",
        "wyy": "netease",
        "ne": "netease",
    }
    lower = raw.lower()
    for source_text, source in source_aliases.items():
        for separator in ("", " ", "：", ":"):
            prefix = f"{source_text}{separator}{action}"
            if lower.startswith(prefix.lower()):
                query = raw[len(prefix) :].lstrip(" ：:　")
                return source, query
    if not lower.startswith(action.lower()):
        return None, ""
    rest = raw[len(action) :].lstrip(" ：:　")
    parts = rest.split(maxsplit=1)
    if parts:
        first = parts[0].lower()
        if first in source_aliases:
            return source_aliases[first], parts[1].strip() if len(parts) > 1 else ""
    return None, rest


def source_label(source: Optional[str]) -> str:
    if source == "qq":
        return "QQ音乐"
    if source == "netease":
        return "网易云"
    return "QQ音乐 + 网易云"


class BotFeatures:
    def __init__(
        self,
        *,
        rest: KookREST,
        music: MusicManager,
        owner_ids: Sequence[str],
        guild_names: Sequence[str],
        bot_name: str,
        bot_id: str,
        get_status: Callable[[], Dict[str, Any]],
    ) -> None:
        self.rest = rest
        self.music = music
        self.owner_ids = {str(item) for item in owner_ids if item}
        self.guild_names = list(guild_names)
        self.bot_name = bot_name
        self.bot_id = bot_id
        self.get_status = get_status
        self._name_cache: Dict[str, str] = {}
        self._name_cache_at = 0.0
        self._web_sessions: Dict[str, Dict[str, Any]] = {}
        self.delta_passwords = DeltaPasswordService()

    # ----------------------------------------------------------- permissions

    def admin_ids(self) -> Set[str]:
        return self.owner_ids | {item for item in env_list("KOOK_ADMIN_IDS")}

    def is_admin(self, user_id: Optional[str]) -> bool:
        return bool(user_id) and str(user_id) in self.admin_ids()

    def _help_menu(self) -> List[Dict[str, Any]]:
        loop_mode = ""
        try:
            loop_mode = str(
                self.music.loop_mode
                or self.music.snapshot().get("loop_mode")
                or "one"
            )
        except Exception:
            loop_mode = "one"
        return help_card(loop_mode=loop_mode)

    async def _member_name_map(self) -> Dict[str, str]:
        now = time.time()
        if self._name_cache and now - self._name_cache_at < 120:
            return dict(self._name_cache)
        names: Dict[str, str] = {}
        try:
            for guild in await self.rest.fetch_guilds():
                for member in await self.rest.fetch_guild_members(
                    str(guild.get("id") or "")
                ):
                    if member.id:
                        names[member.id] = member.display_name
        except Exception as exc:
            logger.warning("resolve member names failed: %s", exc)
            return dict(self._name_cache)
        if names:
            self._name_cache = names
            self._name_cache_at = now
        return dict(self._name_cache)

    async def _admin_display(self) -> Tuple[List[str], List[str]]:
        names = await self._member_name_map()
        owners = [names.get(item, item) for item in sorted(self.owner_ids)]
        extras = [
            f"{names.get(item, item)}（{item}）" if names.get(item) else item
            for item in sorted(self.admin_ids() - self.owner_ids)
        ]
        return owners, extras

    async def _admin_card_names(self) -> List[str]:
        owners, extras = await self._admin_display()
        return owners + extras

    def _save_extra_admins(self, ids: Set[str]) -> None:
        update_env_file({"KOOK_ADMIN_IDS": ",".join(sorted(ids))})

    async def _handle_admin_mentions(
        self,
        channel_id: str,
        sender_id: str,
        lower: str,
        mention_ids: Sequence[str],
    ) -> None:
        targets = [
            str(item)
            for item in mention_ids
            if item and str(item) != self.bot_id
        ]
        if not targets:
            await self.reply(channel_id, "请 @ 要操作的用户。")
            return
        removing = lower in ADMIN_REMOVE_COMMANDS
        if removing and any(item in self.owner_ids for item in targets):
            await self.reply(channel_id, "此用户为总管理员无法移除")
            return
        if not self.is_admin(sender_id):
            await self.reply(channel_id, "❌ 没有管理员权限")
            return
        names = await self._member_name_map()

        def label(user_id: str) -> str:
            return names.get(user_id, user_id)

        if not removing:
            current = set(env_list("KOOK_ADMIN_IDS"))
            added: List[str] = []
            already_owner: List[str] = []
            already: List[str] = []
            for item in targets:
                if item in self.owner_ids:
                    already_owner.append(item)
                elif item in current:
                    already.append(item)
                else:
                    current.add(item)
                    added.append(item)
            if added:
                self._save_extra_admins(current)
            parts: List[str] = []
            if added:
                parts.append("✅ 已添加管理员：" + "、".join(label(item) for item in added))
            if already_owner:
                parts.append("ℹ️ 已经是总管理员：" + "、".join(label(item) for item in already_owner))
            if already:
                parts.append("ℹ️ 已经是管理员：" + "、".join(label(item) for item in already))
            await self.reply(channel_id, "\n".join(parts) or "未改动管理员。")
            return

        current = set(env_list("KOOK_ADMIN_IDS"))
        removed: List[str] = []
        missing: List[str] = []
        for item in targets:
            if item in current:
                current.discard(item)
                removed.append(item)
            else:
                missing.append(item)
        if removed:
            self._save_extra_admins(current)
        parts = []
        if removed:
            parts.append("✅ 已移除管理员：" + "、".join(label(item) for item in removed))
        if missing:
            parts.append("ℹ️ 不是额外管理员：" + "、".join(label(item) for item in missing))
        await self.reply(channel_id, "\n".join(parts) or "未改动管理员。")

    # ---------------------------------------------------------------- helpers

    async def reply(self, channel_id: str, content: str) -> None:
        try:
            await self.rest.send_message(channel_id, content, msg_type=9)
        except Exception as exc:
            logger.warning("send message failed: %s", exc)

    async def reply_card(self, channel_id: str, card: List[Dict[str, Any]]) -> bool:
        try:
            await self.rest.send_message(
                channel_id,
                json.dumps(card, ensure_ascii=False),
                msg_type=10,
            )
            return True
        except Exception as exc:
            logger.warning("send card failed: %s", exc)
            return False

    async def user_voice_channel(
        self, guild_id: str, user_id: str
    ) -> Optional[Tuple[str, str]]:
        items = await self.rest.fetch_joined_voice_channels(guild_id, user_id)
        if not items:
            return None
        item = items[0]
        channel_id = str(item.get("id") or item.get("channel_id") or "")
        name = str(item.get("name") or "")
        if not channel_id:
            return None
        if not name:
            with_ctx = item.get("channel") or {}
            if isinstance(with_ctx, dict):
                name = str(with_ctx.get("name") or "")
        if not name:
            try:
                detail = await self.rest.fetch_channel(channel_id)
                name = str(detail.get("name") or "")
            except KookAPIError:
                name = channel_id
        return channel_id, name

    def _status_from_owner(self) -> Dict[str, Any]:
        try:
            return self.get_status() or {}
        except Exception:
            return {}

    # --------------------------------------------------------------- messages

    async def on_message(self, msg: Any) -> None:
        try:
            await self._on_message(msg)
        except Exception:
            logger.exception("message handler error")

    async def _on_message(self, msg: Any) -> None:
        if not isinstance(msg, PublicMessage):
            return
        if getattr(msg.author, "bot", False):
            return
        if msg.ctx.guild is None:
            return
        content = strip_kook_markup(msg.content or "")
        if not content:
            return
        if content[0] in "/!！.":
            content = content[1:].lstrip()
        if not content:
            return

        guild_id = str(msg.ctx.guild.id)
        channel_id = str(msg.ctx.channel.id)
        user_id = str(msg.author_id)
        user_name = (
            getattr(msg.author, "nickname", "")
            or getattr(msg.author, "username", "")
            or user_id
        )
        lower = content.lower()
        try:
            mention_ids = [
                str(item)
                for item in (getattr(msg, "mention", None) or [])
                if item
            ]
        except Exception:
            extra = getattr(msg, "extra", None) or {}
            mention_ids = [
                str(item) for item in (extra.get("mention") or []) if item
            ]
        if mention_ids and lower in (ADMIN_ADD_COMMANDS | ADMIN_REMOVE_COMMANDS):
            await self._handle_admin_mentions(
                channel_id, user_id, lower, mention_ids
            )
            return

        # Menus and help
        if lower in {"帮助", "菜单", "help", "点歌帮助", "音乐菜单", "指令"}:
            await self.reply_card(channel_id, self._help_menu())
            return
        if lower in {"状态", "机器人状态", "status"}:
            await self._send_status(channel_id)
            return
        if lower in {"管理", "管理菜单", "管理员菜单"}:
            is_admin = self.is_admin(user_id)
            admins = await self._admin_card_names() if is_admin else []
            await self.reply_card(
                channel_id,
                admin_card(
                    is_admin=is_admin,
                    admins=admins,
                ),
            )
            return
        if lower in {"管理员列表", "管理列表"}:
            owners, extras = await self._admin_display()
            lines = []
            if owners:
                lines.append("**总管理员**：" + "、".join(owners))
            if extras:
                lines.append("**额外管理员**：" + "、".join(extras))
            await self.reply(channel_id, "\n".join(lines) or "**管理员**：无")
            return
        if lower.startswith("歌单"):
            playlist_text = content[2:].strip()
            if playlist_text:
                await self._do_playlist(
                    guild_id, channel_id, user_id, user_name, playlist_text
                )
                return
        if lower in {"队列", "播放列表", "歌单"}:
            await self._send_queue(channel_id)
            return

        # Playback controls
        if lower in {"切歌", "下一首", "跳过"}:
            await self._do_skip(channel_id)
            return
        if lower in {"暂停", "暂停播放"}:
            await self._do_pause(channel_id)
            return
        if lower in {"继续", "继续播放", "恢复", "播放"}:
            await self._do_resume(channel_id)
            return
        if lower in {"停止", "停止播放", "停歌"}:
            await self._do_stop(channel_id)
            return
        if lower in {"离开语音", "退房"}:
            await self._do_stop(channel_id)
            return
        if lower in {"加入语音", "进语音"}:
            await self._do_join_voice(guild_id, channel_id, user_id)
            return
        if lower.startswith("音量"):
            await self._do_volume(channel_id, content)
            return
        if lower.startswith("循环"):
            await self._do_loop(channel_id, content)
            return
        if lower in {"清空队列", "清空播放列表"}:
            await self._do_clear(channel_id, user_id)
            return

        # Music search / point
        if lower.startswith("搜歌") or any(
            lower.startswith(prefix)
            for prefix in ("qq搜歌", "qq 搜歌", "qq音乐搜歌", "网易搜歌", "网易 搜歌", "网易云搜歌")
        ):
            source, query = parse_music_request(content, "搜歌")
            await self._do_search(guild_id, channel_id, user_id, user_name, source, query)
            return
        if lower.startswith("点歌") or any(
            lower.startswith(prefix)
            for prefix in ("qq点歌", "qq 点歌", "qq音乐点歌", "网易点歌", "网易 点歌", "网易云点歌")
        ):
            source, query = parse_music_request(content, "点歌")
            await self._do_point(guild_id, channel_id, user_id, user_name, source, query)
            return
        if lower.startswith("b站视频"):
            await self._do_bili_video(channel_id, content[4:])
            return
        if lower.startswith("视频"):
            await self._do_video(channel_id, content[2:])
            return
        if lower.startswith("网页"):
            await self._do_web_page(channel_id, content[2:])
            return
        if lower.startswith("b站"):
            await self._do_web_search(
                "bilibili", content[2:].lstrip(" ：:"), channel_id
            )
            return
        if lower.startswith("搜索"):
            await self._do_web_search(
                "bing", content[2:].lstrip(" ：:"), channel_id
            )
            return
        if lower.startswith(
            ("今日密码", "三角洲密码", "三角洲今日密码", "三角洲 今日密码")
        ):
            await self._do_delta_password(channel_id, content)
            return
        custom_reply = self._custom_command_reply(content)
        if custom_reply is not None:
            await self.reply(channel_id, custom_reply)

    async def _send_queue(self, channel_id: str) -> None:
        snap = self.music.snapshot()
        await self.reply_card(
            channel_id,
            queue_card(
                self.music.current,
                list(self.music.queue),
                paused=bool(snap.get("paused")),
                loop_mode=str(snap.get("loop_mode") or "off"),
                voice_channel=str(snap.get("voice_channel_name") or ""),
            ),
        )

    async def _send_status(self, channel_id: str) -> None:
        status = self._status_from_owner()
        snap = self.music.snapshot()
        await self.reply_card(
            channel_id,
            status_card(
                bot_name=status.get("bot_name") or self.bot_name,
                bot_id=status.get("bot_id") or self.bot_id,
                online=status.get("online"),
                music_enabled=bool(snap.get("enabled")),
                current=self.music.current,
                paused=bool(snap.get("paused")),
                queue_len=int(snap.get("queue_len") or 0),
                guilds=list(status.get("guilds") or self.guild_names),
                loop_mode=str(snap.get("loop_mode") or "off"),
            ),
        )

    async def _do_search(
        self,
        guild_id: str,
        channel_id: str,
        user_id: str,
        user_name: str,
        source: Optional[str],
        query: str,
    ) -> None:
        if not query:
            await self.reply_card(channel_id, self._help_menu())
            return
        try:
            tracks, errors, sid = await self.music.search_menu(
                query,
                source=source,
                user_id=user_id,
                user_name=user_name,
                channel_id=channel_id,
                limit=6,
            )
        except MusicCommandError as exc:
            await self.reply(channel_id, f"❌ {exc}")
            return
        except Exception as exc:
            logger.exception("search failed")
            await self.reply(channel_id, f"❌ 搜索失败：{exc}")
            return
        label = source_label(source or env_str("KOOK_MUSIC_SOURCE", "all"))
        sent = await self.reply_card(
            channel_id, search_card(query, tracks, sid, label)
        )
        if not sent:
            if tracks:
                lines = [f"**搜索：{query}**"]
                for index, track in enumerate(tracks[:6], start=1):
                    lines.append(
                        f"{index}. {track.title} - {track.artist or '未知歌手'}"
                        f"（{track.source_label}）"
                    )
                lines.append("搜索卡片发送失败，可以先发送 `点歌 歌名`。")
                await self.reply(channel_id, "\n".join(lines))
            else:
                await self.reply(channel_id, "搜索卡片发送失败，请稍后重试。")
        if errors and not tracks:
            await self.reply(channel_id, "⚠️ " + "；".join(errors))

    async def _do_point(
        self,
        guild_id: str,
        channel_id: str,
        user_id: str,
        user_name: str,
        source: Optional[str],
        query: str,
    ) -> None:
        if not query:
            await self.reply_card(channel_id, self._help_menu())
            return
        voice = await self.user_voice_channel(guild_id, user_id)
        if voice is None:
            await self.reply(channel_id, "🎤 请先进入一个语音频道，再发送点歌指令")
            return
        voice_id, voice_name = voice
        try:
            track = await self.music.point(
                query,
                source=source,
                user_id=user_id,
                user_name=user_name,
                channel_id=channel_id,
                guild_id=guild_id,
                voice_channel_id=voice_id,
                voice_channel_name=voice_name,
                limit=10,
            )
        except MusicCommandError as exc:
            await self.reply(channel_id, f"❌ {exc}")
            return
        except Exception as exc:
            logger.exception("point failed")
            await self.reply(channel_id, f"❌ 点歌失败：{exc}")
            return
        await self.reply(
            channel_id,
            f"🎵 已点歌：**{track.title}** - {track.artist or '未知歌手'}"
            f"（{track.source_label}）",
        )

    async def _do_playlist(
        self,
        guild_id: str,
        channel_id: str,
        user_id: str,
        user_name: str,
        link: str,
    ) -> None:
        source, playlist_id = parse_playlist_link(link)
        if not source or not playlist_id:
            await self.reply(
                channel_id,
                "用法：`歌单 QQ音乐/网易云歌单链接`",
            )
            return
        voice = await self.user_voice_channel(guild_id, user_id)
        if voice is None:
            await self.reply(
                channel_id, "🎤 请先进入一个语音频道，再发送歌单指令"
            )
            return
        voice_id, voice_name = voice
        try:
            if source == "netease":
                name, tracks = await self.music.api.fetch_netease_playlist(
                    playlist_id
                )
            else:
                name, tracks = await self.music.api.fetch_qq_playlist(playlist_id)
        except Exception as exc:
            logger.exception("fetch playlist failed")
            await self.reply(channel_id, f"❌ 读取歌单失败：{exc}")
            return
        tracks = tracks[:1000]
        await self.reply(
            channel_id,
            f"🎵 正在加入歌单：**{name}**（{len(tracks)} 首）…",
        )
        loop_note = ""
        if self.music.loop_mode == "one":
            self.music.loop_mode = "all"
            loop_note = "循环模式已临时切为列表循环。"
        added = 0
        for track in tracks:
            chosen = track.assign_requester(user_id, user_name)
            try:
                await self.music.add_track(
                    chosen,
                    guild_id=guild_id,
                    voice_channel_id=voice_id,
                    voice_channel_name=voice_name,
                    text_channel_id=channel_id,
                    enforce_limit=False,
                )
                added += 1
            except MusicCommandError as exc:
                await self.reply(channel_id, f"❌ {exc}")
                break
            except Exception as exc:
                logger.exception("add playlist track failed")
                await self.reply(channel_id, f"❌ 加入歌单失败：{exc}")
                break
        await self.reply(
            channel_id,
            f"🎵 已加入歌单：**{name}**，共 {added} 首。"
            + (f"\n{loop_note}" if loop_note else ""),
        )

    async def _do_join_voice(
        self, guild_id: str, channel_id: str, user_id: str
    ) -> None:
        voice = await self.user_voice_channel(guild_id, user_id)
        if voice is None:
            await self.reply(channel_id, "🎤 请先进入一个语音频道")
            return
        voice_id, voice_name = voice
        try:
            joined = await self.music.join_voice(
                guild_id=guild_id,
                voice_channel_id=voice_id,
                voice_channel_name=voice_name,
                text_channel_id=channel_id,
            )
        except MusicCommandError as exc:
            await self.reply(channel_id, f"❌ {exc}")
            return
        await self.reply(
            channel_id,
            "🎧 已加入语音频道" if joined else "🎧 机器人已经在这个语音频道里了",
        )

    async def _do_skip(self, channel_id: str) -> None:
        try:
            await self.music.skip()
        except MusicCommandError as exc:
            await self.reply(channel_id, f"❌ {exc}")
            return
        await self.reply(channel_id, "⏭ 正在切歌…")

    async def _do_pause(self, channel_id: str) -> None:
        try:
            changed = await self.music.pause()
        except MusicCommandError as exc:
            await self.reply(channel_id, f"❌ {exc}")
            return
        await self.reply(channel_id, "⏸ 已暂停" if changed else "当前已经是暂停状态")

    async def _do_resume(self, channel_id: str) -> None:
        try:
            changed = await self.music.resume()
        except MusicCommandError as exc:
            await self.reply(channel_id, f"❌ {exc}")
            return
        await self.reply(channel_id, "▶ 已继续播放" if changed else "当前正在播放")

    async def _do_stop(self, channel_id: str) -> None:
        try:
            stopped = await self.music.stop()
        except Exception as exc:
            logger.exception("stop failed")
            await self.reply(channel_id, f"❌ 停止失败：{exc}")
            return
        await self.reply(
            channel_id,
            "⏹ 已停止播放并离开语音频道" if stopped else "当前没有在播放",
        )

    async def _do_volume(self, channel_id: str, content: str) -> None:
        arg = content[2:].strip().lstrip("：: ").replace("%", "")
        if not arg:
            await self.reply(channel_id, f"🔊 当前音量：{self.music.volume}（发送 `音量 0-100` 调整）")
            return
        try:
            volume = int(arg)
        except ValueError:
            await self.reply(channel_id, "用法：`音量 0-100`")
            return
        new_volume = await self.music.set_volume(volume)
        await self.reply(channel_id, f"🔊 音量已设置为 {new_volume}")

    async def _do_loop(self, channel_id: str, content: str) -> None:
        arg = content[2:].strip().lstrip("：: ")
        mapping = {
            "": None,
            "关闭": "off",
            "关": "off",
            "off": "off",
            "单曲": "one",
            "单曲循环": "one",
            "one": "one",
            "列表": "all",
            "列表循环": "all",
            "all": "all",
        }
        if arg.lower() not in mapping:
            await self.reply(channel_id, "用法：`循环 关闭` / `循环 单曲` / `循环 列表`")
            return
        mode = mapping[arg.lower()]
        if mode is None:
            cycle = {"off": "all", "all": "one", "one": "off"}
            mode = cycle.get(self.music.loop_mode, "off")
        try:
            mode = await self.music.set_loop(mode)
        except MusicCommandError as exc:
            await self.reply(channel_id, f"❌ {exc}")
            return
        await self.reply(
            channel_id,
            "🔁 循环模式：" + {"off": "关闭", "one": "单曲循环", "all": "列表循环"}[mode],
        )

    async def _do_clear(self, channel_id: str, user_id: str) -> None:
        if not self.is_admin(user_id):
            await self.reply(channel_id, "❌ 只有管理员可以清空队列")
            return
        count = await self.music.clear_queue()
        await self.reply(channel_id, f"🧹 已清空 {count} 首待播歌曲")

    # ---------------------------------------------------------------- buttons

    async def on_button(self, event: Any) -> None:
        try:
            await self._on_button(event)
        except Exception:
            logger.exception("button handler error")

    async def _on_button(self, event: Any) -> None:
        if not isinstance(event, Event):
            return
        body = event.body if isinstance(event.body, dict) else {}
        value = str(body.get("value") or "")
        if not value:
            return
        user_id = str(body.get("user_id") or event.author_id or "")
        channel_id = str(body.get("target_id") or event.target_id or "")
        if not channel_id:
            return
        user_info = body.get("user_info") or {}
        if isinstance(user_info, dict):
            user_name = str(
                user_info.get("nickname") or user_info.get("username") or user_id
            )
        else:
            user_name = user_id

        if value == "menu:help":
            await self.reply_card(channel_id, self._help_menu())
            return
        if value == "menu:queue":
            await self._send_queue(channel_id)
            return
        if value == "menu:status":
            await self._send_status(channel_id)
            return
        if value == "menu:admin":
            is_admin = self.is_admin(user_id)
            admins = await self._admin_card_names() if is_admin else []
            await self.reply_card(
                channel_id,
                admin_card(
                    is_admin=is_admin,
                    admins=admins,
                ),
            )
            return
        if value == "admin:clear_queue":
            if not self.is_admin(user_id):
                await self.reply(channel_id, "❌ 没有管理员权限")
                return
            count = await self.music.clear_queue()
            await self.reply(channel_id, f"🧹 已清空 {count} 首待播歌曲")
            return
        if value == "music:skip":
            await self._do_skip(channel_id)
            return
        if value == "music:pause":
            await self._do_pause(channel_id)
            return
        if value == "music:resume":
            await self._do_resume(channel_id)
            return
        if value == "music:stop":
            await self._do_stop(channel_id)
            return
        if value.startswith("music:pick:"):
            parts = value.split(":")
            if len(parts) != 4:
                return
            sid = parts[2]
            try:
                index = int(parts[3])
            except ValueError:
                return
            await self._pick_search(sid, index, user_id, user_name, channel_id)
            return
        if value.startswith("web:page:"):
            parts = value.split(":")
            if len(parts) != 4:
                return
            try:
                page = int(parts[3])
            except ValueError:
                return
            await self._pick_web_page(parts[2], page, channel_id)

    def _prune_web_sessions(self) -> None:
        while len(self._web_sessions) > 40:
            self._web_sessions.pop(next(iter(self._web_sessions)))

    async def _do_web_search(
        self, kind: str, query: str, channel_id: str
    ) -> None:
        query = query.strip()
        if not query:
            await self.reply(
                channel_id,
                "用法：`B站 关键词` 搜索 B站视频，`搜索 关键词` 使用 Bing 搜索",
            )
            return
        try:
            page = await (
                search_bilibili if kind == "bilibili" else search_bing
            )(query, 1, 3)
        except Exception as exc:
            logger.warning("web search failed: %s", exc)
            await self.reply(channel_id, f"❌ 搜索失败：{exc}")
            return
        sid = secrets.token_urlsafe(6)
        self._web_sessions[sid] = {
            "kind": kind,
            "query": query,
            "total_pages": page.total_pages,
        }
        self._prune_web_sessions()
        await self.reply_card(
            channel_id,
            web_search_card(
                kind=kind,
                query=query,
                page=page.page,
                total_pages=page.total_pages,
                results=page.results,
                has_more=page.has_more,
                session_id=sid,
            ),
        )

    async def _do_web_page(self, channel_id: str, text: str) -> None:
        match = re.search(r"https?://\S+", text or "")
        if not match:
            await self.reply(channel_id, "用法：`网页 <http/https 链接>`")
            return
        try:
            page = await fetch_web_page(match.group(0))
        except Exception as exc:
            logger.warning("fetch web page failed: %s", exc)
            await self.reply(channel_id, f"❌ 打开网页失败：{exc}")
            return
        if not await self.reply_card(channel_id, web_page_card(page)):
            await self.reply(channel_id, f"🌐 [{page.title}]({page.url})")

    async def _do_video(self, channel_id: str, text: str) -> None:
        match = re.search(r"https?://\S+", text or "")
        if not match:
            await self.reply(channel_id, "用法：`视频 <视频直链>`")
            return
        url = match.group(0)
        if not url.lower().startswith(("http://", "https://")):
            await self.reply(channel_id, "用法：`视频 <视频直链>`")
            return
        title = urlparse(url).path.rsplit("/", 1)[-1] or "视频"
        if not await self.reply_card(channel_id, video_card(url, title)):
            await self.reply(channel_id, f"❌ 视频发送失败，可尝试直接打开：{url}")

    async def _do_bili_video(self, channel_id: str, text: str) -> None:
        bvid = await resolve_bvid_text(text or "")
        if not bvid:
            await self.reply(
                channel_id,
                "用法：`B站视频 BV号` 或 `B站视频 https://www.bilibili.com/video/BV...`",
            )
            return
        if not env_bool("KOOK_BILIBILI_UPLOAD", False):
            try:
                video = await fetch_bilibili_info(bvid)
            except Exception as exc:
                logger.warning("fetch bilibili info failed: %s", exc)
                await self.reply(channel_id, f"❌ 解析 B站视频失败：{exc}")
                return
            await self.reply_card(channel_id, bili_link_card(video))
            return
        try:
            video = await resolve_bilibili_video(bvid)
        except Exception as exc:
            logger.warning("resolve bilibili video failed: %s", exc)
            await self.reply(channel_id, f"❌ 解析 B站视频失败：{exc}")
            return
        owner = f"\nUP主：{video.owner}" if video.owner else ""
        await self.reply(
            channel_id,
            f"🎬 **{video.title}**{owner}\n📥 正在转存视频，请稍等…",
        )
        temp_path: Optional[Path] = None
        try:
            with tempfile.NamedTemporaryFile(
                suffix=".mp4", delete=False
            ) as tmp:
                temp_path = Path(tmp.name)
            await download_bilibili_video(video, temp_path)
            asset_url = await self.rest.upload_asset(temp_path)
            sent = await self.reply_card(
                channel_id, video_card(asset_url, video.title)
            )
            if not sent:
                await self.reply(
                    channel_id,
                    f"❌ 视频发送失败，可尝试直接打开："
                    f"https://www.bilibili.com/video/{video.bvid}",
                )
        except Exception as exc:
            logger.warning("bilibili download/upload failed: %s", exc)
            sent = await self.reply_card(
                channel_id, video_card(video.url, video.title)
            )
            if not sent:
                await self.reply(
                    channel_id,
                    f"❌ 视频转存失败，可尝试直接打开："
                    f"https://www.bilibili.com/video/{video.bvid}",
                )
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    async def _pick_web_page(
        self, sid: str, page: int, channel_id: str
    ) -> None:
        session = self._web_sessions.get(sid)
        if session is None:
            await self.reply(channel_id, "搜索已过期，请重新发送搜索指令。")
            return
        if page < 1:
            return
        total_pages = session.get("total_pages")
        if total_pages and page > int(total_pages):
            await self.reply(channel_id, "已经是最后一页了。")
            return
        kind = str(session.get("kind") or "")
        query = str(session.get("query") or "")
        try:
            result = await (
                search_bilibili if kind == "bilibili" else search_bing
            )(query, page, 3)
        except Exception as exc:
            logger.warning("web search page failed: %s", exc)
            await self.reply(channel_id, f"❌ 翻页搜索失败：{exc}")
            return
        session["total_pages"] = result.total_pages or total_pages
        await self.reply_card(
            channel_id,
            web_search_card(
                kind=kind,
                query=query,
                page=result.page,
                total_pages=result.total_pages,
                results=result.results,
                has_more=result.has_more,
                session_id=sid,
            ),
        )

    def _custom_command_reply(self, content: str) -> Optional[str]:
        try:
            for entry in load_custom_commands():
                if content.casefold() == entry["command"].casefold():
                    return entry["reply"]
        except Exception as exc:
            logger.warning("load custom commands failed: %s", exc)
        return None

    async def _do_delta_password(
        self, channel_id: str, content: str
    ) -> None:
        prefix = next(
            (
                item
                for item in (
                    "三角洲 今日密码",
                    "三角洲今日密码",
                    "三角洲密码",
                    "今日密码",
                )
                if content.startswith(item)
            ),
            "",
        )
        if not prefix:
            return
        arg = content[len(prefix) :].strip(" ：:　")
        parts = [part for part in arg.replace("　", " ").split() if part]
        force = any(part in {"刷新", "更新"} for part in parts)
        show_locations = any(part in {"位置", "地点"} for part in parts)
        map_parts = [
            part
            for part in parts
            if part not in {"刷新", "更新", "位置", "地点"}
        ]
        map_query = " ".join(map_parts)
        try:
            data = await self.delta_passwords.today(
                force=force, include_locations=show_locations
            )
        except DeltaPasswordError as exc:
            await self.reply(channel_id, f"❌ {exc}")
            return
        entries = data.entries
        if map_query:
            wanted = normalize_map_name(map_query)
            entries = [
                entry for entry in entries if entry.map_name == wanted
            ]
            if not entries:
                await self.reply(
                    channel_id,
                    f"没有找到地图“{map_query}”。可用：零号大坝 / 长弓溪谷 / "
                    "巴克什 / 航天基地 / 潮汐监狱 / AZ3",
                )
                return
        await self.reply_card(
            channel_id,
            delta_password_card(
                data, entries, show_locations=show_locations
            ),
        )

    async def _pick_search(
        self,
        sid: str,
        index: int,
        user_id: str,
        user_name: str,
        channel_id: str,
    ) -> None:
        try:
            channel = await self.rest.fetch_channel(channel_id)
            guild_id = str(channel.get("guild_id") or "")
        except KookAPIError as exc:
            await self.reply(channel_id, f"❌ 无法识别频道：{exc}")
            return
        voice = await self.user_voice_channel(guild_id, user_id)
        if voice is None:
            await self.reply(channel_id, "🎤 请先进入一个语音频道，再点击点歌按钮")
            return
        voice_id, voice_name = voice
        try:
            track = await self.music.pick_search(
                sid,
                index,
                user_id=user_id,
                user_name=user_name,
                channel_id=channel_id,
                guild_id=guild_id,
                voice_channel_id=voice_id,
                voice_channel_name=voice_name,
            )
        except MusicCommandError as exc:
            await self.reply(channel_id, f"❌ {exc}")
            return
        except Exception as exc:
            logger.exception("pick search failed")
            await self.reply(channel_id, f"❌ 点歌失败：{exc}")
            return
        await self.reply(
            channel_id,
            f"🎵 已点歌：**{track.title}** - {track.artist or '未知歌手'}"
            f"（{track.source_label}）",
        )
