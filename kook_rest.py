"""KOOK 开放平台 REST API 封装。

这个模块只使用官方公开接口：
  * GET  /api/v3/user/me
  * GET  /api/v3/user/get-online-status
  * GET  /api/v3/game
  * GET  /api/v3/guild/list
  * GET  /api/v3/channel/list
  * GET  /api/v3/channel/view
  * GET  /api/v3/channel-user/get-joined-channel
  * POST /api/v3/message/create
  * GET  /api/v3/friend
  * POST /api/v3/friend/handle-request
  * POST /api/v3/direct-message/create
  * POST /api/v3/game/create
  * POST /api/v3/game/activity
  * POST /api/v3/game/delete-activity
  * POST /api/v3/voice/join
  * POST /api/v3/voice/keep-alive
  * POST /api/v3/voice/leave

所有请求都使用 ``Authorization: Bot <token>`` 鉴权。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiohttp

logger = logging.getLogger(__name__)

API_BASE = "https://www.kookapp.cn/api/v3"
DEFAULT_TIMEOUT = 20
PAGE_SIZE = 50
MAX_PAGES = 100


class KookAPIError(RuntimeError):
    """KOOK 返回了非 0 的 ``code``，或者 HTTP 请求失败。"""

    def __init__(
        self,
        message: str,
        *,
        code: Optional[int] = None,
        http_status: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


@dataclass(frozen=True)
class GameInfo:
    """``/api/v3/game`` 返回的游戏条目。"""

    id: int
    name: str
    type: int = 0
    icon: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GameInfo":
        return cls(
            id=int(data["id"]),
            name=str(data.get("name", "")),
            type=int(data.get("type") or 0),
            icon=str(data.get("icon") or ""),
        )


@dataclass(frozen=True)
class FriendRequest:
    """``GET /api/v3/friend?type=request`` 返回的好友申请。"""

    id: int
    user_id: str
    nickname: str
    own: bool = False

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "FriendRequest":
        info = data.get("friend_info") or {}
        user_id = str(info.get("id") or "")
        nickname = str(info.get("nickname") or info.get("username") or user_id)
        return cls(
            id=int(data["id"]),
            user_id=user_id,
            nickname=nickname,
            own=bool(data.get("own", False)),
        )


@dataclass(frozen=True)
class GuildMember:
    """``GET /api/v3/guild/user-list`` 返回的服务器成员。"""

    id: str
    username: str
    nickname: str
    identify_num: str = ""
    bot: bool = False

    @property
    def display_name(self) -> str:
        return self.nickname or self.username or self.id

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GuildMember":
        return cls(
            id=str(data.get("id") or ""),
            username=str(data.get("username") or ""),
            nickname=str(data.get("nickname") or ""),
            identify_num=str(data.get("identify_num") or ""),
            bot=bool(data.get("bot", False)),
        )


def normalize_token(raw: str) -> str:
    """容忍用户从后台复制时带上 ``Bot `` 前缀或引号。"""

    token = (raw or "").strip()
    if len(token) >= 2 and token[0] == token[-1] and token[0] in ("'", '"'):
        token = token[1:-1].strip()
    if token.lower().startswith("authorization:"):
        token = token.split(":", 1)[1].strip()
    if token.lower().startswith("bot "):
        token = token[4:].strip()
    return token


class KookREST:
    """带连接池的 KOOK REST 客户端。"""

    def __init__(
        self,
        token: str,
        *,
        base_url: str = API_BASE,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.token = normalize_token(token)
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._session: Optional[aiohttp.ClientSession] = None

    async def __aenter__(self) -> "KookREST":
        await self.open()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    async def open(self) -> None:
        if not self.token:
            raise ValueError("缺少 KOOK Bot Token")
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout),
                headers={
                    "Accept": "application/json",
                    "Accept-Language": "zh-CN",
                    "User-Agent": "kook-game-status-bot/1.0",
                },
            )

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
    ) -> Any:
        await self.open()
        if self._session is None:  # pragma: no cover - 防御性检查
            raise RuntimeError("HTTP session 未初始化")

        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = {"Authorization": f"Bot {self.token}"}
        try:
            async with self._session.request(
                method,
                url,
                params=params,
                json=json_body,
                headers=headers,
            ) as response:
                raw = await response.text()
                status = response.status
        except (aiohttp.ClientError, OSError) as exc:
            raise KookAPIError(f"无法连接 KOOK API：{exc}") from exc

        try:
            payload = json.loads(raw)
        except (TypeError, ValueError) as exc:
            snippet = raw[:200].replace("\n", " ")
            raise KookAPIError(
                f"KOOK API 返回了非 JSON 内容（HTTP {status}）：{snippet}",
                http_status=status,
            ) from exc

        code = payload.get("code")
        if status >= 400 or code != 0:
            message = str(payload.get("message") or f"HTTP {status}")
            if status == 401 or code == 401:
                message += (
                    "（请检查 Bot Token 是否完整、是否被重置，"
                    "以及机器人是否开启 WebSocket 模式）"
                )
            raise KookAPIError(
                message,
                code=code if isinstance(code, int) else None,
                http_status=status,
            )

        return payload.get("data", {})

    async def get_me(self) -> Dict[str, Any]:
        """当前机器人账号信息；也用于检查 Token 是否有效。"""

        data = await self._request("GET", "user/me")
        if not isinstance(data, dict):
            raise KookAPIError("user/me 返回格式异常")
        return data

    async def get_online_status(self) -> Dict[str, Any]:
        """机器人当前在线状态。"""

        data = await self._request("GET", "user/get-online-status")
        return data if isinstance(data, dict) else {}

    async def fetch_guilds(self) -> List[Dict[str, Any]]:
        """机器人当前加入的服务器列表（分页拉取全部）。"""

        guilds: List[Dict[str, Any]] = []
        page = 1
        page_total = 1

        while page <= page_total and page <= MAX_PAGES:
            data = await self._request(
                "GET",
                "guild/list",
                params={"page": page, "page_size": PAGE_SIZE},
            )
            if not isinstance(data, dict):
                raise KookAPIError("guild/list 返回格式异常")

            items = data.get("items") or []
            guilds.extend(item for item in items if isinstance(item, dict))

            meta = data.get("meta") or {}
            raw_total = meta.get("page_total")
            if raw_total is not None:
                try:
                    page_total = int(raw_total)
                except (TypeError, ValueError):
                    page_total = page
            else:
                total = int(meta.get("total") or len(items))
                size = int(meta.get("page_size") or PAGE_SIZE)
                page_total = max(1, (total + size - 1) // size)

            if not items:
                break
            page += 1

        return guilds

    async def fetch_channels(
        self, guild_id: str, channel_type: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """获取服务器频道。channel_type: 1 文字，2 语音，None 不传查询参数。"""

        channels: List[Dict[str, Any]] = []
        page = 1
        page_total = 1
        while page <= page_total and page <= MAX_PAGES:
            params: Dict[str, Any] = {
                "guild_id": guild_id,
                "page": page,
                "page_size": PAGE_SIZE,
            }
            if channel_type is not None:
                params["type"] = channel_type
            data = await self._request("GET", "channel/list", params=params)
            if not isinstance(data, dict):
                raise KookAPIError("channel/list 返回格式异常")
            items = data.get("items") or []
            channels.extend(item for item in items if isinstance(item, dict))
            meta = data.get("meta") or {}
            raw_total = meta.get("page_total")
            if raw_total is not None:
                try:
                    page_total = int(raw_total)
                except (TypeError, ValueError):
                    page_total = page
            else:
                total = int(meta.get("total") or len(items))
                size = int(meta.get("page_size") or PAGE_SIZE)
                page_total = max(1, (total + size - 1) // size)
            if not items:
                break
            page += 1
        return channels

    async def fetch_channel(self, channel_id: str) -> Dict[str, Any]:
        data = await self._request(
            "GET", "channel/view", params={"target_id": channel_id}
        )
        if not isinstance(data, dict):
            raise KookAPIError("channel/view 返回格式异常")
        return data

    async def fetch_joined_voice_channels(
        self, guild_id: str, user_id: str
    ) -> List[Dict[str, Any]]:
        """返回某用户当前所在的语音频道（一般 0 或 1 个）。"""

        data = await self._request(
            "GET",
            "channel-user/get-joined-channel",
            params={"guild_id": guild_id, "user_id": user_id},
        )
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        if isinstance(data, dict):
            items = data.get("items") or []
            return [item for item in items if isinstance(item, dict)]
        return []

    async def fetch_voice_channel_users(
        self, channel_id: str
    ) -> List[Dict[str, Any]]:
        """返回当前连接在某个语音频道的用户。"""

        data = await self._request(
            "GET",
            "channel/user-list",
            params={"channel_id": str(channel_id)},
        )
        if isinstance(data, dict):
            items = data.get("items") or []
            return [item for item in items if isinstance(item, dict)]
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        return []

    async def send_message(
        self,
        channel_id: str,
        content: str,
        *,
        msg_type: int = 9,
        quote: Optional[str] = None,
    ) -> Dict[str, Any]:
        """发送频道消息。type 9 = KMarkdown，10 = 卡片。"""

        body: Dict[str, Any] = {
            "target_id": channel_id,
            "content": content,
            "type": int(msg_type),
        }
        if quote:
            body["quote"] = quote
        data = await self._request("POST", "message/create", json_body=body)
        return data if isinstance(data, dict) else {}

    async def update_message(self, msg_id: str, content: str) -> None:
        await self._request(
            "POST",
            "message/update",
            json_body={"msg_id": msg_id, "content": content},
        )

    async def upload_asset(
        self, path: Path, content_type: str = "video/mp4"
    ) -> str:
        """Upload a video/file to KOOK and return its asset URL."""

        await self.open()
        form = aiohttp.FormData()
        with path.open("rb") as handle:
            form.add_field(
                "file",
                handle,
                filename=path.name,
                content_type=content_type,
            )
            timeout = aiohttp.ClientTimeout(total=300)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    f"{self.base_url}/asset/create",
                    data=form,
                    headers={"Authorization": f"Bot {self.token}"},
                ) as response:
                    raw = await response.text()
                    status = response.status
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            raise KookAPIError(f"KOOK 媒体上传返回异常（HTTP {status}）") from exc
        if not isinstance(payload, dict) or status >= 400:
            raise KookAPIError(
                f"KOOK 媒体上传失败：{payload.get('message') if isinstance(payload, dict) else status}"
            )
        if payload.get("code") not in (0, None):
            raise KookAPIError(f"KOOK 媒体上传失败：{payload.get('message')}")
        url = str((payload.get("data") or {}).get("url") or "")
        if not url:
            raise KookAPIError("KOOK 媒体上传没有返回 URL")
        return url

    async def delete_message(self, msg_id: str) -> None:
        await self._request(
            "POST",
            "message/delete",
            json_body={"msg_id": msg_id},
        )

    async def fetch_friend_requests(self) -> List[FriendRequest]:
        """拉取当前账号的待处理好友申请。"""

        data = await self._request("GET", "friend", params={"type": "request"})
        if not isinstance(data, dict):
            return []
        result: List[FriendRequest] = []
        for item in data.get("request") or []:
            if not isinstance(item, dict):
                continue
            try:
                request = FriendRequest.from_dict(item)
            except (TypeError, ValueError):
                continue
            if request.user_id:
                result.append(request)
        return result

    async def fetch_guild_members(self, guild_id: str) -> List[GuildMember]:
        members: List[GuildMember] = []
        seen: set[str] = set()
        page = 1
        while page <= MAX_PAGES:
            data = await self._request(
                "GET",
                "guild/user-list",
                params={
                    "guild_id": str(guild_id),
                    "page": page,
                    "page_size": PAGE_SIZE,
                },
            )
            items = data.get("items") or []
            for item in items:
                try:
                    member = GuildMember.from_dict(item)
                except (TypeError, ValueError):
                    continue
                if member.id and member.id not in seen:
                    seen.add(member.id)
                    members.append(member)
            meta = data.get("meta") or {}
            if page >= int(meta.get("page_total") or 1):
                break
            page += 1
        return members

    async def handle_friend_request(self, request_id: int, accept: bool) -> None:
        await self._request(
            "POST",
            "friend/handle-request",
            json_body={"id": int(request_id), "accept": bool(accept)},
        )

    async def send_direct_message(
        self,
        user_id: str,
        content: str,
        *,
        msg_type: int = 9,
    ) -> Dict[str, Any]:
        """通过私聊会话发送消息；KMarkdown 用 type=9，纯文本用 type=1。"""

        data = await self._request(
            "POST",
            "direct-message/create",
            json_body={
                "target_id": str(user_id),
                "content": content,
                "type": int(msg_type),
            },
        )
        return data if isinstance(data, dict) else {}

    async def fetch_games(self, game_type: int = 0) -> List[GameInfo]:
        """分页拉取全部游戏。``game_type=0`` 表示全部。"""

        games: List[GameInfo] = []
        seen: set[int] = set()
        page = 1
        page_total = 1

        while page <= page_total and page <= MAX_PAGES:
            data = await self._request(
                "GET",
                "game",
                params={"type": game_type, "page": page, "page_size": PAGE_SIZE},
            )
            if not isinstance(data, dict):
                raise KookAPIError("game 列表返回格式异常")

            items = data.get("items") or []
            for item in items:
                try:
                    game = GameInfo.from_dict(item)
                except (KeyError, TypeError, ValueError):
                    logger.warning("跳过字段异常的游戏条目：%r", item)
                    continue
                if game.id not in seen:
                    seen.add(game.id)
                    games.append(game)

            meta = data.get("meta") or {}
            raw_total = meta.get("page_total")
            if raw_total is not None:
                try:
                    page_total = int(raw_total)
                except (TypeError, ValueError):
                    page_total = page
            else:
                total = int(meta.get("total") or len(items))
                size = int(meta.get("page_size") or PAGE_SIZE)
                page_total = max(1, (total + size - 1) // size)

            if not items:
                break
            page += 1

        return games

    async def find_games(self, name: str) -> List[GameInfo]:
        """按名称查找候选，精确匹配排在前面，其次是不区分大小写的包含匹配。"""

        needle = (name or "").strip().casefold()
        if not needle:
            return []

        games = await self.fetch_games()
        exact = [game for game in games if game.name.strip().casefold() == needle]
        partial = [
            game
            for game in games
            if needle in game.name.casefold() and game not in exact
        ]
        return exact + partial

    async def create_game(self, name: str, icon: Optional[str] = None) -> GameInfo:
        """在 KOOK 创建一个自定义游戏条目（单日最多 5 个）。"""

        body: Dict[str, Any] = {"name": name}
        if icon:
            body["icon"] = icon
        data = await self._request("POST", "game/create", json_body=body)
        if not isinstance(data, dict):
            raise KookAPIError("game/create 返回格式异常")
        return GameInfo.from_dict(data)

    async def resolve_game(
        self,
        name: str,
        *,
        allow_create: bool = False,
        icon: Optional[str] = None,
    ) -> GameInfo:
        """查找 ``七日世界`` 对应的游戏 ID；找不到时可选择创建。

        优先精确匹配；没有精确匹配但只有一个模糊匹配时使用它。
        有多个模糊匹配时不会猜测，而是提示手动设置 ``KOOK_GAME_ID``。
        """

        matches = await self.find_games(name)
        exact = [game for game in matches if game.name.strip().casefold() == name.strip().casefold()]

        if exact:
            if len(exact) > 1:
                ids = ", ".join(str(game.id) for game in exact)
                logger.warning(
                    "「%s」有多个精确同名游戏（%s），将使用 ID 最小的一个；"
                    "如不对请设置 KOOK_GAME_ID。",
                    name,
                    ids,
                )
            return min(exact, key=lambda game: game.id)

        if len(matches) == 1:
            logger.info("使用模糊匹配到的游戏：%s (id=%s)", matches[0].name, matches[0].id)
            return matches[0]

        if len(matches) > 1:
            candidates = "；".join(f"{game.name} (id={game.id})" for game in matches[:10])
            raise KookAPIError(
                f"「{name}」有多个候选，无法确定：{candidates}。"
                "请把正确 ID 填到 .env 的 KOOK_GAME_ID。"
            )

        if not allow_create:
            raise KookAPIError(
                f"游戏列表中找不到「{name}」。"
                "可以设置 KOOK_CREATE_GAME_IF_MISSING=true 让脚本自动创建，"
                "或手动设置 KOOK_GAME_ID。"
            )

        logger.info("游戏列表中未找到「%s」，调用 game/create 创建自定义游戏…", name)
        return await self.create_game(name, icon=icon)

    async def set_game_activity(self, game_id: int) -> None:
        """开始/刷新“正在玩”游戏状态（data_type=1）。"""

        await self._request(
            "POST",
            "game/activity",
            json_body={"id": int(game_id), "data_type": 1},
        )

    async def clear_game_activity(self) -> None:
        """清除机器人的游戏动态。"""

        await self._request(
            "POST",
            "game/delete-activity",
            json_body={"data_type": 1},
        )

    async def voice_join(self, channel_id: str) -> Dict[str, Any]:
        data = await self._request(
            "POST",
            "voice/join",
            json_body={"channel_id": channel_id, "rtcp_mux": True},
        )
        if not isinstance(data, dict) or not data.get("ip") or not data.get("port"):
            raise KookAPIError(f"voice/join 返回异常：{data!r}")
        return data

    async def voice_leave(self, channel_id: str) -> None:
        await self._request(
            "POST", "voice/leave", json_body={"channel_id": channel_id}
        )

    async def voice_keep_alive(self, channel_id: str) -> None:
        await self._request(
            "POST", "voice/keep-alive", json_body={"channel_id": channel_id}
        )

    async def voice_list(self) -> List[Dict[str, Any]]:
        data = await self._request("GET", "voice/list")
        if isinstance(data, dict):
            items = data.get("items") or []
            return [item for item in items if isinstance(item, dict)]
        return []
