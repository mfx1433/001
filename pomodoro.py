#!/usr/bin/env python3
"""番茄钟桌面应用 — Python + tkinter，零额外依赖
经典模式：25分钟工作 + 5分钟休息
特性：系统托盘、定时提醒、今日统计、窗口置顶
"""

import tkinter as tk
from tkinter import messagebox, ttk
import json
import os
import sys
import ctypes
import ctypes.wintypes
import winsound
import threading
from datetime import date, datetime
from pathlib import Path

# ─── 常量 ─────────────────────────────────────────────────────────────
APP_NAME = "番茄钟"
WORK_MINUTES = 25
REST_MINUTES = 5
STATS_FILE = Path(__file__).parent / "pomodoro_stats.json"

# Windows API 常量
WM_USER = 0x0400
WM_TRAY_ICON = WM_USER + 1
WM_COMMAND = 0x0111
NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 1
NIF_ICON = 2
NIF_TIP = 4
NIF_INFO = 0x10
NIIF_INFO = 1
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
TPM_LEFTALIGN = 0
TPM_LEFTBUTTON = 0
TPM_RIGHTBUTTON = 2
TPM_RETURNCMD = 0x0100
TPM_NONOTIFY = 0x0080

ID_TRAY_SHOW = 1001
ID_TRAY_TOGGLE_TOP = 1002
ID_TRAY_EXIT = 1003

# 颜色
COLOR_WORK = "#e74c3c"      # 工作 — 红色
COLOR_REST = "#2ecc71"      # 休息 — 绿色
COLOR_PAUSED = "#f39c12"    # 暂停 — 橙色
COLOR_IDLE = "#bdc3c7"      # 等待 — 灰色
COLOR_BG = "#1e1e2e"
COLOR_FRAME = "#313244"
COLOR_TEXT = "#cdd6f4"
COLOR_BUTTON = "#45475a"


# ─── 托盘图标生成 ────────────────────────────────────────────────────
def create_tray_icon(color_hex, size=32):
    """用 PIL 画一个纯色圆角方形，转为 Win32 图标句柄"""
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    margin = 3
    draw.rounded_rectangle(
        [margin, margin, size - margin - 1, size - margin - 1],
        radius=6, fill=color_hex
    )
    # 转为 .ico 格式字节并被 Win32 API 接受
    hicon = None
    try:
        # 保存为临时 bmp 格式的 icon：用 Image 的 tobitmap + 手动构造
        # 简单方案：生成 .ico 字节写入临时文件
        import tempfile
        fd, tmpname = tempfile.mkstemp(suffix=".ico")
        os.close(fd)
        img.save(tmpname, format="ICO", sizes=[(size, size)])
        # 用 LoadImageW 加载
        user32 = ctypes.windll.user32
        LR_LOADFROMFILE = 0x0010
        IMAGE_ICON = 1
        hicon = user32.LoadImageW(None, tmpname, IMAGE_ICON, size, size, LR_LOADFROMFILE)
        try:
            os.unlink(tmpname)
        except OSError:
            pass
    except Exception:
        pass
    # 如果上面失败，回退：用默认图标
    if not hicon:
        user32 = ctypes.windll.user32
        IDI_APPLICATION = 32512
        hicon = user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))
    return hicon


# ─── Windows 系统托盘 ─────────────────────────────────────────────────
class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.wintypes.DWORD),
        ("hWnd", ctypes.wintypes.HWND),
        ("uID", ctypes.wintypes.UINT),
        ("uFlags", ctypes.wintypes.UINT),
        ("uCallbackMessage", ctypes.wintypes.UINT),
        ("hIcon", ctypes.wintypes.HICON),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", ctypes.wintypes.DWORD),
        ("dwStateMask", ctypes.wintypes.DWORD),
        ("szInfo", ctypes.c_wchar * 256),
        ("uTimeoutOrVersion", ctypes.wintypes.UINT),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", ctypes.wintypes.DWORD),
    ]


class SystemTray:
    """Windows 系统托盘管理"""

    def __init__(self, hwnd, on_show=None, on_exit=None, on_toggle_top=None):
        self.hwnd = hwnd
        self.on_show = on_show or (lambda: None)
        self.on_exit = on_exit or (lambda: None)
        self.on_toggle_top = on_toggle_top or (lambda: None)
        self.icon_added = False
        self._hicons = {}  # 缓存不同颜色的图标句柄

    def add(self, tooltip="番茄钟", color=COLOR_IDLE):
        """添加托盘图标"""
        self._ensure_hicon(color)
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY_ICON
        nid.hIcon = self._hicons.get(color) or self._hicons.get(COLOR_IDLE)
        nid.szTip = tooltip
        ret = ctypes.windll.shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
        self.icon_added = (ret != 0)

    def modify(self, tooltip=None, color=None):
        """更新托盘图标和提示"""
        if not self.icon_added:
            return
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = 0
        if tooltip is not None:
            nid.uFlags |= NIF_TIP
            nid.szTip = tooltip
        if color is not None:
            self._ensure_hicon(color)
            nid.uFlags |= NIF_ICON
            nid.hIcon = self._hicons.get(color) or self._hicons.get(COLOR_IDLE)
        if nid.uFlags:
            ctypes.windll.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def remove(self):
        """删除托盘图标"""
        if not self.icon_added:
            return
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        ctypes.windll.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        self.icon_added = False

    def show_context_menu(self):
        """弹出右键菜单（纯 Win32 API）"""
        user32 = ctypes.windll.user32
        # 创建弹出菜单
        hmenu = user32.CreatePopupMenu()
        # 项目
        user32.AppendMenuW(hmenu, 0x0000, ID_TRAY_SHOW, "显示窗口")
        user32.AppendMenuW(hmenu, 0x0000, ID_TRAY_TOGGLE_TOP, "切换置顶")
        user32.AppendMenuW(hmenu, 0x0008, 0, "")      # 分隔线
        user32.AppendMenuW(hmenu, 0x0000, ID_TRAY_EXIT, "退出")
        # 获取光标位置
        pt = ctypes.wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        # 确保菜单在最前
        ctypes.windll.user32.SetForegroundWindow(self.hwnd)
        flags = TPM_LEFTALIGN | TPM_LEFTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY
        cmd = user32.TrackPopupMenu(hmenu, flags, pt.x, pt.y, 0, self.hwnd, None)
        # 处理命令
        if cmd == ID_TRAY_SHOW:
            self.on_show()
        elif cmd == ID_TRAY_TOGGLE_TOP:
            self.on_toggle_top()
        elif cmd == ID_TRAY_EXIT:
            self.on_exit()
        user32.DestroyMenu(hmenu)

    def _ensure_hicon(self, color):
        if color not in self._hicons:
            self._hicons[color] = create_tray_icon(color)
        return self._hicons[color]

    def destroy(self):
        for h in self._hicons.values():
            if h:
                ctypes.windll.user32.DestroyIcon(h)
        self._hicons.clear()
        self.remove()


# ─── 数据持久化 ───────────────────────────────────────────────────────
def load_stats():
    """读取统计 JSON"""
    try:
        if STATS_FILE.exists():
            data = json.loads(STATS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (json.JSONDecodeError, OSError):
        pass
    return {}


def save_stats(data):
    """写入统计 JSON"""
    try:
        STATS_FILE.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )
    except OSError:
        pass


def today_key():
    return date.today().isoformat()


def today_count(data):
    return data.get(today_key(), 0)


def increment_today(data):
    k = today_key()
    data[k] = data.get(k, 0) + 1
    return data


# ─── 主应用 ───────────────────────────────────────────────────────────
class PomodoroApp:
    """番茄钟主窗口"""

    def __init__(self, root):
        self.root = root
        self.root.title(APP_NAME)
        self.root.geometry("320x420")
        self.root.resizable(False, False)
        self.root.configure(bg=COLOR_BG)

        # ── 状态 ──
        # 阶段: 'idle' | 'working' | 'resting'
        self.phase = 'idle'
        # 运行状态: 'running' | 'paused' | 'stopped'
        self.run_state = 'stopped'
        self.remaining = WORK_MINUTES * 60
        self.total_seconds = WORK_MINUTES * 60
        self.today_done = 0       # 今日完成番茄数
        self.today_work_count = 0 # 当前 session 中第几个工作周期
        self.always_on_top = True

        # 加载统计
        self.stats = load_stats()
        self.today_done = today_count(self.stats)

        # ── 禁止关闭按钮直接退出 → 改为最小化到托盘 ──
        self.root.protocol("WM_DELETE_WINDOW", self.minimize_to_tray)

        # ── 构建 UI ──
        self._build_ui()

        # ── 初始化托盘 ──
        self.tray = SystemTray(
            hwnd=self._get_hwnd(),
            on_show=self.show_window,
            on_exit=self.quit_app,
            on_toggle_top=self.toggle_always_on_top,
        )
        # 延迟添加托盘（等窗口映射完成）
        self.root.after(500, self._setup_tray)

        # ── 注册 Windows 消息处理托盘事件 ──
        self.root.after(100, self._install_wnd_proc)

        # ── 初始置顶 ──
        self.root.wm_attributes("-topmost", True)

        # ── 窗口关闭时清理托盘 ──
        self.root.protocol("WM_DELETE_WINDOW", self.minimize_to_tray)

    # ── UI 构建 ─────────────────────────────────────────────────────

    def _build_ui(self):
        # 主容器
        main = tk.Frame(self.root, bg=COLOR_BG, padx=24, pady=20)
        main.pack(fill="both", expand=True)

        # 标题
        title = tk.Label(
            main, text="🍅 番茄钟", font=("Segoe UI", 20, "bold"),
            fg="#f5c2e7", bg=COLOR_BG,
        )
        title.pack(pady=(0, 16))

        # ── 倒计时显示 ──
        self.timer_var = tk.StringVar(value="25:00")
        timer_label = tk.Label(
            main, textvariable=self.timer_var,
            font=("Consolas", 48, "bold"),
            fg=COLOR_TEXT, bg=COLOR_BG,
        )
        timer_label.pack(pady=(0, 4))

        # 阶段标签
        self.phase_var = tk.StringVar(value="准备开始")
        self.phase_label = tk.Label(
            main, textvariable=self.phase_var,
            font=("Segoe UI", 12),
            fg=COLOR_IDLE, bg=COLOR_BG,
        )
        self.phase_label.pack(pady=(0, 16))

        # ── 进度条 ──
        self.progress = ttk.Progressbar(
            main, mode="determinate", length=240,
            style="pomodoro.Horizontal.TProgressbar"
        )
        self.progress["maximum"] = self.total_seconds
        self.progress["value"] = self.total_seconds
        self.progress.pack(pady=(0, 20))

        # ── 控制按钮 ──
        btn_frame = tk.Frame(main, bg=COLOR_BG)
        btn_frame.pack(pady=(0, 16))

        self.btn_start = tk.Button(
            btn_frame, text="▶  开始", command=self.start,
            font=("Segoe UI", 11, "bold"),
            bg="#a6e3a1", fg="#1e1e2e", activebackground="#94d89f",
            relief="flat", padx=18, pady=6,
            cursor="hand2",
        )
        self.btn_start.pack(side="left", padx=4)

        self.btn_pause = tk.Button(
            btn_frame, text="⏸  暂停", command=self.pause,
            font=("Segoe UI", 11),
            bg="#f9e2af", fg="#1e1e2e", activebackground="#f1d68b",
            relief="flat", padx=18, pady=6,
            cursor="hand2", state="disabled",
        )
        self.btn_pause.pack(side="left", padx=4)

        self.btn_reset = tk.Button(
            btn_frame, text="↺  重置", command=self.reset,
            font=("Segoe UI", 11),
            bg="#eba0ac", fg="#1e1e2e", activebackground="#e38b99",
            relief="flat", padx=18, pady=6,
            cursor="hand2",
        )
        self.btn_reset.pack(side="left", padx=4)

        # ── 置顶切换 ──
        toggle_frame = tk.Frame(main, bg=COLOR_BG)
        toggle_frame.pack(pady=(0, 12))

        self.top_var = tk.BooleanVar(value=True)
        top_cb = tk.Checkbutton(
            toggle_frame, text="窗口置顶", variable=self.top_var,
            command=self.toggle_always_on_top,
            font=("Segoe UI", 9),
            fg=COLOR_TEXT, bg=COLOR_BG,
            selectcolor=COLOR_FRAME,
            activebackground=COLOR_BG,
            activeforeground=COLOR_TEXT,
            cursor="hand2",
        )
        top_cb.pack()

        # ── 统计 ──
        stats_frame = tk.Frame(main, bg=COLOR_FRAME, padx=16, pady=10)
        stats_frame.pack(fill="x")

        self.stats_var = tk.StringVar(
            value=f"📊 今日已完成：{self.today_done} 个番茄"
        )
        tk.Label(
            stats_frame, textvariable=self.stats_var,
            font=("Segoe UI", 10),
            fg=COLOR_TEXT, bg=COLOR_FRAME,
        ).pack()

        # 底部提示
        tip = tk.Label(
            main, text="关闭窗口 → 最小化到托盘",
            font=("Segoe UI", 8),
            fg="#6c7086", bg=COLOR_BG,
        )
        tip.pack(side="bottom", pady=(8, 0))

    # ── Win32 窗口句柄 ──────────────────────────────────────────────

    def _get_hwnd(self):
        """获取 tkinter 窗口的 Win32 HWND"""
        self.root.update_idletasks()
        # 用 root.frame() 返回的整数就是 HWND
        hwnd = self.root.winfo_id()
        # 对于某些 tk 版本，需要用 frame
        # 直接用 int(self.root.frame(), 16) 也可以
        return hwnd

    def _install_wnd_proc(self):
        """通过 `ctypes` 向 tkinter 窗口注入消息处理"""
        hwnd = self._get_hwnd()
        if not hwnd:
            self.root.after(200, self._install_wnd_proc)
            return
        # 用 CallWindowProcW 子类化比较麻烦，这里用定时轮询 + PeekMessage 的简化方案
        # 实际上 tkinter 的 Tk 会自己处理消息，所以我们换一种方式：
        # 通过 tkinter 的 createfilehandler 或直接用 after 轮询
        # 更简单：注册一个 tkinter 命令来响应 WM_TRAY_ICON
        self.root.createcommand("tray_callback", self._on_tray_message)
        # 用 tk.call 注册 Windows 消息
        try:
            self.root.tk.call("::tk::unsupported::MacWindowStyle", "")
        except Exception:
            pass
        # 用 tk 的 client 注册 Windows 消息处理器
        try:
            # 给 tk 的 Win 消息循环添加自定义消息处理
            # tkinter 在某些平台上支持这个
            self.root.bind("<<TrayIcon>>", lambda e: None)
        except Exception:
            pass
        # 启动轮询
        self._poll_tray()

    def _poll_tray(self):
        """轮询 Windows 消息队列中的托盘事件"""
        try:
            # 用 PeekMessageW 检查是否有 WM_TRAY_ICON 消息
            msg = ctypes.wintypes.MSG()
            PM_REMOVE = 1
            user32 = ctypes.windll.user32
            while user32.PeekMessageW(
                ctypes.byref(msg), self._get_hwnd(),
                WM_TRAY_ICON, WM_TRAY_ICON, PM_REMOVE
            ):
                self._handle_tray_msg(msg)
        except Exception:
            pass
        self.root.after(300, self._poll_tray)

    def _handle_tray_msg(self, msg):
        """处理托盘消息"""
        if msg.message == WM_TRAY_ICON:
            lparam = msg.lParam
            if lparam == WM_LBUTTONDBLCLK:
                self.show_window()
            elif lparam == WM_RBUTTONUP:
                self.tray.show_context_menu()

    def _on_tray_message(self):
        """占位回调"""
        pass

    # ── 托盘操作 ────────────────────────────────────────────────────

    def _setup_tray(self):
        self.tray.add(tooltip="番茄钟 — 准备开始", color=COLOR_IDLE)

    def minimize_to_tray(self):
        """最小化到系统托盘"""
        self.root.withdraw()
        self.tray.modify(tooltip=self._tray_tooltip(), color=self._tray_color())

    def show_window(self):
        """从托盘恢复显示窗口"""
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.tray.modify(tooltip=self._tray_tooltip(), color=self._tray_color())

    def _tray_color(self):
        if self.run_state == 'paused':
            return COLOR_PAUSED
        elif self.phase == 'working':
            return COLOR_WORK
        elif self.phase == 'resting':
            return COLOR_REST
        return COLOR_IDLE

    def _tray_tooltip(self):
        remain = self._fmt_time(self.remaining)
        if self.phase == 'working':
            return f"🍅 工作中 — {remain}"
        elif self.phase == 'resting':
            return f"☕ 休息中 — {remain}"
        elif self.run_state == 'paused':
            return f"⏸ 已暂停 — {remain}"
        return "番茄钟 — 准备开始"

    # ── 计时逻辑 ────────────────────────────────────────────────────

    def _fmt_time(self, seconds):
        m, s = divmod(seconds, 60)
        return f"{m:02d}:{s:02d}"

    def start(self):
        """开始计时"""
        if self.run_state == 'paused':
            # 恢复
            self.run_state = 'running'
            self._tick()
            self._update_buttons()
            return

        if self.run_state == 'running':
            return  # 已经在运行

        # 首次开始或重置后开始
        self.run_state = 'running'
        if self.phase == 'idle' or self.phase == 'resting':
            # 开始新一轮工作
            self.phase = 'working'
            self.remaining = WORK_MINUTES * 60
            self.total_seconds = self.remaining
            self.today_work_count += 1
        elif self.phase == 'working' and self.remaining <= 0:
            self.remaining = WORK_MINUTES * 60
            self.total_seconds = self.remaining

        self.progress["maximum"] = self.total_seconds
        self.progress["value"] = self.remaining
        self._update_display()
        self._update_buttons()
        self._tick()
        self.tray.modify(tooltip=self._tray_tooltip(), color=self._tray_color())

    def pause(self):
        """暂停计时"""
        if self.run_state != 'running':
            return
        self.run_state = 'paused'
        self._update_display()
        self._update_buttons()
        self.tray.modify(tooltip=self._tray_tooltip(), color=self._tray_color())

    def reset(self):
        """重置到初始状态"""
        self.run_state = 'stopped'
        self.phase = 'idle'
        self.remaining = WORK_MINUTES * 60
        self.total_seconds = self.remaining
        self.today_work_count = 0
        self.progress["maximum"] = self.total_seconds
        self.progress["value"] = self.total_seconds
        self._update_display()
        self._update_buttons()
        self.tray.modify(tooltip=self._tray_tooltip(), color=self._tray_color())

    def _tick(self):
        """每秒回调 — 倒计时核心"""
        if self.run_state != 'running':
            return

        if self.remaining > 0:
            self.remaining -= 1
            self.progress["value"] = self.remaining
            self._update_display()
            # 每 30 秒更新一次托盘提示
            if self.remaining % 30 == 0:
                self.tray.modify(tooltip=self._tray_tooltip(), color=self._tray_color())
            self._tick_job = self.root.after(1000, self._tick)
        else:
            self._phase_complete()

    def _phase_complete(self):
        """当前阶段到时间"""
        self.run_state = 'stopped'
        if self.phase == 'working':
            # 工作完成 → 记录统计 → 切换到休息
            self.stats = increment_today(self.stats)
            save_stats(self.stats)
            self.today_done = today_count(self.stats)
            self.stats_var.set(f"📊 今日已完成：{self.today_done} 个番茄")

            self._notify("工作完成！", f"番茄钟完成！休息 {REST_MINUTES} 分钟吧 ☕")

            self.phase = 'resting'
            self.remaining = REST_MINUTES * 60
            self.total_seconds = self.remaining
            self.progress["maximum"] = self.total_seconds
            self.progress["value"] = self.total_seconds
            self.run_state = 'running'
            self._tick_job = self.root.after(1000, self._tick)
        elif self.phase == 'resting':
            # 休息结束 → 回到空闲
            self._notify("休息结束！", f"该开始新的番茄钟了 🍅")
            self.phase = 'idle'
            self.remaining = WORK_MINUTES * 60
            self.total_seconds = self.remaining
            self.progress["maximum"] = self.total_seconds
            self.progress["value"] = self.total_seconds

        self._update_display()
        self._update_buttons()
        self.tray.modify(tooltip=self._tray_tooltip(), color=self._tray_color())

    # ── 通知 ────────────────────────────────────────────────────────

    def _notify(self, title, message):
        """弹出消息框 + 播放声音"""
        # 播放系统提示音
        threading.Thread(target=self._play_sound, daemon=True).start()
        # 如果在托盘，先闪烁恢复
        if not self.root.winfo_viewable():
            self.show_window()
        # 弹窗
        self.root.after(200, lambda: messagebox.showinfo(title, message))

    def _play_sound(self):
        """播放提示音"""
        try:
            winsound.MessageBeep(0x00000040)  # MB_ICONASTERISK
            # 再放一次确保听到
            winsound.PlaySound("SystemAsterisk", winsound.SND_ALIAS)
        except Exception:
            pass

    # ── 显示更新 ────────────────────────────────────────────────────

    def _update_display(self):
        """刷新倒计时和阶段标签"""
        self.timer_var.set(self._fmt_time(self.remaining))

        if self.run_state == 'paused':
            label = "⏸ 已暂停"
            color = COLOR_PAUSED
        elif self.phase == 'working':
            label = f"🍅 工作中 ({self.today_work_count})"
            color = COLOR_WORK
        elif self.phase == 'resting':
            label = "☕ 休息中"
            color = COLOR_REST
        else:
            label = "准备开始"
            color = COLOR_IDLE

        self.phase_var.set(label)
        self.phase_label.configure(fg=color)

    def _update_buttons(self):
        """根据状态启用/禁用按钮"""
        if self.run_state == 'running':
            self.btn_start.configure(state="disabled")
            self.btn_pause.configure(state="normal")
            self.btn_reset.configure(state="normal")
        elif self.run_state == 'paused':
            self.btn_start.configure(text="▶  继续", state="normal")
            self.btn_pause.configure(state="disabled")
            self.btn_reset.configure(state="normal")
        else:
            # stopped
            self.btn_start.configure(text="▶  开始", state="normal")
            self.btn_pause.configure(state="disabled")
            self.btn_reset.configure(state="normal")
            if self.phase == 'idle':
                self.today_work_count = 0

    # ── 置顶 ────────────────────────────────────────────────────────

    def toggle_always_on_top(self):
        self.always_on_top = not self.always_on_top
        self.root.wm_attributes("-topmost", self.always_on_top)
        self.top_var.set(self.always_on_top)

    # ── 退出 ────────────────────────────────────────────────────────

    def quit_app(self):
        """完全退出应用"""
        if hasattr(self, '_tick_job'):
            self.root.after_cancel(self._tick_job)
        save_stats(self.stats)
        self.tray.destroy()
        self.root.destroy()

    def run(self):
        """启动主循环"""
        self.root.mainloop()


# ─── 入口 ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    # Windows 单实例检查
    try:
        import ctypes.wintypes
        mutex_name = "Global\\PomodoroTimerApp_MFX"
        CreateMutex = ctypes.windll.kernel32.CreateMutexW
        CreateMutex.argtypes = [ctypes.c_void_p, ctypes.wintypes.BOOL, ctypes.c_wchar_p]
        CreateMutex.restype = ctypes.wintypes.HANDLE
        h_mutex = CreateMutex(None, False, mutex_name)
        if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            messagebox.showinfo(APP_NAME, "番茄钟已在运行中 🍅\n请查看系统托盘图标。")
            sys.exit(0)
    except Exception:
        pass  # 单实例检查失败不影响启动

    root = tk.Tk()

    # 设置 ttk 进度条样式
    style = ttk.Style()
    style.theme_use("clam")
    style.configure(
        "pomodoro.Horizontal.TProgressbar",
        troughcolor=COLOR_FRAME,
        background=COLOR_WORK,
        darkcolor=COLOR_WORK,
        lightcolor=COLOR_WORK,
        bordercolor=COLOR_FRAME,
        thickness=8,
    )

    app = PomodoroApp(root)
    app.run()
