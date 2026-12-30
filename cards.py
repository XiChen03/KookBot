"""KOOK card builders used by the bot menus."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from app_config import env_str
from music_api import Track


def _card(theme: str, modules: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {"type": "card", "theme": theme, "modules": modules}


def _header(text: str) -> Dict[str, Any]:
    return {"type": "header", "text": {"type": "plain-text", "content": text[:100]}}


def _section(text: str, accessory: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    module: Dict[str, Any] = {
        "type": "section",
        "text": {"type": "kmarkdown", "content": text[:5000]},
    }
    if accessory is not None:
        module["accessory"] = accessory
    return module


def _context(*elements: Any) -> Dict[str, Any]:
    normalized: List[Any] = []
    for element in elements:
        if isinstance(element, str):
            normalized.append({"type": "plain-text", "content": element[:2000]})
        else:
            normalized.append(element)
    return {"type": "context", "elements": normalized[:10]}


def _divider() -> Dict[str, Any]:
    return {"type": "divider"}


def _button(text: str, value: str, theme: str = "primary") -> Dict[str, Any]:
    return {
        "type": "button",
        "theme": theme,
        "value": value[:255],
        "click": "return-val",
        "text": {"type": "plain-text", "content": text[:30]},
    }


def _buttons(*buttons: Dict[str, Any]) -> Dict[str, Any]:
    return {"type": "action-group", "elements": list(buttons[:4])}


def _link_button(text: str, url: str, theme: str = "primary") -> Dict[str, Any]:
    return {
        "type": "button",
        "theme": theme,
        "value": url,
        "click": "link",
        "text": {"type": "plain-text", "content": text[:30]},
    }


def help_card(loop_mode: Optional[str] = None) -> List[Dict[str, Any]]:
    menu_title = env_str("KOOK_MENU_TITLE", "KookBot") or "KookBot"
    loop_label = {
        "off": "关闭",
        "one": "单曲循环",
        "all": "列表循环",
    }.get(str(loop_mode or ""), "")
    modules = [
        _header(f"🎵 {menu_title} 中文菜单"),
        _section(
            "**点歌**\n"
            "`点歌 晴天` 自动搜索并播放\n"
            "`QQ点歌 晴天` 只搜 QQ 音乐\n"
            "`网易点歌 晴天` 只搜网易云\n"
            "`搜歌 晴天` 打开候选菜单，自己选版本\n"
            "`歌单 链接` 按顺序播放整个 QQ 音乐/网易云歌单"
        ),
        _divider(),
        _section(
            "**播放控制**\n"
            "`队列`  `切歌`  `暂停`  `继续`  `停止`\n"
            "`音量 80`  `循环`  `加入语音`  `离开语音`"
            + (f"\n当前循环模式：**{loop_label}**" if loop_label else "")
        ),
        _divider(),
        _section(
            "**状态与管理**\n"
            "`状态`  `管理`\n"
            "管理菜单只对服务器主/管理员开放。"
        ),
        _divider(),
        _section(
            "**网页搜索**\n"
            "`B站 关键词` 搜索 B站视频，每页 3 条，可翻页\n"
            "`搜索 关键词` 使用 Bing 搜索，每页 3 条，可翻页"
        ),
        _section(
            "**网页与视频**\n"
            "`网页 链接` 显示网页标题、摘要、封面和打开按钮\n"
            "`视频 直链` 在 KOOK 里播放视频直链\n"
            "`B站视频 BV号/链接` 解析并发送 B站视频"
        ),
        _section(
            "**三角洲行动**\n"
            "`今日密码` 查看今日全部地图密码\n"
            "`今日密码 零号大坝` 查看指定地图\n"
            "`今日密码 位置` 显示密码房位置；`今日密码 刷新` 强制刷新"
        ),
        _section(
            "**自定义指令**\n"
            "在设置页「自定义」里添加指令和回复，发送相同文字即可触发。"
        ),
        _context("先进入一个语音频道，点歌时机器人会自动加入。"),
        _buttons(
            _button("当前队列", "menu:queue"),
            _button("点歌帮助", "menu:help"),
            _button("管理菜单", "menu:admin", "secondary"),
            _button("机器人状态", "menu:status", "secondary"),
        ),
    ]
    return [_card("primary", modules)]


def queue_card(
    current: Optional[Track],
    queue: Sequence[Track],
    *,
    paused: bool,
    loop_mode: str,
    voice_channel: str = "",
) -> List[Dict[str, Any]]:
    modules: List[Dict[str, Any]] = [_header("🎧 播放队列")]
    if current is None:
        modules.append(_context("当前没有播放中的歌曲。"))
    else:
        state = "已暂停" if paused else "正在播放"
        channel = f" · 语音频道：{voice_channel}" if voice_channel else ""
        modules.append(
            _section(
                f"**{state}**\n"
                f"{current.title} - {current.artist or '未知歌手'}\n"
                f"{current.source_label} · 点歌人：{current.requester_name or '未知'}"
                f"{channel}"
            )
        )

    loop_label = {"off": "关闭", "one": "单曲循环", "all": "列表循环"}.get(loop_mode, "关闭")
    modules.append(_context(f"循环：{loop_label} · 待播：{len(queue)} 首"))
    modules.append(_divider())

    upcoming = list(queue)[:8]
    if upcoming:
        lines = [
            f"**{index}.** {track.title} - {track.artist or '未知歌手'} "
            f"（{track.source_label}）"
            for index, track in enumerate(upcoming, 1)
        ]
        modules.append(_section("\n".join(lines)))
        if len(queue) > len(upcoming):
            modules.append(_context(f"还有 {len(queue) - len(upcoming)} 首未显示。"))
    else:
        modules.append(_context("队列里没有待播歌曲。"))

    pause_button = (
        _button("继续", "music:resume", "success")
        if paused
        else _button("暂停", "music:pause", "secondary")
    )
    modules.append(
        _buttons(
            _button("切歌", "music:skip"),
            pause_button,
            _button("停止", "music:stop", "danger"),
            _button("刷新队列", "menu:queue", "secondary"),
        )
    )
    return [_card("info", modules)]


def search_card(
    query: str,
    tracks: Sequence[Track],
    session_id: str,
    source_label: str,
) -> List[Dict[str, Any]]:
    modules: List[Dict[str, Any]] = [
        _header(f"🔍 搜索：{query[:40]}"),
        _context(f"来源：{source_label}　点击下方按钮选择版本"),
    ]
    track_buttons: List[Dict[str, Any]] = []
    for index, track in enumerate(tracks[:6]):
        vip = " · 可能需会员" if track.vip else ""
        text = (
            f"**{index + 1}. {track.title}**\n"
            f"{track.artist or '未知歌手'} · {track.source_label}{vip}"
        )
        modules.append(_section(text))
        track_buttons.append(
            _button(f"点歌 {index + 1}", f"music:pick:{session_id}:{index}")
        )
    for start in range(0, len(track_buttons), 4):
        modules.append(_buttons(*track_buttons[start : start + 4]))
    if not tracks:
        modules.append(_context("没有搜到结果。"))
    modules.append(
        _buttons(
            _button("当前队列", "menu:queue"),
            _button("点歌帮助", "menu:help"),
            _button("管理员菜单", "menu:admin", "secondary"),
            _button("机器人状态", "menu:status", "secondary"),
        )
    )
    return [_card("primary", modules)]


def web_search_card(
    *,
    kind: str,
    query: str,
    page: int,
    total_pages: Optional[int],
    results: Sequence[Any],
    has_more: bool,
    session_id: str,
) -> List[Dict[str, Any]]:
    label = "B站" if kind == "bilibili" else "Bing"
    page_text = (
        f"第 {page} / {total_pages} 页"
        if total_pages
        else f"第 {page} 页"
    )
    modules: List[Dict[str, Any]] = [
        _header(f"🔎 {label}搜索"),
        _context(f"关键词：{query} · {page_text}"),
    ]
    if not results:
        modules.append(_section("没有搜到结果，换个关键词试试。"))
    for index, result in enumerate(results, 1):
        title = str(getattr(result, "title", "") or "（无标题）")
        title = title.replace("[", "［").replace("]", "］")
        url = str(getattr(result, "url", "") or "")
        meta = str(getattr(result, "meta", "") or "")
        snippet = str(getattr(result, "snippet", "") or "")
        text = f"**{index}. [{title}]({url})**"
        if meta:
            text += f"\n{meta}"
        if snippet:
            text += f"\n{snippet[:200]}"
        modules.append(_section(text))
    buttons: List[Dict[str, Any]] = []
    if page > 1:
        buttons.append(
            _button("上一页", f"web:page:{session_id}:{page - 1}", "secondary")
        )
    if has_more or (total_pages and page < total_pages):
        buttons.append(
            _button("下一页", f"web:page:{session_id}:{page + 1}", "primary")
        )
    if buttons:
        modules.append(_buttons(*buttons))
    return [_card("primary", modules)]


def video_card(url: str, title: str = "视频") -> List[Dict[str, Any]]:
    return [
        _card(
            "primary",
            [
                {
                    "type": "video",
                    "src": url,
                    "title": (title or "视频")[:120],
                }
            ],
        )
    ]


def web_page_card(page: Any) -> List[Dict[str, Any]]:
    url = str(getattr(page, "url", "") or "")
    title = str(getattr(page, "title", "") or "网页").replace("[", "［").replace("]", "］")
    description = str(getattr(page, "description", "") or "")
    image = str(getattr(page, "image", "") or "")
    site = str(getattr(page, "site", "") or "")
    text = f"**[{title}]({url})**"
    if description:
        text += f"\n{description[:900]}"
    modules: List[Dict[str, Any]] = [
        _header(f"🌐 网页预览 · {site}"[:100]),
        _section(text),
    ]
    image_path = image.lower().split("?", 1)[0]
    if image and not image_path.endswith((".webp", ".svg", ".avif")):
        modules.append(
            {
                "type": "image-group",
                "elements": [{"type": "image", "src": image}],
            }
        )
    if site:
        modules.append(_context(site))
    modules.append(_buttons(_link_button("打开网页", url)))
    return [_card("primary", modules)]


def bili_link_card(video: Any) -> List[Dict[str, Any]]:
    title = str(getattr(video, "title", "") or "B站视频").replace("[", "［").replace("]", "］")
    url = str(getattr(video, "url", "") or "")
    owner = str(getattr(video, "owner", "") or "")
    cover = str(getattr(video, "cover", "") or "")
    if cover.startswith("http://"):
        cover = "https://" + cover[len("http://") :]
    text = f"**[{title}]({url})**"
    if owner:
        text += f"\nUP主：{owner}"
    modules: List[Dict[str, Any]] = [
        _header("🎬 B站视频"),
        _section(text),
    ]
    if cover:
        modules.append(
            {
                "type": "image-group",
                "elements": [{"type": "image", "src": cover}],
            }
        )
    modules.append(_buttons(_link_button("在 B站打开", url)))
    return [_card("primary", modules)]


def delta_password_card(
    data: Any,
    entries: Sequence[Any],
    *,
    show_locations: bool = False,
) -> List[Dict[str, Any]]:
    lines: List[str] = []
    for entry in entries:
        line = f"**{getattr(entry, 'map_name', '')}**：`{getattr(entry, 'password', '')}`"
        location = str(getattr(entry, "location", "") or "")
        if show_locations and location:
            line += f"\n{location[:500]}"
        lines.append(line)
    modules: List[Dict[str, Any]] = [
        _header("🎯 三角洲行动 · 今日密码"),
        _context(f"日期：{getattr(data, 'date', '')}"),
    ]
    if getattr(data, "stale", False):
        modules.append(_context("今日数据源尚未更新，当前显示的是缓存数据。"))
    modules.append(_section("\n\n".join(lines) or "暂无数据"))
    modules.append(
        _context(
            f"更新时间：{getattr(data, 'updated_at', '')} · "
            f"来源：{getattr(data, 'source', '')}"
        )
    )
    modules.append(_context("第三方数据，仅供参考，最终以游戏内为准。"))
    return [_card("primary", modules)]


def admin_card(*, is_admin: bool, admins: Sequence[str]) -> List[Dict[str, Any]]:
    if not is_admin:
        return [
            _card(
                "warning",
                [
                    _header("🛠 管理菜单"),
                    _section("只有服务器主或管理员可以使用管理菜单。"),
                ],
            )
        ]
    admin_text = "、".join(admins[:10]) if admins else "服务器主自动拥有权限"
    modules = [
        _header("🛠 管理菜单"),
        _section(
            "**点歌管理**\n"
            "`清空队列` 清空待播歌曲\n"
            "`停止点歌` 停止播放并离开语音"
        ),
        _section(
            "**信息**\n"
            "`状态` 查看机器人、音乐和服务器状态\n"
            "`管理员列表` 查看当前管理员"
        ),
        _section(
            "**管理员管理**\n"
            "`添加管理员 @用户` 添加额外管理员\n"
            "`移除管理员 @用户` 移除额外管理员\n"
            "服务器主（总管理员）无法被移除"
        ),
        _context(f"管理员：{admin_text}"),
        _buttons(
            _button("清空队列", "admin:clear_queue", "secondary"),
            _button("停止点歌", "music:stop", "danger"),
            _button("机器人状态", "menu:status", "secondary"),
        ),
    ]
    return [_card("warning", modules)]


def status_card(
    *,
    bot_name: str,
    bot_id: str,
    online: Optional[bool],
    music_enabled: bool,
    current: Optional[Track],
    paused: bool,
    queue_len: int,
    guilds: Sequence[str],
    loop_mode: str,
) -> List[Dict[str, Any]]:
    online_label = "在线" if online is True else ("离线" if online is False else "未知")
    modules = [
        _header("🤖 机器人状态"),
        _section(f"**账号**：{bot_name or '未知'}（{bot_id or '?'}）"),
        _section(f"**连接**：{online_label}"),
        _section(
            f"**点歌系统**：{'开启' if music_enabled else '关闭'}\n"
            f"**当前歌曲**："
            + (
                f"{current.title} - {current.artist or '未知歌手'}"
                + ("（已暂停）" if paused else "")
                if current
                else "无"
            )
            + f"\n**待播**：{queue_len} 首 · 循环："
            + {"off": "关闭", "one": "单曲循环", "all": "列表循环"}.get(loop_mode, "关闭")
        ),
        _context("已加入服务器：" + ("、".join(guilds[:5]) if guilds else "无")),
        _buttons(
            _button("当前队列", "menu:queue"),
            _button("点歌帮助", "menu:help"),
            _button("管理菜单", "menu:admin", "secondary"),
        ),
    ]
    return [_card("info", modules)]


def music_help_text() -> str:
    return (
        "**点歌帮助**\n"
        "`点歌 歌名` 自动选可播放版本；`搜歌 歌名` 自己选版本\n"
        "`QQ点歌 歌名` / `网易点歌 歌名` 指定音源\n"
        "`队列` `切歌` `暂停` `继续` `停止` `音量 80` `循环`\n"
        "先进入语音频道，点歌时机器人会自动加入。"
    )
