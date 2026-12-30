"""Long-running worker process that owns the KOOK bot, music and game status."""

import asyncio
import contextlib
import logging
import os
import signal
import time
from typing import Any, Dict, List, Optional

from app_config import (
    REFRESH_REQUEST_FILE,
    WORKER_MUTEX_NAME,
    WORKER_STOP_FILE,
    env_bool,
    env_int,
    env_list,
    env_str,
)
from app_logging import setup_logging
from bot_features import BotFeatures
from game_schedule import active_schedule, load_game_schedule
from kook_rest import KookAPIError, KookREST
from music_api import MusicAPI
from music_manager import MusicManager
from win_utils import acquire_mutex, release_mutex

logger = logging.getLogger("kook-game")


class SessionError(RuntimeError):
    pass


class WorkerState:
    def __init__(self) -> None:
        self.data: Dict[str, Any] = {
            "pid": os.getpid(),
            "state": "starting",
            "started_at": time.time(),
            "updated_at": time.time(),
            "online": None,
            "bot_name": "",
            "bot_id": "",
            "game_name": env_str("KOOK_GAME_NAME", "七日世界"),
            "game_id": env_str("KOOK_GAME_ID", ""),
            "default_game_name": env_str("KOOK_GAME_NAME", "七日世界"),
            "default_game_id": env_str("KOOK_GAME_ID", ""),
            "game_source": "未显示",
            "schedule_active": False,
            "activity_enabled": env_bool("KOOK_ACTIVITY_ENABLED", True),
            "activity_interval": env_int("KOOK_ACTIVITY_INTERVAL", 600, 60, 86400),
            "last_activity_refresh": 0.0,
            "activity_last_error": "",
            "friend_auto_accept": env_bool("KOOK_AUTO_ACCEPT_FRIENDS", False),
            "last_friend_action": "",
            "friend_last_error": "",
            "friend_requests": [],
            "friend_requests_updated": 0.0,
            "owner_ids": [],
            "admin_ids": [],
            "member_names": {},
            "connection_mode": env_str("KOOK_CONNECTION_MODE", "websocket") or "websocket",
            "webhook_port": env_int("KOOK_WEBHOOK_PORT", 5000, 1, 65535),
            "webhook_route": env_str("KOOK_WEBHOOK_ROUTE", "/khl-wh") or "/khl-wh",
            "guilds": [],
            "last_error": "",
        }
        self.music: Optional[MusicManager] = None

    def update(self, **values: Any) -> None:
        self.data.update(values)

    def snapshot(self) -> Dict[str, Any]:
        payload = dict(self.data)
        payload["activity_enabled"] = env_bool("KOOK_ACTIVITY_ENABLED", True)
        payload["activity_interval"] = env_int("KOOK_ACTIVITY_INTERVAL", 600, 60, 86400)
        payload["friend_auto_accept"] = env_bool("KOOK_AUTO_ACCEPT_FRIENDS", False)
        payload["admin_ids"] = sorted(
            set(payload.get("owner_ids") or [])
            | set(env_list("KOOK_ADMIN_IDS"))
        )
        payload["music"] = self.music.snapshot() if self.music is not None else {}
        payload["updated_at"] = time.time()
        return payload


def _write_status(state: WorkerState) -> None:
    try:
        from app_config import write_worker_status

        write_worker_status(state.snapshot())
    except Exception as exc:
        logger.warning("write status failed: %s", exc)


async def _wait_or_stop(stop_event: asyncio.Event, timeout: float) -> None:
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=timeout)
    except asyncio.TimeoutError:
        pass


async def _stop_and_refresh_watcher(
    stop_event: asyncio.Event, refresh_event: asyncio.Event
) -> None:
    while not stop_event.is_set():
        if WORKER_STOP_FILE.exists():
            logger.info("worker stop requested by GUI")
            stop_event.set()
            break
        try:
            if REFRESH_REQUEST_FILE.exists():
                REFRESH_REQUEST_FILE.unlink(missing_ok=True)
                refresh_event.set()
        except OSError:
            pass
        await asyncio.sleep(1)


async def _env_watcher() -> None:
    try:
        from app_config import reload_external_env

        while True:
            if reload_external_env():
                logger.info("配置已重新加载")
            await asyncio.sleep(2)
    except asyncio.CancelledError:
        raise


async def _status_writer(state: WorkerState) -> None:
    try:
        while True:
            _write_status(state)
            await asyncio.sleep(2)
    except asyncio.CancelledError:
        raise


async def _online_probe(
    rest: KookREST, stop_event: asyncio.Event, state: WorkerState
) -> None:
    while not stop_event.is_set():
        try:
            data = await rest.get_online_status()
            state.update(online=bool(data.get("online")))
        except KookAPIError as exc:
            logger.debug("online probe failed: %s", exc)
        except Exception:
            logger.exception("online probe error")
        await asyncio.sleep(10)


async def _activity_loop(
    rest: KookREST,
    game_id: str,
    game_name: str,
    stop_event: asyncio.Event,
    refresh_event: asyncio.Event,
    state: WorkerState,
) -> None:
    loop = asyncio.get_running_loop()
    next_due = 0.0
    unset = object()
    last_candidate: object = unset
    first_sync_done = False
    while not stop_event.is_set():
        enabled = env_bool("KOOK_ACTIVITY_ENABLED", True)
        interval = env_int("KOOK_ACTIVITY_INTERVAL", 600, 60, 86400)
        state.update(activity_enabled=enabled, activity_interval=interval)

        default_id = game_id
        raw_default = env_str("KOOK_GAME_ID")
        if raw_default:
            try:
                default_id = str(int(raw_default))
            except ValueError:
                default_id = ""
        default_name = env_str("KOOK_GAME_NAME") or game_name

        schedule_data = load_game_schedule()
        schedule = active_schedule(schedule_data)
        fallback = bool(schedule_data.get("fallback", True))
        if not enabled:
            target_id: Optional[str] = None
            target_name = ""
            source = "已关闭"
        elif schedule is not None:
            target_id = str(schedule.get("game_id") or "")
            target_name = str(schedule.get("game_name") or "")
            source = (
                f"定时计划 {schedule.get('start', '')}-{schedule.get('end', '')}"
            )
        elif fallback and default_id:
            target_id = default_id
            target_name = default_name
            source = "默认游戏"
        else:
            target_id = None
            target_name = ""
            source = "未显示"

        state.update(
            default_game_id=str(default_id or ""),
            default_game_name=default_name,
            game_id=str(target_id or ""),
            game_name=target_name,
            game_source=source,
            schedule_active=bool(schedule is not None),
        )

        changed = target_id != last_candidate
        if changed:
            last_candidate = target_id
        now = loop.time()
        should_sync = (
            changed or refresh_event.is_set() or now >= next_due
        )
        if should_sync:
            refresh_event.clear()
            if target_id is None:
                try:
                    await rest.clear_game_activity()
                except KookAPIError as exc:
                    state.update(activity_last_error=str(exc))
                    logger.warning("清除游戏状态失败，稍后重试：%s", exc)
                    next_due = now + 30
                except Exception as exc:
                    state.update(activity_last_error=str(exc))
                    logger.exception("清除游戏状态异常")
                    next_due = now + 30
                else:
                    state.update(
                        last_activity_refresh=time.time(),
                        activity_last_error="",
                    )
                    logger.info("清除游戏状态（%s）", source)
                    next_due = float("inf")
            else:
                try:
                    await rest.set_game_activity(int(target_id))
                except KookAPIError as exc:
                    state.update(activity_last_error=str(exc))
                    logger.error("刷新游戏状态失败，稍后重试：%s", exc)
                    next_due = now + 30
                except Exception as exc:
                    state.update(activity_last_error=str(exc))
                    logger.exception("刷新游戏状态异常")
                    next_due = now + 30
                else:
                    state.update(
                        last_activity_refresh=time.time(),
                        activity_last_error="",
                    )
                    logger.info(
                        "已刷新游戏状态：%s (id=%s, 来源=%s)",
                        target_name,
                        target_id,
                        source,
                    )
                    if not first_sync_done:
                        first_sync_done = True
                        # The bot may still be connecting at startup. Re-apply
                        # once after it is online so KOOK does not miss it.
                        next_due = now + min(10.0, float(interval))
                    else:
                        next_due = now + interval
        await asyncio.sleep(1)


async def _accept_pending_friends(
    rest: KookREST,
    seen: set[int],
    state: Optional[WorkerState] = None,
    requests: Optional[List[Any]] = None,
) -> int:
    """处理一批待处理好友申请；返回本次同意数量。"""

    if requests is None:
        requests = await rest.fetch_friend_requests()
    template = env_str("KOOK_FRIEND_WELCOME_MESSAGE")
    accepted = 0
    for request in requests:
        if request.own or request.id in seen:
            continue
        try:
            await rest.handle_friend_request(request.id, True)
        except KookAPIError as exc:
            if state is not None:
                state.update(friend_last_error=str(exc))
            logger.warning(
                "同意好友申请失败：%s(%s)：%s",
                request.nickname,
                request.user_id,
                exc,
            )
            continue
        except Exception as exc:
            if state is not None:
                state.update(friend_last_error=str(exc))
            logger.exception("同意好友申请异常")
            continue
        seen.add(request.id)
        accepted += 1
        logger.info(
            "已自动同意好友申请：%s(%s)", request.nickname, request.user_id
        )
        if state is not None:
            state.update(
                last_friend_action=f"已同意 {request.nickname}",
                friend_last_error="",
            )
        if not template:
            continue
        content = template.replace("{nickname}", request.nickname)
        for attempt in range(3):
            try:
                await rest.send_direct_message(
                    request.user_id, content, msg_type=9
                )
            except KookAPIError as exc:
                if attempt == 2:
                    if state is not None:
                        state.update(friend_last_error=str(exc))
                    logger.warning(
                        "同意好友后发送私聊失败：%s：%s",
                        request.nickname,
                        exc,
                    )
                else:
                    await asyncio.sleep(1)
            except Exception as exc:
                if attempt == 2:
                    if state is not None:
                        state.update(friend_last_error=str(exc))
                    logger.exception("同意好友后发送私聊异常")
                else:
                    await asyncio.sleep(1)
            else:
                logger.info("已向好友发送欢迎私聊：%s", request.nickname)
                break
    return accepted


async def _friend_loop(
    rest: KookREST,
    stop_event: asyncio.Event,
    state: WorkerState,
) -> None:
    seen: set[int] = set()
    while not stop_event.is_set():
        enabled = env_bool("KOOK_AUTO_ACCEPT_FRIENDS", False)
        try:
            requests = await rest.fetch_friend_requests()
            pending = [
                {
                    "id": request.id,
                    "user_id": request.user_id,
                    "nickname": request.nickname,
                }
                for request in requests
                if not request.own
            ]
            state.update(
                friend_requests=pending,
                friend_requests_updated=time.time(),
                friend_last_error="",
            )
            if enabled:
                await _accept_pending_friends(
                    rest, seen, state, requests=requests
                )
        except Exception as exc:
            state.update(friend_last_error=str(exc))
            logger.warning("拉取好友申请失败：%s", exc)
        await asyncio.sleep(15 if enabled else 30)


async def _run_session(
    stop_event: asyncio.Event,
    refresh_event: asyncio.Event,
    state: WorkerState,
) -> None:
    token = env_str("KOOK_BOT_TOKEN", "").strip()
    if not token:
        raise SessionError("没有找到 KOOK_BOT_TOKEN")
    # Normalize a pasted "Bot " prefix.
    if token.lower().startswith("bot "):
        token = token[4:].strip()

    rest = KookREST(token)
    api = MusicAPI(
        qq_cookie=env_str("KOOK_MUSIC_QQ_COOKIE"),
        qq_uin=env_str("KOOK_MUSIC_QQ_UIN"),
        netease_cookie=env_str("KOOK_MUSIC_NETEASE_COOKIE"),
    )
    manager: Optional[MusicManager] = None
    bot = None
    activity_task: Optional[asyncio.Task] = None
    friend_task: Optional[asyncio.Task] = None
    probe_task: Optional[asyncio.Task] = None
    bot_task: Optional[asyncio.Task] = None
    stop_task: Optional[asyncio.Task] = None
    try:
        await rest.open()
        await api.open()
        try:
            me = await rest.get_me()
        except KookAPIError as exc:
            raise SessionError(f"Token 校验失败：{exc}") from exc
        bot_name = str(me.get("nickname") or me.get("username") or "未知")
        bot_id = str(me.get("id") or "")
        try:
            guilds = await rest.fetch_guilds()
        except KookAPIError as exc:
            raise SessionError(f"读取服务器列表失败：{exc}") from exc
        owner_ids = []
        guild_names = []
        for guild in guilds:
            owner = guild.get("master_id") or guild.get("user_id")
            if owner:
                owner_ids.append(str(owner))
            guild_names.append(str(guild.get("name") or guild.get("id") or "未命名"))
        member_names = {}
        for guild in guilds:
            guild_id = str(guild.get("id") or "")
            if not guild_id:
                continue
            try:
                for member in await rest.fetch_guild_members(guild_id):
                    if member.id and not member.bot:
                        member_names[member.id] = member.display_name
            except KookAPIError as exc:
                logger.warning("读取服务器成员失败：%s", exc)
        state.update(member_names=member_names)

        game_name = env_str("KOOK_GAME_NAME", "七日世界") or "七日世界"
        raw_game_id = env_str("KOOK_GAME_ID")
        if raw_game_id:
            try:
                game_id = str(int(raw_game_id))
            except ValueError as exc:
                raise SessionError(f"KOOK_GAME_ID 不是整数：{raw_game_id!r}") from exc
        else:
            try:
                game = await rest.resolve_game(
                    game_name,
                    allow_create=env_bool("KOOK_CREATE_GAME_IF_MISSING", True),
                    icon=env_str("KOOK_GAME_ICON") or None,
                )
            except KookAPIError as exc:
                raise SessionError(f"查找游戏 ID 失败：{exc}") from exc
            game_id = str(game.id)
            game_name = game.name

        manager = MusicManager(rest, api, bot_id=bot_id)
        if manager.ffmpeg_path is None:
            logger.warning("没有找到 ffmpeg，点歌系统将无法推流")
        state.music = manager
        connection_mode = (
            env_str("KOOK_CONNECTION_MODE", "websocket").strip().lower()
            or "websocket"
        )
        if connection_mode not in {"websocket", "webhook"}:
            raise SessionError(
                "KOOK_CONNECTION_MODE 只能是 websocket 或 webhook"
            )
        webhook_port = env_int("KOOK_WEBHOOK_PORT", 5000, 1, 65535)
        webhook_route = env_str("KOOK_WEBHOOK_ROUTE", "/khl-wh").strip() or "/khl-wh"
        if not webhook_route.startswith("/"):
            webhook_route = "/" + webhook_route
        state.update(
            state="running",
            online=False,
            bot_name=bot_name,
            bot_id=bot_id,
            game_id=game_id,
            game_name=game_name,
            default_game_id=game_id,
            default_game_name=game_name,
            game_source="启动中",
            guilds=guild_names,
            owner_ids=owner_ids,
            connection_mode=connection_mode,
            webhook_port=webhook_port,
            webhook_route=webhook_route,
            last_error="",
        )
        logger.info(
            "worker session ready: bot=%s(%s) guilds=%s game=%s(%s)",
            bot_name,
            bot_id,
            guild_names,
            game_name,
            game_id,
        )

        try:
            from khl import Bot, Cert, EventTypes, Message
        except ImportError as exc:
            raise SessionError("没有安装 khl.py") from exc

        if connection_mode == "webhook":
            verify_token = env_str("KOOK_WEBHOOK_VERIFY_TOKEN").strip()
            if not verify_token:
                raise SessionError(
                    "Webhook 模式需要先填写 KOOK_WEBHOOK_VERIFY_TOKEN"
                )
            cert = Cert(
                type=Cert.Types.WEBHOOK,
                token=token,
                verify_token=verify_token,
                encrypt_key=env_str("KOOK_WEBHOOK_ENCRYPT_KEY").strip(),
            )
            bot = Bot(
                cert=cert,
                port=webhook_port,
                route=webhook_route,
                compress=False,
            )
        else:
            bot = Bot(token=token)
        features = BotFeatures(
            rest=rest,
            music=manager,
            owner_ids=owner_ids,
            guild_names=guild_names,
            bot_name=bot_name,
            bot_id=bot_id,
            get_status=lambda: state.snapshot(),
        )

        @bot.on_message()
        async def _handle_message(msg: Message) -> None:
            await features.on_message(msg)

        @bot.on_event(EventTypes.MESSAGE_BTN_CLICK)
        async def _handle_button(_bot: Any, event: Any) -> None:
            await features.on_button(event)

        activity_task = asyncio.create_task(
            _activity_loop(rest, game_id, game_name, stop_event, refresh_event, state),
            name="game-activity",
        )
        probe_task = asyncio.create_task(
            _online_probe(rest, stop_event, state),
            name="online-probe",
        )
        friend_task = asyncio.create_task(
            _friend_loop(rest, stop_event, state),
            name="friend-requests",
        )
        if connection_mode == "webhook":
            logger.info(
                "正在启动 KOOK Webhook 监听：http://0.0.0.0:%s%s",
                webhook_port,
                webhook_route,
            )
            bot_task = asyncio.create_task(
                bot.start(), name="kook-webhook"
            )
        else:
            logger.info("正在连接 KOOK WebSocket…")
            bot_task = asyncio.create_task(
                bot.start(), name="kook-websocket"
            )
        stop_task = asyncio.create_task(stop_event.wait(), name="worker-stop")

        done, _ = await asyncio.wait(
            {bot_task, stop_task}, return_when=asyncio.FIRST_COMPLETED
        )
        if bot_task in done:
            exc = bot_task.exception()
            if exc is not None:
                raise SessionError(
                    f"KOOK {connection_mode} 连接断开：{exc}"
                ) from exc
            raise SessionError(
                f"KOOK {connection_mode} 客户端意外退出"
            )
        logger.info("收到退出请求，正在停止机器人…")
    finally:
        if stop_task is not None:
            stop_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await stop_task
        for task in (activity_task, friend_task, probe_task):
            if task is not None and not task.done():
                task.cancel()
        for task in (activity_task, friend_task, probe_task):
            if task is not None:
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        if manager is not None:
            with contextlib.suppress(Exception):
                await manager.shutdown()
        if bot_task is not None and not bot_task.done():
            bot_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await bot_task
        if bot is not None:
            requester = getattr(getattr(bot.client, "gate", None), "requester", None)
            session = getattr(requester, "_cs", None)
            if session is not None and not session.closed:
                with contextlib.suppress(Exception):
                    await session.close()
        state.music = None
        state.update(online=False)
        await rest.close()
        await api.close()


async def _worker_main() -> None:
    stop_event = asyncio.Event()
    refresh_event = asyncio.Event()
    state = WorkerState()
    _write_status(state)
    try:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError, RuntimeError):
                loop.add_signal_handler(sig, stop_event.set)
    except Exception:
        logger.debug("signal handlers not available", exc_info=True)

    tasks: List[asyncio.Task] = [
        asyncio.create_task(
            _stop_and_refresh_watcher(stop_event, refresh_event), name="worker-watch"
        ),
        asyncio.create_task(_env_watcher(), name="env-watch"),
        asyncio.create_task(_status_writer(state), name="status-writer"),
    ]
    try:
        while not stop_event.is_set():
            try:
                await _run_session(stop_event, refresh_event, state)
                if stop_event.is_set():
                    break
            except SessionError as exc:
                logger.error("%s", exc)
                state.update(
                    state="retrying",
                    last_error=str(exc),
                    online=False,
                    music={},
                )
                state.music = None
            except Exception as exc:
                logger.exception("worker session failed")
                state.update(
                    state="retrying",
                    last_error=str(exc),
                    online=False,
                    music={},
                )
                state.music = None
            if stop_event.is_set():
                break
            await _wait_or_stop(stop_event, 8)
    finally:
        state.update(state="stopping", online=False)
        _write_status(state)
        for task in tasks:
            if not task.done():
                task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        state.update(state="stopped", online=False, music={})
        _write_status(state)
        with contextlib.suppress(OSError):
            WORKER_STOP_FILE.unlink(missing_ok=True)


def run_worker(verbose: bool = False) -> int:
    setup_logging(
        verbose,
        log_env="KOOK_LOG_FILE",
        default_file="logs/kook-game.log",
    )
    mutex = acquire_mutex(WORKER_MUTEX_NAME)
    if mutex is None:
        logger.warning("已有 worker 进程在运行，退出")
        return 0
    try:
        asyncio.run(_worker_main())
    except KeyboardInterrupt:
        logger.info("worker 已停止")
    finally:
        release_mutex(mutex)
    return 0
