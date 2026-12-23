#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 The JusicRoomPlayer Authors
"""
Jusic 房间播放器 · 图形界面版 (ttk/tkinter)
==============================================
复用 jusic_core.RoomClient，零额外依赖（websockets 除外）。

双击运行: 直接双击 jusic_gui.py（或 jusic_gui.pyw）即可打开界面；
          为免弹黑色控制台，程序会自动改用 pythonw 无窗口方式运行。
命令行:
    python jusic_gui.py --console        # 保留控制台（调试时用）
    python jusic_gui.py --host 你的域名  # 对接自建 Jusic-Serve-Houses
    python jusic_gui.py --mpv mpv路径    # 手动指定 mpv

操作:
    * 左侧双击房间 / 选中后回车或点「进入房间」即可切换房间（密码房会询问密码）
    * 搜索框支持按房间名/简介过滤
    * 下方日志区显示连接/切歌/公告等动态；勾选“显示聊天”可看房间聊天流
    * 音量滑块即时生效（拖动过程中声音实时变化，无需等下一首）
    * 在点歌队列里选中某首后点「👍 点赞选中歌曲」点赞成功会显示点赞标记（👍 列）
    * 点「点歌…」可按歌名/歌手搜索各音源曲库并加入房间队列（标准 320k / 高清 FLAC）
    * 点歌被拒时（房间禁止点歌 / 进房等待未满 / 无点歌权限等）会**把服务端的原话提示出来**：
      日志区、底部状态栏与点歌面板状态行都会显示（官网同款提示，非 20000 码的通知也不会再被丢掉）
    * 「♡ 收藏」把当前歌曲加入「我的收藏」；「我的收藏…」窗口可查看/点歌/播放全部/
      导出/导入/清空（与网页端「我的收藏」同款：只存本机，JSON 可与网页端互相导入）
    * 「我的收藏」列表可排序：点首行表头「歌曲 / 歌手 · 专辑 / 音源 / 时长」即按该列
      升序排列，再点一次同一表头改为降序（不影响收藏存档本身的顺序）
    * 点「在线人员…」可查询当前房间的在线成员（昵称/身份/会话 ID/加入时间，本人带 ★ 标记）
    * 点「分享房间…」可复制/打开直达链接，并生成二维码（手机扫码进房）
    * 最小化窗口时自动隐藏到系统托盘（后台继续播放）；双击托盘图标恢复窗口，
      右键托盘图标弹出菜单可“显示主界面 / 退出程序”；关闭窗口即退出
"""

import argparse
import base64
import json
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, simpledialog, ttk

# ---- 双击/打包(冻结)启动支持 ----
# 普通运行时 BASE_DIR=脚本目录；PyInstaller 单文件 exe 运行时 BASE_DIR=解包临时目录(sys._MEIPASS)
if getattr(sys, "frozen", False):
    BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPT_DIR = BASE_DIR
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
if not getattr(sys, "frozen", False):
    try:
        os.chdir(SCRIPT_DIR)          # 冻结时不解压目录改工作目录
    except OSError:
        pass


def bundled_mpv_path() -> str:
    """PyInstaller 打包进 exe 的内置 mpv（映射到 _engine/mpv/mpv.exe）。"""
    path = os.path.join(BASE_DIR, "_engine", "mpv", "mpv.exe")
    return path if os.path.isfile(path) else ""


def _fatal_error(msg: str) -> None:
    """无控制台环境（双击 / pythonw）也能让用户看到致命错误。"""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, msg, "Jusic 房间播放器", 0x10)  # MB_ICONERROR
    except Exception:
        try:
            print(msg, file=sys.stderr)
        except Exception:
            pass
    sys.exit(1)


try:
    import websockets  # noqa: F401
    import jusic_qr                          # 纯 Python 二维码（分享房间用）
    import jusic_update                      # 版本更新检查（GitHub / Gitee Releases）
    from jusic_core import (DEFAULT_HOST, MUSIC_API, SONG_SOURCE_CODES, UI_URL,
                            RoomClient, MpvEngine, DownloadCancelled,
                            clean_nickname, describe_room_state, describe_vote_rule,
                            download_file, get_mini_code,
                            guess_audio_ext, human_seconds, lyric_index,
                            member_display_name, member_joined_text,
                            member_role_label, parse_lyrics, room_share_url,
                            room_state_chips, sanitize_filename, song_album,
                            song_unavailable, sort_rooms, source_code)
    try:
        from jusic_tray import TrayIcon      # 纯 ctypes 托盘（Windows）
    except Exception:                        # 缺失/不支持时退化为普通最小化
        TrayIcon = None
except (ImportError, SystemExit) as exc:
    _fatal_error("缺少运行依赖，请先执行：\n\n"
                 "    python -m pip install -r requirements.txt\n\n"
                 f"详细信息：{exc}")

FONT = "Microsoft YaHei UI"
PICK_TREE_STYLE = "Pick.Treeview"        # 点歌结果列表专用样式（选中行高对比底色）
PICK_SEL_FALLBACK = "#0d6efd"            # 拿不到主题色时的选中底色（通用蓝）
FAVORITES_FILE = "favorites.json"        # 我的收藏本地存档（网页端为 localStorage 的 collectMusic）
PICK_WAIT_SECONDS = 15                   # 点歌请求的等待回执窗口（与网页端 pendingPicks 一致）
# 服务端对点歌请求的应答（正常/失败）通常带这些字样，用于把 NOTICE 关联到刚发的点歌
PICK_NOTICE_HINTS = ("点歌", "歌曲", "歌名", "权限", "禁止", "失败", "无法", "不可用",
                     "不存在", "添加", "等待", "超时")


def color_luminance(color: str) -> float:
    """粗略感知亮度（0~255），用于挑对比色。"""
    text = str(color).lstrip("#")
    r, g, b = (int(text[i:i + 2], 16) for i in (0, 2, 4))
    return 0.299 * r + 0.587 * g + 0.114 * b


def contrast_text_color(bg: str, dark: str = "#111111", light: str = "#ffffff") -> str:
    """按底色亮度选深/浅字色，保证任何主题下选中行上的文字都看得清。"""
    try:
        return dark if color_luminance(bg) > 150 else light
    except Exception:
        return light


def pick_selection_colors(root, style=None) -> tuple:
    """点歌结果列表「选中行」的（底色, 字色）。

    普通 ``ttk.Treeview`` 没有 ``selectbackground`` 控件选项，只能通过自定义
    样式设置；而部分主题（尤其深色主题）默认选中态几乎看不出来，所以这里显式
    指定：优先跟随 ttkbootstrap 主题主色（主题界面版），主色与列表底色太接近
    或取不到时用通用蓝兜底。
    """
    base = PICK_SEL_FALLBACK
    try:
        if style is None:
            style = ttk.Style(root)
        colors = getattr(style, "colors", None)      # 只有 ttkbootstrap 的 Style 有
        primary = getattr(colors, "primary", None)
        row_bg = getattr(colors, "bg", None)
        if primary:
            candidate = str(primary)
            apart = (not row_bg) or abs(color_luminance(candidate)
                                        - color_luminance(str(row_bg))) >= 60
            if apart:
                base = candidate
    except Exception:
        pass
    return base, contrast_text_color(base)


# ===================================================================== #
# 我的收藏：本地存档（对照网页端 localStorage 里的 collectMusic）
# ===================================================================== #
def favorites_store_path() -> str:
    """收藏存档路径（%APPDATA%/JusicRoomPlayer/favorites.json，与界面配置同目录）。"""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "JusicRoomPlayer", FAVORITES_FILE)


def favorite_song_key(song) -> str:
    """收藏去重键（与网页端 isFavorite() 一致：按歌曲 id 的字符串形式比对）。"""
    return str((song or {}).get("id") or "").strip()


def normalize_favorites(data) -> list:
    """把收藏数据整理成去重后的歌曲列表，并保持原顺序。

    归档/导出用的是网页端同款格式 ``{"<id>": {...}}``；也兼容歌曲数组，
    这样网页端导出的收藏 JSON 可以直接导入本程序。
    """
    if isinstance(data, dict):
        items = list(data.values())
    elif isinstance(data, list):
        items = data
    else:
        return []
    songs, seen = [], set()
    for item in items:
        if not isinstance(item, dict):
            continue
        key = favorite_song_key(item)
        if not key or key in seen:
            continue
        seen.add(key)
        songs.append(dict(item))
    return songs


def load_favorites(path="") -> list:
    """读取本地收藏；文件不存在或损坏时返回空列表（不影响启动）。"""
    try:
        with open(path or favorites_store_path(), encoding="utf-8") as fh:
            return normalize_favorites(json.load(fh))
    except Exception:
        return []


def save_favorites(songs, path="") -> bool:
    """把收藏写回本地存档（``{id: song}`` JSON，与网页端导出的收藏文件一致）。"""
    target = path or favorites_store_path()
    payload = {favorite_song_key(s): s for s in (songs or []) if favorite_song_key(s)}
    try:
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


class JusicGui:
    # 「我的收藏」列表列定义（列 id, 表头文字）：点表头即可按该列排序
    FAV_COLUMNS = (("n", "歌曲"), ("a", "歌手 · 专辑"), ("s", "音源"), ("d", "时长"))
    THEME_UI = False             # 主题界面版（BootstrapGui）覆写为 True，用于挑对下载附件

    def __init__(self, root: tk.Tk, args):
        self.root = root
        self.args = args
        self.rooms = []
        self._room_by_iid = {}
        self._auto_entered = False
        self._lyrics = []            # [(start_ms, text), ...]
        self._lyric_t0 = 0.0         # 本曲本地起播时刻（time.monotonic）
        self._lyric_idx = -1
        self._lyric_after = None
        self._current_music = None   # 最近一次 MUSIC（用于下载）
        self._downloading = False    # 是否有下载任务进行中
        self._pending_reselect = None  # 刷新房间列表后要恢复选中的房间 id

        # 跨线程事件桥
        self.evq = queue.Queue()

        # 系统托盘：最小化时驻留托盘、后台继续播放
        self._tray = None
        self._in_tray = False

        # 点歌面板（打开时才创建）与搜索结果上下文
        self._pick_win = None
        self._pick_state = None
        self._pick_songs = {}

        # 点赞：队列数据 / 行映射 / 本会话点过的歌 / 已点赞的歌（去重）
        self._queue_songs = []
        self._queue_by_iid = {}
        self._liked_ids = set()
        self._picked_ids = set()      # 本会话自己点过歌的 id（服务端点赞仅认这些）
        self._last_like = None        # (歌曲id, 时间)：服务端拒绝时用来撤回 👍 标记

        # 我的收藏（本地存档，对应网页端 localStorage 的 collectMusic）
        self._favorites = load_favorites()
        self._favorite_ids = {favorite_song_key(s) for s in self._favorites}
        self._favorites_win = None    # 经典界面「我的收藏」窗口
        self._fav_page = None         # 主题界面「我的收藏」标签页
        self._fav_by_iid = {}
        self._fav_sort = ("", False)  # 收藏列表排序（列 id, 是否降序）；空列=按收藏顺序
        self._fav_count_var = None
        self._fav_status_var = None
        self._fav_playall_btn = None
        self.fav_tree = None
        self.fav_btn = None           # 播放栏 ♥ 按钮

        # 在线人员（SEND /house/houseuser）
        self._members = []
        self._member_by_iid = {}
        self._members_win = None      # 经典界面「在线人员」窗口
        self._members_page = None     # 主题界面「在线人员」标签页
        self.members_tree = None
        self._members_count_var = None
        self._members_status_var = None
        self._members_token = 0       # 请求序号：用于超时回调失效

        # 刚发出、还在等服务端回执的点歌请求：[(歌名, 音质标签, time.monotonic)]
        # 服务端的应答是 NOTICE 帧（可能是非 20000 的失败提示），用它提示到对应界面。
        self._pick_pending = []

        # 版本更新检查（GitHub / Gitee Releases）
        self._update_checking = False    # 是否有检查请求在途
        self._update_result = None       # 最近一次检查结果
        self._update_win = None          # 「检查更新」窗口
        self._update_auto_var = None     # 窗口里的「自动检查更新」勾选变量
        self._update_auto_chk = None     # 勾选框控件（☑️/☐ 文本样式）
        self._update_label = None        # 状态栏「检查更新」入口

        # 未显式指定 mpv 时，优先使用打进 exe 的内置 mpv
        mpv_path = args.mpv or bundled_mpv_path()
        self.client = RoomClient(host=args.host, volume=args.volume,
                                 mpv_path=mpv_path, listener=self._on_core_event)

        self._build_ui()
        self._init_tray()
        if self._favorites:
            self._log(f"已载入 {len(self._favorites)} 首本地收藏（点「我的收藏…」查看）", "muted")
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        # 启动后延迟自动检查最新版本（用户可在「检查更新」窗口里取消勾选关闭）
        try:
            if jusic_update.auto_check_enabled():
                self.root.after(1500, lambda: self._check_for_update(auto=True))
        except Exception:
            pass

    # ===================================================================== #
    # UI 搭建
    # ===================================================================== #
    def _build_ui(self):
        root = self.root
        self._version = self._app_version()
        root.title(f"Jusic 房间播放器 v{self._version}（低内存 · mpv 内核）")
        root.geometry("1000x720")
        root.minsize(860, 560)
        # 最小化 → 隐藏到系统托盘（见 _on_unmap）
        root.bind("<Unmap>", self._on_unmap)

        style = ttk.Style(root)
        try:
            style.theme_use("clam")
        except Exception:
            pass

        # ---- 总布局 ---- #
        outer = ttk.Frame(root, padding=6)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)

        paned = ttk.Panedwindow(outer, orient="horizontal")
        paned.grid(row=0, column=0, sticky="nsew")
        outer.rowconfigure(1, weight=0)
        outer.columnconfigure(1, weight=0)

        # ---- 左：房间列表 ---- #
        left = ttk.Frame(paned, padding=4)
        left.rowconfigure(2, weight=1)
        left.columnconfigure(0, weight=1)

        ttk.Label(left, text="房间列表（双击进入）",
                  font=(FONT, 10, "bold")).grid(row=0, column=0, sticky="w", pady=(0, 4))

        search_row = ttk.Frame(left)
        search_row.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        search_row.columnconfigure(0, weight=1)
        self.kw_var = tk.StringVar()
        ttk.Entry(search_row, textvariable=self.kw_var).grid(row=0, column=0, sticky="ew")
        ttk.Button(search_row, text="过滤", command=self._apply_filter).grid(row=0, column=1, padx=(4, 0))
        ttk.Button(search_row, text="刷新", command=self._refresh).grid(row=0, column=2, padx=(4, 0))

        tree_frame = ttk.Frame(left)
        tree_frame.grid(row=2, column=0, sticky="nsew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)
        cols = ("name", "pop", "lock", "desc")
        self.tree = ttk.Treeview(tree_frame, columns=cols, show="headings", height=16)
        self.tree.heading("name", text="房间")
        self.tree.heading("pop", text="在线")
        self.tree.heading("lock", text="锁")
        self.tree.heading("desc", text="简介")
        self.tree.column("name", width=210, anchor="w")
        self.tree.column("pop", width=52, anchor="center")
        self.tree.column("lock", width=40, anchor="center")
        self.tree.column("desc", width=180, anchor="w")
        vs = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")

        self.tree.bind("<Double-1>", lambda e: self._enter_selected())
        self.tree.bind("<Return>", lambda e: self._enter_selected())

        btn_row = ttk.Frame(left)
        btn_row.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        btn_row.columnconfigure(0, weight=1)
        ttk.Button(btn_row, text="进入选中房间", command=self._enter_selected).grid(row=0, column=0, sticky="ew")
        ttk.Button(btn_row, text="离开房间", command=self._leave).grid(row=0, column=1, padx=(6, 0))

        # ---- 右：播放信息 + 队列 + 日志 ---- #
        right = ttk.Frame(paned, padding=4)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(2, weight=2)     # 歌词区（可伸缩）
        right.rowconfigure(4, weight=1)     # 日志区

        info = ttk.Labelframe(right, text="当前播放", padding=6)
        info.grid(row=0, column=0, sticky="ew")
        info.columnconfigure(1, weight=1)
        self.track_var = tk.StringVar(value="—")
        ttk.Label(info, textvariable=self.track_var, font=(FONT, 13, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w")
        self.sub_var = tk.StringVar(value="等待房间歌曲推送…")
        ttk.Label(info, textvariable=self.sub_var, foreground="#555").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))

        self.room_var = tk.StringVar(value="未进入房间")
        self.online_var = tk.StringVar(value="—")
        ttk.Label(info, textvariable=self.room_var, foreground="#0a6").grid(row=2, column=0, sticky="w", pady=(4, 0))
        ttk.Label(info, textvariable=self.online_var, foreground="#06a").grid(row=2, column=1, sticky="e", pady=(4, 0))
        act = ttk.Frame(info)
        act.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        act.columnconfigure(4, weight=1)
        ttk.Button(act, text="切歌（投票）",
                   command=self._skip_vote).grid(row=0, column=0, sticky="w")
        ttk.Button(act, text="点歌…",
                   command=self._open_pick_dialog).grid(row=0, column=1, sticky="w", padx=(6, 0))
        self.fav_btn = ttk.Button(act, text="♡ 收藏",
                                  command=self._toggle_current_favorite)
        self.fav_btn.grid(row=0, column=2, sticky="w", padx=(6, 0))
        ttk.Button(act, text="我的收藏…",
                   command=self._open_favorites_dialog).grid(row=0, column=3, sticky="w", padx=(6, 0))
        ttk.Button(act, text="分享房间…",
                   command=self._share_room).grid(row=0, column=4, sticky="e")
        ttk.Button(act, text="在线人员…",
                   command=self._open_members_dialog).grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Label(act, text="普通成员投票，票数达标自动切歌",
                  foreground="#888", font=(FONT, 8)).grid(
            row=1, column=1, columnspan=4, sticky="w", padx=(6, 0), pady=(4, 0))

        vol_row = ttk.Frame(right)
        vol_row.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        vol_row.columnconfigure(1, weight=1)
        ttk.Label(vol_row, text="音量").grid(row=0, column=0, sticky="w")
        self.vol_var = tk.DoubleVar(value=self.args.volume)
        ttk.Scale(vol_row, from_=0, to=100, variable=self.vol_var,
                  command=lambda v: self.client.set_volume(int(float(v)))).grid(
            row=0, column=1, sticky="ew", padx=6)
        self.vol_label = ttk.Label(vol_row, text=f"{int(self.args.volume)}%", width=6)
        self.vol_label.grid(row=0, column=2, sticky="e")
        self.vol_var.trace_add("write", lambda *_: self.vol_label.config(text=f"{int(self.vol_var.get())}%"))
        ttk.Button(vol_row, text="选mpv…", width=8,
                   command=self._pick_mpv).grid(row=0, column=3, padx=(6, 0))
        dl_btn = ttk.Menubutton(vol_row, text="下载▾", width=8)
        dl_menu = tk.Menu(dl_btn, tearoff=0)
        dl_menu.add_command(label="下载当前歌曲（音频）", command=self._download_song)
        dl_menu.add_command(label="下载当前歌词（.lrc）", command=self._download_lyrics)
        dl_menu.add_command(label="下载歌曲 + 歌词（一起）", command=self._download_both)
        dl_btn["menu"] = dl_menu
        dl_btn.grid(row=0, column=4, padx=(6, 0))

        # 歌词（LRC，随播放时间同步高亮当前句）
        lyrf = ttk.Labelframe(right, text="歌词", padding=4)
        lyrf.grid(row=2, column=0, sticky="nsew", pady=(6, 0))
        lyrf.rowconfigure(0, weight=1)
        lyrf.columnconfigure(0, weight=1)
        self.lyr = tk.Text(lyrf, height=7, state="disabled", wrap="word",
                           font=(FONT, 10), foreground="#666",
                           highlightthickness=0, borderwidth=0)
        self.lyr.tag_configure("cur", foreground="#d01818", font=(FONT, 11, "bold"))
        self.lyr.tag_configure("next", foreground="#333")
        self.lyr.tag_configure("muted", foreground="#999")
        lyvs = ttk.Scrollbar(lyrf, orient="vertical", command=self.lyr.yview)
        self.lyr.configure(yscrollcommand=lyvs.set)
        self.lyr.grid(row=0, column=0, sticky="nsew")
        lyvs.grid(row=0, column=1, sticky="ns")
        self._lyric_hint("等待歌曲…")

        # 队列
        qf = ttk.Labelframe(right, text="点歌队列", padding=4)
        qf.grid(row=3, column=0, sticky="nsew", pady=(6, 0))
        qf.rowconfigure(0, weight=1)
        qf.columnconfigure(0, weight=1)
        qcols = ("n", "d", "fav", "liked")
        self.queue_tree = ttk.Treeview(qf, columns=qcols, show="headings", height=6)
        self.queue_tree.heading("n", text="歌曲")
        self.queue_tree.heading("d", text="时长/点歌人")
        self.queue_tree.heading("fav", text="收藏")
        self.queue_tree.heading("liked", text="点赞")
        self.queue_tree.column("n", width=190, anchor="w")
        self.queue_tree.column("d", width=142, anchor="w")
        self.queue_tree.column("fav", width=46, anchor="center")
        self.queue_tree.column("liked", width=48, anchor="center")
        qvs = ttk.Scrollbar(qf, orient="vertical", command=self.queue_tree.yview)
        self.queue_tree.configure(yscrollcommand=qvs.set)
        self.queue_tree.grid(row=0, column=0, sticky="nsew")
        qvs.grid(row=0, column=1, sticky="ns")
        qbar = ttk.Frame(qf)
        qbar.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Button(qbar, text="👍 点赞选中歌曲",
                   command=self._like_selected_queue).pack(side="left")
        ttk.Button(qbar, text="♡ 收藏选中歌曲",
                   command=self._favorite_selected_queue).pack(side="left", padx=(6, 0))

        # 日志
        lf = ttk.Labelframe(right, text="动态/日志", padding=4)
        lf.grid(row=4, column=0, sticky="nsew", pady=(6, 0))
        lf.rowconfigure(0, weight=1)
        lf.columnconfigure(0, weight=1)
        self.log = tk.Text(lf, height=8, state="disabled", wrap="word",
                           font=(FONT, 9), foreground="#333")
        self.log.tag_configure("music", foreground="#b00")
        self.log.tag_configure("warn", foreground="#a60")
        self.log.tag_configure("good", foreground="#0a6")
        self.log.tag_configure("muted", foreground="#777")
        ls = ttk.Scrollbar(lf, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=ls.set)
        self.log.grid(row=0, column=0, sticky="nsew")
        ls.grid(row=0, column=1, sticky="ns")
        # “显示聊天”：默认开启；用 ☑️/☐ 文本样式（避免主题默认的打叉样式）
        self.chat_var = tk.BooleanVar(value=True)
        self.chat_btn = tk.Checkbutton(right, text="", variable=self.chat_var,
                                       indicatoron=False, relief="flat", anchor="w",
                                       cursor="hand2", font=(FONT, 9),
                                       bg=self.root.cget("bg"),
                                       activebackground=self.root.cget("bg"),
                                       selectcolor=self.root.cget("bg"),
                                       highlightthickness=0, borderwidth=0)
        self.chat_btn.grid(row=5, column=0, sticky="w", pady=(4, 0))
        self.chat_var.trace_add("write", lambda *_: self._sync_chat_text())
        self._sync_chat_text()

        # 聊天输入行（回车或点“发送”）
        chat_row = ttk.Frame(right)
        chat_row.grid(row=6, column=0, sticky="ew", pady=(4, 0))
        chat_row.columnconfigure(0, weight=1)
        self.chat_input = ttk.Entry(chat_row, font=(FONT, 9))
        self.chat_input.grid(row=0, column=0, sticky="ew")
        self.chat_input.bind("<Return>", lambda e: self._send_chat())
        ttk.Button(chat_row, text="发送", width=6,
                   command=self._send_chat).grid(row=0, column=1, padx=(4, 0))

        # 昵称设置行（连接后自动应用；留空则用服务端默认昵称）
        nick_row = ttk.Frame(right)
        nick_row.grid(row=7, column=0, sticky="ew", pady=(4, 2))
        nick_row.columnconfigure(1, weight=1)
        ttk.Label(nick_row, text="昵称").grid(row=0, column=0, sticky="w")
        self.nick_var = tk.StringVar(value="")
        nick_entry = ttk.Entry(nick_row, textvariable=self.nick_var)
        nick_entry.grid(row=0, column=1, sticky="ew", padx=(4, 4))
        nick_entry.bind("<Return>", lambda e: self._apply_nickname())
        ttk.Button(nick_row, text="设置", width=6,
                   command=self._apply_nickname).grid(row=0, column=2)

        paned.add(left, weight=3)
        paned.add(right, weight=2)

        # 房间状态信息栏（切歌规则 / 播放模式 / 访客权限 / 等待时间等，来自 ROOM_STATE 帧）
        self._room_state_bar = self._build_room_state_bar(outer)
        self._room_state_bar.grid(row=1, column=0, sticky="ew", pady=(2, 0))

        # 状态栏
        status = ttk.Frame(outer, padding=(2, 4))
        status.grid(row=2, column=0, sticky="ew")
        self.status_var = tk.StringVar(value=f"后端 https://{self.args.host}{MUSIC_API} ｜ 未连接")
        ttk.Label(status, textvariable=self.status_var, foreground="#555").pack(side="left")
        self.mpv_var = tk.StringVar(value="mpv: …")
        ttk.Label(status, textvariable=self.mpv_var, foreground="#888").pack(side="right")
        # 版本更新入口（点击检查 GitHub / Gitee 上的最新版本；发现新版本时文字会变成提示）
        self._update_label = tk.Label(status, text="检查更新", fg="#0a66c2", cursor="hand2",
                                      font=(FONT, 8), bg=self.root.cget("bg"))
        self._update_label.pack(side="right", padx=(8, 2))
        self._update_label.bind("<Button-1>", lambda e: self._on_update_click())
        # 角落：版本号 + 开源协议与致谢入口（点击查看详情）
        about_label = tk.Label(status, text=f"ℹ 关于 · v{self._version} · GPL-3.0",
                               fg="#0a66c2", cursor="hand2",
                               font=(FONT, 8), bg=self.root.cget("bg"))
        about_label.pack(side="right", padx=(8, 2))
        about_label.bind("<Button-1>", lambda e: self._show_about())

        # 每 10 分钟自动刷新一次房间列表（静默，不打断操作/不刷屏）
        self.root.after(10 * 60 * 1000, self._auto_refresh)

    # ===================================================================== #
    # 房间状态信息栏（ROOM_STATE 帧：切歌规则 / 播放模式 / 访客权限 / 等待时间等）
    # ===================================================================== #
    ROOM_STATE_HINT_DISCONNECTED = "连接房间后显示切歌率与播放模式"
    ROOM_STATE_HINT_PENDING = "房间状态待同步"

    def _room_state_palette(self) -> dict:
        """信息栏配色（主题界面版覆写为跟随当前主题）。"""
        try:
            bg = self.root.cget("background")
        except Exception:
            bg = "#f0f0f0"
        return {
            "bg": bg, "label": "#777777", "rate": "#0a66c2",
            "rate_bg": "#eaf2ff", "on": "#0a8a5f", "off": "#777777",
            "pending": "#a86000", "plain": "#555555",
        }

    def _build_room_state_bar(self, parent):
        """构建房间状态信息栏（经典/主题两套界面共用，主题版只换配色与摆放位置）。"""
        pal = self._room_state_palette()
        bar = ttk.Frame(parent, padding=(4, 2))
        bar.columnconfigure(2, weight=1)
        self._room_state_bar = bar
        self._room_state_label = tk.Label(
            bar, text="房间状态", fg=pal["label"], bg=pal["bg"],
            font=(FONT, 8, "bold"))
        self._room_state_label.grid(row=0, column=0, sticky="w", padx=(0, 6))
        self._room_state_rate = tk.Label(
            bar, text="", fg=pal["rate"], bg=pal["rate_bg"],
            font=(FONT, 9, "bold"), padx=6, pady=1)
        self._room_state_rate.grid(row=0, column=1, sticky="w", padx=(0, 8))
        self._room_state_chips = tk.Frame(bar, bg=pal["bg"])
        self._room_state_chips.grid(row=0, column=2, sticky="ew")
        self._room_state_chips.bind("<Configure>", self._layout_room_state_chips)
        self._room_state_chip_widgets = []
        self._room_state = None
        self._render_room_state(None)
        return bar

    def _render_room_state(self, state):
        """按最新房间状态重绘信息栏；state 为空时显示提示文案。"""
        bar = getattr(self, "_room_state_bar", None)
        if bar is None:
            return
        pal = self._room_state_palette()
        self._room_state_label.configure(fg=pal["label"], bg=pal["bg"])
        self._room_state_chips.configure(bg=pal["bg"])
        for widget in self._room_state_chip_widgets:
            try:
                widget.destroy()
            except Exception:
                pass
        self._room_state_chip_widgets = []
        if not isinstance(state, dict):
            connected = bool(getattr(getattr(self, "client", None), "connected", False))
            hint = (self.ROOM_STATE_HINT_PENDING if connected
                    else self.ROOM_STATE_HINT_DISCONNECTED)
            self._room_state_rate.configure(text=hint, fg=pal["off"], bg=pal["bg"])
            return
        self._room_state_rate.configure(
            text=describe_vote_rule(state), fg=pal["rate"], bg=pal["rate_bg"])
        for chip in room_state_chips(state):
            color = pal.get(chip.get("state") or "plain", pal["plain"])
            widget = tk.Label(
                self._room_state_chips, text="● " + chip["text"], fg=color,
                bg=pal["bg"], font=(FONT, 9))
            self._room_state_chip_widgets.append(widget)
        self._layout_room_state_chips()

    def _layout_room_state_chips(self, event=None):
        """把状态标签按可用宽度自动折行排列（窗口变窄时也不被截断）。"""
        frame = getattr(self, "_room_state_chips", None)
        if frame is None:
            return
        try:
            width = frame.winfo_width()
        except Exception:
            return
        if width <= 1:
            width = 100000                    # 尚未完成布局：先排成一行
        row = col = 0
        used = 0
        gap = 6
        for widget in getattr(self, "_room_state_chip_widgets", []):
            try:
                w = widget.winfo_reqwidth()
            except Exception:
                continue
            if col and used + w + gap > width:
                row += 1
                col = 0
                used = 0
            try:
                widget.grid(row=row, column=col, sticky="w", padx=(0, gap), pady=1)
            except Exception:
                pass
            used += w + gap
            col += 1

    def _sync_chat_text(self):
        """把“显示聊天”复选框渲染成 ☑️/☐ 文本，并同步是否接收聊天事件。"""
        on = bool(self.chat_var.get())
        self.client.show_chat = on
        try:
            self.chat_btn.configure(text=("☑️ 显示聊天" if on else "☐ 显示聊天"),
                                    fg=("#0a6" if on else "#666"))
        except Exception:
            pass

    def _auto_refresh(self):
        """定时静默刷新房间列表，并尽量保留当前选中项。"""
        try:
            sel = self._selected_room()
            self._pending_reselect = str(sel.get("id")) if sel else None
            self.client.refresh_rooms(silent=True)
        except Exception:
            pass
        finally:
            try:
                self.root.after(10 * 60 * 1000, self._auto_refresh)
            except Exception:
                pass

    # ===================================================================== #
    # 动作
    # ===================================================================== #
    def _refresh(self):
        sel = self._selected_room()
        self._pending_reselect = str(sel.get("id")) if sel else None
        self._log("正在获取房间列表…", "muted")
        self.client.refresh_rooms()

    def _apply_filter(self):
        kw = self.kw_var.get().strip().lower()
        self._populate(self.rooms, kw)

    def _populate(self, rooms, keyword: str = ""):
        rows = sort_rooms(rooms)
        if keyword:
            rows = [r for r in rows
                    if keyword in str(r.get("name") or "").lower()
                    or keyword in str(r.get("desc") or "").lower()]
        self._room_by_iid.clear()
        self.tree.delete(*self.tree.get_children())
        for i, r in enumerate(rows):
            iid = str(i)
            self._room_by_iid[iid] = r
            lock = "🔒" if r.get("needPwd") else ""
            self.tree.insert("", "end", iid=iid, values=(
                str(r.get("name") or "")[:22],
                r.get("population") or 0,
                lock,
                str(r.get("desc") or "")[:24],
            ))

    def _selected_room(self):
        sel = self.tree.selection()
        if not sel:
            return None
        return self._room_by_iid.get(sel[0])

    def _enter_selected(self):
        room = self._selected_room()
        if not room:
            self._log("请先在左侧选择一个房间", "warn")
            return
        name = room.get("name") or room.get("id")
        if self.client.room and str(self.client.room.get("id")) == str(room.get("id")):
            self._log(f"已在该房间：{name}", "good")
            return
        pwd = ""
        if room.get("needPwd"):
            pwd = simpledialog.askstring("房间密码", f"房间「{name}」需要密码：",
                                         show="*", parent=self.root) or ""
        self.client.enter_room(str(room.get("id")), pwd)
        self._log(f"正在切换房间：{name} …", "muted")

    def _leave(self):
        self.client.leave_room()
        self._room_state = None
        self._render_room_state(None)
        self._log("已离开房间", "muted")

    def _skip_vote(self):
        """切歌：普通成员为投票切歌（票数达标自动切），管理员直接切歌。"""
        if not self.client.connected:
            self._log("尚未连接房间，无法切歌", "warn")
            return
        self.client.skip_vote()
        self._log("已发送切歌请求（投票切歌）…", "muted")

    def _send_chat(self):
        """把输入框内容发送到房间聊天（服务端会广播回显到日志区）。"""
        text = self.chat_input.get().strip()
        if not text:
            return
        if not self.client.connected:
            self._log("尚未连接房间，无法发送聊天", "warn")
            return
        if self.client.send_chat(text):
            self.chat_input.delete(0, "end")
        else:
            self._log("消息为空，未发送", "warn")

    def _apply_nickname(self):
        """设置房间内昵称（留空则使用服务端默认昵称）。"""
        name = self.nick_var.get().strip()
        if not name:
            self._log("请输入昵称（留空则使用服务端默认昵称）", "warn")
            return
        if not self.client.connected:
            self._log("尚未连接房间，无法设置昵称", "warn")
            return
        self.client.set_nickname(name)
        self._log(f"已发送昵称设置：{name}", "muted")

    # ---------------- 点歌（搜索曲库 / 加入队列） ---------------- #
    def _open_pick_dialog(self):
        """打开点歌面板：搜索各音源曲库，选中后加入房间点歌队列。"""
        if not self.client.connected:
            self._log("尚未连接房间，无法点歌", "warn")
            messagebox.showinfo("还未连接房间",
                                "请先进入一个房间，再使用点歌功能。", parent=self.root)
            return
        win = getattr(self, "_pick_win", None)
        if win is not None and win.winfo_exists():
            win.lift()
            win.focus_force()
            return

        win = tk.Toplevel(self.root)
        self._pick_win = win
        win.title("点歌")
        win.transient(self.root)
        win.minsize(560, 400)
        win.geometry("660x480")
        try:
            self.root.update_idletasks()
            win.geometry(f"+{self.root.winfo_rootx() + 140}+{self.root.winfo_rooty() + 80}")
        except Exception:
            pass
        win.protocol("WM_DELETE_WINDOW", self._close_pick_dialog)
        win.bind("<Escape>", lambda e: self._close_pick_dialog())

        # 搜索结果上下文（关闭面板时清空）
        self._pick_songs = {}          # 行 iid -> 歌曲 dict
        self._pick_state = {"keyword": "", "page": 0, "songs": [], "total": 0,
                            "loading": False, "token": 0}

        body = ttk.Frame(win, padding=8)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(2, weight=1)

        # 搜索行：关键词 + 音源 + 搜索 / 热歌榜
        search_row = ttk.Frame(body)
        search_row.grid(row=0, column=0, sticky="ew")
        search_row.columnconfigure(0, weight=1)
        self._pick_kw_var = tk.StringVar()
        kw_entry = ttk.Entry(search_row, textvariable=self._pick_kw_var)
        kw_entry.grid(row=0, column=0, sticky="ew")
        kw_entry.bind("<Return>", lambda e: self._pick_search(reset=True))
        self._pick_src_var = tk.StringVar(value="网易")
        ttk.Combobox(search_row, textvariable=self._pick_src_var, width=6,
                     state="readonly", values=list(SONG_SOURCE_CODES)).grid(
            row=0, column=1, padx=(6, 0))
        self._pick_search_btn = ttk.Button(search_row, text="搜索",
                                           command=lambda: self._pick_search(reset=True))
        self._pick_search_btn.grid(row=0, column=2, padx=(6, 0))
        ttk.Button(search_row, text="热歌榜",
                   command=self._pick_hot).grid(row=0, column=3, padx=(4, 0))

        self._pick_status_var = tk.StringVar(
            value="输入歌名/歌手后点「搜索」；也可以点「热歌榜」看看热门金曲")
        ttk.Label(body, textvariable=self._pick_status_var,
                  foreground="#555").grid(row=1, column=0, sticky="w", pady=(6, 4))

        # 结果列表
        tree_box = ttk.Frame(body)
        tree_box.grid(row=2, column=0, sticky="nsew")
        tree_box.rowconfigure(0, weight=1)
        tree_box.columnconfigure(0, weight=1)
        cols = ("n", "a", "d")
        self._pick_tree = ttk.Treeview(tree_box, columns=cols, show="headings", height=12)
        self._pick_tree.heading("n", text="歌曲")
        self._pick_tree.heading("a", text="歌手 · 专辑")
        self._pick_tree.heading("d", text="时长")
        self._pick_tree.column("n", width=250, anchor="w")
        self._pick_tree.column("a", width=270, anchor="w")
        self._pick_tree.column("d", width=70, anchor="center")
        vs = ttk.Scrollbar(tree_box, orient="vertical", command=self._pick_tree.yview)
        self._pick_tree.configure(yscrollcommand=vs.set)
        self._pick_tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        # 选中行高亮（底色 + ▶ 前缀）：不再支持双击直接点歌，必须选中后点按钮
        self._style_pick_tree()
        self._pick_tree.bind("<<TreeviewSelect>>", self._pick_mark_selection)
        self._pick_tree.bind("<Return>", lambda e: self._pick_send("320k"))

        # 操作行
        btns = ttk.Frame(body)
        btns.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        btns.columnconfigure(3, weight=1)
        ttk.Button(btns, text="点歌 · 标准",
                   command=lambda: self._pick_send("320k")).grid(row=0, column=0, sticky="w")
        ttk.Button(btns, text="点歌 · 高清",
                   command=lambda: self._pick_send("flac")).grid(row=0, column=1, padx=(6, 0))
        self._pick_more_btn = ttk.Button(btns, text="加载更多", state="disabled",
                                         command=lambda: self._pick_search(reset=False))
        self._pick_more_btn.grid(row=0, column=2, padx=(6, 0))
        ttk.Button(btns, text="关闭", width=8,
                   command=self._close_pick_dialog).grid(row=0, column=4, sticky="e")

        ttk.Label(body, text="先单击选中歌曲（选中行会高亮并带 ▶ 标记），"
                             "再点「点歌 · 标准」或「点歌 · 高清」（FLAC）。"
                             "若房间禁止访客点歌，服务端会推送通知说明。",
                  foreground="#888", font=(FONT, 8)).grid(row=4, column=0, sticky="w", pady=(6, 0))
        kw_entry.focus_set()

    def _close_pick_dialog(self):
        win, self._pick_win = getattr(self, "_pick_win", None), None
        self._pick_state = None
        self._pick_songs = {}
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass

    def _pick_source(self):
        try:
            return source_code(self._pick_src_var.get())
        except Exception:
            return "wy"

    def _pick_search(self, reset=True, keyword=None):
        """发起搜索；reset=False 表示「加载更多」（页码 +1 并追加结果）。"""
        st = getattr(self, "_pick_state", None)
        if st is None or not self.client.connected:
            return
        if reset:
            kw = (self._pick_kw_var.get() if keyword is None else keyword).strip()
            if not kw:
                self._pick_status_var.set("请输入歌名、歌手或关键词")
                return
            self._pick_kw_var.set(kw)
            st.update({"keyword": kw, "page": 0, "songs": [], "total": 0})
        page = st["page"] + 1
        st["page"] = page
        st["loading"] = True
        st["token"] += 1
        token = st["token"]
        if not self.client.search_songs(st["keyword"], self._pick_source(), page):
            st["loading"] = False
            self._pick_status_var.set("搜索关键词为空")
            return
        self._pick_status_var.set(f"正在搜索「{st['keyword']}」（{st['page']}/{self._pick_source()}）…")
        self._pick_more_btn.configure(state="disabled")
        if reset:
            self._render_pick_rows(keep_scroll=False)
        self.root.after(8000, lambda: self._pick_timeout(token))

    def _pick_hot(self):
        """热歌榜：与网页端「热歌」面板一致，用 *热歌榜 作为关键词。"""
        self._pick_search(reset=True, keyword="*热歌榜")

    def _pick_timeout(self, token):
        st = getattr(self, "_pick_state", None)
        if not st or st.get("token") != token or not st.get("loading"):
            return
        st["loading"] = False
        self._pick_status_var.set("搜索响应超时：请重试或换个音源")

    def _on_search_result(self, data):
        """核心层 "search" 事件：把结果渲染进点歌面板。"""
        st = getattr(self, "_pick_state", None)
        win = getattr(self, "_pick_win", None)
        if st is None or win is None or not win.winfo_exists():
            return
        songs = list(data.get("songs") or [])
        st["loading"] = False
        st["token"] += 1                     # 让未触发的超时回调失效
        if st["page"] <= 1:
            st["songs"] = songs
        else:
            st["songs"].extend(songs)
        st["total"] = int(data.get("total") or len(st["songs"]))
        self._render_pick_rows()
        if not st["songs"]:
            self._pick_status_var.set(f"没有找到「{st['keyword']}」，换个关键词或音源试试")
        else:
            self._pick_status_var.set(f"共 {st['total']} 首，已显示 {len(st['songs'])} 首"
                                      f"（音源 {self._pick_src_var.get()}）")

    @staticmethod
    def _song_unavailable(song) -> bool:
        """搜索结果是否不可播（复用核心库判断，命令行版同源）。"""
        return song_unavailable(song)

    @staticmethod
    def _album_label(album) -> str:
        """专辑名：实测后端给的是对象 {"name": ...}，也兼容字符串。"""
        return song_album({"album": album})

    def _style_pick_tree(self):
        """给点歌结果列表换一个「选中行很显眼」的样式。

        普通 ttk.Treeview 没有 selectbackground 控件选项，只能配自定义样式；
        默认样式的选中态在部分主题（尤其深色）下几乎看不出来，所以显式指定
        主题主色为底色 + 自动对比字色，并对 !focus（列表失去键盘焦点）也保持
        同样的颜色，避免点完其他地方后选中行变灰看不清。
        """
        tree = getattr(self, "_pick_tree", None)
        if tree is None:
            return
        try:
            if not tree.winfo_exists():
                return
        except Exception:
            return
        bg, fg = pick_selection_colors(self.root, getattr(self, "style", None))
        try:
            style = ttk.Style(self.root)
            style.configure(PICK_TREE_STYLE, selectbackground=bg, selectforeground=fg)
            style.map(PICK_TREE_STYLE,
                      background=[("selected", bg)],
                      foreground=[("selected", fg)])
            tree.configure(style=PICK_TREE_STYLE)
        except Exception:
            pass

    def _pick_mark_selection(self, event=None):
        """选中行加「▶」前缀（配合底色，让选中哪首一眼可见）。"""
        tree = getattr(self, "_pick_tree", None)
        songs = getattr(self, "_pick_songs", None)
        if tree is None or not songs:
            return
        try:
            sel = tree.selection()
        except Exception:
            return
        chosen = sel[0] if sel else None
        for iid, song in list(songs.items()):
            name = str(song.get("name") or "未知歌曲")[:34]
            try:
                tree.set(iid, "n", ("▶ " if iid == chosen else "") + name)
            except Exception:
                pass

    def _render_pick_rows(self, keep_scroll=True):
        st = getattr(self, "_pick_state", None)
        if st is None:
            return
        pos = self._pick_tree.yview()[0] if keep_scroll else 0.0
        self._pick_tree.delete(*self._pick_tree.get_children())
        self._pick_songs.clear()
        for i, song in enumerate(st["songs"]):
            iid = str(i)
            self._pick_songs[iid] = song
            artist = str(song.get("artist") or "未知歌手")
            album = self._album_label(song.get("album"))
            meta = f"{artist} · {album}" if album else artist
            if self._song_unavailable(song):
                meta = "[不可用] " + meta
            self._pick_tree.insert("", "end", iid=iid, values=(
                str(song.get("name") or "未知歌曲")[:34],
                meta[:44],
                human_seconds(song.get("duration")),
            ))
        if st["songs"]:
            self._pick_tree.yview_moveto(pos)
        more = len(st["songs"]) < st["total"]
        self._pick_more_btn.configure(state=("normal" if more else "disabled"))
        self._pick_mark_selection()        # 重绘后保持「▶」标记

    def _pick_send(self, quality: str = "320k"):
        """把选中歌曲加入房间点歌队列（quality: 320k 标准 / flac 高清）。"""
        sel = self._pick_tree.selection()
        if not sel:
            self._pick_status_var.set("请先在列表中选择一首歌")
            return
        song = self._pick_songs.get(sel[0])
        if not song:
            return
        if self._song_unavailable(song):
            self._pick_status_var.set("这首在当前音源不可用，换一首试试")
            return
        if not self.client.connected:
            self._pick_status_var.set("尚未连接房间，无法点歌")
            return
        label = "高清(FLAC)" if quality == "flac" else "标准(320k)"
        name = str(song.get("name") or "")
        artist = str(song.get("artist") or "")
        ok = self.client.pick_song(song.get("id"), name,
                                   song.get("source") or self._pick_source(), quality)
        if ok:
            self._picked_ids.add(str(song.get("id")))     # 记为本会话自己点的歌
            self._log(f"点歌（{label}）：{name} - {artist}", "good")
            self._track_pending_pick(name, label)         # 等服务端回执（成功/失败）
            self._pick_status_var.set(
                f"已发送点歌请求（{label}）：{name} - {artist}（等待服务端确认…）")
        else:
            self._pick_status_var.set("点歌失败：歌曲 id 无效")

    # ---------------- 服务端提示（NOTICE） ---------------- #
    # 说明：点歌被拒（房间禁止点歌/进房等待未满/无点歌权限）时，服务端回的是
    # **非 20000 码** 的 NOTICE，例如实测：{"code":"40000","message":"进入房间满10分钟后
    # 才能点歌，还需等待约10分钟"}。核心层现在会把这类提示原样传出（不再按 code 过滤）。
    def _on_notice(self, text):
        """处理服务端 NOTICE：优先关联到刚发出的点歌请求，否则记为普通通知。"""
        text = str(text or "").strip()
        if not text:
            return
        if "未发现此歌" in text:
            rolled = self._rollback_last_like()
            self._log("[点赞] 未生效：该后端只接受「自己点的歌」点赞"
                      "（点歌归属不匹配）" + ("，已撤回点赞标记" if rolled else ""), "warn")
            return
        if self._claim_pick_notice(text):
            return                          # 已作为点歌回执提示到点歌/收藏界面
        self._log(f"[通知] {text}", "warn")

    def _track_pending_pick(self, name, label=""):
        """记录一次刚发出的点歌请求，等待服务端回执（与网页端 pendingPicks 同思路）。"""
        now = time.monotonic()
        self._pick_pending = [p for p in getattr(self, "_pick_pending", [])
                              if now - p[2] < PICK_WAIT_SECONDS]
        self._pick_pending.append((str(name or ""), str(label or ""), now))

    def _claim_pick_notice(self, text) -> bool:
        """这条 NOTICE 是不是刚发出的点歌请求的应答？是则提示出来并返回 True。"""
        now = time.monotonic()
        pending = [p for p in getattr(self, "_pick_pending", [])
                   if now - p[2] < PICK_WAIT_SECONDS]
        self._pick_pending = pending
        for entry in pending:
            name, label, _at = entry
            if (name and name in text) or any(h in text for h in PICK_NOTICE_HINTS):
                self._pick_pending.remove(entry)
                self._pick_result_note(text, "点歌成功" in text or "添加成功" in text,
                                       name=name, label=label)
                return True
        return False

    def _pick_result_note(self, text, ok, name="", label=""):
        """把服务端对点歌的应答显示出来：日志 + 底部状态栏 + 点歌/收藏面板状态栏。"""
        clean = str(text or "").strip()
        for prefix in ("点歌成功", "点歌失败"):
            if clean.startswith(prefix):
                clean = clean[len(prefix):].lstrip("：: ")
                break
        msg = f"点歌{'成功' if ok else '失败'}" + (f"：{clean}" if clean else "")
        if label:
            msg += f"（{label}）"
        self._log(msg, "good" if ok else "warn")
        if not ok:
            # 失败时也写到底部状态栏，避免用户没打开点歌面板时“看不到任何提示”
            try:
                self.status_var.set(msg)
            except Exception:
                pass
        for attr in ("_pick_status_var", "_fav_status_var"):
            var = getattr(self, attr, None)
            if var is not None:
                try:
                    var.set(msg)
                except Exception:
                    pass

    # ---------------- 点歌队列渲染 / 点赞 ---------------- #
    def _render_queue(self):
        """重绘点歌队列；「收藏」列 ♥ 表示已收藏，列「点赞」❤ 表示已点赞。"""
        pos = self.queue_tree.yview()[0]
        self.queue_tree.delete(*self.queue_tree.get_children())
        self._queue_by_iid.clear()
        for i, song in enumerate(self._queue_songs, 1):
            iid = str(i - 1)                 # 固定行号，便于按行取歌曲点赞
            self._queue_by_iid[iid] = song
            txt = f"{i}. {song.get('name') or ''} - {song.get('artist') or ''}"
            sub = (f"{human_seconds(song.get('duration'))}　点："
                   f"{song.get('nickName') or song.get('picker') or '?'}")
            liked = "👍" if str(song.get("id")) in self._liked_ids else ""
            fav = "♥" if self._is_favorite(song) else ""
            self.queue_tree.insert("", "end", iid=iid,
                                   values=(txt[:44], sub[:36], fav, liked))
        if self._queue_songs:
            try:
                self.queue_tree.yview_moveto(pos)      # 重绘后保持滚动位置
            except Exception:
                pass

    def _like_song(self, song, where="") -> bool:
        """给指定歌曲点赞（对应网页端播放栏/队列的「点赞」）。

        实测该后端按「点歌归属表」匹配：**只接受自己点的歌**，别人的歌会立刻回
        NOTICE「点歌列表未发现此歌」；且点赞数并不下发（MUSIC 帧无计数字段，
        网页端也只在本地 +1）。因此这里只发指令 + 日志说明 + 本房间内去重。
        """
        if not song or not str(song.get("id") or "").strip():
            self._log("没有可以点赞的歌曲", "warn")
            return False
        if not self.client.connected:
            self._log("尚未连接房间，无法点赞", "warn")
            return False
        sid = str(song.get("id"))
        if sid in self._liked_ids:
            self._log(f"这首已经点过赞了：{song.get('name') or sid}", "muted")
            return False
        if not self.client.good_song(sid):
            self._log("点赞失败：歌曲 id 无效", "warn")
            return False
        self._liked_ids.add(sid)
        self._last_like = (sid, time.monotonic())
        note = "（房间已开启点赞排序，顺序可能随之调整）" if self.client.good_mode else ""
        self._log(f"已发送点赞请求{where}：{song.get('name') or sid}"
                  f" - {song.get('artist') or ''}{note}", "good")
        if sid not in self._picked_ids:
            self._log("  提示：服务端只接受「自己点的歌」点赞，别人的歌可能回"
                      "“点歌列表未发现此歌”（本次会话没点过这首）", "muted")
        self._render_queue()          # 队列里立刻显示 👍 标记
        return True

    def _rollback_last_like(self):
        """服务端明确拒绝点赞时，撤回刚打上的 👍 标记（避免显示不实状态）。"""
        last, self._last_like = self._last_like, None
        if not last:
            return False
        sid, at = last
        if time.monotonic() - at > 15:        # 太久的通知不再关联
            return False
        if sid in self._liked_ids:
            self._liked_ids.discard(sid)
            self._render_queue()
            return True
        return False

    def _like_selected_queue(self):
        """点赞点歌队列中选中的歌曲（房间开启点赞排序时会影响顺序）。"""
        sel = self.queue_tree.selection()
        if not sel:
            self._log("请先在点歌队列中选择一首歌", "warn")
            return
        song = self._queue_by_iid.get(sel[0])
        if not song:
            self._log("这首歌已不在队列中，请等待队列刷新", "warn")
            return
        self._like_song(song, "队列")

    # ---------------- 我的收藏（网页端「我的收藏」同款） ---------------- #
    def _is_favorite(self, song_or_id) -> bool:
        """是否已收藏（按歌曲 id 比对，与网页端 isFavorite() 一致）。"""
        if isinstance(song_or_id, dict):
            key = favorite_song_key(song_or_id)
        else:
            key = str(song_or_id or "").strip()
        return bool(key) and key in self._favorite_ids

    def _persist_favorites(self):
        """写回本地存档（%APPDATA%/JusicRoomPlayer/favorites.json）。"""
        if not save_favorites(self._favorites):
            self._log("收藏写入本地存档失败（文件可能被占用或没有写入权限）", "warn")

    def _fav_note(self, text, tag=None):
        """收藏相关提示：写入日志区，并同步到「我的收藏」界面状态栏（如已打开）。"""
        self._log(text, tag)
        var = getattr(self, "_fav_status_var", None)
        if var is not None:
            try:
                var.set(text)
            except Exception:
                pass

    def _sync_favorite_button(self):
        """同步播放栏 ♥ 按钮（当前歌曲是否已收藏）。"""
        btn = getattr(self, "fav_btn", None)
        if btn is None:
            return
        try:
            btn.configure(text=("♥ 已收藏" if self._is_favorite(self._current_music)
                                else "♡ 收藏"))
        except Exception:
            pass

    def _refresh_favorite_state(self):
        """收藏变化后统一刷新：去重索引、播放栏 ♥、队列 ♥ 列、收藏列表。"""
        self._favorite_ids = {favorite_song_key(s) for s in self._favorites}
        self._sync_favorite_button()
        self._render_queue()
        self._render_favorites()

    def _toggle_favorite(self, song=None, where="") -> bool:
        """收藏 / 取消收藏一首歌（对应网页端播放栏 ♥ 与队列行 ♥）。

        与网页端行为一致：已在收藏中就移除；否则插到列表最前（收藏时不保留歌词）。
        收藏只写本机存档，不影响房间，也不受服务端限制。
        """
        song = self._current_music if song is None else song
        key = favorite_song_key(song)
        if not song or not key:
            self._log("当前没有可收藏的歌曲", "warn")
            return False
        index = next((i for i, item in enumerate(self._favorites)
                      if favorite_song_key(item) == key), -1)
        name = str(song.get("name") or key)
        artist = str(song.get("artist") or "")
        if index >= 0:
            self._favorites.pop(index)
            added = False
        else:
            item = dict(song)
            item["lyric"] = ""                  # 网页端收藏时同样不保留歌词
            self._favorites.insert(0, item)     # 最新收藏排最前
            added = True
        self._persist_favorites()
        self._refresh_favorite_state()
        label = f"{name} - {artist}".strip(" -")
        self._fav_note(f"{'已收藏' if added else '已取消收藏'}{where}：{label}",
                       "good" if added else "muted")
        return added

    def _toggle_current_favorite(self):
        """播放栏 ♥：收藏 / 取消收藏当前播放的歌曲。"""
        if not self._current_music:
            self._log("当前没有播放中的歌曲，无法收藏", "warn")
            return
        self._toggle_favorite(self._current_music, "当前播放")

    def _favorite_selected_queue(self):
        """收藏 / 取消收藏点歌队列中选中的歌曲（对应网页端队列行的 ♥）。"""
        sel = self.queue_tree.selection()
        if not sel:
            self._log("请先在点歌队列中选择一首歌", "warn")
            return
        song = self._queue_by_iid.get(sel[0])
        if not song:
            self._log("这首歌已不在队列中，请等待队列刷新", "warn")
            return
        self._toggle_favorite(song, "（队列）")

    def _selected_favorite(self):
        """取「我的收藏」列表中选中的歌曲；未选中时给出提示并返回 None。"""
        tree = getattr(self, "fav_tree", None)
        if tree is None:
            self._fav_note("请先打开「我的收藏」", "warn")
            return None
        try:
            sel = tree.selection()
        except Exception:
            sel = ()
        if not sel:
            self._fav_note("请先在收藏列表中选择一首歌", "warn")
            return None
        song = self._fav_by_iid.get(sel[0])
        if not song:
            self._fav_note("这首收藏已不在列表中，请重新选择", "warn")
            return None
        return song

    def _favorite_pick(self, song, quality="320k") -> bool:
        """把收藏里的歌加入房间点歌队列（对应网页端收藏行的「播放」）。"""
        key = favorite_song_key(song)
        if not key:
            self._fav_note("这首歌缺少歌曲 id，无法点歌", "warn")
            return False
        if not self.client.connected:
            self._fav_note("尚未连接房间，无法点歌", "warn")
            return False
        name = str(song.get("name") or key)
        artist = str(song.get("artist") or "")
        label = "高清(FLAC)" if quality == "flac" else "标准(320k)"
        if not self.client.pick_song(key, name, song.get("source") or "wy", quality):
            self._fav_note("点歌失败：歌曲 id 无效", "warn")
            return False
        self._picked_ids.add(key)              # 记为本会话自己点的歌（点赞需要）
        self._track_pending_pick(name, label)  # 等服务端回执（成功/失败）
        self._fav_note(f"点歌（{label}）：{name} - {artist}（等待服务端确认…）".strip(" -"),
                       "good")
        return True

    def _favorite_pick_selected(self, quality="320k"):
        """点歌选中的收藏（双击收藏项也可以）。"""
        song = self._selected_favorite()
        if song is not None:
            self._favorite_pick(song, quality)

    def _favorite_remove_selected(self):
        """取消收藏选中的歌（对应网页端收藏行的「取消收藏」）。"""
        song = self._selected_favorite()
        if song is not None:
            self._toggle_favorite(song, "（收藏列表）")

    def _favorite_play_all(self):
        """播放全部：把收藏依次加入房间点歌队列（对应网页端「播放全部」）。"""
        if not self._favorites:
            self._fav_note("收藏列表为空，没有可点播的歌曲", "warn")
            return
        if not self.client.connected:
            self._fav_note("尚未连接房间，无法点歌", "warn")
            return
        sent = 0
        for song in list(self._favorites):
            if self._favorite_pick(song):
                sent += 1
        self._fav_note(f"已把 {sent}/{len(self._favorites)} 首收藏发送到点歌队列", "good")

    def _favorite_clear(self):
        """清空收藏（对应网页端收藏面板的「清空」）。"""
        if not self._favorites:
            self._fav_note("收藏列表已经是空的", "muted")
            return
        if not messagebox.askyesno(
                "清空我的收藏",
                f"确定要清空全部 {len(self._favorites)} 首收藏吗？\n"
                "此操作不可撤销（可先「导出」备份）。",
                parent=self._favorites_win or self.root):
            return
        self._favorites = []
        self._persist_favorites()
        self._refresh_favorite_state()
        self._fav_note("收藏已清空", "muted")

    def _favorite_export(self):
        """导出收藏为 JSON（与网页端「导出」同格式，可互相导入）。"""
        if not self._favorites:
            self._fav_note("收藏列表为空，没有可导出的内容", "warn")
            return
        path = filedialog.asksaveasfilename(
            parent=self._favorites_win or self.root, title="导出我的收藏",
            initialfile=f"jusic-favorites-{int(time.time())}.json",
            defaultextension=".json",
            filetypes=[("JSON 收藏文件", "*.json"), ("所有文件", "*.*")])
        if not path:
            return
        if save_favorites(self._favorites, path):
            self._fav_note(f"已导出 {len(self._favorites)} 首收藏："
                           f"{os.path.basename(path)}", "good")
        else:
            self._fav_note("导出失败：无法写入该文件", "warn")

    def _favorite_import(self):
        """从 JSON 导入收藏（兼容网页端「导出」的文件：对象或数组均可）。"""
        path = filedialog.askopenfilename(
            parent=self._favorites_win or self.root, title="导入我的收藏（JSON）",
            filetypes=[("JSON 收藏文件", "*.json"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as fh:
                incoming = normalize_favorites(json.load(fh))
        except Exception as exc:
            self._fav_note(f"收藏文件读取失败：{exc}", "warn")
            return
        if not incoming:
            self._fav_note("收藏文件里没有可识别的歌曲，请确认是网页端导出的收藏 JSON", "warn")
            return
        merged = {favorite_song_key(s): s for s in self._favorites}
        added = 0
        for song in incoming:
            key = favorite_song_key(song)
            if not key:
                continue
            if key not in merged:
                added += 1
            merged[key] = song
        self._favorites = list(merged.values())
        self._persist_favorites()
        self._refresh_favorite_state()
        self._fav_note(f"已导入 {len(incoming)} 首收藏（新增 {added} 首）", "good")

    # ---------------- 收藏列表排序（点表头即排序） ---------------- #
    @staticmethod
    def _favorite_sort_value(column, song):
        """取某列用于排序的键：时长按毫秒数值，其余按不区分大小写的文本。"""
        song = song or {}
        if column == "n":
            return str(song.get("name") or "").lower()
        if column == "s":
            return str(song.get("source") or "").lower()
        if column == "d":
            try:
                return int(float(song.get("duration") or 0))
            except (TypeError, ValueError):
                return 0
        return (str(song.get("artist") or "").lower(),
                str(song_album(song) or "").lower())

    def _favorite_rows(self):
        """按当前排序设置返回收藏列表（不改动本机收藏存档里的顺序）。

        排序只影响列表显示：导出、播放全部与后续新增收藏的顺序仍以存档为准。
        """
        rows = list(self._favorites)
        column, reverse = getattr(self, "_fav_sort", ("", False))
        if column:
            try:
                rows.sort(key=lambda s: self._favorite_sort_value(column, s),
                          reverse=bool(reverse))
            except Exception:
                pass
        return rows

    def _apply_fav_headings(self):
        """刷新「我的收藏」表头：当前排序列带 ▲/▼ 标记，并绑定点击即排序。"""
        tree = getattr(self, "fav_tree", None)
        if tree is None:
            return
        column, reverse = getattr(self, "_fav_sort", ("", False))
        for col, text in self.FAV_COLUMNS:
            mark = (" ▼" if reverse else " ▲") if col == column else ""
            try:
                tree.heading(col, text=text + mark,
                             command=lambda c=col: self._favorite_sort_by(c))
            except Exception:
                pass

    def _favorite_sort_by(self, column):
        """点表头排序：首点升序，再点同一列改降序（不影响其它界面）。"""
        titles = dict(self.FAV_COLUMNS)
        if column not in titles:
            return
        current, reverse = getattr(self, "_fav_sort", ("", False))
        reverse = (not reverse) if current == column else False
        self._fav_sort = (column, reverse)
        self._apply_fav_headings()
        self._render_favorites()
        var = getattr(self, "_fav_status_var", None)
        if var is not None:
            try:
                var.set(f"已按「{titles[column]}」{'降序' if reverse else '升序'}排列"
                        "（再点同一表头可反向；存档顺序不变）")
            except Exception:
                pass

    def _render_favorites(self):
        """重绘「我的收藏」列表（经典界面在窗口里，主题界面在标签页里）。"""
        count_var = getattr(self, "_fav_count_var", None)
        if count_var is not None:
            try:
                count_var.set(f"共 {len(self._favorites)} 首收藏")
            except Exception:
                pass
        play_all = getattr(self, "_fav_playall_btn", None)
        if play_all is not None:
            try:
                play_all.configure(state=("normal" if self._favorites else "disabled"))
            except Exception:
                pass
        win = getattr(self, "_favorites_win", None)
        if win is not None:
            try:
                if win.winfo_exists():
                    win.title(f"我的收藏（{len(self._favorites)} 首）")
            except Exception:
                pass
        tree = getattr(self, "fav_tree", None)
        if tree is None:
            return
        try:
            if not tree.winfo_exists():
                return
        except Exception:
            return
        self._fav_by_iid = {}
        try:
            tree.delete(*tree.get_children())
        except Exception:
            return
        for i, song in enumerate(self._favorite_rows()):
            iid = str(i)
            self._fav_by_iid[iid] = song
            artist = str(song.get("artist") or "未知歌手")
            album = song_album(song)
            meta = f"{artist} · {album}" if album else artist
            try:
                tree.insert("", "end", iid=iid, values=(
                    str(song.get("name") or f"歌曲 {song.get('id')}")[:34],
                    meta[:44],
                    str(song.get("source") or "wy"),
                    human_seconds(song.get("duration")),
                ))
            except Exception:
                pass

    def _close_favorites_dialog(self):
        """关闭经典界面的「我的收藏」窗口，并清掉对已销毁控件的引用。"""
        win, self._favorites_win = getattr(self, "_favorites_win", None), None
        self.fav_tree = None
        self._fav_by_iid = {}
        self._fav_count_var = None
        self._fav_status_var = None
        self._fav_playall_btn = None
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass

    def _open_favorites_dialog(self):
        """经典界面：打开「我的收藏」窗口（主题界面覆写为切到收藏标签页）。"""
        win = getattr(self, "_favorites_win", None)
        if win is not None and win.winfo_exists():
            win.lift()
            win.focus_force()
            return

        win = tk.Toplevel(self.root)
        self._favorites_win = win
        win.title(f"我的收藏（{len(self._favorites)} 首）")
        win.transient(self.root)
        win.minsize(620, 420)
        win.geometry("720x500")
        try:
            self.root.update_idletasks()
            win.geometry(f"+{self.root.winfo_rootx() + 120}+{self.root.winfo_rooty() + 70}")
        except Exception:
            pass
        win.protocol("WM_DELETE_WINDOW", self._close_favorites_dialog)
        win.bind("<Escape>", lambda e: self._close_favorites_dialog())

        body = ttk.Frame(win, padding=8)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(3, weight=1)

        ttk.Label(body, text="我的收藏", font=(FONT, 12, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(body, text="收藏只保存在本机（与网页端「我的收藏」同款）；"
                             "导出的 JSON 可与网页端互相导入。",
                  foreground="#666", justify="left").grid(row=1, column=0, sticky="w", pady=(2, 6))

        toolbar = ttk.Frame(body)
        toolbar.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        toolbar.columnconfigure(4, weight=1)
        self._fav_playall_btn = ttk.Button(toolbar, text="▶ 播放全部",
                                           command=self._favorite_play_all)
        self._fav_playall_btn.grid(row=0, column=0, sticky="w")
        ttk.Button(toolbar, text="导出", width=6,
                   command=self._favorite_export).grid(row=0, column=1, padx=(6, 0))
        ttk.Button(toolbar, text="导入", width=6,
                   command=self._favorite_import).grid(row=0, column=2, padx=(4, 0))
        ttk.Button(toolbar, text="清空", width=6,
                   command=self._favorite_clear).grid(row=0, column=3, padx=(4, 0))
        self._fav_count_var = tk.StringVar(value=f"共 {len(self._favorites)} 首收藏")
        ttk.Label(toolbar, textvariable=self._fav_count_var, foreground="#555").grid(
            row=0, column=4, sticky="e")

        tree_box = ttk.Frame(body)
        tree_box.grid(row=3, column=0, sticky="nsew")
        tree_box.rowconfigure(0, weight=1)
        tree_box.columnconfigure(0, weight=1)
        cols = ("n", "a", "s", "d")
        self.fav_tree = ttk.Treeview(tree_box, columns=cols, show="headings", height=12)
        self.fav_tree.column("n", width=240, anchor="w")
        self.fav_tree.column("a", width=270, anchor="w")
        self.fav_tree.column("s", width=56, anchor="center")
        self.fav_tree.column("d", width=64, anchor="center")
        self._apply_fav_headings()      # 表头文字 + 点击排序（当前排序列带 ▲/▼）
        vs = ttk.Scrollbar(tree_box, orient="vertical", command=self.fav_tree.yview)
        self.fav_tree.configure(yscrollcommand=vs.set)
        self.fav_tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        self.fav_tree.bind("<Double-1>", lambda e: self._favorite_pick_selected())
        self.fav_tree.bind("<Return>", lambda e: self._favorite_pick_selected())

        btns = ttk.Frame(body)
        btns.grid(row=4, column=0, sticky="ew", pady=(6, 0))
        btns.columnconfigure(3, weight=1)
        ttk.Button(btns, text="点歌 · 标准",
                   command=lambda: self._favorite_pick_selected("320k")).grid(
            row=0, column=0, sticky="w")
        ttk.Button(btns, text="点歌 · 高清",
                   command=lambda: self._favorite_pick_selected("flac")).grid(
            row=0, column=1, padx=(6, 0))
        ttk.Button(btns, text="取消收藏",
                   command=self._favorite_remove_selected).grid(row=0, column=2, padx=(6, 0))
        ttk.Button(btns, text="关闭", width=8,
                   command=self._close_favorites_dialog).grid(row=0, column=4, sticky="e")

        self._fav_status_var = tk.StringVar(
            value="选中一首后点「点歌 · 标准/高清」，或双击收藏项直接点歌")
        ttk.Label(body, textvariable=self._fav_status_var, foreground="#888",
                  font=(FONT, 8), wraplength=660, justify="left").grid(
            row=5, column=0, sticky="w", pady=(6, 0))
        self._render_favorites()

    # ---------------- 在线人员（网页端「在线成员」面板同款） ---------------- #
    def _members_note(self, text, tag=None, log=True):
        """在线人员相关提示：写入日志区（可选），并同步到界面状态栏（如已打开）。"""
        if log:
            self._log(text, tag)
        var = getattr(self, "_members_status_var", None)
        if var is not None:
            try:
                var.set(text)
            except Exception:
                pass

    def _member_is_self(self, member) -> bool:
        """是否为本人（与网页端 isCurrentMember 等价：会话 ID 优先，昵称兜底）。

        实测 HOUSE_USER 里的 sessionId 与连接 URL 中的会话段一致，因此连接后
        我们一定能认出自己；昵称兜底用于会话 ID 缺失的老后端。
        """
        member = member or {}
        if member.get("me") is True or member.get("isMe") is True or member.get("self") is True:
            return True
        sid = str(getattr(self.client, "session_id", "") or "")
        mine = str(member.get("sessionId") or member.get("userId") or "").strip()
        if sid and mine and mine == sid:
            return True
        nick = ""
        try:
            nick = clean_nickname(self.nick_var.get())
        except Exception:
            nick = ""
        if nick:
            name = str(member.get("nickName") or member.get("nickname")
                       or member.get("userName") or member.get("name") or "")
            if clean_nickname(name) == nick:
                return True
        return False

    def _request_members(self, quiet=False):
        """查询在线人员（SEND /house/houseuser）。

        quiet=True 时只更新状态栏、不写日志（用于切换到成员标签页等自动触发场景）。
        """
        if not self.client.connected:
            self._members_note("尚未连接房间，无法查询在线人员",
                               "warn" if not quiet else None, log=not quiet)
            return False
        self.client.list_members()
        self._members_token += 1
        token = self._members_token
        self._members_note("正在查询在线人员…", "muted", log=not quiet)
        try:
            self.root.after(8000, lambda: self._members_timeout(token))
        except Exception:
            pass
        return True

    def _members_timeout(self, token):
        if token != self._members_token:
            return                       # 已有结果或又发起了新请求
        self._members_note("查询在线人员超时：请重试，或检查房间连接是否正常", "warn")

    def _on_members(self, data):
        """核心层 "members" 事件：刷新成员列表，并顺带校正在线人数。"""
        self._members_token += 1         # 让未触发的超时回调失效
        self._members = list(data or [])
        if self._members:
            try:
                self.online_var.set(f"在线 {len(self._members)} 人")
            except Exception:
                pass
            self._members_note(f"在线人员 {len(self._members)} 位", "muted")
        else:
            self._members_note("没有获取到在线成员（可能刚重连，稍后再刷新）", "warn")
        self._render_members()

    def _render_members(self):
        """重绘「在线人员」列表（经典界面在窗口里，主题界面在标签页里）。"""
        count_var = getattr(self, "_members_count_var", None)
        if count_var is not None:
            try:
                count_var.set(f"共 {len(self._members)} 位成员")
            except Exception:
                pass
        win = getattr(self, "_members_win", None)
        if win is not None:
            try:
                if win.winfo_exists():
                    win.title(f"在线人员（{len(self._members)}）")
            except Exception:
                pass
        tree = getattr(self, "members_tree", None)
        if tree is None:
            return
        try:
            if not tree.winfo_exists():
                return
        except Exception:
            return
        self._member_by_iid = {}
        try:
            tree.delete(*tree.get_children())
        except Exception:
            return
        for i, member in enumerate(self._members):
            iid = str(i)
            self._member_by_iid[iid] = member
            name = member_display_name(member)
            if self._member_is_self(member):
                name = f"★ {name}（本人）"
            try:
                tree.insert("", "end", iid=iid, values=(
                    name[:34],
                    member_role_label(member),
                    str(member.get("sessionId") or "—"),
                    member_joined_text(member),
                ))
            except Exception:
                pass

    def _close_members_dialog(self):
        """关闭经典界面的「在线人员」窗口，并清掉对已销毁控件的引用。"""
        win, self._members_win = getattr(self, "_members_win", None), None
        self.members_tree = None
        self._member_by_iid = {}
        self._members_count_var = None
        self._members_status_var = None
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass

    def _open_members_dialog(self):
        """经典界面：打开「在线人员」窗口（主题界面覆写为切到成员标签页）。"""
        win = getattr(self, "_members_win", None)
        if win is not None and win.winfo_exists():
            win.lift()
            win.focus_force()
            self._request_members()
            return

        win = tk.Toplevel(self.root)
        self._members_win = win
        win.title(f"在线人员（{len(self._members)}）")
        win.transient(self.root)
        win.minsize(520, 380)
        win.geometry("640x460")
        try:
            self.root.update_idletasks()
            win.geometry(f"+{self.root.winfo_rootx() + 150}+{self.root.winfo_rooty() + 90}")
        except Exception:
            pass
        win.protocol("WM_DELETE_WINDOW", self._close_members_dialog)
        win.bind("<Escape>", lambda e: self._close_members_dialog())

        body = ttk.Frame(win, padding=8)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(3, weight=1)

        ttk.Label(body, text="在线人员", font=(FONT, 12, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(body, text="向服务端查询（/house/houseuser）当前房间的在线成员；"
                             "服务端只下发昵称与掩码 IP，同昵称可用「会话 ID」区分。",
                  foreground="#666", justify="left", wraplength=600).grid(
            row=1, column=0, sticky="w", pady=(2, 6))

        toolbar = ttk.Frame(body)
        toolbar.grid(row=2, column=0, sticky="ew")
        toolbar.columnconfigure(2, weight=1)
        ttk.Button(toolbar, text="刷新成员",
                   command=self._request_members).grid(row=0, column=0, sticky="w")
        ttk.Button(toolbar, text="关闭", width=8,
                   command=self._close_members_dialog).grid(row=0, column=1, padx=(6, 0))
        self._members_count_var = tk.StringVar(value=f"共 {len(self._members)} 位成员")
        ttk.Label(toolbar, textvariable=self._members_count_var, foreground="#555").grid(
            row=0, column=2, sticky="e")

        tree_box = ttk.Frame(body)
        tree_box.grid(row=3, column=0, sticky="nsew", pady=(6, 0))
        tree_box.rowconfigure(0, weight=1)
        tree_box.columnconfigure(0, weight=1)
        cols = ("n", "r", "s", "j")
        self.members_tree = ttk.Treeview(tree_box, columns=cols, show="headings", height=12)
        self.members_tree.heading("n", text="昵称")
        self.members_tree.heading("r", text="身份")
        self.members_tree.heading("s", text="会话 ID")
        self.members_tree.heading("j", text="加入时间")
        self.members_tree.column("n", width=250, anchor="w")
        self.members_tree.column("r", width=90, anchor="center")
        self.members_tree.column("s", width=110, anchor="center")
        self.members_tree.column("j", width=96, anchor="center")
        vs = ttk.Scrollbar(tree_box, orient="vertical", command=self.members_tree.yview)
        self.members_tree.configure(yscrollcommand=vs.set)
        self.members_tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")

        self._members_status_var = tk.StringVar(value="正在查询在线人员…")
        ttk.Label(body, textvariable=self._members_status_var, foreground="#888",
                  font=(FONT, 8), wraplength=600, justify="left").grid(
            row=4, column=0, sticky="w", pady=(6, 0))
        self._render_members()
        self._request_members()

    # ---------------- 分享房间（链接 / 二维码 / 小程序码） ---------------- #
    def _share_room(self):
        """生成当前房间的分享链接与二维码（与网页端「分享房间」等价）。"""
        room = self.client.room
        if not room:
            self._log("尚未进入房间，无法分享", "warn")
            messagebox.showinfo("还未进入房间",
                                "请先进入一个房间，再使用分享功能。", parent=self.root)
            return
        url = room_share_url(room.get("id"), room.get("password") or "")
        self._open_share_dialog(room, url)

    def _open_share_dialog(self, room, url):
        name = room.get("name") or room.get("id")
        win = tk.Toplevel(self.root)
        win.title("分享房间")
        win.transient(self.root)
        win.resizable(False, False)
        try:
            win.grab_set()
        except Exception:
            pass
        try:                                    # 就近于主窗口显示，避免贴着屏幕边缘
            self.root.update_idletasks()
            win.geometry(f"+{self.root.winfo_rootx() + 90}+{self.root.winfo_rooty() + 70}")
        except Exception:
            pass

        body = ttk.Frame(win, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=f"分享房间：{name}", font=(FONT, 12, "bold")).pack(anchor="w")
        tip = ("朋友用浏览器打开链接即可直达本房间；密码已写入链接，"
               "请只分享给可信的朋友。" if room.get("password") else
               "朋友用浏览器打开链接即可直达本房间，一起实时听歌。")
        ttk.Label(body, text=tip, foreground="#666", justify="left",
                  wraplength=420).pack(anchor="w", pady=(2, 8))

        link_row = ttk.Frame(body)
        link_row.pack(fill="x")
        link_row.columnconfigure(0, weight=1)
        link = ttk.Entry(link_row, state="readonly", width=48)
        link.grid(row=0, column=0, sticky="ew")
        link.configure(state="normal")          # 直接写入文本，避免变量被回收后丢失
        link.insert(0, url)
        link.configure(state="readonly")
        try:
            link.selection_range(0, "end")      # 便于直接 Ctrl+C
        except Exception:
            pass

        # 二维码（与网页端一致：静区 4 个模块，用 Canvas 直接绘制，无需图片库）
        matrix = None
        qr_box = ttk.Labelframe(body, text="扫码进房（手机相机 / 微信扫一扫）", padding=6)
        try:
            matrix = jusic_qr.encode(url)
            self._draw_qr(qr_box, matrix)
            qr_box.pack(pady=(10, 0))
        except Exception as exc:
            ttk.Label(qr_box, text=f"二维码生成失败：{exc}",
                      foreground="#a60", wraplength=320).pack()
            qr_box.pack(pady=(10, 0))

        row1 = ttk.Frame(body)
        row1.pack(fill="x", pady=(10, 0))
        for col in range(3):
            row1.columnconfigure(col, weight=1)
        ttk.Button(row1, text="复制链接",
                   command=lambda: self._copy_share_link(url, win)).grid(
            row=0, column=0, sticky="ew")
        ttk.Button(row1, text="浏览器打开",
                   command=lambda: self._open_share_link(url)).grid(
            row=0, column=1, sticky="ew", padx=4)
        ttk.Button(row1, text="保存二维码",
                   command=lambda: self._save_qr_png(matrix, name, win)).grid(
            row=0, column=2, sticky="ew")

        row2 = ttk.Frame(body)
        row2.pack(fill="x", pady=(6, 0))
        row2.columnconfigure(0, weight=1)
        ttk.Button(row2, text="微信小程序码…",
                   command=lambda: self._fetch_mini_code(room.get("id"), name)).grid(
            row=0, column=0, sticky="ew")
        ttk.Button(row2, text="关闭", width=8,
                   command=win.destroy).grid(row=0, column=1, padx=(4, 0))
        win.bind("<Escape>", lambda e: win.destroy())

    def _draw_qr(self, parent, matrix):
        """用 Canvas 逐模块绘制二维码（深色模块画成小方块）。"""
        n = len(matrix)
        scale = max(2, 210 // (n + 8))          # 目标边长约 210px（与网页端一致）
        side = (n + 8) * scale
        canvas = tk.Canvas(parent, width=side, height=side, bg="white",
                           highlightthickness=0, borderwidth=0)
        canvas.pack()
        offset = 4 * scale                      # 标准静区：4 个模块
        for r, row in enumerate(matrix):
            y0 = offset + r * scale
            for c, value in enumerate(row):
                if value:
                    x0 = offset + c * scale
                    canvas.create_rectangle(x0, y0, x0 + scale, y0 + scale,
                                            fill="#000000", outline="", width=0)
        return canvas

    def _copy_share_link(self, url, win=None):
        parent = win or self.root
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(url)
            self.root.update_idletasks()        # 刷新剪贴板，程序退出后内容仍保留
        except Exception as exc:
            self._log(f"复制链接失败：{exc}", "warn")
            messagebox.showwarning("复制失败", f"请手动复制链接：\n\n{url}", parent=parent)
            return
        self._log("房间链接已复制到剪贴板", "good")
        messagebox.showinfo("已复制", "房间链接已复制到剪贴板，发给朋友即可进房。",
                            parent=parent)

    def _open_share_link(self, url):
        try:
            webbrowser.open(url)
            self._log("已在浏览器中打开分享链接", "muted")
        except Exception as exc:
            self._log(f"打开浏览器失败：{exc}", "warn")

    def _save_qr_png(self, matrix, name, win=None):
        parent = win or self.root
        if not matrix:
            messagebox.showwarning("无法保存", "二维码未生成成功，无法保存。", parent=parent)
            return
        path = filedialog.asksaveasfilename(
            parent=parent, title="保存房间二维码",
            initialfile=sanitize_filename(f"房间二维码-{name}") + ".png",
            defaultextension=".png",
            filetypes=[("PNG 图片", "*.png"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, "wb") as fh:
                fh.write(jusic_qr.png_bytes(matrix, scale=8, border=4))
            self._log(f"二维码已保存：{os.path.basename(path)}", "good")
        except Exception as exc:
            self._log(f"二维码保存失败：{exc}", "warn")

    def _fetch_mini_code(self, room_id, name):
        """拉取微信小程序码（后台线程，避免阻塞界面），完成后选择保存位置。"""
        if not room_id:
            return
        self._log("正在获取微信小程序码…", "muted")

        def worker():
            try:
                self.evq.put(("minicode", (get_mini_code(self.args.host, room_id), name)))
            except Exception as exc:
                self.evq.put(("minicode-error", f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=worker, daemon=True, name="jusic-minicode").start()

    def _save_mini_code(self, raw, name):
        text = str(raw or "").strip()
        if text.startswith("data:") and "," in text:
            text = text.split(",", 1)[1]
        try:
            blob = base64.b64decode(text, validate=False)
        except Exception as exc:
            self._log(f"小程序码解析失败：{exc}", "warn")
            return
        if not blob:
            self._log("服务端未返回小程序码", "warn")
            return
        ext = ".jpg" if blob[:2] == b"\xff\xd8" else ".png"
        path = filedialog.asksaveasfilename(
            parent=self.root, title="保存微信小程序码",
            initialfile=sanitize_filename(f"小程序码-{name}") + ext,
            defaultextension=ext,
            filetypes=[("图片文件", "*" + ext), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, "wb") as fh:
                fh.write(blob)
            self._log(f"小程序码已保存：{os.path.basename(path)}", "good")
        except Exception as exc:
            self._log(f"小程序码保存失败：{exc}", "warn")

    # ---------------- 歌词（LRC）显示 ---------------- #
    def _begin_lyrics(self, lrc_text, duration_ms):
        """切到新歌：解析歌词并以本地播放起点计时。"""
        self._lyrics = parse_lyrics(lrc_text)
        self._lyric_t0 = time.monotonic()
        self._lyric_idx = -1
        self._lyric_end = duration_ms or 0
        if self._lyrics:
            self._lyric_draw(max(0, lyric_index(self._lyrics, 0.0)))
            self._schedule_lyric()
        else:
            self._lyric_hint("暂无歌词")

    def _clear_lyrics(self):
        self._lyrics = []
        self._lyric_hint("等待歌曲…")
        if self._lyric_after is not None:
            try:
                self.root.after_cancel(self._lyric_after)
            except Exception:
                pass
            self._lyric_after = None

    def _schedule_lyric(self):
        if self._lyric_after is not None:
            try:
                self.root.after_cancel(self._lyric_after)
            except Exception:
                pass
            self._lyric_after = None
        self._lyric_after = self.root.after(200, self._lyric_tick)

    def _lyric_tick(self):
        self._lyric_after = None
        if not self._lyrics:
            return
        t_ms = (time.monotonic() - self._lyric_t0) * 1000.0
        idx = lyric_index(self._lyrics, t_ms)
        if idx != self._lyric_idx:
            self._lyric_idx = idx
            self._lyric_draw(idx)
        # 结束时停止计时：超过歌曲时长 3s，或歌词结束后 8s
        if self._lyrics:
            last_t = self._lyrics[-1][0]
            over = self._lyric_end > 0 and t_ms > self._lyric_end + 3000
            stale = t_ms > last_t + 8000
        else:
            over = stale = True
        if not over and not stale:
            self._lyric_after = self.root.after(200, self._lyric_tick)

    def _lyric_hint(self, text):
        try:
            self.lyr.configure(state="normal")
            self.lyr.delete("1.0", "end")
            self.lyr.insert("1.0", text, "muted")
            self.lyr.configure(state="disabled")
        except Exception:
            pass

    def _lyric_draw(self, idx):
        """只显示当前句附近几行，当前句高亮并带 ▶。"""
        if not self._lyrics:
            return
        try:
            self.lyr.configure(state="normal")
            self.lyr.delete("1.0", "end")
            lo = max(0, idx - 2)
            hi = min(len(self._lyrics), idx + 6)
            for i in range(lo, hi):
                _, text = self._lyrics[i]
                if i == idx:
                    tag, prefix = "cur", "▶ "
                elif i == idx + 1:
                    tag, prefix = "next", ""
                else:
                    tag, prefix = "muted", ""
                self.lyr.insert("end", prefix + text + "\n", tag)
            self.lyr.configure(state="disabled")
        except Exception:
            pass

    # ---------------- 下载当前歌曲 / 歌词 ---------------- #
    def _song_title(self):
        m = self._current_music or {}
        return sanitize_filename(
            f"{m.get('name') or 'song'} - {m.get('artist') or ''}".strip(" -")) or "song"

    def _download_song(self):
        m = self._current_music
        if not m:
            self._log("当前没有正在播放的歌曲，无法下载", "warn")
            return
        url = m.get("url") or ""
        if not url:
            self._log("当前歌曲没有可用的下载地址", "warn")
            return
        if self._downloading:
            self._log("已有下载任务进行中，请稍候…", "warn")
            return
        ext = guess_audio_ext(url, m.get("source"))
        path = filedialog.asksaveasfilename(
            parent=self.root, title="保存当前歌曲",
            initialfile=self._song_title() + ext, defaultextension=ext,
            filetypes=[("音频文件", "*" + ext), ("所有文件", "*.*")])
        if not path:
            return
        self._downloading = True
        self._log(f"开始下载：{os.path.basename(path)}", "muted")
        threading.Thread(target=self._download_worker, args=(url, path, "歌曲"),
                         daemon=True, name="jusic-download").start()

    def _download_lyrics(self):
        m = self._current_music or {}
        lyric = (m.get("lyric") or "").strip()
        if not lyric:
            self._log("当前歌曲暂无歌词可下载", "warn")
            return
        path = filedialog.asksaveasfilename(
            parent=self.root, title="保存当前歌词",
            initialfile=self._song_title() + ".lrc", defaultextension=".lrc",
            filetypes=[("LRC 歌词", "*.lrc"), ("文本文件", "*.txt"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(lyric + "\n")
            self._log(f"歌词已保存：{os.path.basename(path)}", "good")
        except Exception as exc:
            self._log(f"歌词保存失败：{exc}", "warn")

    def _download_both(self):
        """音频与歌词一起下载：音频存到用户选择的位置，歌词存为同名 .lrc。"""
        m = self._current_music
        if not m:
            self._log("当前没有正在播放的歌曲，无法下载", "warn")
            return
        url = m.get("url") or ""
        if not url:
            self._log("当前歌曲没有可用的下载地址", "warn")
            return
        if self._downloading:
            self._log("已有下载任务进行中，请稍候…", "warn")
            return
        ext = guess_audio_ext(url, m.get("source"))
        path = filedialog.asksaveasfilename(
            parent=self.root, title="保存歌曲（歌词将保存为同名 .lrc）",
            initialfile=self._song_title() + ext, defaultextension=ext,
            filetypes=[("音频文件", "*" + ext), ("所有文件", "*.*")])
        if not path:
            return
        lyric = (m.get("lyric") or "").strip()
        lyrics = ((os.path.splitext(path)[0] + ".lrc"), lyric) if lyric else None
        self._downloading = True
        note = "歌曲 + 歌词" if lyrics else "歌曲（当前无歌词）"
        self._log(f"开始下载：{os.path.basename(path)}（{note}）", "muted")
        threading.Thread(target=self._download_worker, args=(url, path, "歌曲+歌词", lyrics),
                         daemon=True, name="jusic-download").start()

    def _download_worker(self, url, path, kind, lyrics=None):
        """lyrics 为 (lrc_path, text) 时，音频下载完成后一并写出歌词。"""
        last = [0.0]

        def prog(done, total):
            now = time.monotonic()
            if now - last[0] >= 0.5 or (total and done >= total):
                last[0] = now
                self.evq.put(("dl-progress", (done, total)))

        try:
            done, _total = download_file(url, path, progress=prog)
            lrc_saved = None
            if lyrics and lyrics[0] and lyrics[1]:
                lrc_path, text = lyrics
                try:
                    with open(lrc_path, "w", encoding="utf-8", newline="\n") as fh:
                        fh.write(text if text.endswith("\n") else text + "\n")
                    lrc_saved = lrc_path
                except Exception as exc:
                    self.evq.put(("dl-error", f"歌词保存失败：{exc}"))
            self.evq.put(("dl-done", (path, done, lrc_saved)))
        except DownloadCancelled:
            self.evq.put(("dl-error", "下载已取消"))
        except Exception as exc:
            self.evq.put(("dl-error", f"{type(exc).__name__}: {exc}"))
        finally:
            self._downloading = False

    # ---------------- mpv 内核 ---------------- #
    def _update_mpv_status(self):
        path = MpvEngine.find_mpv(self.client.engine.mpv_path)
        if path:
            self.mpv_var.set(f"mpv: {os.path.basename(os.path.dirname(path))}")
        else:
            self.mpv_var.set("mpv: 未找到（播放会失败，可点“选mpv…”）")

    def _pick_mpv(self):
        path = filedialog.askopenfilename(
            parent=self.root, title="选择 mpv.exe（播放内核）",
            filetypes=[("mpv 程序", "mpv.exe"), ("可执行文件", "*.exe")])
        if not path:
            return
        self.client.engine.mpv_path = path
        self._update_mpv_status()
        self._log(f"已设置 mpv：{path}", "good")

    def _warn_mpv_missing(self):
        if MpvEngine.find_mpv(self.client.engine.mpv_path) is None:
            messagebox.showwarning(
                "未找到播放内核 mpv",
                "未找到 mpv.exe，进入房间后将无法出声。\n\n"
                "1) 点右上“选mpv…”手动指定 mpv.exe；或\n"
                "2) 在命令行执行  winget install shinchiro.mpv  后重启本程序。",
                parent=self.root)

    # ---------------- 关于/开源致谢 ---------------- #
    def _app_version(self) -> str:
        try:
            with open(os.path.join(BASE_DIR, "VERSION"), encoding="utf-8") as fh:
                return fh.read().strip() or "1.0.0"
        except Exception:
            return "1.0.0"

    def _show_about(self):
        ver = getattr(self, "_version", None) or self._app_version()
        lines = [
            "JusicRoomPlayer " + ver + "（一起听歌吧 · 轻量房间客户端）",
            "",
            "Copyright (C) 2026 The JusicRoomPlayer Authors",
            "本软件以 GNU GPL v3 开源（SPDX: GPL-3.0-only），",
            "完整许可证见项目根目录 LICENSE 文件。",
            "",
            "──────── 基于以下开源项目开发 ────────",
            "▪ 播放内核 mpv（http 音频解码/播放）",
            "  https://github.com/mpv-player/mpv   LGPL-2.1+ / ISC",
            "▪ 房间服务与协议参考 Jusic-Serve-Houses",
            "  https://github.com/JumpAlang/Jusic-Serve-Houses   GPL-3.0",
            "▪ 实时通信库 websockets",
            "  https://github.com/python-websockets/websockets   BSD-3-Clause",
            "▪ 图形界面 Tkinter/Tcl-Tk（随 Python 分发，PSF/Tcl 许可）",
            "▪ 打包 PyInstaller（GPL-2.0+，含 Bootloader 例外）",
            "▪ 第三方许可汇总：THIRD_PARTY_NOTICES（项目根目录）",
            "",
            "仅用于个人学习与合法收听场景；歌曲版权归原权利人所有，",
            "请遵守所用服务的使用条款与版权规定。",
        ]
        win = tk.Toplevel(self.root)
        win.title("关于")
        win.transient(self.root)
        win.grab_set()
        text = tk.Text(win, width=72, height=len(lines) + 1, wrap="word",
                       font=(FONT, 9), relief="flat", padx=10, pady=8)
        text.pack(padx=8, pady=(8, 2))
        text.insert("1.0", "\n".join(lines))
        text.configure(state="disabled")
        ttk.Button(win, text="关闭", command=win.destroy).pack(pady=(2, 8))

    # ---------------- 版本更新检查（GitHub / Gitee Releases） ---------------- #
    def _is_theme_ui(self) -> bool:
        """当前是否主题界面版（用于挑选对应的下载附件）。"""
        return bool(getattr(self, "THEME_UI", False))

    def _set_update_label(self, text):
        """更新状态栏「检查更新」入口的文字（主题界面版是 ttb.Label，通用 configure）。"""
        label = getattr(self, "_update_label", None)
        if label is None:
            return
        try:
            label.configure(text=text)
        except Exception:
            pass

    def _on_update_click(self):
        """点击状态栏「检查更新」：已有“发现新版本”的结果时直接看详情，否则重新查询。"""
        result = getattr(self, "_update_result", None)
        if (isinstance(result, dict) and result.get("has_update")
                and not getattr(self, "_update_checking", False)):
            self._show_update_dialog(result, auto=False)
            return
        self._check_for_update(auto=False)

    def _check_for_update(self, auto=False):
        """后台线程查询 GitHub / Gitee 的最新 Release，结果经事件队列回到 UI 线程。"""
        if getattr(self, "_update_checking", False):
            if not auto:
                self._log("正在检查更新，请稍候…", "muted")
            return
        self._update_checking = True
        self._set_update_label("检查更新中…")
        if not auto:
            self._log("正在检查更新（GitHub / Gitee）…", "muted")
        current = getattr(self, "_version", "") or self._app_version()

        def worker():
            try:
                result = jusic_update.check_for_update(current)
            except Exception as exc:         # 兜底：任何异常都要让界面恢复可用
                result = {"current": current, "ok": False, "has_update": False,
                          "latest": "", "sources": [], "best": None,
                          "summary": "", "error": str(exc) or exc.__class__.__name__}
            self.evq.put(("update-result", {"auto": bool(auto), "result": result}))

        try:
            threading.Thread(target=worker, name="jusic-update-check",
                             daemon=True).start()
        except Exception as exc:
            self._update_checking = False
            self._set_update_label("检查更新")
            self._log(f"检查更新失败：{exc}", "warn")

    def _on_update_result(self, payload):
        """处理检查结果：自动检查仅在有新版本时弹窗；手动检查总会给出反馈。"""
        payload = payload or {}
        result = payload.get("result") or {}
        auto = bool(payload.get("auto"))
        self._update_checking = False
        self._update_result = result
        current = (result.get("current") or getattr(self, "_version", "")
                   or self._app_version())
        if not result.get("ok"):
            self._set_update_label("检查更新")
            error = result.get("error") or "网络不可用"
            self._log(f"[更新] 检查失败：{error}", "warn")
            if not auto:
                messagebox.showwarning(
                    "检查更新失败",
                    "无法从 GitHub / Gitee 获取最新版本信息：\n\n" + error
                    + "\n\n请检查网络后重试。", parent=self.root)
            return
        summary = result.get("summary") or ""
        latest = result.get("latest") or ""
        if result.get("has_update"):
            self._set_update_label(f"🆕 新版本 v{latest}")
            self._log(f"[更新] 发现新版本 v{latest}（当前 v{current}）· {summary}", "good")
            self._show_update_dialog(result, auto=auto)
        else:
            self._set_update_label("已是最新")
            self._log(f"[更新] 已是最新版本 v{current} · {summary}", "muted")
            if not auto:
                self._show_update_dialog(result, auto=auto)

    def _show_update_dialog(self, result, auto=False):
        """「检查更新」窗口：版本对比、各来源结果、更新说明、下载入口与自动检查开关。"""
        old = getattr(self, "_update_win", None)
        if old is not None:
            try:
                if old.winfo_exists():
                    old.destroy()
            except Exception:
                pass
            self._update_win = None
        try:
            win = tk.Toplevel(self.root)
        except Exception:
            return
        self._update_win = win
        win.title("检查更新")
        win.transient(self.root)
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", lambda: self._close_update_dialog(win))
        win.bind("<Escape>", lambda e: self._close_update_dialog(win))
        try:                                    # 就近于主窗口显示，避免贴着屏幕边缘
            self.root.update_idletasks()
            win.geometry(f"+{self.root.winfo_rootx() + 90}+{self.root.winfo_rooty() + 70}")
        except Exception:
            pass

        current = result.get("current") or ""
        latest = result.get("latest") or ""
        has_update = bool(result.get("has_update"))
        body = ttk.Frame(win, padding=12)
        body.pack(fill="both", expand=True)

        if has_update:
            head_text = f"发现新版本：v{latest}（当前 v{current}）"
        else:
            head_text = f"当前已是最新版本：v{current}"
        ttk.Label(body, text=head_text, font=(FONT, 12, "bold")).pack(anchor="w")

        # 各来源查询结果（GitHub / Gitee 各占一行；一个失败不影响另一个）
        source_box = ttk.Frame(body)
        source_box.pack(fill="x", pady=(8, 0))
        for item in result.get("sources") or []:
            if item.get("ok"):
                newer = jusic_update.is_newer(item.get("version", ""), current)
                text = (f"● {item.get('source')}：v{item.get('version')}"
                        f"（{'有更新' if newer else '已是最新'}）")
                color = "#0a6" if newer else "#666"
            else:
                text = (f"● {item.get('source')}：查询失败 — "
                        f"{item.get('error') or '未知错误'}")
                color = "#a60"
            ttk.Label(source_box, text=text, font=(FONT, 9), foreground=color,
                      wraplength=560, justify="left").pack(anchor="w")

        # 更新说明（版本最高那个来源的 Release 正文摘录）
        best = result.get("best") or {}
        notes = jusic_update.release_notes_excerpt(best.get("notes") or "")
        if notes:
            ttk.Label(body, text="更新说明：", font=(FONT, 9, "bold")).pack(
                anchor="w", pady=(10, 2))
            notes_box = ttk.Frame(body)
            notes_box.pack(fill="both", expand=True)
            notes_text = tk.Text(notes_box, width=72, height=11, wrap="word",
                                 font=(FONT, 9), relief="flat", padx=8, pady=6)
            notes_scroll = ttk.Scrollbar(notes_box, orient="vertical",
                                         command=notes_text.yview)
            notes_text.configure(yscrollcommand=notes_scroll.set)
            notes_text.pack(side="left", fill="both", expand=True)
            notes_scroll.pack(side="right", fill="y")
            notes_text.insert("1.0", notes)
            notes_text.configure(state="disabled")

        # 下载入口：每个查询成功的来源一个发布页按钮 + 匹配当前界面的附件直链
        ok_sources = [item for item in (result.get("sources") or []) if item.get("ok")]
        ok_sources.sort(
            key=lambda it: 0 if jusic_update.is_newer(it.get("version", ""), current) else 1)
        action_row = ttk.Frame(body)
        action_row.pack(fill="x", pady=(10, 0))
        for item in ok_sources:
            url = item.get("url") or item.get("page_url") or ""
            ttk.Button(action_row, text=f"打开发布页（{item.get('source')}）",
                       command=lambda u=url: self._open_update_url(u)).pack(
                side="left", padx=(0, 6))
        chosen = jusic_update.pick_asset(
            best, theme_ui=self._is_theme_ui(),
            prefer_portable=not getattr(sys, "frozen", False))
        if chosen:
            ttk.Button(action_row, text="复制下载链接",
                       command=lambda a=chosen: self._copy_update_link(a)).pack(
                side="left", padx=(0, 6))

        # 自动检查开关 + 重新检查 / 关闭
        option_row = ttk.Frame(body)
        option_row.pack(fill="x", pady=(10, 0))
        self._update_auto_var = tk.BooleanVar(value=jusic_update.auto_check_enabled())
        # 用 ☑️/☐ 文本样式（与“显示聊天”一致）：ttk 默认勾选框在 Windows 下显示“☒”叉号，这里改成对勾
        self._update_auto_chk = tk.Checkbutton(
            option_row, text="", variable=self._update_auto_var,
            indicatoron=False, relief="flat", anchor="w", cursor="hand2",
            font=(FONT, 9), highlightthickness=0, borderwidth=0,
            command=self._on_auto_update_toggle)
        self._update_auto_chk.pack(side="left")
        self._sync_update_auto_check()
        ttk.Button(option_row, text="关闭", width=8,
                   command=lambda: self._close_update_dialog(win)).pack(side="right")
        ttk.Button(option_row, text="重新检查",
                   command=lambda: self._recheck_update(win)).pack(
            side="right", padx=(0, 6))

        hint = "检查依据：GitHub / Gitee 仓库的最新 Release"
        if result.get("checked_at"):
            hint += f" · 检查时间 {result.get('checked_at')}"
        ttk.Label(body, text=hint, font=(FONT, 8), foreground="#888").pack(
            anchor="w", pady=(8, 0))

    def _close_update_dialog(self, win=None):
        target = win or getattr(self, "_update_win", None)
        if target is not None:
            try:
                target.destroy()
            except Exception:
                pass
        if target is getattr(self, "_update_win", None):
            self._update_win = None
        self._update_auto_var = None
        self._update_auto_chk = None

    def _sync_update_auto_check(self):
        """把「启动时自动检查更新」勾选框渲染成 ☑️/☐ 文本（不用默认的叉号样式）。"""
        check = getattr(self, "_update_auto_chk", None)
        variable = getattr(self, "_update_auto_var", None)
        if check is None or variable is None:
            return
        try:
            on = bool(variable.get())
            check.configure(text=("☑️ 启动时自动检查更新" if on else "☐ 启动时自动检查更新"),
                            fg=("#0a6" if on else "#666"))
        except Exception:
            pass

    def _recheck_update(self, win=None):
        """「重新检查」：关掉当前窗口并重新查询。"""
        self._close_update_dialog(win)
        self._update_result = None
        self._check_for_update(auto=False)

    def _on_auto_update_toggle(self):
        """勾选/取消「启动时自动检查更新」：立即写入 ui.json，下次启动生效。"""
        variable = getattr(self, "_update_auto_var", None)
        if variable is None:
            return
        try:
            enabled = bool(variable.get())
        except Exception:
            return
        self._sync_update_auto_check()
        if jusic_update.set_auto_check(enabled):
            self._log("自动检查更新："
                      + ("已开启（下次启动生效）" if enabled else "已关闭"), "muted")
        else:
            self._log("保存「自动检查更新」设置失败（配置目录不可写）", "warn")

    def _open_update_url(self, url):
        if not url:
            return
        try:
            webbrowser.open(url)
            self._log("已在浏览器中打开发布页", "muted")
        except Exception as exc:
            self._log(f"打开浏览器失败：{exc}", "warn")

    def _copy_update_link(self, asset):
        url = str((asset or {}).get("url") or "")
        name = str((asset or {}).get("name") or "")
        if not url:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(url)
            self.root.update_idletasks()
        except Exception as exc:
            self._log(f"复制下载链接失败：{exc}", "warn")
            return
        self._log(f"已复制下载链接：{name or url}", "good")

    # ---------------- 系统托盘（最小化驻留） ---------------- #
    def _init_tray(self):
        """创建系统托盘图标；不可用时退化为普通最小化（不影响主功能）。"""
        if TrayIcon is None or not TrayIcon.available():
            return
        try:
            ver = getattr(self, "_version", "") or self._app_version()
            self._tray = TrayIcon(
                tooltip=f"Jusic 房间播放器 v{ver}（双击显示主界面）",
                on_show=lambda: self.evq.put(("tray-show", None)),
                on_quit=lambda: self.evq.put(("tray-quit", None)),
            )
            if not self._tray.start():
                self._tray = None
        except Exception:
            self._tray = None

    def _on_unmap(self, event):
        """窗口被最小化（iconify）时，隐藏到系统托盘。"""
        if event.widget is not self.root or self._tray is None:
            return
        try:
            if self.root.state() == "iconic":
                self.root.after(10, self._hide_to_tray)
        except Exception:
            pass

    def _hide_to_tray(self):
        if self._tray is None or self._in_tray:
            return
        try:
            if self.root.state() != "iconic":
                return
            self._in_tray = True
            self.root.withdraw()          # 收起窗口与任务栏按钮，仅保留托盘图标
        except Exception:
            self._in_tray = False
            return
        self._log("已最小化到系统托盘（双击托盘图标可恢复窗口）", "muted")
        if not getattr(self, "_tray_tip_shown", False):
            self._tray_tip_shown = True
            self._tray.balloon("已最小化到系统托盘",
                               "程序仍在后台播放：双击托盘图标恢复窗口，右键图标可退出程序。")

    def _restore_from_tray(self):
        """从系统托盘恢复主窗口。"""
        if not self._in_tray:
            return
        self._in_tray = False
        try:
            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            self.root.focus_force()
        except Exception:
            pass
        self._log("已从系统托盘恢复窗口", "muted")

    def _stop_tray(self):
        tray, self._tray = self._tray, None
        if tray is not None:
            try:
                tray.stop()
            except Exception:
                pass

    def _on_close(self):
        try:
            # 先同步停 mpv（防止窗口关闭后仍有声音残留）
            self.client.engine.stop()
            self.client.stop()
        except Exception:
            pass
        finally:
            self._stop_tray()
            try:
                self.root.destroy()
            except Exception:
                pass

    # ===================================================================== #
    # 事件桥：后台线程 -> UI 队列 -> after 轮询
    # ===================================================================== #
    def _on_core_event(self, event, data):
        self.evq.put((event, data))

    def _poll(self):
        try:
            while True:
                event, data = self.evq.get_nowait()
                self._dispatch(event, data)
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def _dispatch(self, event, data):
        if event == "rooms":
            self.rooms = list(data or [])
            self._populate(self.rooms, self.kw_var.get().strip().lower())
            if not self._auto_entered:
                self._auto_entered = True
                target = self.args.house
                if not target and self.rooms:
                    default = next((r for r in self.rooms if str(r.get("id")) == "DEFAULT"),
                                   self.rooms[0])
                    target = str(default.get("id"))
                if target:
                    pwd = self.args.password or ""
                    room = next((r for r in self.rooms if str(r.get("id")) == target), None)
                    if room and room.get("needPwd") and not pwd:
                        pwd = simpledialog.askstring("房间密码", f"房间需要密码：",
                                                     show="*", parent=self.root) or ""
                    self.client.enter_room(target, pwd)
                    self._log(f"自动进入房间：{target}", "muted")
            # 刷新后恢复之前选中的房间（自动/手动刷新都适用）
            if self._pending_reselect:
                rid = str(self._pending_reselect)
                for iid, room in self._room_by_iid.items():
                    if str(room.get("id")) == rid:
                        try:
                            self.tree.selection_set(iid)
                            self.tree.see(iid)
                        except Exception:
                            pass
                        break
                self._pending_reselect = None
        elif event == "connected":
            info = data or {}
            name = info.get("name") if info else ""
            self.room_var.set(f"房间：{name or '—'}")
            self.status_var.set(f"后端 https://{self.args.host}{MUSIC_API} ｜ 已连接 {name}")
            self._room_state = None       # 新房间：等 ROOM_STATE 帧到达后再显示
            self._render_room_state(None)
            self._clear_lyrics()          # 新房间：先清空上一房间歌词
            self._liked_ids.clear()       # 新房间：清空本地点赞去重记录
            self._picked_ids.clear()      # 新房间：自己点过的歌也随之失效
            self._last_like = None
            self._render_queue()          # 同步清掉队列里的 👍 标记
            self._members = []            # 新房间：旧的在线人员列表作废
            self._pick_pending = []       # 新房间：之前的点歌回执不再关联
            self._render_members()
            # 通道完全就绪后，若已填写昵称则自动应用
            if info.get("ready") and self.nick_var.get().strip():
                self.client.set_nickname(self.nick_var.get().strip())
        elif event == "reconnecting":
            self.status_var.set(f"后端 https://{self.args.host}{MUSIC_API} ｜ 重连中（{data}）")
        elif event == "music":
            m = data or {}
            self._current_music = m
            title = m.get("name") or "—"
            artist = m.get("artist") or ""
            dur = human_seconds(m.get("duration"))
            self.track_var.set(f"{title} - {artist}")
            self.sub_var.set(f"时长 {dur}　来源 {m.get('source') or m.get('platform') or '—'}")
            self._log(f"[♪] {title} - {artist} {dur}", "music")
            self._sync_favorite_button()      # 播放栏 ♥ 跟随当前歌曲
            # 歌词：LRC 解析 + 按本地起播时间同步滚动
            self._begin_lyrics(m.get("lyric") or "", m.get("duration"))
        elif event == "search":
            self._on_search_result(data or {})
        elif event == "members":
            self._on_members(data or [])
        elif event == "good-mode":
            self._log("房间点赞排序：" + ("已开启（点赞会调整播放顺序）" if data
                                          else "未开启（点赞不影响播放顺序）"), "muted")
        elif event == "room-state":
            self._room_state = dict(data) if isinstance(data, dict) else None
            self._render_room_state(self._room_state)
        elif event == "online":
            self.online_var.set(f"在线 {data} 人")
        elif event == "queue":
            self._queue_songs = list(data or [])
            self._render_queue()
        elif event == "chat":
            if self.chat_var.get():
                self._log(f"[聊天] {data.get('name')}: {data.get('text')}", "muted")
        elif event == "notice":
            self._on_notice(data)
        elif event == "announce":
            self._log(f"[公告] {(data or {}).get('content', '')[:240]}", "warn")
        elif event == "dl-progress":
            done, total = data
            if total:
                self.status_var.set(
                    f"下载中… {done / 1048576:.1f}/{total / 1048576:.1f} MB"
                    f"（{done * 100 // total}%）")
            else:
                self.status_var.set(f"下载中… {done / 1048576:.1f} MB")
        elif event == "dl-done":
            path, done, lrc = data
            msg = f"下载完成：{os.path.basename(path)}（{done / 1048576:.1f} MB）"
            if lrc:
                msg += f" + 歌词 {os.path.basename(lrc)}"
            self._log(msg, "good")
            self.status_var.set(msg)
        elif event == "dl-error":
            self._log(f"[下载失败] {data}", "warn")
            self.status_var.set(f"下载失败：{data}")
        elif event == "minicode":
            self._save_mini_code(*data)
        elif event == "minicode-error":
            self._log(f"小程序码获取失败：{data}", "warn")
        elif event == "tray-show":
            self._restore_from_tray()
        elif event == "tray-quit":
            self._on_close()
        elif event == "log":
            self._log(data, "muted")
        elif event == "update-result":
            self._on_update_result(data or {})
        elif event == "error":
            self._log(f"[错误] {data}", "warn")
            self.status_var.set(f"后端 https://{self.args.host}{MUSIC_API} ｜ {data}")

    def _log(self, text, tag=None):
        try:
            self.log.configure(state="normal")
            self.log.insert("end", text + "\n", tag)
            self.log.see("end")
            # 限制行数，避免长跑内存增长
            nlines = int(self.log.index("end-1c").split(".")[0])
            if nlines > 400:
                self.log.delete("1.0", f"{nlines - 300}.0")
            self.log.configure(state="disabled")
        except Exception:
            pass


def parse_args(argv):
    p = argparse.ArgumentParser(prog="jusic_gui",
                                description="Jusic 房间播放器图形界面（ttk，mpv 内核）")
    p.add_argument("--host", default=DEFAULT_HOST,
                   help=f"Jusic 后端域名（默认 {DEFAULT_HOST}）")
    p.add_argument("--house", default="", help="启动后自动进入的房间 ID")
    p.add_argument("--password", default="", help="房间密码")
    p.add_argument("--mpv", default="", help="mpv.exe 绝对路径")
    p.add_argument("--volume", type=int, default=90, help="默认音量 0-100")
    p.add_argument("--console", action="store_true",
                   help="保留控制台运行（默认双击时会自动改用 pythonw 无窗口运行）")
    return p.parse_args(argv)


def _relaunch_without_console(argv):
    """直接双击 .py 会附带黑色控制台窗口，这里改用 pythonw.exe 无窗口重启。
    命令行手动运行时加 --console 可保留控制台。"""
    if os.name != "nt":
        return False
    if "--console" in argv or getattr(sys, "frozen", False):
        return False
    if os.environ.get("JUSIC_GUI_PYW") == "1":
        return False
    exe = os.path.normcase(os.path.abspath(sys.executable))
    if not exe.endswith("python.exe"):
        return False
    pyw = exe[:-len("python.exe")] + "pythonw.exe"
    if not os.path.isfile(pyw):
        return False
    env = dict(os.environ)
    env["JUSIC_GUI_PYW"] = "1"
    try:
        subprocess.Popen([pyw, os.path.abspath(__file__)] + list(argv),
                         cwd=SCRIPT_DIR, env=env)
        return True
    except Exception:
        return False


def _main_impl(raw):
    args = parse_args(raw)
    try:
        root = tk.Tk()
    except Exception as exc:
        _fatal_error("无法创建图形窗口（是否缺少 tkinter？）\n\n" + str(exc))
    gui = JusicGui(root, args)
    gui.client.start()
    gui._update_mpv_status()
    gui.client.refresh_rooms()
    root.after(100, gui._poll)
    # 首次启动后检查 mpv 是否就绪，缺失时给引导提示
    root.after(1200, gui._warn_mpv_missing)
    try:
        root.mainloop()
    finally:
        # mainloop 结束后兜底清理（关闭窗口/异常等都会走到这里）
        gui._stop_tray()
        gui.client.engine.stop()
        gui.client.stop()


def main(argv=None):
    raw = sys.argv[1:] if argv is None else list(argv)
    if _relaunch_without_console(raw):
        return                       # 已用 pythonw 重启，本进程直接退出
    try:
        _main_impl(raw)
    except Exception:
        import traceback
        text = traceback.format_exc()
        # 冻结（exe）环境把错误写到可执行文件所在目录，便于排错
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(sys.executable)),
                                   "JusicRoomPlayer-error.log"),
                      "w", encoding="utf-8") as fh:
                fh.write(text)
        except Exception:
            pass
        _fatal_error("程序运行出错，已写入日志：JusicRoomPlayer-error.log\n\n" + text[-1200:])


if __name__ == "__main__":
    main()
