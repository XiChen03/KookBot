#!/usr/bin/env python3
"""KookBot 启动入口。

默认启动 Windows 设置界面；``--worker`` 是 GUI 拉起的后台机器人进程。
旧的查游戏 ID / 检查 Token 命令行工具保留在 ``--check``、``--find-game`` 等。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from app_config import env_bool, env_int, env_str
from app_logging import setup_logging
from kook_rest import KookAPIError, KookREST, normalize_token

log = logging.getLogger("kook-game")

DEFAULT_GAME_NAME = "七日世界"
DEFAULT_INTERVAL = 600
MIN_INTERVAL = 60


@dataclass(frozen=True)
class Settings:
    token: str
    game_name: str
    game_id: Optional[int]
    interval: int
    create_if_missing: bool
    game_icon: Optional[str]


class ConfigError(ValueError):
    """配置有误。"""


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="KookBot：KOOK 在线状态、点歌系统与中文管理菜单。"
    )
    parser.add_argument("--game-id", type=int, help="手动指定游戏 ID（覆盖 .env）")
    parser.add_argument("--name", help=f"游戏名称（默认 {DEFAULT_GAME_NAME}）")
    parser.add_argument("--icon", help="自动创建游戏时使用的图标 URL")
    parser.add_argument(
        "--interval",
        type=int,
        help=f"刷新游戏状态的间隔秒数（默认 {DEFAULT_INTERVAL}，最小 {MIN_INTERVAL}）",
    )
    parser.add_argument("--minimized", action="store_true", help="启动后最小化到托盘")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("-v", "--verbose", action="store_true", help="输出 DEBUG 日志")

    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="只校验 Token、查找游戏 ID 并查看在线状态，不连接 WebSocket",
    )
    mode.add_argument(
        "--find-game",
        action="store_true",
        help="只查询游戏列表并列出匹配「七日世界」的候选",
    )
    mode.add_argument(
        "--set-once",
        action="store_true",
        help="只设置一次游戏状态后退出，可用于 cron/systemd timer",
    )
    mode.add_argument(
        "--clear",
        action="store_true",
        help="清除机器人当前游戏动态后退出",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="配合 --find-game 使用，以 JSON 输出结果",
    )

    create_group = parser.add_mutually_exclusive_group()
    create_group.add_argument(
        "--create",
        action="store_true",
        help="找不到游戏时自动创建自定义游戏（--find-game 默认不创建）",
    )
    create_group.add_argument(
        "--no-create",
        action="store_true",
        help="找不到游戏时不要自动创建，直接报错",
    )
    return parser.parse_args(argv)


def load_settings(args: argparse.Namespace) -> Settings:
    token = normalize_token(env_str("KOOK_BOT_TOKEN"))
    if not token:
        raise ConfigError(
            "没有找到 KOOK_BOT_TOKEN。请在 .env 中填写 KOOK 开发者后台「机器人」"
            "页面的 Bot Token。"
        )

    game_name = (args.name or env_str("KOOK_GAME_NAME") or DEFAULT_GAME_NAME).strip()
    if not game_name:
        raise ConfigError("KOOK_GAME_NAME 不能为空")

    game_id = args.game_id
    if game_id is None:
        raw_game_id = env_str("KOOK_GAME_ID")
        if raw_game_id:
            try:
                game_id = int(raw_game_id)
            except ValueError as exc:
                raise ConfigError(f"KOOK_GAME_ID 必须是整数，当前值是 {raw_game_id!r}") from exc
    if game_id is not None and game_id <= 0:
        raise ConfigError("游戏 ID 必须是大于 0 的整数")

    interval = args.interval if args.interval is not None else env_int(
        "KOOK_ACTIVITY_INTERVAL", DEFAULT_INTERVAL, MIN_INTERVAL
    )
    if interval < MIN_INTERVAL:
        log.warning("刷新间隔 %s 秒过短，已调整为最小值 %s 秒", interval, MIN_INTERVAL)
        interval = MIN_INTERVAL

    create_if_missing = env_bool("KOOK_CREATE_GAME_IF_MISSING", True)
    if args.create:
        create_if_missing = True
    elif args.no_create:
        create_if_missing = False

    icon = (args.icon or env_str("KOOK_GAME_ICON") or "").strip() or None

    return Settings(
        token=token,
        game_name=game_name,
        game_id=game_id,
        interval=interval,
        create_if_missing=create_if_missing,
        game_icon=icon,
    )


def _print_json(payload: Dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


async def cmd_find_game(
    args: argparse.Namespace, settings: Settings, rest: KookREST
) -> int:
    try:
        matches = await rest.find_games(settings.game_name)
    except KookAPIError as exc:
        log.error("查询游戏列表失败：%s", exc)
        return 2

    result: Dict[str, Any] = {
        "query": settings.game_name,
        "matches": [
            {"id": game.id, "name": game.name, "type": game.type, "icon": game.icon}
            for game in matches
        ],
    }

    if matches:
        if args.json:
            _print_json(result)
        else:
            print(f"游戏列表里匹配「{settings.game_name}」的条目：")
            for index, game in enumerate(matches, 1):
                print(f"  {index}. {game.name}")
                print(f"     ID: {game.id}")
                print(f"     类型: {game.type}")
                if game.icon:
                    print(f"     图标: {game.icon}")
        return 0

    if args.create:
        try:
            game = await rest.create_game(settings.game_name, icon=settings.game_icon)
        except KookAPIError as exc:
            log.error("创建游戏失败：%s", exc)
            return 2
        result["created"] = {
            "id": game.id,
            "name": game.name,
            "type": game.type,
            "icon": game.icon,
        }
        if args.json:
            _print_json(result)
        else:
            print("游戏列表里没有找到，已创建自定义游戏：")
            print(f"  名称: {game.name}")
            print(f"  ID: {game.id}")
            print("请把该 ID 填入 .env 的 KOOK_GAME_ID（可选；不填脚本也会自动查找）。")
        return 0

    if args.json:
        _print_json(result)
    else:
        print(
            f"游戏列表里没有找到「{settings.game_name}」。\n"
            "可以运行 `python main.py --find-game --create` 创建一个同名自定义游戏，"
            "或手动把已有游戏 ID 填到 .env 的 KOOK_GAME_ID。"
        )
    return 1


async def _validate_token(rest: KookREST) -> Optional[Dict[str, Any]]:
    try:
        me = await rest.get_me()
    except KookAPIError as exc:
        log.error("Token 校验失败：%s", exc)
        return None

    name = me.get("nickname") or me.get("username") or "未知"
    log.info("Token 有效：%s (id=%s)", name, me.get("id", "?"))
    if not me.get("bot", False):
        log.warning("这个 Token 对应的账号不是机器人账号，请确认复制的是 Bot Token。")
    return me


async def _get_guilds_summary(rest: KookREST) -> Optional[str]:
    try:
        guilds = await rest.fetch_guilds()
    except KookAPIError as exc:
        log.warning("读取机器人所在服务器失败：%s", exc)
        return None

    if not guilds:
        return "机器人还没有加入任何服务器"

    names = [str(guild.get("name") or guild.get("id") or "未命名") for guild in guilds[:5]]
    more = " 等" if len(guilds) > len(names) else ""
    return f"机器人已加入 {len(guilds)} 个服务器：{'、'.join(names)}{more}"


async def cmd_check(settings: Settings, rest: KookREST) -> int:
    me = await _validate_token(rest)
    if me is None:
        return 2

    if settings.game_id is not None:
        game_id = settings.game_id
        game_name = settings.game_name
        log.info("使用配置中的游戏 ID：%s（%s）", game_id, game_name)
    else:
        try:
            game = await rest.resolve_game(
                settings.game_name,
                allow_create=False,
                icon=settings.game_icon,
            )
        except KookAPIError as exc:
            log.error("查找游戏 ID 失败：%s", exc)
            return 2
        game_id = game.id
        game_name = game.name
        log.info("游戏「%s」的 ID：%s", game_name, game_id)

    try:
        status = await rest.get_online_status()
    except KookAPIError as exc:
        log.warning("读取在线状态失败：%s", exc)
    else:
        online = bool(status.get("online"))
        if online:
            platforms = ", ".join(status.get("online_os") or []) or "未知"
            print(f"机器人当前在线：是（{platforms}）")
        else:
            print("机器人当前在线：否（--check 不会建立 WebSocket；正常运行时会上线）")

    guild_summary = await _get_guilds_summary(rest)
    if guild_summary is not None:
        print(guild_summary)
        if guild_summary == "机器人还没有加入任何服务器":
            print("请到开发者后台「机器人 → 邀请链接」生成链接，把机器人邀请进你的服务器。")

    print(f"准备就绪：游戏「{game_name}」ID={game_id}")
    return 0


async def cmd_set_once(settings: Settings, rest: KookREST) -> int:
    me = await _validate_token(rest)
    if me is None:
        return 2

    game_id, game_name = settings.game_id, settings.game_name
    if game_id is None:
        try:
            game = await rest.resolve_game(
                settings.game_name,
                allow_create=settings.create_if_missing,
                icon=settings.game_icon,
            )
        except KookAPIError as exc:
            log.error("解析游戏 ID 失败：%s", exc)
            return 2
        game_id, game_name = game.id, game.name

    try:
        await rest.set_game_activity(game_id)
    except KookAPIError as exc:
        log.error("设置游戏状态失败：%s", exc)
        return 2

    log.info("已设置游戏状态：%s (id=%s)", game_name, game_id)
    return 0


async def cmd_clear(rest: KookREST) -> int:
    me = await _validate_token(rest)
    if me is None:
        return 2
    try:
        await rest.clear_game_activity()
    except KookAPIError as exc:
        log.error("清除游戏状态失败：%s", exc)
        return 2
    print("已清除机器人的游戏动态。")
    return 0


async def async_main(args: argparse.Namespace, settings: Settings) -> int:
    async with KookREST(settings.token) as rest:
        if args.find_game:
            return await cmd_find_game(args, settings, rest)
        if args.check:
            return await cmd_check(settings, rest)
        if args.set_once:
            return await cmd_set_once(settings, rest)
        if args.clear:
            return await cmd_clear(rest)
        return 2


def cli(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    if args.worker:
        from worker import run_worker

        return run_worker(args.verbose)

    legacy_mode = args.find_game or args.check or args.set_once or args.clear
    if not legacy_mode:
        from gui import run_gui

        return run_gui(minimized=args.minimized, verbose=args.verbose)

    setup_logging(args.verbose)
    try:
        settings = load_settings(args)
    except ConfigError as exc:
        log.error("%s", exc)
        return 2

    try:
        return asyncio.run(async_main(args, settings))
    except KeyboardInterrupt:
        log.info("已停止")
        return 0
    except KookAPIError as exc:
        log.error("KOOK API 调用失败：%s", exc)
        return 2
    except RuntimeError as exc:
        log.error("%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(cli())
