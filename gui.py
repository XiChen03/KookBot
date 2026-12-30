"""Tkinter settings window and system tray for KookBot."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from tkinter import font as tkfont
from tkinter import messagebox, ttk
from typing import Any
import tkinter as tk

from app_config import (
    ENV_FILE,
    FIRST_RUN_FILE,
    GUI_MUTEX_NAME,
    GUI_SHOW_EVENT_NAME,
    LOG_DIR,
    REFRESH_REQUEST_FILE,
    RESOURCE_DIR,
    BASE_DIR,
    env_bool,
    env_int,
    env_str,
    update_env_file,
)
from app_logging import setup_logging, worker_log_path
from custom_commands import load_custom_commands, save_custom_commands
from game_schedule import (
    format_time,
    load_game_schedule,
    parse_time,
    save_game_schedule,
    schedule_entry_overlaps,
)
from kook_rest import GameInfo, KookREST, normalize_token
from music_login import LOGIN_SPECS, MusicLoginError, login_with_edge
from win_utils import (
    acquire_mutex,
    close_handle,
    consume_show_event,
    create_show_event,
    get_autostart_command,
    launch_command,
    release_mutex,
    remove_autostart,
    set_autostart_command,
    signal_show_event,
)
from worker_supervisor import WorkerSupervisor

logger = logging.getLogger("kook-game.gui")

APP_VERSION = "2.18.0"

BG = "#FFF4F9"
CARD = "#FFFFFF"
TEXT = "#3B2832"
MUTED = "#8B6F7C"
ACCENT = "#D94A84"
ACCENT_DARK = "#B83669"
GREEN = "#16A34A"
RED = "#DC2626"
ORANGE = "#D97706"
BORDER = "#F0D2E0"

SOURCE_LABELS = {
    "all": "聚合（QQ 音乐优先）",
    "qq": "QQ 音乐",
    "netease": "网易云音乐",
}
SOURCE_VALUES = {label: value for value, label in SOURCE_LABELS.items()}


def _icon_image():
    from PIL import Image

    candidates = [
        RESOURCE_DIR / "assets" / "kook.ico",
        BASE_DIR / "assets" / "kook.ico",
        BASE_DIR / "kook.ico",
    ]
    for candidate in candidates:
        if candidate.is_file():
            try:
                return Image.open(candidate).convert("RGBA")
            except Exception:
                continue
    image = Image.new("RGBA", (64, 64), (217, 74, 132, 255))
    return image


class KookBotSettingsApp:
    def __init__(self, root: tk.Tk, *, minimized: bool, show_event: int | None) -> None:
        self.root = root
        self.show_event = show_event
        self.supervisor = WorkerSupervisor()
        self.closing = False
        self.window_visible = False
        self.tray = None
        self._tray_thread = None
        self._last_status: dict | None = None
        self._minimized_start = minimized
        self._member_picker: tk.Toplevel | None = None
        self._member_list: list[dict] = []
        self._member_search_var: tk.StringVar | None = None
        self._member_guild_var: tk.StringVar | None = None
        self._member_status_var: tk.StringVar | None = None
        self._member_tree: ttk.Treeview | None = None
        self._music_login_dialog: tk.Toplevel | None = None
        self._music_login_stop: threading.Event | None = None
        self._music_login_kind = ""
        self._music_login_status_var: tk.StringVar | None = None

        self._init_fonts()
        self._init_vars()
        self._build_ui()
        self.root.update_idletasks()
        self._center_window()
        self._setup_window()
        self._start_tray()

        self.supervisor.start_worker()
        self.root.after(250, self._poll_show_event)
        self.root.after(1000, self._poll_status)
        self.root.after(1800, self._poll_logs)

        if minimized:
            self.root.withdraw()
            self.window_visible = False
            self.root.after(900, self._notify_started_hidden)
        else:
            self.root.deiconify()
            self.window_visible = True

    # --------------------------------------------------------------- settings

    def _init_vars(self) -> None:
        self.activity_enabled_var = tk.BooleanVar(
            value=env_bool("KOOK_ACTIVITY_ENABLED", True)
        )
        self.activity_interval_var = tk.StringVar(
            value=str(env_int("KOOK_ACTIVITY_INTERVAL", 600, 60, 86400))
        )
        self.music_enabled_var = tk.BooleanVar(value=env_bool("KOOK_MUSIC_ENABLED", True))
        current_source = env_str("KOOK_MUSIC_SOURCE", "all").lower()
        self.music_source_var = tk.StringVar(
            value=SOURCE_LABELS.get(current_source, SOURCE_LABELS["all"])
        )
        self.music_qq_status_var = tk.StringVar(
            value=(
                "QQ音乐：已登录"
                if env_str("KOOK_MUSIC_QQ_COOKIE").strip()
                else "QQ音乐：未登录"
            )
        )
        self.music_netease_status_var = tk.StringVar(
            value=(
                "网易云：已登录"
                if env_str("KOOK_MUSIC_NETEASE_COOKIE").strip()
                else "网易云：未登录"
            )
        )
        self.music_volume_var = tk.StringVar(
            value=str(env_int("KOOK_MUSIC_VOLUME", 60, 0, 100))
        )
        self.connection_mode_var = tk.StringVar(
            value=(env_str("KOOK_CONNECTION_MODE", "websocket") or "websocket").strip().lower()
        )
        self.webhook_verify_var = tk.StringVar(
            value=env_str("KOOK_WEBHOOK_VERIFY_TOKEN")
        )
        self.webhook_encrypt_var = tk.StringVar(
            value=env_str("KOOK_WEBHOOK_ENCRYPT_KEY")
        )
        self.webhook_port_var = tk.StringVar(
            value=str(env_int("KOOK_WEBHOOK_PORT", 5000, 1, 65535))
        )
        self.webhook_route_var = tk.StringVar(
            value=env_str("KOOK_WEBHOOK_ROUTE", "/khl-wh") or "/khl-wh"
        )
        self.webhook_public_var = tk.StringVar(
            value=env_str("KOOK_WEBHOOK_PUBLIC_URL")
        )
        self.music_idle_var = tk.StringVar(
            value=str(env_int("KOOK_MUSIC_IDLE_LEAVE", 360, 0, 3600))
        )
        self.music_max_queue_var = tk.StringVar(
            value=str(env_int("KOOK_MUSIC_MAX_QUEUE", 30, 1, 100))
        )
        self.bilibili_upload_var = tk.BooleanVar(
            value=env_bool("KOOK_BILIBILI_UPLOAD", False)
        )
        self._custom_commands: list[dict] = load_custom_commands()
        self.custom_command_var = tk.StringVar()
        self.custom_command_status_var = tk.StringVar(
            value="发送与“指令”完全相同的文字，机器人回复这里的内容。"
        )
        self.custom_reply_text: tk.Text | None = None
        self.custom_tree: ttk.Treeview | None = None
        self.admin_ids_var = tk.StringVar(value=env_str("KOOK_ADMIN_IDS"))
        self._admin_saved = self.admin_ids_var.get().strip()
        self.start_minimized_var = tk.BooleanVar(
            value=env_bool("GUI_START_MINIMIZED", True)
        )
        self.close_to_tray_var = tk.BooleanVar(
            value=env_bool("GUI_CLOSE_TO_TRAY", True)
        )
        self.autostart_var = tk.BooleanVar(value=bool(get_autostart_command()))
        self.bot_token_var = tk.StringVar()
        self.show_token_var = tk.BooleanVar(value=False)
        self.token_status_var = tk.StringVar()
        self.token_entries: list[ttk.Entry] = []
        self.friend_auto_accept_var = tk.BooleanVar(
            value=env_bool("KOOK_AUTO_ACCEPT_FRIENDS", False)
        )
        self.menu_title_var = tk.StringVar(
            value=env_str("KOOK_MENU_TITLE", "KookBot") or "KookBot"
        )
        self.default_game_label_var = tk.StringVar()
        self.game_search_var = tk.StringVar()
        self.game_search_result_var = tk.StringVar()
        self.game_search_status_var = tk.StringVar(
            value="输入游戏名搜索可显示的游戏。"
        )
        self.selected_game_var = tk.StringVar(value="未选择游戏")
        self.schedule_start_var = tk.StringVar(value="20:00")
        self.schedule_end_var = tk.StringVar(value="23:00")
        self.schedule_enabled_var = tk.BooleanVar(value=True)
        schedule_data = load_game_schedule()
        self._schedules: list[dict] = list(schedule_data.get("schedules") or [])
        self.schedule_fallback_var = tk.BooleanVar(
            value=bool(schedule_data.get("fallback", True))
        )
        self._selected_game: GameInfo | None = None
        self._game_results: dict[str, GameInfo] = {}
        self._games_cache: list[GameInfo] = []
        self._games_cache_at = 0.0
        self._game_search_busy = False
        self._refresh_token_status()
        self._refresh_default_game_label()

    def _init_fonts(self) -> None:
        self.font_title = tkfont.Font(family="Microsoft YaHei UI", size=20, weight="bold")
        self.font_h2 = tkfont.Font(family="Microsoft YaHei UI", size=12, weight="bold")
        self.font_ui = tkfont.Font(family="Microsoft YaHei UI", size=10)
        self.font_bold = tkfont.Font(family="Microsoft YaHei UI", size=10, weight="bold")
        self.font_small = tkfont.Font(family="Microsoft YaHei UI", size=9)
        self.font_tab = tkfont.Font(family="Microsoft YaHei UI", size=11)
        self.font_big = tkfont.Font(family="Microsoft YaHei UI", size=16, weight="bold")
        self.font_status = tkfont.Font(family="Microsoft YaHei UI", size=18, weight="bold")
        self.font_log = tkfont.Font(family="Consolas", size=9)

    # -------------------------------------------------------------------- UI

    def _build_ui(self) -> None:
        self.root.title("KookBot 控制台")
        self.root.configure(bg=BG)
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        client_w = max(860, min(1000, screen_w - 80))
        client_h = max(560, min(700, screen_h - 100))
        outer_w = client_w + 16
        outer_h = client_h + 39
        pos_x = max(0, (screen_w - outer_w) // 2)
        pos_y = max(0, (screen_h - outer_h) // 2)
        self.root.geometry(f"{client_w}x{client_h}+{pos_x}+{pos_y}")
        self.root.minsize(client_w, client_h)
        self._apply_style()
        self._set_window_icon()

        self.header = tk.Frame(self.root, bg=ACCENT, height=94)
        self.header.pack(fill="x")
        self.header.pack_propagate(False)
        self._build_header()

        self.footer = tk.Frame(self.root, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        self.footer.pack(side="bottom", fill="x")
        self._build_footer()

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=18, pady=(14, 10))

        self.overview_tab = tk.Frame(self.notebook, bg=BG)
        self.game_tab = tk.Frame(self.notebook, bg=BG)
        self.music_tab = tk.Frame(self.notebook, bg=BG)
        self.custom_tab = tk.Frame(self.notebook, bg=BG)
        self.system_tab = tk.Frame(self.notebook, bg=BG)
        self.connection_tab = tk.Frame(self.notebook, bg=BG)
        self.log_tab = tk.Frame(self.notebook, bg=BG)
        self.notebook.add(self.overview_tab, text="总览")
        self.notebook.add(self.game_tab, text="游戏")
        self.notebook.add(self.music_tab, text="点歌")
        self.notebook.add(self.custom_tab, text="自定义")
        self.notebook.add(self.system_tab, text="系统")
        self.notebook.add(self.connection_tab, text="连接")
        self.notebook.add(self.log_tab, text="日志")
        self.notebook.bind("<<NotebookTabChanged>>", lambda _e: self._poll_logs())

        self._build_overview()
        self._build_game()
        self._build_music()
        self._build_custom()
        self._build_system()
        self._build_connection()
        self._build_logs()
        initial_tab = env_str("GUI_INITIAL_TAB")
        if initial_tab:
            mapping = {
                "总览": self.overview_tab,
                "游戏": self.game_tab,
                "点歌": self.music_tab,
                "自定义": self.custom_tab,
                "系统": self.system_tab,
                "连接": self.connection_tab,
                "日志": self.log_tab,
            }
            if initial_tab in mapping:
                self.notebook.select(mapping[initial_tab])

    def _apply_style(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure(
            "TNotebook.Tab",
            padding=(25, 11),
            font=self.font_tab,
            background="#FBE2EE",
            foreground="#8A6275",
            borderwidth=0,
        )
        style.map(
            "TNotebook.Tab",
            padding=[("selected", (27, 12))],
            background=[("selected", CARD), ("active", "#F9EAF3")],
            foreground=[("selected", ACCENT), ("active", ACCENT_DARK)],
        )
        style.configure(
            "Accent.TButton",
            font=self.font_bold,
            foreground="#FFFFFF",
            background=ACCENT,
            borderwidth=0,
            padding=(18, 9),
        )
        style.map(
            "Accent.TButton",
            background=[("active", ACCENT_DARK), ("disabled", "#D8A8BF")],
            foreground=[("disabled", "#FFF3F8")],
        )
        style.configure(
            "Secondary.TButton",
            font=self.font_ui,
            foreground=TEXT,
            background="#FCEAF4",
            borderwidth=0,
            padding=(15, 9),
        )
        style.map("Secondary.TButton", background=[("active", "#F8D9E9")])
        style.configure(
            "Small.TButton",
            font=self.font_small,
            foreground=TEXT,
            background="#FCEAF4",
            borderwidth=0,
            padding=(9, 5),
        )
        style.map("Small.TButton", background=[("active", "#F8D9E9")])
        style.configure("TEntry", padding=7, fieldbackground="#FFFFFF")
        style.configure("TCombobox", padding=6)
        style.configure("TSpinbox", padding=5)
        style.configure("TCheckbutton", background=BG, foreground=TEXT, font=self.font_ui)
        style.configure(
            "Card.TCheckbutton",
            background=CARD,
            foreground=TEXT,
            font=self.font_ui,
        )
        style.configure("Card.TRadiobutton", background=CARD, foreground=TEXT, font=self.font_ui)
        style.configure(
            "Game.Treeview",
            font=self.font_small,
            rowheight=27,
            background="#FFFFFF",
            fieldbackground="#FFFFFF",
            foreground=TEXT,
            borderwidth=0,
        )
        style.map(
            "Game.Treeview",
            background=[("selected", ACCENT)],
            foreground=[("selected", "#FFFFFF")],
        )
        style.configure(
            "Game.Treeview.Heading",
            font=self.font_small,
            background="#FCE8F1",
            foreground=TEXT,
        )
        try:
            from PIL import Image, ImageDraw, ImageTk

            size = 18
            off = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            ImageDraw.Draw(off).ellipse(
                (4, 4, 13, 13), outline="#D5A5BB", width=1
            )
            on = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            ImageDraw.Draw(on).ellipse((4, 4, 13, 13), fill=ACCENT)
            self._check_indicator_images = (
                ImageTk.PhotoImage(off),
                ImageTk.PhotoImage(on),
            )
            style.element_create(
                "KookDot.Checkbutton.indicator",
                "image",
                self._check_indicator_images[0],
                ("selected", self._check_indicator_images[1]),
            )
            style.layout(
                "Card.TCheckbutton",
                [
                    (
                        "Checkbutton.padding",
                        {
                            "sticky": "nswe",
                            "children": [
                                (
                                    "KookDot.Checkbutton.indicator",
                                    {"side": "left", "sticky": ""},
                                ),
                                (
                                    "Checkbutton.focus",
                                    {
                                        "side": "left",
                                        "sticky": "w",
                                        "children": [
                                            (
                                                "Checkbutton.label",
                                                {"sticky": "nswe"},
                                            )
                                        ],
                                    },
                                ),
                            ],
                        },
                    )
                ],
            )
        except Exception:
            logger.debug("custom checkbox indicator failed", exc_info=True)

    def _center_window(self) -> None:
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        client_w = max(860, min(1000, screen_w - 80))
        client_h = max(560, min(700, screen_h - 100))
        outer_w = client_w + 16
        outer_h = client_h + 39
        pos_x = max(0, (screen_w - outer_w) // 2)
        pos_y = max(0, (screen_h - outer_h) // 2)
        self.root.geometry(f"{client_w}x{client_h}+{pos_x}+{pos_y}")
        logger.info(
            "GUI window screen=%sx%s client=%sx%s pos=+%s+%s",
            screen_w,
            screen_h,
            client_w,
            client_h,
            pos_x,
            pos_y,
        )

    def _set_window_icon(self) -> None:
        candidates = [
            RESOURCE_DIR / "assets" / "kook.ico",
            BASE_DIR / "assets" / "kook.ico",
        ]
        for candidate in candidates:
            if candidate.is_file():
                try:
                    self.root.iconbitmap(default=str(candidate))
                    return
                except tk.TclError:
                    pass

    def _build_header(self) -> None:
        try:
            from PIL import ImageTk

            image = _icon_image().resize((58, 58))
            self._header_icon = ImageTk.PhotoImage(image)
            tk.Label(self.header, image=self._header_icon, bg=ACCENT).pack(
                side="left", padx=(24, 12), pady=15
            )
        except Exception:
            logger.debug("header icon failed", exc_info=True)

        text_frame = tk.Frame(self.header, bg=ACCENT)
        text_frame.pack(side="left", pady=16)
        tk.Label(
            text_frame,
            text="KookBot 控制台",
            bg=ACCENT,
            fg="#FFFFFF",
            font=self.font_title,
        ).pack(anchor="w")
        tk.Label(
            text_frame,
            text="KOOK 状态 · 中文点歌 · 持久在线",
            bg=ACCENT,
            fg="#FFE3EF",
            font=self.font_small,
        ).pack(anchor="w", pady=(3, 0))

        self.header_status = tk.Label(
            self.header,
            text="● 启动中",
            bg=ACCENT,
            fg="#FFE3EF",
            font=self.font_bold,
        )
        self.header_status.pack(side="right", padx=26)

    def _build_footer(self) -> None:
        self.footer_label = tk.Label(
            self.footer,
            text="设置保存后会自动应用，无需手动重启机器人。",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
        )
        self.footer_label.pack(side="left", padx=20, pady=15)
        ttk.Button(
            self.footer,
            text="退出程序",
            style="Secondary.TButton",
            command=self.quit_app,
        ).pack(side="right", padx=(0, 20), pady=12)
        ttk.Button(
            self.footer,
            text="重启机器人",
            style="Secondary.TButton",
            command=self.restart_robot,
        ).pack(side="right", padx=(0, 8), pady=12)
        ttk.Button(
            self.footer,
            text="保存并应用",
            style="Accent.TButton",
            command=self.save_settings,
        ).pack(side="right", padx=(0, 8), pady=12)

    def _card(self, parent: tk.Widget) -> tk.Frame:
        frame = tk.Frame(
            parent,
            bg=CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        return frame

    def _build_overview(self) -> None:
        top = tk.Frame(self.overview_tab, bg=BG)
        top.pack(fill="both", expand=True, padx=4, pady=4)
        top.grid_columnconfigure(0, weight=1, uniform="overview")
        top.grid_columnconfigure(1, weight=1, uniform="overview")
        top.grid_rowconfigure(0, weight=1)
        top.grid_rowconfigure(1, weight=1)

        # Bot card
        card = self._card(top)
        card.grid(row=0, column=0, sticky="nsew", padx=(0, 9), pady=(0, 9))
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=20, pady=16)
        tk.Label(inner, text="机器人", bg=CARD, fg=MUTED, font=self.font_small).pack(anchor="w")
        self.ov_online = tk.Label(inner, text="● 等待启动", bg=CARD, fg=ORANGE, font=self.font_status)
        self.ov_online.pack(anchor="w", pady=(4, 2))
        self.ov_state = tk.Label(inner, text="后台进程启动中…", bg=CARD, fg=MUTED, font=self.font_ui)
        self.ov_state.pack(anchor="w")
        tk.Frame(inner, height=1, bg=BORDER).pack(fill="x", pady=10)
        self.ov_bot = tk.Label(inner, text="账号：—", bg=CARD, fg=TEXT, font=self.font_ui)
        self.ov_bot.pack(anchor="w", pady=2)
        self.ov_guilds = tk.Label(inner, text="服务器：—", bg=CARD, fg=TEXT, font=self.font_ui)
        self.ov_guilds.pack(anchor="w", pady=2)
        self.ov_admin = tk.Label(
            inner,
            text="管理员：—",
            bg=CARD,
            fg=TEXT,
            font=self.font_ui,
            wraplength=380,
            justify="left",
        )
        self.ov_admin.pack(anchor="w", pady=2)
        self.ov_friend_requests = tk.Label(
            inner,
            text="好友申请：—",
            bg=CARD,
            fg=TEXT,
            font=self.font_ui,
            wraplength=380,
            justify="left",
        )
        self.ov_friend_requests.pack(anchor="w", pady=2)

        # Game card
        card = self._card(top)
        card.grid(row=0, column=1, sticky="nsew", padx=(9, 0), pady=(0, 9))
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=20, pady=16)
        tk.Label(inner, text="游戏状态", bg=CARD, fg=MUTED, font=self.font_small).pack(anchor="w")
        self.ov_game = tk.Label(inner, text="七日世界", bg=CARD, fg=TEXT, font=self.font_big)
        self.ov_game.pack(anchor="w", pady=(6, 2))
        self.ov_game_id = tk.Label(inner, text="游戏 ID：—", bg=CARD, fg=MUTED, font=self.font_ui)
        self.ov_game_id.pack(anchor="w")
        tk.Frame(inner, height=1, bg=BORDER).pack(fill="x", pady=10)
        self.ov_game_enabled = tk.Label(
            inner,
            text="状态刷新：—",
            bg=CARD,
            fg=TEXT,
            font=self.font_ui,
            wraplength=380,
            justify="left",
        )
        self.ov_game_enabled.pack(anchor="w", pady=2)
        self.ov_last_refresh = tk.Label(inner, text="上次刷新：—", bg=CARD, fg=TEXT, font=self.font_ui)
        self.ov_last_refresh.pack(anchor="w", pady=2)

        # Music card
        card = self._card(top)
        card.grid(row=1, column=0, sticky="nsew", padx=(0, 9), pady=(9, 0))
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=20, pady=16)
        tk.Label(inner, text="点歌系统", bg=CARD, fg=MUTED, font=self.font_small).pack(anchor="w")
        self.ov_current = tk.Label(
            inner, text="当前歌曲：暂无", bg=CARD, fg=TEXT, font=self.font_ui, wraplength=380, justify="left"
        )
        self.ov_current.pack(anchor="w", pady=(7, 2))
        self.ov_queue = tk.Label(inner, text="待播：0 首 · 循环：单曲循环", bg=CARD, fg=TEXT, font=self.font_ui)
        self.ov_queue.pack(anchor="w", pady=2)
        self.ov_voice = tk.Label(inner, text="语音：未加入", bg=CARD, fg=TEXT, font=self.font_ui)
        self.ov_voice.pack(anchor="w", pady=2)
        self.ov_volume = tk.Label(inner, text="音量：60%", bg=CARD, fg=MUTED, font=self.font_ui)
        self.ov_volume.pack(anchor="w", pady=2)

        # Info card
        card = self._card(top)
        card.grid(row=1, column=1, sticky="nsew", padx=(9, 0), pady=(9, 0))
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=20, pady=16)
        tk.Label(inner, text="运行信息", bg=CARD, fg=MUTED, font=self.font_small).pack(anchor="w")
        self.ov_uptime = tk.Label(inner, text="后台运行：—", bg=CARD, fg=TEXT, font=self.font_ui)
        self.ov_uptime.pack(anchor="w", pady=(7, 2))
        self.ov_worker = tk.Label(inner, text="Worker：—", bg=CARD, fg=TEXT, font=self.font_ui)
        self.ov_worker.pack(anchor="w", pady=2)
        self.ov_error = tk.Label(
            inner, text="上次异常：无", bg=CARD, fg=TEXT, font=self.font_ui, wraplength=380, justify="left"
        )
        self.ov_error.pack(anchor="w", pady=2)
        self.ov_activity_error = tk.Label(
            inner, text="游戏刷新异常：无", bg=CARD, fg=TEXT, font=self.font_ui, wraplength=380, justify="left"
        )
        self.ov_activity_error.pack(anchor="w", pady=2)

        button_row = tk.Frame(self.overview_tab, bg=BG)
        button_row.pack(fill="x", padx=4, pady=(2, 2))
        ttk.Button(
            button_row,
            text="立即刷新游戏",
            style="Secondary.TButton",
            command=self.refresh_game,
        ).pack(side="left")
        ttk.Button(
            button_row,
            text="重启机器人",
            style="Secondary.TButton",
            command=self.restart_robot,
        ).pack(side="left", padx=8)
        ttk.Button(
            button_row,
            text="打开日志文件夹",
            style="Secondary.TButton",
            command=self.open_log_folder,
        ).pack(side="left")

    def _build_game(self) -> None:
        container = tk.Frame(self.game_tab, bg=BG)
        container.pack(fill="both", expand=True, padx=4, pady=4)
        container.grid_columnconfigure(0, weight=2, uniform="game")
        container.grid_columnconfigure(1, weight=3, uniform="game")
        container.grid_rowconfigure(0, weight=1)

        left = self._card(container)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 9))
        left_inner = tk.Frame(left, bg=CARD)
        left_inner.pack(fill="both", expand=True, padx=20, pady=12)
        tk.Label(left_inner, text="游戏状态", bg=CARD, fg=TEXT, font=self.font_h2).pack(anchor="w")
        tk.Label(
            left_inner,
            text="搜索 KOOK 游戏列表，确认可显示后选择版本。",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            wraplength=330,
            justify="left",
        ).pack(anchor="w", pady=(4, 10))
        ttk.Checkbutton(
            left_inner,
            text="启用游戏状态（关闭会清除“正在玩”动态）",
            variable=self.activity_enabled_var,
            style="Card.TCheckbutton",
        ).pack(anchor="w")

        row = tk.Frame(left_inner, bg=CARD)
        row.pack(fill="x", pady=(8, 0))
        tk.Label(row, text="刷新间隔", bg=CARD, fg=TEXT, font=self.font_ui, width=10, anchor="w").pack(side="left")
        ttk.Spinbox(
            row,
            from_=60,
            to=86400,
            increment=30,
            width=9,
            textvariable=self.activity_interval_var,
        ).pack(side="left")
        tk.Label(row, text="秒（建议 600）", bg=CARD, fg=MUTED, font=self.font_small).pack(side="left", padx=8)

        tk.Frame(left_inner, height=1, bg=BORDER).pack(fill="x", pady=10)
        tk.Label(
            left_inner,
            textvariable=self.default_game_label_var,
            bg=CARD,
            fg=TEXT,
            font=self.font_bold,
            wraplength=330,
            justify="left",
        ).pack(anchor="w", pady=(2, 8))

        tk.Label(left_inner, text="搜索游戏", bg=CARD, fg=TEXT, font=self.font_ui).pack(anchor="w")
        search_row = tk.Frame(left_inner, bg=CARD)
        search_row.pack(fill="x", pady=(4, 0))
        self.game_search_entry = ttk.Entry(search_row, textvariable=self.game_search_var)
        self.game_search_entry.pack(side="left", fill="x", expand=True)
        self.game_search_entry.bind("<Return>", lambda _event: self.search_games())
        self.game_search_button = ttk.Button(
            search_row,
            text="搜索游戏",
            style="Small.TButton",
            command=self.search_games,
        )
        self.game_search_button.pack(side="left", padx=(6, 0))

        self.game_search_status_label = tk.Label(
            left_inner,
            textvariable=self.game_search_status_var,
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            wraplength=330,
            justify="left",
        )
        self.game_search_status_label.pack(anchor="w", pady=(6, 4))
        self.game_results_combo = ttk.Combobox(
            left_inner,
            textvariable=self.game_search_result_var,
            state="disabled",
            width=36,
        )
        self.game_results_combo.pack(fill="x")
        self.game_results_combo.bind("<<ComboboxSelected>>", self._on_game_result_select)

        game_actions = tk.Frame(left_inner, bg=CARD)
        game_actions.pack(fill="x", pady=(8, 0))
        self.set_default_button = ttk.Button(
            game_actions,
            text="设为默认游戏",
            style="Small.TButton",
            command=self.set_default_game,
            state="disabled",
        )
        self.set_default_button.pack(side="left")
        self.add_schedule_button = ttk.Button(
            game_actions,
            text="加入定时计划",
            style="Small.TButton",
            command=self.add_schedule,
            state="disabled",
        )
        self.add_schedule_button.pack(side="left", padx=(6, 0))
        tk.Label(
            left_inner,
            textvariable=self.selected_game_var,
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            wraplength=330,
            justify="left",
        ).pack(anchor="w", pady=(8, 0))

        right = self._card(container)
        right.grid(row=0, column=1, sticky="nsew", padx=(9, 0))
        right_inner = tk.Frame(right, bg=CARD)
        right_inner.pack(fill="both", expand=True, padx=20, pady=18)
        tk.Label(right_inner, text="每日定时显示", bg=CARD, fg=TEXT, font=self.font_h2).pack(anchor="w")
        tk.Label(
            right_inner,
            text="在设定时间段内优先显示指定游戏（本机时间，支持跨午夜）；同一时间只能生效一条计划。",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            wraplength=500,
            justify="left",
        ).pack(anchor="w", pady=(4, 10))

        form = tk.Frame(right_inner, bg=CARD)
        form.pack(fill="x")
        tk.Label(form, text="每天", bg=CARD, fg=TEXT, font=self.font_ui).pack(side="left")
        ttk.Entry(form, textvariable=self.schedule_start_var, width=7).pack(side="left", padx=(6, 4))
        tk.Label(form, text="至", bg=CARD, fg=TEXT, font=self.font_ui).pack(side="left")
        ttk.Entry(form, textvariable=self.schedule_end_var, width=7).pack(side="left", padx=(4, 10))
        ttk.Checkbutton(
            form,
            text="启用",
            variable=self.schedule_enabled_var,
            style="Card.TCheckbutton",
            command=self._on_schedule_enabled_toggled,
        ).pack(side="left")
        tk.Label(form, text="（HH:MM）", bg=CARD, fg=MUTED, font=self.font_small).pack(side="left", padx=(8, 0))

        schedule_buttons = tk.Frame(right_inner, bg=CARD)
        schedule_buttons.pack(fill="x", pady=(8, 6))
        ttk.Button(
            schedule_buttons,
            text="添加新计划",
            style="Small.TButton",
            command=self.add_schedule,
        ).pack(side="left")
        ttk.Button(
            schedule_buttons,
            text="更新选中",
            style="Small.TButton",
            command=self.update_selected_schedule,
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            schedule_buttons,
            text="删除选中",
            style="Small.TButton",
            command=self.delete_selected_schedule,
        ).pack(side="left", padx=(6, 0))

        tree_frame = tk.Frame(right_inner, bg=CARD)
        tree_frame.pack(fill="both", expand=True)
        self.schedule_tree = ttk.Treeview(
            tree_frame,
            columns=("game", "start", "end", "enabled"),
            show="headings",
            height=6,
            selectmode="browse",
            style="Game.Treeview",
        )
        self.schedule_tree.heading("game", text="游戏")
        self.schedule_tree.heading("start", text="开始")
        self.schedule_tree.heading("end", text="结束")
        self.schedule_tree.heading("enabled", text="启用")
        self.schedule_tree.column("game", width=250, anchor="w", stretch=True)
        self.schedule_tree.column("start", width=60, anchor="center", stretch=False)
        self.schedule_tree.column("end", width=60, anchor="center", stretch=False)
        self.schedule_tree.column("enabled", width=56, anchor="center", stretch=False)
        self.schedule_tree.pack(side="left", fill="both", expand=True)
        tree_scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.schedule_tree.yview)
        tree_scroll.pack(side="right", fill="y")
        self.schedule_tree.configure(yscrollcommand=tree_scroll.set)
        self.schedule_tree.bind("<<TreeviewSelect>>", self._on_schedule_select)

        ttk.Checkbutton(
            right_inner,
            text="定时时段外继续显示默认游戏（取消则定时外不显示游戏）",
            variable=self.schedule_fallback_var,
            style="Card.TCheckbutton",
            command=self._on_fallback_changed,
        ).pack(anchor="w", pady=(8, 0))
        tk.Label(
            right_inner,
            text="时间段开始的那一分钟开始显示，到结束时间停止。可添加多个不重叠的计划。",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
        ).pack(anchor="w", pady=(4, 0))

        self._refresh_schedule_tree()
        self._update_selected_game_ui()

    # ------------------------------------------------------- game / schedule

    @staticmethod
    def _game_type_label(game_type: int) -> str:
        return {0: "游戏", 1: "VUP", 2: "进程"}.get(int(game_type or 0), "类型未知")

    def _game_display(self, game: GameInfo) -> str:
        return f"{game.name}  (ID {game.id} · {self._game_type_label(game.type)})"

    def _refresh_default_game_label(self) -> None:
        game_name = env_str("KOOK_GAME_NAME", "七日世界") or "七日世界"
        game_id = env_str("KOOK_GAME_ID")
        suffix = f"（ID {game_id}）" if game_id else "（ID 自动解析）"
        self.default_game_label_var.set(f"默认游戏：{game_name} {suffix}")

    def _update_selected_game_ui(self) -> None:
        game = self._selected_game
        if game is None:
            self.selected_game_var.set("未选择游戏")
            state = "disabled"
        else:
            self.selected_game_var.set(f"当前选择：{game.name}（ID {game.id}）")
            state = "normal"
        if hasattr(self, "set_default_button"):
            self.set_default_button.config(state=state)
            self.add_schedule_button.config(state=state)

    def _clear_schedule_selection(self) -> None:
        if not hasattr(self, "schedule_tree"):
            return
        selection = self.schedule_tree.selection()
        if selection:
            self.schedule_tree.selection_remove(*selection)

    def _set_selected_game(self, game: GameInfo | None) -> None:
        self._selected_game = game
        self._update_selected_game_ui()

    def search_games(self) -> None:
        if self._game_search_busy:
            return
        query = self.game_search_var.get().strip()
        if not query:
            self.game_search_status_var.set("请输入游戏名。")
            self.game_search_status_label.config(fg=ORANGE)
            return
        token = env_str("KOOK_BOT_TOKEN", "").strip()
        if not token:
            self.game_search_status_var.set("无法显示：没有配置 Bot Token，请选择其他游戏。")
            self.game_search_status_label.config(fg=RED)
            return
        self._game_search_busy = True
        self.game_search_button.config(state="disabled")
        self.game_search_status_var.set(f"正在搜索“{query}”…")
        self.game_search_status_label.config(fg=MUTED)
        threading.Thread(
            target=self._search_games_worker,
            args=(query, token),
            daemon=True,
            name="game-search",
        ).start()

    def _search_games_worker(self, query: str, token: str) -> None:
        error = ""
        matches: list[GameInfo] = []
        try:
            if not self._games_cache or time.time() - self._games_cache_at > 600:
                async def fetch():
                    async with KookREST(token) as rest:
                        return await rest.fetch_games()

                self._games_cache = asyncio.run(fetch())
                self._games_cache_at = time.time()
            games = list(self._games_cache)
            needle = query.casefold()
            matches = [game for game in games if needle in game.name.casefold()]
            matches.sort(
                key=lambda game: (
                    0 if game.name.casefold() == needle else 1 if game.name.casefold().startswith(needle) else 2,
                    game.name.casefold(),
                    game.id,
                )
            )
            matches = matches[:40]
        except Exception as exc:
            logger.exception("game search failed")
            error = str(exc) or exc.__class__.__name__
        try:
            self.root.after(0, self._apply_game_search_results, query, matches, error)
        except tk.TclError:
            pass

    def _apply_game_search_results(
        self, query: str, matches: list[GameInfo], error: str
    ) -> None:
        if self.closing:
            return
        self._game_search_busy = False
        self.game_search_button.config(state="normal")
        self._game_results = {}
        self.game_search_result_var.set("")
        self._selected_game = None
        self._clear_schedule_selection()
        if error:
            self.game_search_status_var.set(
                f"无法显示：请选择其他游戏（搜索失败：{error}）"
            )
            self.game_search_status_label.config(fg=RED)
            self.game_results_combo.config(values=[], state="disabled")
            self._update_selected_game_ui()
            return
        if not matches:
            self.game_search_status_var.set(
                f"无法显示：请选择其他游戏（没有找到“{query}”）"
            )
            self.game_search_status_label.config(fg=RED)
            self.game_results_combo.config(values=[], state="disabled")
            self._update_selected_game_ui()
            return
        self.game_search_status_var.set(
            f"可以显示：找到 {len(matches)} 个选项，请选择下面的版本。"
        )
        self.game_search_status_label.config(fg=GREEN)
        self._game_results = {self._game_display(game): game for game in matches}
        self.game_results_combo.config(
            values=list(self._game_results),
            state="readonly",
        )
        first_label = next(iter(self._game_results))
        self.game_search_result_var.set(first_label)
        self._selected_game = self._game_results[first_label]
        self._update_selected_game_ui()

    def _on_game_result_select(self, _event: object = None) -> None:
        label = self.game_search_result_var.get()
        game = self._game_results.get(label)
        if game is None:
            return
        self._selected_game = game
        self._clear_schedule_selection()
        self._update_selected_game_ui()

    def set_default_game(self) -> None:
        game = self._selected_game
        if game is None:
            messagebox.showinfo("KookBot", "请先搜索并选择一个游戏。", parent=self.root)
            return
        try:
            update_env_file(
                {
                    "KOOK_GAME_ID": str(game.id),
                    "KOOK_GAME_NAME": game.name,
                }
            )
        except OSError as exc:
            messagebox.showerror("KookBot", f"保存默认游戏失败：{exc}", parent=self.root)
            return
        self._refresh_default_game_label()
        self.set_footer(f"默认游戏已改为 {game.name}，后台会自动生效。")

    def _schedule_from_form(self, *, exclude_index: int | None = None) -> dict | None:
        game = self._selected_game
        if game is None:
            messagebox.showinfo(
                "KookBot", "请先搜索并选择要定时的游戏。", parent=self.root
            )
            return None
        try:
            start = parse_time(self.schedule_start_var.get())
            end = parse_time(self.schedule_end_var.get())
        except ValueError as exc:
            messagebox.showerror(
                "KookBot", f"时间格式不正确：{exc}。请使用 24 小时制 HH:MM。", parent=self.root
            )
            return None
        if start == end:
            messagebox.showerror(
                "KookBot", "开始时间和结束时间不能相同。", parent=self.root
            )
            return None
        entry = {
            "game_id": int(game.id),
            "game_name": game.name,
            "start": format_time(start),
            "end": format_time(end),
            "enabled": bool(self.schedule_enabled_var.get()),
        }
        conflict = schedule_entry_overlaps(
            entry, self._schedules, exclude_index=exclude_index
        )
        if conflict is not None:
            other = self._schedules[conflict]
            messagebox.showerror(
                "KookBot",
                f"时间与「{other.get('game_name')} {other.get('start')}-{other.get('end')}」重叠，请调整。",
                parent=self.root,
            )
            return None
        return entry

    def _persist_schedule(self, footer: str = "") -> bool:
        data = {
            "version": 1,
            "fallback": bool(self.schedule_fallback_var.get()),
            "schedules": self._schedules,
        }
        try:
            save_game_schedule(data)
        except OSError as exc:
            messagebox.showerror("KookBot", f"保存定时计划失败：{exc}", parent=self.root)
            return False
        if footer:
            self.set_footer(footer)
        try:
            REFRESH_REQUEST_FILE.write_text(str(time.time()), encoding="utf-8")
        except OSError:
            pass
        return True

    def _on_fallback_changed(self) -> None:
        self._persist_schedule("定时外显示默认游戏的设置已保存。")

    def _on_schedule_enabled_toggled(self) -> None:
        selection = self.schedule_tree.selection()
        if not selection:
            return
        try:
            index = int(selection[0])
        except ValueError:
            return
        if not (0 <= index < len(self._schedules)):
            return
        entry = self._schedules[index]
        desired = bool(self.schedule_enabled_var.get())
        if bool(entry.get("enabled", True)) == desired:
            return
        previous = entry.get("enabled", True)
        entry["enabled"] = desired
        footer = (
            "已启用选中计划，后台会立即切换。"
            if desired
            else "已停用选中计划，后台会立即切换。"
        )
        if not self._persist_schedule(footer):
            entry["enabled"] = previous
            self.schedule_enabled_var.set(bool(previous))
            return
        self._refresh_schedule_tree(select_index=index)

    def _refresh_schedule_tree(self, *, select_index: int | None = None) -> None:
        for item in self.schedule_tree.get_children():
            self.schedule_tree.delete(item)
        for index, entry in enumerate(self._schedules):
            self.schedule_tree.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    entry.get("game_name", ""),
                    entry.get("start", ""),
                    entry.get("end", ""),
                    "是" if entry.get("enabled", True) else "否",
                ),
                tags=("disabled",) if not entry.get("enabled", True) else (),
            )
        self.schedule_tree.tag_configure("disabled", foreground=MUTED)
        if select_index is not None and 0 <= select_index < len(self._schedules):
            iid = str(select_index)
            self.schedule_tree.selection_set(iid)
            self.schedule_tree.focus(iid)
            self.schedule_tree.see(iid)

    def _on_schedule_select(self, _event: object = None) -> None:
        selection = self.schedule_tree.selection()
        if not selection:
            return
        try:
            index = int(selection[0])
            entry = self._schedules[index]
        except (ValueError, IndexError):
            return
        self.schedule_start_var.set(str(entry.get("start") or ""))
        self.schedule_end_var.set(str(entry.get("end") or ""))
        self.schedule_enabled_var.set(bool(entry.get("enabled", True)))
        try:
            game = GameInfo(
                id=int(entry.get("game_id")),
                name=str(entry.get("game_name") or ""),
                type=0,
            )
        except (TypeError, ValueError):
            game = None
        self._selected_game = game
        self.game_search_result_var.set("")
        if game is not None:
            self.game_search_var.set(game.name)
            self.game_search_status_var.set(
                f"可以显示：已选择计划中的 {game.name}（ID {game.id}）。"
            )
            self.game_search_status_label.config(fg=GREEN)
        self._update_selected_game_ui()
        self.set_footer("已载入选中计划；改时间后点「更新选中」，启用复选框会立即生效。")

    def add_schedule(self) -> None:
        entry = self._schedule_from_form()
        if entry is None:
            return
        self._schedules.append(entry)
        if not self._persist_schedule("定时计划已保存，后台会在 1 秒内切换。"):
            self._schedules.pop()
            return
        self._refresh_schedule_tree(select_index=len(self._schedules) - 1)

    def update_selected_schedule(self) -> None:
        selection = self.schedule_tree.selection()
        if not selection:
            messagebox.showinfo("KookBot", "请先在下方列表选中要更新的计划。", parent=self.root)
            return
        try:
            index = int(selection[0])
        except ValueError:
            return
        entry = self._schedule_from_form(exclude_index=index)
        if entry is None:
            return
        if not (0 <= index < len(self._schedules)):
            return
        previous = self._schedules[index]
        self._schedules[index] = entry
        if not self._persist_schedule("定时计划已更新，后台会在 1 秒内切换。"):
            self._schedules[index] = previous
            return
        self._refresh_schedule_tree(select_index=index)

    def delete_selected_schedule(self) -> None:
        selection = self.schedule_tree.selection()
        if not selection:
            messagebox.showinfo("KookBot", "请先在下方列表选中要删除的计划。", parent=self.root)
            return
        try:
            index = int(selection[0])
        except ValueError:
            return
        if not (0 <= index < len(self._schedules)):
            return
        removed = self._schedules.pop(index)
        if not self._persist_schedule("定时计划已删除，后台会在 1 秒内切换。"):
            self._schedules.insert(index, removed)
            return
        self._refresh_schedule_tree()

    def _build_music(self) -> None:
        card = self._card(self.music_tab)
        card.pack(fill="x", padx=4, pady=4)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=22, pady=20)
        tk.Label(inner, text="语音点歌系统", bg=CARD, fg=TEXT, font=self.font_h2).pack(anchor="w")
        tk.Label(
            inner,
            text="进入语音频道后，在文字频道发送中文指令即可点歌。QQ 音乐与网易云都会自动尝试。",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
        ).pack(anchor="w", pady=(4, 14))
        ttk.Checkbutton(
            inner,
            text="启用点歌系统",
            variable=self.music_enabled_var,
            style="Card.TCheckbutton",
        ).pack(anchor="w")
        ttk.Checkbutton(
            inner,
            text="B站视频自动转存到 KOOK（关闭 = 只发 B站链接，由用户打开播放/下载）",
            variable=self.bilibili_upload_var,
            style="Card.TCheckbutton",
        ).pack(anchor="w", pady=(6, 0))

        settings_row = tk.Frame(inner, bg=CARD)
        settings_row.pack(fill="x", pady=(10, 0))
        grid = tk.Frame(settings_row, bg=CARD)
        grid.pack(side="left", anchor="n")
        grid.grid_columnconfigure(1, weight=1)
        account = tk.Frame(settings_row, bg=CARD)
        account.pack(side="left", fill="x", expand=True, padx=(36, 0))
        tk.Label(
            account, text="音乐账号", bg=CARD, fg=TEXT, font=self.font_h2
        ).pack(anchor="w")
        tk.Label(
            account,
            text="扫码登录后自动保存 Cookie，机器人重启后使用登录权益。",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
        ).pack(anchor="w", pady=(4, 8))
        login_buttons = tk.Frame(account, bg=CARD)
        login_buttons.pack(anchor="w")
        ttk.Button(
            login_buttons,
            text="QQ音乐扫码登录",
            style="Small.TButton",
            command=lambda: self.open_music_login("qq"),
        ).pack(side="left")
        ttk.Button(
            login_buttons,
            text="网易云扫码登录",
            style="Small.TButton",
            command=lambda: self.open_music_login("netease"),
        ).pack(side="left", padx=(8, 0))
        tk.Label(
            account,
            textvariable=self.music_qq_status_var,
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
        ).pack(anchor="w", pady=(8, 0))
        tk.Label(
            account,
            textvariable=self.music_netease_status_var,
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
        ).pack(anchor="w")
        tk.Label(
            account,
            text="点击后打开 Edge 官方登录页：在浏览器点击登录，用手机 App 扫码；成功后自动保存并重启机器人。",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            wraplength=420,
            justify="left",
        ).pack(anchor="w", pady=(8, 0))

        def add_row(row: int, label: str, widget: tk.Widget) -> None:
            tk.Label(grid, text=label, bg=CARD, fg=TEXT, font=self.font_ui, anchor="w").grid(
                row=row, column=0, sticky="w", pady=7
            )
            widget.grid(row=row, column=1, sticky="w", pady=7)

        add_row(
            0,
            "默认音源",
            ttk.Combobox(
                grid,
                textvariable=self.music_source_var,
                values=list(SOURCE_LABELS.values()),
                state="readonly",
                width=22,
            ),
        )
        add_row(
            1,
            "音量（0-100）",
            ttk.Spinbox(grid, from_=0, to=100, increment=5, width=8, textvariable=self.music_volume_var),
        )
        add_row(
            2,
            "独自在语音频道多久后退出（秒，0=永不）",
            ttk.Spinbox(grid, from_=0, to=3600, increment=30, width=8, textvariable=self.music_idle_var),
        )
        add_row(
            3,
            "最大待播数量",
            ttk.Spinbox(grid, from_=1, to=100, increment=1, width=8, textvariable=self.music_max_queue_var),
        )

        tk.Label(
            inner,
            text="常用指令：点歌 歌名 ｜ QQ点歌 歌名 ｜ 网易点歌 歌名 ｜ 搜歌 歌名 ｜ 队列 ｜ 切歌 ｜ 暂停 ｜ 继续 ｜ 停止",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            wraplength=840,
            justify="left",
        ).pack(anchor="w", pady=(16, 0))
        tk.Label(
            inner,
            text="会员/无版权歌曲：未登录时 QQ 音乐的部分歌曲需要会员；系统会自动尝试其他音源，也可用「搜歌」手动选择版本。",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            wraplength=840,
            justify="left",
        ).pack(anchor="w", pady=(6, 0))

    def _refresh_token_status(self) -> None:
        token = env_str("KOOK_BOT_TOKEN", "").strip()
        self.token_status_var.set(
            "当前 Token：已保存（隐藏）" if token else "当前 Token：未设置"
        )

    def _toggle_token_visibility(self) -> None:
        for entry in self.token_entries:
            try:
                entry.config(show="" if self.show_token_var.get() else "*")
            except tk.TclError:
                pass

    def _load_current_token(self) -> None:
        token = env_str("KOOK_BOT_TOKEN", "").strip()
        if not token:
            messagebox.showinfo(
                "KookBot",
                "当前没有保存 Token。请从 KOOK 开发者后台复制后填入。",
                parent=self.root,
            )
            return
        self.bot_token_var.set(token)
        self.set_footer("已读取当前 Token 到输入框；勾选「显示」可查看，注意不要外传。")

    def _clear_saved_token(self) -> None:
        if not env_str("KOOK_BOT_TOKEN", "").strip():
            messagebox.showinfo("KookBot", "当前没有保存 Token。", parent=self.root)
            return
        if not messagebox.askyesno(
            "清除 Token",
            "确定要清空已保存的 Token 吗？\n清空后机器人将无法上线，需要重新填写。",
            parent=self.root,
        ):
            return
        try:
            update_env_file({"KOOK_BOT_TOKEN": ""})
        except OSError as exc:
            messagebox.showerror("KookBot", f"清除 Token 失败：{exc}", parent=self.root)
            return
        self.bot_token_var.set("")
        self._refresh_token_status()
        self.supervisor.request_restart()
        self.set_footer("Token 已清空，正在重启机器人…")

    def open_member_picker(self) -> None:
        if self._member_picker is not None and self._member_picker.winfo_exists():
            self._member_picker.lift()
            return
        token = env_str("KOOK_BOT_TOKEN", "").strip()
        if not token:
            messagebox.showinfo(
                "KookBot", "请先在系统页填写并保存 Bot Token。", parent=self.root
            )
            return
        top = tk.Toplevel(self.root)
        top.title("选择管理员")
        top.configure(bg=BG)
        top.transient(self.root)
        top.minsize(660, 420)
        width, height = 760, 480
        x = self.root.winfo_rootx() + max(
            0, (self.root.winfo_width() - width) // 2
        )
        y = self.root.winfo_rooty() + max(
            0, (self.root.winfo_height() - height) // 2
        )
        top.geometry(f"{width}x{height}+{x}+{y}")
        top.protocol("WM_DELETE_WINDOW", self._close_member_picker)
        self._member_picker = top
        self._member_list = []

        tk.Label(
            top,
            text="选择管理员",
            bg=BG,
            fg=TEXT,
            font=self.font_h2,
        ).pack(anchor="w", padx=16, pady=(14, 2))
        tk.Label(
            top,
            text="只列出机器人所在服务器里的非机器人成员；对方没加入服务器时不会出现。",
            bg=BG,
            fg=MUTED,
            font=self.font_small,
        ).pack(anchor="w", padx=16, pady=(0, 8))

        server_row = tk.Frame(top, bg=BG)
        server_row.pack(fill="x", padx=16, pady=(0, 8))
        tk.Label(
            server_row, text="服务器", bg=BG, fg=TEXT, font=self.font_ui
        ).pack(side="left")
        self._member_guild_var = tk.StringVar(value="")
        self._member_guild_combo = ttk.Combobox(
            server_row,
            textvariable=self._member_guild_var,
            values=["全部服务器"],
            state="readonly",
            width=24,
        )
        self._member_guild_combo.pack(side="left", padx=(8, 0))
        self._member_guild_combo.bind(
            "<<ComboboxSelected>>", lambda _event: self._refresh_member_tree()
        )

        search_row = tk.Frame(top, bg=BG)
        search_row.pack(fill="x", padx=16)
        tk.Label(
            search_row, text="搜索", bg=BG, fg=TEXT, font=self.font_ui
        ).pack(side="left")
        self._member_search_var = tk.StringVar()
        self._member_search_var.trace_add(
            "write", lambda *_args: self._refresh_member_tree()
        )
        ttk.Entry(
            search_row, textvariable=self._member_search_var
        ).pack(side="left", fill="x", expand=True, padx=(8, 8))
        ttk.Button(
            search_row,
            text="刷新",
            style="Small.TButton",
            command=lambda: self._start_member_fetch(token),
        ).pack(side="left")

        self._member_status_var = tk.StringVar(value="正在读取服务器成员…")
        tk.Label(
            top,
            textvariable=self._member_status_var,
            bg=BG,
            fg=MUTED,
            font=self.font_small,
        ).pack(anchor="w", padx=16, pady=(8, 4))

        tree_frame = tk.Frame(top, bg=BG)
        tree_frame.pack(fill="both", expand=True, padx=16, pady=4)
        self._member_tree = ttk.Treeview(
            tree_frame,
            columns=("nickname", "account", "user_id", "guild", "note"),
            show="headings",
            height=13,
            selectmode="extended",
            style="Game.Treeview",
        )
        for column, title, width in (
            ("nickname", "昵称", 140),
            ("account", "用户名#编号", 150),
            ("user_id", "用户 ID", 110),
            ("guild", "服务器", 150),
            ("note", "备注", 170),
        ):
            self._member_tree.heading(column, text=title)
            self._member_tree.column(column, width=width, anchor="w", stretch=True)
        self._member_tree.pack(side="left", fill="both", expand=True)
        member_scroll = ttk.Scrollbar(
            tree_frame, orient="vertical", command=self._member_tree.yview
        )
        member_scroll.pack(side="right", fill="y")
        self._member_tree.configure(yscrollcommand=member_scroll.set)
        self._member_tree.bind("<Double-1>", self._on_member_double_click)

        button_row = tk.Frame(top, bg=BG)
        button_row.pack(fill="x", padx=16, pady=(8, 14))
        ttk.Button(
            button_row,
            text="取消",
            style="Secondary.TButton",
            command=self._close_member_picker,
        ).pack(side="right")
        ttk.Button(
            button_row,
            text="添加选中",
            style="Accent.TButton",
            command=self._add_selected_members,
        ).pack(side="right", padx=(0, 8))

        top.grab_set()
        self._start_member_fetch(token)

    def _start_member_fetch(self, token: str) -> None:
        if self._member_status_var is not None:
            self._member_status_var.set("正在读取服务器成员…")
        threading.Thread(
            target=self._fetch_member_worker,
            args=(token,),
            daemon=True,
            name="member-list",
        ).start()

    def _fetch_member_worker(self, token: str) -> None:
        members: list[dict] = []
        error = ""
        try:
            async def fetch():
                async with KookREST(token) as rest:
                    guilds = await rest.fetch_guilds()
                    result: list[dict] = []
                    seen: set[str] = set()
                    for guild in guilds:
                        guild_id = str(guild.get("id") or "")
                        guild_name = str(guild.get("name") or guild_id)
                        owner = str(
                            guild.get("master_id") or guild.get("user_id") or ""
                        )
                        for member in await rest.fetch_guild_members(guild_id):
                            if member.bot or member.id in seen:
                                continue
                            seen.add(member.id)
                            result.append(
                                {
                                    "id": member.id,
                                    "nickname": member.display_name,
                                    "username": member.username,
                                    "identify_num": member.identify_num,
                                    "guild": guild_name,
                                    "owner": member.id == owner,
                                }
                            )
                    return result

            members = asyncio.run(fetch())
        except Exception as exc:
            logger.exception("fetch guild members failed")
            error = str(exc) or exc.__class__.__name__
        try:
            self.root.after(0, self._apply_member_list, members, error)
        except tk.TclError:
            pass

    def _apply_member_list(self, members: list[dict], error: str) -> None:
        if self._member_picker is None or not self._member_picker.winfo_exists():
            return
        if error:
            if self._member_status_var is not None:
                self._member_status_var.set(f"读取失败：{error}")
            return
        self._member_list = members
        guild_names: list[str] = []
        for member in members:
            name = str(member.get("guild") or "")
            if name and name not in guild_names:
                guild_names.append(name)
        values = ["全部服务器"] + guild_names
        if hasattr(self, "_member_guild_combo"):
            self._member_guild_combo.config(values=values)
        if self._member_guild_var is not None:
            if self._member_guild_var.get() not in values:
                self._member_guild_var.set(guild_names[0] if guild_names else "全部服务器")
        self._refresh_member_tree()

    def _refresh_member_tree(self) -> None:
        if self._member_tree is None or not self._member_tree.winfo_exists():
            return
        query = (self._member_search_var.get() if self._member_search_var else "").strip().casefold()
        guild_filter = (
            self._member_guild_var.get() if self._member_guild_var else ""
        )
        admin_ids = {
            item.strip()
            for item in self.admin_ids_var.get().split(",")
            if item.strip()
        }
        for item in self._member_tree.get_children():
            self._member_tree.delete(item)
        shown = 0
        for index, member in enumerate(self._member_list):
            guild_name = str(member.get("guild") or "")
            if (
                guild_filter
                and guild_filter != "全部服务器"
                and guild_name != guild_filter
            ):
                continue
            haystack = " ".join(
                str(member.get(key) or "")
                for key in ("nickname", "username", "identify_num", "id", "guild")
            ).casefold()
            if query and query not in haystack:
                continue
            note = ""
            if member.get("owner"):
                note = "服务器主（已自动管理员）"
            elif str(member.get("id")) in admin_ids:
                note = "已在额外管理员"
            account = str(member.get("username") or "")
            if member.get("identify_num"):
                account += f"#{member.get('identify_num')}"
            self._member_tree.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    member.get("nickname") or "未命名",
                    account,
                    member.get("id") or "",
                    member.get("guild") or "",
                    note,
                ),
            )
            shown += 1
        if self._member_status_var is not None:
            if not self._member_list:
                self._member_status_var.set(
                    "当前没有可选成员；服务器只有机器人，或对方还没加入服务器。"
                )
            elif query and shown == 0:
                self._member_status_var.set("没有匹配的成员。")
            else:
                self._member_status_var.set(
                    f"共 {len(self._member_list)} 位成员，当前显示 {shown} 位；双击或选中后点「添加选中」。"
                )

    def _add_selected_members(self) -> None:
        if self._member_tree is None:
            return
        selection = self._member_tree.selection()
        if not selection:
            messagebox.showinfo("KookBot", "请先选择一个成员。", parent=self.root)
            return
        current = [
            item.strip()
            for item in self.admin_ids_var.get().split(",")
            if item.strip()
        ]
        added: list[str] = []
        for iid in selection:
            try:
                member = self._member_list[int(iid)]
            except (ValueError, IndexError):
                continue
            user_id = str(member.get("id") or "")
            if user_id and user_id not in current:
                current.append(user_id)
                added.append(user_id)
        if not added:
            messagebox.showinfo(
                "KookBot", "选中的用户已经在额外管理员列表里。", parent=self.root
            )
            return
        self.admin_ids_var.set(", ".join(current))
        self.set_footer("已填入管理员 ID，请点「保存并应用」生效。")
        self._close_member_picker()

    def _on_member_double_click(self, event: tk.Event) -> None:
        if self._member_tree is None:
            return
        iid = self._member_tree.identify_row(event.y)
        if not iid:
            return
        self._member_tree.selection_set(iid)
        self._add_selected_members()

    def _close_member_picker(self) -> None:
        top = self._member_picker
        self._member_picker = None
        self._member_tree = None
        self._member_search_var = None
        self._member_guild_var = None
        self._member_status_var = None
        if top is not None:
            try:
                top.grab_release()
            except tk.TclError:
                pass
            try:
                top.destroy()
            except tk.TclError:
                pass

    def open_music_login(self, kind: str) -> None:
        if kind not in LOGIN_SPECS:
            return
        if self._music_login_dialog is not None and self._music_login_dialog.winfo_exists():
            self._music_login_dialog.lift()
            return
        spec = LOGIN_SPECS[kind]
        top = tk.Toplevel(self.root)
        top.title(f"{spec['label']}扫码登录")
        top.configure(bg=BG)
        top.transient(self.root)
        top.minsize(500, 190)
        width, height = 540, 220
        x = self.root.winfo_rootx() + max(
            0, (self.root.winfo_width() - width) // 2
        )
        y = self.root.winfo_rooty() + max(
            0, (self.root.winfo_height() - height) // 2
        )
        top.geometry(f"{width}x{height}+{x}+{y}")
        top.protocol("WM_DELETE_WINDOW", self._close_music_login)
        self._music_login_dialog = top
        self._music_login_kind = kind
        self._music_login_stop = threading.Event()
        self._music_login_status_var = tk.StringVar(
            value=f"正在打开 {spec['label']} 登录页…"
        )
        tk.Label(
            top,
            text=f"{spec['label']}扫码登录",
            bg=BG,
            fg=TEXT,
            font=self.font_h2,
        ).pack(anchor="w", padx=18, pady=(16, 4))
        tk.Label(
            top,
            text="已打开 Edge 官方登录页。在浏览器里点击登录，用手机 App 扫码；成功后会自动保存 Cookie 并重启机器人。",
            bg=BG,
            fg=MUTED,
            font=self.font_small,
            wraplength=500,
            justify="left",
        ).pack(anchor="w", padx=18)
        tk.Label(
            top,
            textvariable=self._music_login_status_var,
            bg=BG,
            fg=ACCENT,
            font=self.font_ui,
            wraplength=500,
            justify="left",
        ).pack(anchor="w", padx=18, pady=(14, 0))
        ttk.Button(
            top,
            text="取消登录",
            style="Secondary.TButton",
            command=self._close_music_login,
        ).pack(side="right", padx=18, pady=(14, 0))
        stop = self._music_login_stop
        top.grab_set()
        threading.Thread(
            target=self._music_login_worker,
            args=(kind, stop),
            daemon=True,
            name="music-login",
        ).start()

    def _post_music_login_status(self, text: str) -> None:
        try:
            self.root.after(0, self._set_music_login_status, text)
        except tk.TclError:
            pass

    def _set_music_login_status(self, text: str) -> None:
        if (
            self._music_login_dialog is not None
            and self._music_login_dialog.winfo_exists()
            and self._music_login_status_var is not None
        ):
            self._music_login_status_var.set(text)

    def _music_login_worker(self, kind: str, stop: threading.Event) -> None:
        try:
            result = asyncio.run(
                login_with_edge(
                    kind,
                    stop_event=stop,
                    status=self._post_music_login_status,
                )
            )
        except MusicLoginError as exc:
            self.root.after(0, self._music_login_failed, str(exc))
        except Exception as exc:
            logger.exception("music login failed")
            self.root.after(0, self._music_login_failed, str(exc))
        else:
            self.root.after(0, self._music_login_success, kind, result)

    def _music_login_success(self, kind: str, result: object) -> None:
        updates = {}
        if kind == "qq":
            updates["KOOK_MUSIC_QQ_COOKIE"] = result.cookie
            if getattr(result, "uin", ""):
                updates["KOOK_MUSIC_QQ_UIN"] = result.uin
        else:
            updates["KOOK_MUSIC_NETEASE_COOKIE"] = result.cookie
        try:
            update_env_file(updates)
        except OSError as exc:
            self._music_login_failed(f"保存 Cookie 失败：{exc}")
            return
        if kind == "qq" and self.music_qq_status_var is not None:
            self.music_qq_status_var.set("QQ音乐：已登录")
        elif kind == "netease" and self.music_netease_status_var is not None:
            self.music_netease_status_var.set("网易云：已登录")
        self._close_music_login()
        label = LOGIN_SPECS[kind]["label"]
        messagebox.showinfo(
            "KookBot",
            f"{label} 登录成功，Cookie 已保存；正在重启机器人。",
            parent=self.root,
        )
        self.set_footer(f"{label} 登录成功，正在重启机器人…")
        self.supervisor.request_restart()

    def _music_login_failed(self, message: str) -> None:
        if (
            self._music_login_dialog is not None
            and self._music_login_dialog.winfo_exists()
            and self._music_login_status_var is not None
        ):
            self._music_login_status_var.set(f"登录失败：{message}")

    def _close_music_login(self) -> None:
        stop = self._music_login_stop
        if stop is not None:
            stop.set()
        top = self._music_login_dialog
        self._music_login_dialog = None
        self._music_login_stop = None
        self._music_login_status_var = None
        if top is not None:
            try:
                top.grab_release()
            except tk.TclError:
                pass
            try:
                top.destroy()
            except tk.TclError:
                pass

    def _build_custom(self) -> None:
        card = self._card(self.custom_tab)
        card.pack(fill="both", expand=True, padx=4, pady=4)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=22, pady=14)
        tk.Label(
            inner,
            text="自定义指令",
            bg=CARD,
            fg=TEXT,
            font=self.font_h2,
        ).pack(anchor="w")
        tk.Label(
            inner,
            text=(
                "发送与“指令”完全相同的文字，机器人就回复“回复内容”。"
                "每条指令只能保存一个回复，可以无限添加。内置指令优先。"
            ),
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            wraplength=820,
            justify="left",
        ).pack(anchor="w", fill="x", pady=(4, 12))
        body = tk.Frame(inner, bg=CARD)
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=1)
        left = tk.Frame(body, bg=CARD)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 16))
        right = tk.Frame(body, bg=CARD)
        right.grid(row=0, column=1, sticky="nsew")
        left_buttons = tk.Frame(left, bg=CARD)
        left_buttons.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Button(
            left_buttons,
            text="清空表单",
            style="Small.TButton",
            command=self._custom_new,
        ).pack(side="left")
        ttk.Button(
            left_buttons,
            text="删除选中",
            style="Small.TButton",
            command=self._custom_delete,
        ).pack(side="left", padx=(8, 0))
        tree_frame = tk.Frame(left, bg=CARD)
        tree_frame.pack(side="top", fill="both", expand=True)
        self.custom_tree = ttk.Treeview(
            tree_frame,
            columns=("command", "reply"),
            show="headings",
            height=8,
            style="Game.Treeview",
        )
        self.custom_tree.heading("command", text="指令")
        self.custom_tree.heading("reply", text="回复预览")
        self.custom_tree.column(
            "command", width=110, minwidth=80, anchor="w", stretch=False
        )
        self.custom_tree.column(
            "reply", width=250, minwidth=150, anchor="w", stretch=True
        )
        self.custom_tree.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(
            tree_frame, orient="vertical", command=self.custom_tree.yview
        )
        scrollbar.pack(side="right", fill="y")
        self.custom_tree.configure(yscrollcommand=scrollbar.set)
        self.custom_tree.bind("<<TreeviewSelect>>", self._on_custom_select)
        tk.Label(
            right, text="指令", bg=CARD, fg=TEXT, font=self.font_ui
        ).pack(anchor="w")
        ttk.Entry(
            right, textvariable=self.custom_command_var, width=40
        ).pack(fill="x", pady=(4, 12))
        tk.Label(
            right, text="回复内容（支持 KMarkdown）", bg=CARD, fg=TEXT, font=self.font_ui
        ).pack(anchor="w")
        self.custom_reply_text = tk.Text(
            right,
            height=8,
            wrap="word",
            font=self.font_ui,
            bg=CARD,
            fg=TEXT,
            relief="solid",
            borderwidth=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
        )
        self.custom_reply_text.pack(fill="both", expand=True, pady=(4, 12))
        right_buttons = tk.Frame(right, bg=CARD)
        right_buttons.pack(anchor="w")
        ttk.Button(
            right_buttons,
            text="添加指令",
            style="Small.TButton",
            command=self._custom_add,
        ).pack(side="left")
        ttk.Button(
            right_buttons,
            text="保存修改",
            style="Small.TButton",
            command=self._custom_update,
        ).pack(side="left", padx=(8, 0))
        tk.Label(
            right,
            textvariable=self.custom_command_status_var,
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            justify="left",
            wraplength=420,
        ).pack(anchor="w", pady=(8, 0))
        self._refresh_custom_tree()

    def _refresh_custom_tree(self) -> None:
        tree = self.custom_tree
        if tree is None:
            return
        for item in tree.get_children():
            tree.delete(item)
        for index, entry in enumerate(self._custom_commands):
            preview = str(entry.get("reply") or "").replace("\n", " ")[:80]
            tree.insert("", "end", iid=str(index), values=(entry.get("command"), preview))

    def _on_custom_select(self, _event: Any = None) -> None:
        tree = self.custom_tree
        if tree is None:
            return
        selected = tree.selection()
        if not selected:
            return
        try:
            index = int(selected[0])
        except (TypeError, ValueError):
            return
        if index < 0 or index >= len(self._custom_commands):
            return
        entry = self._custom_commands[index]
        self.custom_command_var.set(str(entry.get("command") or ""))
        if self.custom_reply_text is not None:
            self.custom_reply_text.delete("1.0", "end")
            self.custom_reply_text.insert("1.0", str(entry.get("reply") or ""))

    def _custom_new(self) -> None:
        self.custom_command_var.set("")
        if self.custom_reply_text is not None:
            self.custom_reply_text.delete("1.0", "end")
        if self.custom_tree is not None:
            for item in self.custom_tree.selection():
                self.custom_tree.selection_remove(item)
        self.custom_command_status_var.set(
            "填写指令和回复内容后点击“添加指令”；修改已有指令先选中再点“保存修改”。"
        )

    def _custom_values(self) -> tuple[str, str] | None:
        command = self.custom_command_var.get().strip()
        reply = (
            self.custom_reply_text.get("1.0", "end").strip()
            if self.custom_reply_text is not None
            else ""
        )
        if not command:
            messagebox.showerror("KookBot", "指令不能为空。", parent=self.root)
            return
        if not reply:
            messagebox.showerror("KookBot", "回复内容不能为空。", parent=self.root)
            return None
        return command, reply

    def _custom_add(self) -> None:
        values = self._custom_values()
        if values is None:
            return
        command, reply = values
        duplicate = next(
            (
                entry
                for entry in self._custom_commands
                if str(entry.get("command") or "").casefold() == command.casefold()
            ),
            None,
        )
        if duplicate is not None:
            messagebox.showerror(
                "KookBot",
                "这个指令已经存在，请先选中它，再点“保存修改”。",
                parent=self.root,
            )
            return
        self._custom_commands.append({"command": command, "reply": reply})
        save_custom_commands(self._custom_commands)
        self._refresh_custom_tree()
        index = len(self._custom_commands) - 1
        tree = self.custom_tree
        if tree is not None:
            tree.selection_set(str(index))
            tree.see(str(index))
        self.custom_command_status_var.set(
            f"已添加“{command}”，当前共 {len(self._custom_commands)} 条指令。"
        )

    def _custom_update(self) -> None:
        tree = self.custom_tree
        selected = tree.selection() if tree is not None else ()
        if not selected:
            messagebox.showinfo(
                "KookBot", "请先选中要修改的指令。", parent=self.root
            )
            return
        tree = self.custom_tree
        try:
            index = int(selected[0])
        except (TypeError, ValueError):
            return
        if index < 0 or index >= len(self._custom_commands):
            return
        values = self._custom_values()
        if values is None:
            return
        command, reply = values
        duplicate = next(
            (
                i
                for i, entry in enumerate(self._custom_commands)
                if i != index
                and str(entry.get("command") or "").casefold() == command.casefold()
            ),
            None,
        )
        if duplicate is not None:
            messagebox.showerror(
                "KookBot",
                "这个指令已经被另一条占用，请换一个指令名。",
                parent=self.root,
            )
            return
        self._custom_commands[index] = {"command": command, "reply": reply}
        save_custom_commands(self._custom_commands)
        self._refresh_custom_tree()
        if tree is not None:
            tree.selection_set(str(index))
            tree.see(str(index))
        self.custom_command_status_var.set(
            f"已修改“{command}”，当前共 {len(self._custom_commands)} 条指令。"
        )

    def _custom_delete(self) -> None:
        tree = self.custom_tree
        selected = tree.selection() if tree is not None else ()
        if not selected:
            messagebox.showinfo("KookBot", "请先选中要删除的指令。", parent=self.root)
            return
        try:
            index = int(selected[0])
        except (TypeError, ValueError):
            return
        if index < 0 or index >= len(self._custom_commands):
            return
        command = str(self._custom_commands[index].get("command") or "")
        if not messagebox.askyesno(
            "KookBot", f"确定删除指令“{command}”吗？", parent=self.root
        ):
            return
        del self._custom_commands[index]
        save_custom_commands(self._custom_commands)
        self._refresh_custom_tree()
        self._custom_new()
        self.custom_command_status_var.set(
            f"已删除“{command}”，当前还有 {len(self._custom_commands)} 条指令。"
        )

    def _build_system(self) -> None:
        container = tk.Frame(self.system_tab, bg=BG)
        container.pack(fill="both", expand=True, padx=4, pady=4)
        container.grid_columnconfigure(0, weight=1, uniform="system")
        container.grid_columnconfigure(1, weight=1, uniform="system")
        container.grid_rowconfigure(0, weight=1)

        left = self._card(container)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 9))
        inner = tk.Frame(left, bg=CARD)
        inner.pack(fill="both", expand=True, padx=20, pady=18)
        tk.Label(inner, text="运行与开机自启", bg=CARD, fg=TEXT, font=self.font_h2).pack(anchor="w")
        tk.Label(
            inner,
            text="后台 Worker 异常退出会自动重启；关闭窗口时可以只缩到托盘，不影响机器人。",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            wraplength=380,
            justify="left",
        ).pack(anchor="w", pady=(4, 12))
        ttk.Checkbutton(
            inner,
            text="开机自启（登录 Windows 后自动启动，建议保持勾选）",
            variable=self.autostart_var,
            style="Card.TCheckbutton",
        ).pack(anchor="w", pady=2)
        ttk.Checkbutton(
            inner,
            text="启动时自动最小化到托盘",
            variable=self.start_minimized_var,
            style="Card.TCheckbutton",
        ).pack(anchor="w", pady=2)
        ttk.Checkbutton(
            inner,
            text="关闭窗口时最小化到托盘，保持机器人在线",
            variable=self.close_to_tray_var,
            style="Card.TCheckbutton",
        ).pack(anchor="w", pady=2)

        tk.Frame(inner, height=1, bg=BORDER).pack(fill="x", pady=12)
        row = tk.Frame(inner, bg=CARD)
        row.pack(fill="x")
        tk.Label(row, text="额外管理员", bg=CARD, fg=TEXT, font=self.font_ui, width=10, anchor="w").pack(side="left")
        ttk.Entry(row, textvariable=self.admin_ids_var, width=24).pack(side="left", fill="x", expand=True)
        ttk.Button(
            row,
            text="选择成员",
            style="Small.TButton",
            command=self.open_member_picker,
        ).pack(side="left", padx=(6, 0))
        tk.Label(
            inner,
            text="填 KOOK 用户 ID（逗号分隔）；服务器主自动拥有管理员权限。",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            wraplength=380,
            justify="left",
        ).pack(anchor="w", pady=(6, 0))
        tk.Frame(inner, height=1, bg=BORDER).pack(fill="x", pady=12)
        title_row = tk.Frame(inner, bg=CARD)
        title_row.pack(fill="x")
        tk.Label(
            title_row,
            text="菜单名称",
            bg=CARD,
            fg=TEXT,
            font=self.font_ui,
            width=12,
            anchor="w",
        ).pack(side="left")
        ttk.Entry(
            title_row, textvariable=self.menu_title_var, width=36
        ).pack(side="left", fill="x", expand=True)
        tk.Label(
            inner,
            text="显示为「菜单名称 中文菜单」；默认 KookBot。修改后发送一次「帮助」生成新卡片。",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            wraplength=380,
            justify="left",
        ).pack(anchor="w", pady=(6, 0))
        tk.Label(
            inner,
            text=f"应用版本：{APP_VERSION}　配置：{ENV_FILE.name}",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
        ).pack(anchor="w", pady=(14, 0))

        right = self._card(container)
        right.grid(row=0, column=1, sticky="nsew", padx=(9, 0))
        token_inner = tk.Frame(right, bg=CARD)
        token_inner.pack(fill="both", expand=True, padx=20, pady=18)
        tk.Label(token_inner, text="好友申请", bg=CARD, fg=TEXT, font=self.font_h2).pack(anchor="w")
        tk.Label(
            token_inner,
            text="自动处理待处理的好友申请；Bot Token 已移到「连接」页。",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            wraplength=380,
            justify="left",
        ).pack(anchor="w", pady=(4, 6))
        ttk.Checkbutton(
            token_inner,
            text="自动同意好友申请",
            variable=self.friend_auto_accept_var,
            style="Card.TCheckbutton",
        ).pack(anchor="w", pady=(4, 0))
        tk.Label(
            token_inner,
            text="同意后自动私聊内容（留空只同意；支持 {nickname}）",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
        ).pack(anchor="w", pady=(8, 2))
        friend_frame = tk.Frame(token_inner, bg=CARD)
        friend_frame.pack(fill="x")
        self.friend_message_text = tk.Text(
            friend_frame,
            height=2,
            wrap="word",
            bg="#FFFFFF",
            fg=TEXT,
            font=self.font_ui,
            insertbackground=TEXT,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
        )
        self.friend_message_text.pack(side="left", fill="both", expand=True)
        self.friend_message_text.insert(
            "1.0", env_str("KOOK_FRIEND_WELCOME_MESSAGE", "")
        )
        friend_scroll = ttk.Scrollbar(
            friend_frame, orient="vertical", command=self.friend_message_text.yview
        )
        friend_scroll.pack(side="right", fill="y")
        self.friend_message_text.configure(yscrollcommand=friend_scroll.set)
        tk.Label(
            token_inner,
            text="可用 {nickname} 替换为对方昵称；支持换行和 KMarkdown。",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
        ).pack(anchor="w", pady=(4, 0))

    def _build_token_section(self, parent: tk.Frame) -> tk.Frame:
        section = tk.Frame(parent, bg=CARD)
        tk.Label(section, text="Bot Token", bg=CARD, fg=TEXT, font=self.font_h2).pack(anchor="w")
        tk.Label(
            section,
            text="输入框默认留空，不显示已保存值；留空保存不会覆盖。",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            wraplength=260,
            justify="left",
        ).pack(anchor="w", pady=(4, 8))
        token_row = tk.Frame(section, bg=CARD)
        token_row.pack(fill="x")
        entry = ttk.Entry(token_row, textvariable=self.bot_token_var, show="*")
        entry.pack(side="left", fill="x", expand=True)
        self.token_entries.append(entry)
        ttk.Checkbutton(
            token_row,
            text="显示",
            variable=self.show_token_var,
            style="Card.TCheckbutton",
            command=self._toggle_token_visibility,
        ).pack(side="left", padx=(8, 0))
        tk.Label(
            section,
            textvariable=self.token_status_var,
            bg=CARD,
            fg=TEXT,
            font=self.font_small,
        ).pack(anchor="w", pady=(6, 0))
        actions = tk.Frame(section, bg=CARD)
        actions.pack(fill="x", pady=(8, 0))
        ttk.Button(
            actions,
            text="读取当前",
            style="Small.TButton",
            command=self._load_current_token,
        ).pack(side="left")
        ttk.Button(
            actions,
            text="清除已保存",
            style="Small.TButton",
            command=self._clear_saved_token,
        ).pack(side="left", padx=(6, 0))
        tk.Label(
            section,
            text="填新 Token 并保存会自动重启；Token 在 .env，请勿外传。",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            wraplength=260,
            justify="left",
        ).pack(anchor="w", pady=(8, 0))
        return section

    def _on_connection_mode_changed(self) -> None:
        mode = (self.connection_mode_var.get() or "websocket").strip().lower()
        for panel in (self.websocket_panel, self.webhook_panel):
            if panel is not None:
                panel.pack_forget()
        panel = self.webhook_panel if mode == "webhook" else self.websocket_panel
        if panel is not None:
            panel.pack(fill="both", expand=True)

    def _build_connection(self) -> None:
        card = self._card(self.connection_tab)
        card.pack(fill="both", expand=True, padx=4, pady=4)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=22, pady=18)
        tk.Label(
            inner, text="连接模式", bg=CARD, fg=TEXT, font=self.font_h2
        ).pack(anchor="w")
        tk.Label(
            inner,
            text="WebSocket（默认）与 Webhook（回调）二选一；KOOK 开发者后台的连接模式必须与此一致，二者不能同时使用。",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            wraplength=900,
            justify="left",
        ).pack(anchor="w", pady=(4, 12))
        mode_row = tk.Frame(inner, bg=CARD)
        mode_row.pack(anchor="w")
        tk.Label(
            mode_row, text="连接方式", bg=CARD, fg=TEXT, font=self.font_ui
        ).pack(side="left", padx=(0, 12))
        ttk.Radiobutton(
            mode_row,
            text="WebSocket（直连，默认）",
            variable=self.connection_mode_var,
            value="websocket",
            style="Card.TRadiobutton",
            command=self._on_connection_mode_changed,
        ).pack(side="left")
        ttk.Radiobutton(
            mode_row,
            text="Webhook（公网回调）",
            variable=self.connection_mode_var,
            value="webhook",
            style="Card.TRadiobutton",
            command=self._on_connection_mode_changed,
        ).pack(side="left", padx=(18, 0))

        mode_holder = tk.Frame(inner, bg=CARD)
        mode_holder.pack(fill="both", expand=True, pady=(12, 0))
        self.websocket_panel = tk.Frame(mode_holder, bg=CARD)
        token_ws = self._build_token_section(self.websocket_panel)
        token_ws.pack(anchor="nw")

        self.webhook_panel = tk.Frame(mode_holder, bg=CARD)
        columns = tk.Frame(self.webhook_panel, bg=CARD)
        columns.pack(fill="x")
        token_webhook = self._build_token_section(columns)
        token_webhook.pack(side="left", fill="y", padx=(0, 28))
        webhook_fields = tk.Frame(columns, bg=CARD)
        webhook_fields.pack(side="left", fill="x", expand=True)
        webhook_fields.grid_columnconfigure(1, weight=1)

        def add_webhook_row(row: int, label: str, widget: tk.Widget) -> None:
            tk.Label(
                webhook_fields,
                text=label,
                bg=CARD,
                fg=TEXT,
                font=self.font_ui,
                anchor="w",
            ).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 12))
            widget.grid(row=row, column=1, sticky="w", pady=4)

        add_webhook_row(
            0,
            "Webhook 本地端口",
            ttk.Spinbox(
                webhook_fields,
                from_=1,
                to=65535,
                increment=1,
                width=10,
                textvariable=self.webhook_port_var,
            ),
        )
        add_webhook_row(
            1,
            "回调路由",
            ttk.Entry(webhook_fields, textvariable=self.webhook_route_var, width=30),
        )
        add_webhook_row(
            2,
            "Verify Token",
            ttk.Entry(webhook_fields, textvariable=self.webhook_verify_var, width=44),
        )
        add_webhook_row(
            3,
            "Encrypt Key（可选）",
            ttk.Entry(webhook_fields, textvariable=self.webhook_encrypt_var, width=44),
        )
        public_row = tk.Frame(webhook_fields, bg=CARD)
        ttk.Entry(
            public_row, textvariable=self.webhook_public_var, width=44
        ).pack(side="left")
        ttk.Button(
            public_row,
            text="复制回调地址",
            style="Small.TButton",
            command=self._copy_webhook_callback,
        ).pack(side="left", padx=(8, 0))
        add_webhook_row(4, "公网回调地址", public_row)

        tk.Label(
            self.webhook_panel,
            text=(
                "配置步骤：\n"
                "1. 在 KOOK 开发者后台 → 机器人 → 设置 → 机器人，连接模式切到 WebHook，"
                "并填写「公网回调地址 + ?compress=0」。\n"
                "2. 复制后台的 Verify Token（如开启了加密，再复制 Encrypt Key）填到这里。\n"
                "3. 本机监听 HTTP 0.0.0.0:端口/路由，需要端口转发或 HTTPS 反向代理/内网穿透；"
                "保存并应用后重启，后台点一次「重试」完成 Challenge。"
            ),
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            wraplength=900,
            justify="left",
        ).pack(anchor="w", pady=(10, 0))
        self._on_connection_mode_changed()

    def _copy_webhook_callback(self) -> None:
        base = self.webhook_public_var.get().strip()
        if not base:
            messagebox.showinfo(
                "KookBot", "请先填写公网回调地址。", parent=self.root
            )
            return
        if "compress=" not in base:
            base += ("&" if "?" in base else "?") + "compress=0"
        self.root.clipboard_clear()
        self.root.clipboard_append(base)
        self.set_footer("已复制 Webhook 回调地址。")

    def _build_logs(self) -> None:
        bar = tk.Frame(self.log_tab, bg=BG)
        bar.pack(fill="x", padx=4, pady=(4, 8))
        tk.Label(
            bar,
            text=f"后台日志：{worker_log_path()}",
            bg=BG,
            fg=MUTED,
            font=self.font_small,
        ).pack(side="left")
        ttk.Button(bar, text="刷新日志", style="Secondary.TButton", command=self._poll_logs).pack(
            side="right"
        )
        ttk.Button(
            bar,
            text="打开日志文件夹",
            style="Secondary.TButton",
            command=self.open_log_folder,
        ).pack(side="right", padx=8)

        frame = tk.Frame(self.log_tab, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        frame.pack(fill="both", expand=True, padx=4, pady=4)
        scrollbar = ttk.Scrollbar(frame, orient="vertical")
        self.log_text = tk.Text(
            frame,
            bg="#2B1B24",
            fg="#FFE6F0",
            insertbackground="#FFFFFF",
            relief="flat",
            borderwidth=0,
            wrap="word",
            font=self.font_log,
            padx=14,
            pady=12,
            state="disabled",
            yscrollcommand=scrollbar.set,
        )
        scrollbar.config(command=self.log_text.yview)
        scrollbar.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)
        self._last_log_signature = None

    # ----------------------------------------------------------------- window

    def _setup_window(self) -> None:
        self.root.protocol("WM_DELETE_WINDOW", self.on_window_close)
        self.root.report_callback_exception = self._tk_exception

    def _tk_exception(self, exc, value, tb) -> None:
        logger.error("Tk callback exception", exc_info=(exc, value, tb))
        try:
            messagebox.showerror("KookBot", f"界面操作失败：{value}")
        except tk.TclError:
            pass

    def _start_tray(self) -> None:
        try:
            import pystray
        except Exception:
            logger.warning("pystray unavailable, tray disabled", exc_info=True)
            return
        try:
            image = _icon_image().resize((64, 64))
        except Exception:
            logger.warning("tray icon image failed", exc_info=True)
            return
        menu = pystray.Menu(
            pystray.MenuItem("打开设置", lambda _icon, _item: self._schedule_show(), default=True),
            pystray.MenuItem("隐藏到托盘", lambda _icon, _item: self._schedule_hide()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("重启机器人", lambda _icon, _item: self._schedule_restart()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", lambda _icon, _item: self._schedule_quit()),
        )
        self.tray = pystray.Icon("KookBot", image, "KookBot · 启动中", menu)
        self._tray_thread = threading.Thread(
            target=self._run_tray, name="tray", daemon=True
        )
        self._tray_thread.start()

    def _run_tray(self) -> None:
        try:
            assert self.tray is not None
            self.tray.run()
        except Exception:
            logger.warning("tray run failed", exc_info=True)

    def show_window(self) -> None:
        if self.closing:
            return
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(180, lambda: self.root.attributes("-topmost", False))
            self.root.focus_force()
        except tk.TclError:
            return
        self.window_visible = True

    def hide_window(self) -> None:
        if self.closing:
            return
        try:
            self.root.withdraw()
        except tk.TclError:
            return
        self.window_visible = False

    def _notify_started_hidden(self) -> None:
        if self.closing or self.window_visible:
            return
        self._notify(
            "KookBot 已在后台运行，机器人保持在线。点击托盘图标可打开设置。",
            "KookBot",
        )

    def _notify(self, message: str, title: str = "KookBot") -> None:
        if self.tray is None:
            return
        try:
            self.tray.notify(message, title)
        except Exception:
            logger.debug("tray notification failed", exc_info=True)

    def on_window_close(self) -> None:
        if bool(self.close_to_tray_var.get()):
            self.hide_window()
            self._notify("KookBot 已最小化到托盘，机器人继续在线。点击托盘图标打开设置。")
        else:
            self.quit_app()

    def _schedule_show(self) -> None:
        self.root.after(0, self.show_window)

    def _schedule_hide(self) -> None:
        self.root.after(0, self.hide_window)

    def _schedule_restart(self) -> None:
        self.root.after(0, self.restart_robot)

    def _schedule_quit(self) -> None:
        self.root.after(0, self.quit_app)

    # ------------------------------------------------------------- operations

    def open_log_folder(self) -> None:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(LOG_DIR))  # type: ignore[attr-defined]
            else:
                import subprocess

                subprocess.Popen(["xdg-open", str(LOG_DIR)])
        except Exception as exc:
            messagebox.showerror("KookBot", f"无法打开日志文件夹：{exc}")

    def refresh_game(self) -> None:
        try:
            REFRESH_REQUEST_FILE.write_text(str(time.time()), encoding="utf-8")
            self.set_footer("已发送立即刷新请求。")
        except OSError as exc:
            self.set_footer(f"发送刷新请求失败：{exc}")

    def restart_robot(self) -> None:
        status = self._last_status or {}
        music = status.get("music") or {}
        if status.get("state") == "running" and music.get("current"):
            if not messagebox.askyesno(
                "重启机器人",
                "重启会中断当前歌曲并清空待播队列，确定继续吗？",
                parent=self.root,
            ):
                return
        self.supervisor.request_restart()
        self.set_footer("正在重启机器人…")

    def quit_app(self) -> None:
        if self.closing:
            return
        self.closing = True
        self.set_footer("正在停止后台机器人…")
        try:
            self.supervisor.shutdown()
        except Exception:
            logger.exception("shutdown worker failed")
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:
                pass
            self.tray = None
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def set_footer(self, text: str) -> None:
        self.footer_label.config(text=text)

    def save_settings(self) -> None:
        try:
            interval = int(self.activity_interval_var.get())
            volume = int(self.music_volume_var.get())
            idle_leave = int(self.music_idle_var.get())
            max_queue = int(self.music_max_queue_var.get())
            webhook_port = int(self.webhook_port_var.get())
        except ValueError:
            messagebox.showerror("KookBot", "刷新间隔、音量、独自离开秒数、队列数量和 Webhook 端口必须是整数。", parent=self.root)
            return
        if not (60 <= interval <= 86400):
            messagebox.showerror("KookBot", "刷新间隔需要在 60 到 86400 秒之间。", parent=self.root)
            return
        if not (0 <= volume <= 100):
            messagebox.showerror("KookBot", "音量需要在 0 到 100 之间。", parent=self.root)
            return
        if not (0 <= idle_leave <= 3600):
            messagebox.showerror("KookBot", "自动退房秒数需要在 0 到 3600 之间。", parent=self.root)
            return
        if not (1 <= max_queue <= 100):
            messagebox.showerror("KookBot", "队列数量需要在 1 到 100 之间。", parent=self.root)
            return
        if not (1 <= webhook_port <= 65535):
            messagebox.showerror("KookBot", "Webhook 端口需要在 1 到 65535 之间。", parent=self.root)
            return
        connection_mode = (self.connection_mode_var.get() or "websocket").strip().lower()
        if connection_mode not in {"websocket", "webhook"}:
            messagebox.showerror("KookBot", "连接方式只能是 WebSocket 或 Webhook。", parent=self.root)
            return
        webhook_route = self.webhook_route_var.get().strip() or "/khl-wh"
        if not webhook_route.startswith("/"):
            webhook_route = "/" + webhook_route
        verify_token = self.webhook_verify_var.get().strip()
        encrypt_key = self.webhook_encrypt_var.get().strip()
        if connection_mode == "webhook" and not verify_token:
            messagebox.showerror(
                "KookBot",
                "Webhook 模式需要填写 Verify Token（在 KOOK 开发者后台的 WebHook 配置里）。",
                parent=self.root,
            )
            return
        source = SOURCE_VALUES.get(self.music_source_var.get(), "all")
        token_entry = self.bot_token_var.get().strip()
        new_token = normalize_token(token_entry) if token_entry else ""
        if token_entry and not new_token:
            messagebox.showerror(
                "KookBot", "Token 内容为空或格式不正确。", parent=self.root
            )
            return
        old_token = normalize_token(env_str("KOOK_BOT_TOKEN", ""))
        token_changed = bool(new_token and new_token != old_token)
        friend_message = self.friend_message_text.get("1.0", "end-1c").strip()
        updates = {
            "KOOK_ACTIVITY_ENABLED": "true" if self.activity_enabled_var.get() else "false",
            "KOOK_ACTIVITY_INTERVAL": interval,
            "KOOK_MUSIC_ENABLED": "true" if self.music_enabled_var.get() else "false",
            "KOOK_MUSIC_SOURCE": source,
            "KOOK_MUSIC_VOLUME": volume,
            "KOOK_MUSIC_IDLE_LEAVE": idle_leave,
            "KOOK_MUSIC_MAX_QUEUE": max_queue,
            "KOOK_BILIBILI_UPLOAD": "true" if self.bilibili_upload_var.get() else "false",
            "KOOK_ADMIN_IDS": self.admin_ids_var.get().strip(),
            "KOOK_MENU_TITLE": self.menu_title_var.get().strip() or "KookBot",
            "KOOK_AUTO_ACCEPT_FRIENDS": "true" if self.friend_auto_accept_var.get() else "false",
            "KOOK_FRIEND_WELCOME_MESSAGE": friend_message,
            "GUI_START_MINIMIZED": "true" if self.start_minimized_var.get() else "false",
            "GUI_CLOSE_TO_TRAY": "true" if self.close_to_tray_var.get() else "false",
            "KOOK_CONNECTION_MODE": connection_mode,
            "KOOK_WEBHOOK_VERIFY_TOKEN": verify_token,
            "KOOK_WEBHOOK_ENCRYPT_KEY": encrypt_key,
            "KOOK_WEBHOOK_PORT": webhook_port,
            "KOOK_WEBHOOK_ROUTE": webhook_route,
            "KOOK_WEBHOOK_PUBLIC_URL": self.webhook_public_var.get().strip(),
        }
        if new_token:
            updates["KOOK_BOT_TOKEN"] = new_token
        if self.admin_ids_var.get().strip() == self._admin_saved:
            updates.pop("KOOK_ADMIN_IDS", None)
        old_connection = (
            (env_str("KOOK_CONNECTION_MODE", "websocket") or "websocket").strip().lower(),
            env_str("KOOK_WEBHOOK_VERIFY_TOKEN").strip(),
            env_str("KOOK_WEBHOOK_ENCRYPT_KEY").strip(),
            env_int("KOOK_WEBHOOK_PORT", 5000, 1, 65535),
            env_str("KOOK_WEBHOOK_ROUTE", "/khl-wh"),
        )
        connection_changed = (
            connection_mode,
            verify_token,
            encrypt_key,
            webhook_port,
            webhook_route,
        ) != old_connection
        try:
            update_env_file(updates)
        except OSError as exc:
            messagebox.showerror("KookBot", f"保存 .env 失败：{exc}", parent=self.root)
            return
        self._admin_saved = self.admin_ids_var.get().strip()

        try:
            if self.autostart_var.get():
                set_autostart_command(
                    launch_command(minimized=bool(self.start_minimized_var.get()))
                )
            else:
                remove_autostart()
        except OSError as exc:
            messagebox.showwarning(
                "KookBot",
                f"设置已保存，但写入开机自启失败：{exc}",
                parent=self.root,
            )
        if new_token:
            self.bot_token_var.set("")
        self._refresh_token_status()
        self._refresh_default_game_label()
        if not self._persist_schedule():
            return
        self.set_footer("配置已保存，正在自动应用…")
        self._last_log_signature = None
        if token_changed or connection_changed:
            self.restart_robot()

    # ------------------------------------------------------------------ polls

    def _poll_show_event(self) -> None:
        if self.closing:
            return
        try:
            if consume_show_event(self.show_event):
                self.show_window()
        except Exception:
            logger.debug("show event poll failed", exc_info=True)
        self.root.after(300, self._poll_show_event)

    def _poll_status(self) -> None:
        if self.closing:
            return
        try:
            status = self.supervisor.poll()
            self._last_status = status
            self._apply_status(status)
        except Exception:
            logger.exception("status poll failed")
        self.root.after(2000, self._poll_status)

    def _apply_status(self, status: dict | None) -> None:
        live = self.supervisor.live_pid(status) is not None
        if not live or status is None:
            self.header_status.config(text="● 已停止", fg="#FECACA")
            self.ov_online.config(text="● 已停止", fg=RED)
            self.ov_state.config(text="后台进程未运行", fg=RED)
            self.ov_bot.config(text="账号：—")
            self.ov_guilds.config(text="服务器：—")
            self.ov_admin.config(text="管理员：—")
            self.ov_friend_requests.config(text="好友申请：—")
            self.ov_game_enabled.config(text="状态刷新：—")
            self.ov_game.config(text="—")
            self.ov_game_id.config(text="游戏 ID：—")
            self.ov_last_refresh.config(text="上次刷新：—")
            self.ov_current.config(text="当前歌曲：暂无")
            self.ov_queue.config(text="待播：0 首 · 循环：单曲循环")
            self.ov_voice.config(text="语音：未加入")
            self.ov_volume.config(text="音量：—")
            self.ov_uptime.config(text="后台运行：—")
            self.ov_worker.config(text="Worker：未运行")
            self.ov_error.config(text="上次异常：无")
            self.ov_activity_error.config(text="游戏刷新异常：无")
            self._set_tray_title("KookBot · 已停止")
            return

        online = bool(status.get("online"))
        state = str(status.get("state") or "unknown")
        state_text = {
            "running": "运行中",
            "retrying": "重试中",
            "starting": "启动中",
            "stopping": "停止中",
            "stopped": "已停止",
        }.get(state, state)
        if online:
            self.header_status.config(text="● 在线", fg="#BBF7D0")
        elif state in {"running", "retrying", "starting"}:
            self.header_status.config(text="● 连接中", fg="#FDE68A")
        else:
            self.header_status.config(text="● 已停止", fg="#FECACA")
        self.ov_online.config(
            text="● 在线" if online else ("● 连接中" if state in {"running", "retrying", "starting"} else "● 离线"),
            fg=GREEN if online else (ORANGE if state in {"running", "retrying", "starting"} else RED),
        )
        self.ov_state.config(text=f"后台状态：{state_text}", fg=MUTED if online else ORANGE)
        bot_name = status.get("bot_name") or "—"
        bot_id = status.get("bot_id") or "—"
        self.ov_bot.config(text=f"账号：{bot_name}（{bot_id}）")
        guilds = status.get("guilds") or []
        self.ov_guilds.config(text="服务器：" + ("、".join(guilds[:3]) if guilds else "无"))
        admin_ids = [str(item) for item in (status.get("admin_ids") or []) if item]
        if not admin_ids:
            admin_ids = [str(item) for item in (status.get("owner_ids") or []) if item]
        member_names = status.get("member_names") or {}
        admin_labels = [str(member_names.get(item) or item) for item in admin_ids]
        self.ov_admin.config(
            text="管理员：" + ("、".join(admin_labels[:3]) if admin_labels else "—")
        )
        friend_requests = status.get("friend_requests") or []
        if friend_requests:
            labels = [
                f"{item.get('nickname') or item.get('user_id') or '未知'}（{item.get('user_id') or '?'}）"
                for item in friend_requests[:2]
            ]
            friend_text = "、".join(labels)
            if len(friend_requests) > 2:
                friend_text += f" 等{len(friend_requests)}个"
            self.ov_friend_requests.config(text="好友申请：" + friend_text)
        else:
            self.ov_friend_requests.config(text="好友申请：无")
        self.ov_game.config(text=str(status.get("game_name") or "未显示游戏"))
        self.ov_game_id.config(
            text=(
                f"游戏 ID：{status.get('game_id')}"
                if status.get("game_id")
                else "游戏 ID：—"
            )
        )
        game_source = str(status.get("game_source") or "")
        self.ov_game_enabled.config(
            text=(
                f"状态刷新：{'开启' if status.get('activity_enabled') else '关闭'}"
                f" · 间隔 {status.get('activity_interval')} 秒"
                + (f" · {game_source}" if game_source else "")
            )
        )
        last_refresh = status.get("last_activity_refresh") or 0
        self.ov_last_refresh.config(
            text=(
                "上次刷新："
                + datetime.fromtimestamp(float(last_refresh)).strftime("%H:%M:%S")
                if last_refresh
                else "上次刷新：尚未上报"
            )
        )
        music = status.get("music") or {}
        current = music.get("current")
        if current:
            self.ov_current.config(
                text=f"当前歌曲：{current.get('title')} - {current.get('artist') or '未知歌手'}"
                + ("（已暂停）" if music.get("paused") else "")
            )
        else:
            self.ov_current.config(text="当前歌曲：暂无")
        loop_label = {"off": "关闭", "one": "单曲循环", "all": "列表循环"}.get(
            str(music.get("loop_mode") or "one"), "单曲循环"
        )
        self.ov_queue.config(
            text=f"待播：{music.get('queue_len') or 0} 首 · 循环：{loop_label}"
        )
        voice = music.get("voice_channel_name") or ""
        self.ov_voice.config(text=f"语音：{voice or '未加入'}")
        self.ov_volume.config(text=f"音量：{music.get('volume', '—')}%")
        started = status.get("started_at") or 0
        if started:
            elapsed = max(0, int(time.time() - float(started)))
            hours, rem = divmod(elapsed, 3600)
            minutes, seconds = divmod(rem, 60)
            self.ov_uptime.config(text=f"后台运行：{hours:02d}:{minutes:02d}:{seconds:02d}")
        else:
            self.ov_uptime.config(text="后台运行：—")
        pid = status.get("pid") or "—"
        self.ov_worker.config(text=f"Worker：PID {pid} · {state_text}")
        self.ov_error.config(
            text="上次异常：" + (str(status.get("last_error")) if status.get("last_error") else "无")
        )
        self.ov_activity_error.config(
            text="游戏刷新异常："
            + (str(status.get("activity_last_error")) if status.get("activity_last_error") else "无")
        )
        self._set_tray_title(
            f"KookBot · {'在线' if online else state_text}"
            + (f" · {current.get('title')}" if current else "")
        )

    def _set_tray_title(self, title: str) -> None:
        if self.tray is None:
            return
        try:
            self.tray.title = title
        except Exception:
            logger.debug("tray title update failed", exc_info=True)

    def _poll_logs(self) -> None:
        if self.closing:
            return
        try:
            selected = self.notebook.select()
            if selected != str(self.log_tab):
                self.root.after(1500, self._poll_logs)
                return
            path = worker_log_path()
            text = self._tail_text(path, 300)
            signature = (path.stat().st_mtime if path.exists() else 0, len(text))
            if signature != self._last_log_signature:
                self._last_log_signature = signature
                self.log_text.config(state="normal")
                self.log_text.delete("1.0", "end")
                self.log_text.insert("1.0", text)
                self.log_text.see("end")
                self.log_text.config(state="disabled")
        except Exception:
            logger.debug("log poll failed", exc_info=True)
        self.root.after(1500, self._poll_logs)

    @staticmethod
    def _tail_text(path: Path, max_lines: int) -> str:
        if not path.is_file():
            return "暂无日志（机器人启动后会生成）。"
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                lines = handle.readlines()
        except OSError as exc:
            return f"读取日志失败：{exc}"
        if len(lines) > max_lines:
            lines = lines[-max_lines:]
        return "".join(lines) or "日志为空。"


def run_gui(*, minimized: bool = False, verbose: bool = False) -> int:
    mutex = acquire_mutex(GUI_MUTEX_NAME)
    if mutex is None:
        if not minimized:
            signal_show_event(GUI_SHOW_EVENT_NAME)
        return 0
    setup_logging(
        verbose,
        log_env="GUI_LOG_FILE",
        default_file="logs/gui.log",
    )
    show_event = create_show_event(GUI_SHOW_EVENT_NAME)
    app: KookBotSettingsApp | None = None
    try:
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            logger.error("无法创建窗口：%s", exc)
            return 2
        should_minimize = bool(minimized or env_bool("GUI_START_MINIMIZED", True))
        if not FIRST_RUN_FILE.exists():
            # On the very first launch, show the settings window once so the
            # user can see the app before later launches minimize to tray.
            should_minimize = False
            try:
                FIRST_RUN_FILE.write_text(str(time.time()), encoding="utf-8")
            except OSError:
                logger.debug("write first-run marker failed", exc_info=True)
        else:
            # If the executable was moved, update the existing Run entry.
            existing_autostart = get_autostart_command()
            if existing_autostart:
                desired = launch_command(
                    minimized=env_bool("GUI_START_MINIMIZED", True)
                )
                if existing_autostart != desired:
                    try:
                        set_autostart_command(desired)
                    except OSError:
                        logger.debug("update autostart failed", exc_info=True)
        if should_minimize:
            root.withdraw()
        app = KookBotSettingsApp(root, minimized=should_minimize, show_event=show_event)
        root.mainloop()
        return 0
    except Exception:
        logger.exception("GUI crashed")
        return 1
    finally:
        if app is not None and not app.closing:
            try:
                app.supervisor.shutdown()
            except Exception:
                logger.exception("shutdown after GUI exit failed")
            if app.tray is not None:
                try:
                    app.tray.stop()
                except Exception:
                    pass
        close_handle(show_event)
        release_mutex(mutex)
