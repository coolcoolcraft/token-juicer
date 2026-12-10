"""Dark floating system-tray popover UI for Windows/Linux aligned with macOS TJPopoverController."""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from typing import Any, Callable, Optional

# Palette matching TokenJuicer macOS dark popover & Web dashboard
_BG_OUTER = "#2c3a52"
_BG_ROOT = "#0f172a"
_BG_CARD = "#162033"
_BG_CARD_BORDER = "#24324a"
_BG_TRACK = "#25334a"
_BG_BTN = "#1e293b"
_BG_BTN_HOVER = "#2d3d57"
_BG_PRIMARY = "#0284c7"
_BG_PRIMARY_HOVER = "#0369a1"
_FG_PRIMARY = "#f1f5f9"
_FG_SECONDARY = "#94a3b8"
_FG_MUTED = "#64748b"
_COLOR_GREEN = "#34d399"
_COLOR_AMBER = "#fbbf24"
_COLOR_RED = "#f87171"
_COLOR_PILL_BG = "#233046"
_COLOR_WARN_BG = "#3b2f16"
_COLOR_OK_BG = "#12352c"
_COLOR_ERR_BG = "#3c1d24"


def _enable_windows_dpi_awareness() -> None:
    if not sys.platform.startswith("win"):
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # PROCESS_SYSTEM_DPI_AWARE
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _get_work_area(root: Any) -> tuple[int, int, int, int]:
    """Return (left, top, right, bottom) of primary monitor work area (excluding taskbar)."""
    if sys.platform.startswith("win"):
        try:
            class _RECT(ctypes.Structure):
                _fields_ = [
                    ("left", ctypes.c_long),
                    ("top", ctypes.c_long),
                    ("right", ctypes.c_long),
                    ("bottom", ctypes.c_long),
                ]

            rect = _RECT()
            # SPI_GETWORKAREA = 0x0030
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                return rect.left, rect.top, rect.right, rect.bottom
        except Exception:
            pass
    sw = int(root.winfo_screenwidth())
    sh = int(root.winfo_screenheight())
    return 0, 0, sw, max(200, sh - 48)


def _pct_color(pct: Optional[float]) -> str:
    if pct is None:
        return _FG_MUTED
    if pct <= 20.0:
        return _COLOR_RED
    if pct <= 50.0:
        return _COLOR_AMBER
    return _COLOR_GREEN


class _ProgressBar:
    """Rounded pill progress bar rendered on a Tkinter Canvas (HiDPI auto-resizing)."""

    def __init__(self, parent: Any, width: int = 314, height: int = 6) -> None:
        import tkinter as tk

        self._w = width
        self._h = height
        self._fraction = 0.0
        self._color = _COLOR_GREEN
        self.canvas = tk.Canvas(
            parent,
            width=width,
            height=height,
            bg=_BG_CARD,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.bind("<Configure>", self._on_resize)
        self.set_value(0.0, _COLOR_GREEN)

    def _on_resize(self, event: Any) -> None:
        new_w = int(getattr(event, "width", 0) or 0)
        if new_w >= 40 and new_w != self._w:
            self._w = new_w
            self._redraw()

    def set_value(self, fraction: float, color: str) -> None:
        self._fraction = max(0.0, min(1.0, float(fraction)))
        self._color = color
        self._redraw()

    def _redraw(self) -> None:
        c = self.canvas
        c.delete("all")
        w, h = self._w, self._h
        fraction = self._fraction
        color = self._color
        r = h / 2.0
        # Track
        c.create_oval(0, 0, h, h, fill=_BG_TRACK, outline="")
        c.create_oval(w - h, 0, w, h, fill=_BG_TRACK, outline="")
        c.create_rectangle(r, 0, w - r, h, fill=_BG_TRACK, outline="")
        # Fill
        clamped = max(0.0, min(1.0, float(fraction)))
        if clamped > 0.0:
            fw = max(h, int(round(w * clamped)))
            c.create_oval(0, 0, h, h, fill=color, outline="")
            c.create_oval(fw - h, 0, fw, h, fill=color, outline="")
            if fw > h:
                c.create_rectangle(r, 0, fw - r, h, fill=color, outline="")


class _ToggleSwitch:
    """macOS-style pill toggle switch rendered on a Tkinter Canvas."""

    def __init__(
        self,
        parent: Any,
        initial: bool = False,
        on_toggle: Optional[Callable[[bool], None]] = None,
    ) -> None:
        import tkinter as tk

        self._state = bool(initial)
        self._on_toggle = on_toggle
        self._w = 34
        self._h = 18
        self.canvas = tk.Canvas(
            parent,
            width=self._w,
            height=self._h,
            bg=_BG_ROOT,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.canvas.bind("<Button-1>", self._handle_click)
        self._draw()

    def _draw(self) -> None:
        c = self.canvas
        c.delete("all")
        w, h = self._w, self._h
        bg = _BG_PRIMARY if self._state else "#334155"
        r = h / 2.0
        c.create_oval(0, 0, h, h, fill=bg, outline="")
        c.create_oval(w - h, 0, w, h, fill=bg, outline="")
        c.create_rectangle(r, 0, w - r, h, fill=bg, outline="")
        pad = 2
        d = h - pad * 2
        kx = (w - pad - d) if self._state else pad
        c.create_oval(kx, pad, kx + d, pad + d, fill="#ffffff", outline="")

    def set_state(self, state: bool) -> None:
        self._state = bool(state)
        self._draw()

    def _handle_click(self, _event: Any) -> None:
        self._state = not self._state
        self._draw()
        if self._on_toggle:
            self._on_toggle(self._state)


class _PoolCard:
    """Single quota pool card matching macOS TJPoolCardView."""

    def __init__(self, parent: Any, font_family: str) -> None:
        import tkinter as tk

        self.outer = tk.Frame(parent, bg=_BG_CARD_BORDER, padx=1, pady=1)
        self.frame = tk.Frame(self.outer, bg=_BG_CARD, padx=10, pady=8)
        self.frame.pack(fill="both", expand=True)

        # Header row: Title + Subtitle (left) | Source pill + Status pill (right)
        top = tk.Frame(self.frame, bg=_BG_CARD)
        top.pack(fill="x")

        left = tk.Frame(top, bg=_BG_CARD)
        left.pack(side="left", fill="x", expand=True)
        self.title_lbl = tk.Label(
            left,
            text="",
            bg=_BG_CARD,
            fg=_FG_PRIMARY,
            font=(font_family, 10, "bold"),
            anchor="w",
        )
        self.title_lbl.pack(side="left")
        self.sub_lbl = tk.Label(
            left,
            text="",
            bg=_BG_CARD,
            fg=_FG_SECONDARY,
            font=(font_family, 8),
            anchor="w",
        )
        self.sub_lbl.pack(side="left", padx=(5, 0))

        right = tk.Frame(top, bg=_BG_CARD)
        right.pack(side="right")
        self.source_pill = tk.Label(
            right,
            text="",
            bg=_COLOR_PILL_BG,
            fg=_FG_SECONDARY,
            font=(font_family, 8),
            padx=5,
            pady=1,
        )
        self.source_pill.pack(side="left", padx=(0, 4))
        self.status_pill = tk.Label(
            right,
            text="",
            bg=_COLOR_OK_BG,
            fg=_COLOR_GREEN,
            font=(font_family, 8, "bold"),
            padx=5,
            pady=1,
        )
        self.status_pill.pack(side="left")

        # 5h row
        r5 = tk.Frame(self.frame, bg=_BG_CARD)
        r5.pack(fill="x", pady=(6, 2))
        tk.Label(
            r5,
            text="5h 窗口",
            bg=_BG_CARD,
            fg=_FG_SECONDARY,
            font=(font_family, 8),
        ).pack(side="left")
        self.five_reset_lbl = tk.Label(
            r5,
            text="· 未开窗",
            bg=_BG_CARD,
            fg=_FG_SECONDARY,
            font=(font_family, 8),
        )
        self.five_reset_lbl.pack(side="right")
        self.five_pct_lbl = tk.Label(
            r5,
            text="--",
            bg=_BG_CARD,
            fg=_FG_PRIMARY,
            font=(font_family, 9, "bold"),
        )
        self.five_pct_lbl.pack(side="right", padx=(0, 3))

        self.five_bar = _ProgressBar(self.frame, width=316, height=6)
        self.five_bar.canvas.pack(fill="x")

        # 7d row
        r7 = tk.Frame(self.frame, bg=_BG_CARD)
        r7.pack(fill="x", pady=(5, 2))
        tk.Label(
            r7,
            text="7d 周限",
            bg=_BG_CARD,
            fg=_FG_SECONDARY,
            font=(font_family, 8),
        ).pack(side="left")
        self.week_reset_lbl = tk.Label(
            r7,
            text="· 未开窗",
            bg=_BG_CARD,
            fg=_FG_SECONDARY,
            font=(font_family, 8),
        )
        self.week_reset_lbl.pack(side="right")
        self.week_pct_lbl = tk.Label(
            r7,
            text="--",
            bg=_BG_CARD,
            fg=_FG_PRIMARY,
            font=(font_family, 9, "bold"),
        )
        self.week_pct_lbl.pack(side="right", padx=(0, 3))

        self.week_bar = _ProgressBar(self.frame, width=316, height=6)
        self.week_bar.canvas.pack(fill="x")

    def apply(self, data: dict[str, Any]) -> None:
        self.title_lbl.config(text=str(data.get("title") or ""))
        self.sub_lbl.config(text=str(data.get("subtitle") or ""))

        is_local = bool(data.get("is_local_estimate"))
        src_text = "本地估算" if is_local else str(data.get("source_label") or "")
        self.source_pill.config(
            text=src_text,
            bg=_COLOR_WARN_BG if is_local else _COLOR_PILL_BG,
            fg=_COLOR_AMBER if is_local else _FG_SECONDARY,
        )

        st_level = str(data.get("status_level") or "ok")
        if st_level == "stop":
            st_bg, st_fg = _COLOR_ERR_BG, _COLOR_RED
        elif st_level == "warn":
            st_bg, st_fg = _COLOR_WARN_BG, _COLOR_AMBER
        else:
            st_bg, st_fg = _COLOR_OK_BG, _COLOR_GREEN
        self.status_pill.config(
            text=str(data.get("status_label") or ""),
            bg=st_bg,
            fg=st_fg,
        )

        five_pct = data.get("five_pct")
        self.five_pct_lbl.config(
            text=f"{float(five_pct):.0f}%" if five_pct is not None else "--"
        )
        self.five_reset_lbl.config(text=f"· {data.get('five_reset') or '未开窗'}")
        self.five_bar.set_value(
            (float(five_pct) / 100.0) if five_pct is not None else 0.0,
            _pct_color(float(five_pct) if five_pct is not None else None),
        )

        wk_pct = data.get("week_pct")
        self.week_pct_lbl.config(
            text=f"{float(wk_pct):.0f}%" if wk_pct is not None else "--"
        )
        self.week_reset_lbl.config(text=f"· {data.get('week_reset') or '未开窗'}")
        self.week_bar.set_value(
            (float(wk_pct) / 100.0) if wk_pct is not None else 0.0,
            _pct_color(float(wk_pct) if wk_pct is not None else None),
        )


class TrayPopover:
    """Floating dark popover panel aligned with macOS TJPopoverController."""

    WIDTH = 364

    def __init__(
        self,
        *,
        on_refresh: Callable[[], dict[str, Any]],
        on_open_web: Callable[[], None],
        on_run_tick: Callable[[], dict[str, Any]],
        on_run_watch_now: Callable[[str], dict[str, Any]],
        on_pause_watch: Callable[[str], dict[str, Any]],
        on_toggle_awake: Callable[[bool], bool],
        on_toggle_auto_start: Callable[[bool], bool],
        on_change_interval: Callable[[int], None],
        on_check_updates: Callable[[], str],
        on_quit: Callable[[], None],
    ) -> None:
        import tkinter as tk

        _enable_windows_dpi_awareness()
        self._tk = tk
        self._on_refresh = on_refresh
        self._on_open_web = on_open_web
        self._on_run_tick = on_run_tick
        self._on_run_watch_now = on_run_watch_now
        self._on_pause_watch = on_pause_watch
        self._on_toggle_awake = on_toggle_awake
        self._on_toggle_auto_start = on_toggle_auto_start
        self._on_change_interval = on_change_interval
        self._on_check_updates = on_check_updates
        self._on_quit = on_quit

        self._font = "Microsoft YaHei UI" if sys.platform.startswith("win") else "Helvetica"
        self._visible = False
        self._closed = False
        self._modal_open = False
        self._hide_after_id: Optional[str] = None
        self._last_hidden_at: float = 0.0
        self._current_interval = 180

        self.root = tk.Tk()
        self.root.title("TokenJuicer")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=_BG_OUTER)
        self.root.withdraw()

        self.root.bind("<Escape>", lambda _e: self.hide())
        self.root.bind("<FocusOut>", self._on_focus_out)
        self.root.bind("<FocusIn>", self._on_focus_in)

        self._build_ui()

    def _make_btn(
        self,
        parent: Any,
        text: str,
        command: Callable[[], None],
        *,
        primary: bool = False,
        ghost: bool = False,
        padx: int = 9,
        pady: int = 4,
        font_size: int = 9,
    ) -> Any:
        tk = self._tk
        bg = _BG_PRIMARY if primary else (_BG_ROOT if ghost else _BG_BTN)
        hover = _BG_PRIMARY_HOVER if primary else _BG_BTN_HOVER
        fg = "#ffffff" if primary else (_FG_SECONDARY if ghost else _FG_PRIMARY)
        btn = tk.Label(
            parent,
            text=text,
            bg=bg,
            fg=fg,
            font=(self._font, font_size, "bold" if primary else "normal"),
            padx=padx,
            pady=pady,
            cursor="hand2",
        )
        btn.bind("<Enter>", lambda _e: btn.config(bg=hover, fg="#ffffff" if primary else _FG_PRIMARY))
        btn.bind("<Leave>", lambda _e: btn.config(bg=bg, fg=fg))
        btn.bind("<Button-1>", lambda _e: command())
        return btn

    def _draw_logo(self, parent: Any) -> Any:
        tk = self._tk
        c = tk.Canvas(parent, width=22, height=22, bg=_BG_ROOT, highlightthickness=0, bd=0)
        # Straw
        c.create_line(12, 10, 16, 3, 19, 3, fill=_FG_PRIMARY, width=1.8, capstyle="round")
        # Glass bowl
        c.create_polygon(4, 6, 18, 6, 11, 14, outline=_FG_PRIMARY, fill="", width=1.6)
        # Liquid fill
        c.create_polygon(7, 9, 15, 9, 11, 13, fill="#f59e0b", outline="")
        # Stem & base
        c.create_line(11, 14, 11, 19, fill=_FG_PRIMARY, width=1.6)
        c.create_line(7, 19, 15, 19, fill=_FG_PRIMARY, width=1.6)
        return c

    def _build_ui(self) -> None:
        tk = self._tk
        body = tk.Frame(self.root, bg=_BG_ROOT, padx=12, pady=11)
        body.pack(fill="both", expand=True, padx=1, pady=1)

        # 1. Header
        header = tk.Frame(body, bg=_BG_ROOT)
        header.pack(fill="x")
        self._draw_logo(header).pack(side="left", padx=(0, 7))

        title_col = tk.Frame(header, bg=_BG_ROOT)
        title_col.pack(side="left", fill="x", expand=True)
        tk.Label(
            title_col,
            text="TokenJuicer",
            bg=_BG_ROOT,
            fg=_FG_PRIMARY,
            font=(self._font, 11, "bold"),
            anchor="w",
        ).pack(anchor="w")
        self.updated_lbl = tk.Label(
            title_col,
            text="正在同步...",
            bg=_BG_ROOT,
            fg=_FG_SECONDARY,
            font=(self._font, 8),
            anchor="w",
        )
        self.updated_lbl.pack(anchor="w")

        self.refresh_btn = self._make_btn(
            header, "刷新", self._trigger_refresh, padx=8, pady=3, font_size=8
        )
        self.refresh_btn.pack(side="right")

        # Divider 1
        tk.Frame(body, bg=_BG_CARD_BORDER, height=1).pack(fill="x", pady=(8, 8))

        # 2. 3 Pool Cards
        self.cards: list[_PoolCard] = []
        for idx in range(3):
            card = _PoolCard(body, self._font)
            card.outer.pack(fill="x", pady=(0, 7 if idx < 2 else 0))
            self.cards.append(card)

        # 3. Active Watches Box
        watch_outer = tk.Frame(body, bg=_BG_CARD_BORDER, padx=1, pady=1)
        watch_outer.pack(fill="x", pady=(8, 0))
        watch_box = tk.Frame(watch_outer, bg="#131c2e", padx=9, pady=7)
        watch_box.pack(fill="both", expand=True)

        tk.Label(
            watch_box,
            text="续跑托管",
            bg="#131c2e",
            fg=_FG_PRIMARY,
            font=(self._font, 9, "bold"),
            anchor="w",
        ).pack(anchor="w", pady=(0, 4))

        self.watches_frame = tk.Frame(watch_box, bg="#131c2e")
        self.watches_frame.pack(fill="x")

        # 4. Action banner (optional status feedback)
        self.banner_lbl = tk.Label(
            body,
            text="",
            bg=_BG_ROOT,
            fg=_COLOR_AMBER,
            font=(self._font, 8),
            anchor="w",
            wraplength=self.WIDTH - 28,
            justify="left",
        )

        # Divider 2
        self._div2 = tk.Frame(body, bg=_BG_CARD_BORDER, height=1)
        self._div2.pack(fill="x", pady=(9, 7))

        # 5. Settings rows
        # Row 1: Refresh interval pills
        row_int = tk.Frame(body, bg=_BG_ROOT)
        row_int.pack(fill="x", pady=(0, 6))
        tk.Label(
            row_int,
            text="自动刷新",
            bg=_BG_ROOT,
            fg=_FG_SECONDARY,
            font=(self._font, 9),
        ).pack(side="left")

        pill_bar = tk.Frame(row_int, bg=_BG_ROOT)
        pill_bar.pack(side="right")
        self._interval_btns: dict[int, Any] = {}
        for sec, label in ((60, "1分"), (180, "3分"), (300, "5分"), (900, "15分")):
            lbl = tk.Label(
                pill_bar,
                text=label,
                bg=_BG_BTN,
                fg=_FG_SECONDARY,
                font=(self._font, 8),
                padx=6,
                pady=2,
                cursor="hand2",
            )
            lbl.pack(side="left", padx=(3, 0))
            lbl.bind("<Button-1>", lambda _e, s=sec: self._select_interval(s))
            self._interval_btns[sec] = lbl

        # Row 2: Launch at login
        row_launch = tk.Frame(body, bg=_BG_ROOT)
        row_launch.pack(fill="x", pady=(0, 6))
        tk.Label(
            row_launch,
            text="登录时自动启动",
            bg=_BG_ROOT,
            fg=_FG_SECONDARY,
            font=(self._font, 9),
        ).pack(side="left")
        self.launch_switch = _ToggleSwitch(
            row_launch, initial=False, on_toggle=self._handle_auto_start
        )
        self.launch_switch.canvas.pack(side="right")

        # Row 3: Keep awake
        row_awake = tk.Frame(body, bg=_BG_ROOT)
        row_awake.pack(fill="x")
        tk.Label(
            row_awake,
            text="过夜值守（防休眠·照常锁屏）",
            bg=_BG_ROOT,
            fg=_FG_SECONDARY,
            font=(self._font, 9),
        ).pack(side="left")
        self.awake_switch = _ToggleSwitch(
            row_awake, initial=False, on_toggle=self._handle_awake
        )
        self.awake_switch.canvas.pack(side="right")

        # Divider 3
        tk.Frame(body, bg=_BG_CARD_BORDER, height=1).pack(fill="x", pady=(8, 8))

        # 6. Footer bar
        footer = tk.Frame(body, bg=_BG_ROOT)
        footer.pack(fill="x")
        self._make_btn(
            footer, "会话续跑台", self._handle_open_web, primary=True, padx=10, pady=4
        ).pack(side="left")
        self._make_btn(
            footer, "检查续跑", self._trigger_watch_tick, padx=9, pady=4
        ).pack(side="left", padx=(6, 0))
        self._make_btn(
            footer, "退出", self._handle_quit, ghost=True, padx=7, pady=4
        ).pack(side="right")
        self._make_btn(
            footer, "更新", self._trigger_check_updates, ghost=True, padx=7, pady=4
        ).pack(side="right", padx=(0, 2))

    def _update_interval_pills(self, selected: int) -> None:
        self._current_interval = selected
        for sec, lbl in self._interval_btns.items():
            if sec == selected:
                lbl.config(bg=_BG_PRIMARY, fg="#ffffff")
            else:
                lbl.config(bg=_BG_BTN, fg=_FG_SECONDARY)

    def _select_interval(self, seconds: int) -> None:
        self._update_interval_pills(seconds)
        self._on_change_interval(seconds)
        self.show_banner(f"已将自动刷新间隔调整为 {seconds // 60} 分钟")

    def _handle_auto_start(self, enabled: bool) -> None:
        actual = self._on_toggle_auto_start(enabled)
        self.launch_switch.set_state(actual)

    def _handle_awake(self, enabled: bool) -> None:
        actual = self._on_toggle_awake(enabled)
        self.awake_switch.set_state(actual)

    def _handle_open_web(self) -> None:
        self.hide()
        threading.Thread(target=self._on_open_web, daemon=True).start()

    def _handle_quit(self) -> None:
        self._closed = True
        try:
            self.root.withdraw()
        except Exception:
            pass
        self._on_quit()

    def _run_async(
        self,
        fn: Callable[[], dict[str, Any]],
        busy_msg: str,
    ) -> None:
        self.show_banner(busy_msg)

        def _worker() -> None:
            try:
                snap = fn()
            except Exception as exc:
                snap = {"action_message": f"操作失败: {exc}"}
            self.schedule_apply(snap)

        threading.Thread(target=_worker, daemon=True).start()

    def _trigger_refresh(self) -> None:
        self._run_async(self._on_refresh, "正在刷新三池额度...")

    def _trigger_watch_tick(self) -> None:
        self._run_async(self._on_run_tick, "正在检查续跑托管...")

    def _trigger_run_watch(self, watch_id: str) -> None:
        self._run_async(lambda: self._on_run_watch_now(watch_id), "正在触发立即续跑...")

    def _trigger_pause_watch(self, watch_id: str) -> None:
        self._run_async(lambda: self._on_pause_watch(watch_id), "正在暂停托管...")

    def _trigger_check_updates(self) -> None:
        self.show_banner("正在检查 GitHub 新版本...")

        def _worker() -> None:
            try:
                msg = self._on_check_updates()
            except Exception as exc:
                msg = f"检查更新失败: {exc}"
            self.schedule_banner(msg)

        threading.Thread(target=_worker, daemon=True).start()

    def show_banner(self, message: str) -> None:
        if message:
            self.banner_lbl.config(text=message)
            if not self.banner_lbl.winfo_ismapped():
                self.banner_lbl.pack(fill="x", pady=(6, 0), before=self._div2)
        else:
            if self.banner_lbl.winfo_ismapped():
                self.banner_lbl.pack_forget()
        if self._visible:
            self._reposition()

    def schedule_banner(self, message: str) -> None:
        if not self._closed:
            try:
                self.root.after(0, self.show_banner, message)
            except Exception:
                pass

    def prompt_update_choice(self, current_ver: str, latest_ver: str) -> Optional[bool]:
        """Show a confirmation dialog on the Tk UI thread (True=update, False=open page, None=cancel)."""
        if self._closed:
            return None
        done = threading.Event()
        result: dict[str, Optional[bool]] = {"choice": None}

        def _ask() -> None:
            from tkinter import messagebox

            self._modal_open = True
            try:
                msg = (
                    f"发现新版本 v{latest_ver}（当前 v{current_ver}）。\n\n"
                    "是否立即下载、SHA256 校验并自动替换更新？\n"
                    "更新完成后将自动重启 TokenJuicer。\n\n"
                    "（点「否」打开 GitHub 发布页，点「取消」暂不更新）"
                )
                result["choice"] = messagebox.askyesnocancel(
                    "TokenJuicer 发现新版本",
                    msg,
                    parent=self.root,
                )
            except Exception:
                result["choice"] = False
            finally:
                self._modal_open = False
                done.set()

        try:
            self.root.after(0, _ask)
            done.wait(timeout=300.0)
        except Exception:
            return False
        return result["choice"]

    def apply_snapshot(self, snapshot: dict[str, Any]) -> None:
        tk = self._tk
        updated = snapshot.get("updated_at")
        if updated:
            self.updated_lbl.config(text=f"更新于 {updated}")

        pools = snapshot.get("pools") or []
        for idx, card in enumerate(self.cards):
            if idx < len(pools):
                card.apply(pools[idx])

        # Rebuild watches list
        for child in self.watches_frame.winfo_children():
            child.destroy()

        watches = snapshot.get("watches") or []
        if watches:
            for w in watches[:4]:
                row = tk.Frame(self.watches_frame, bg="#131c2e")
                row.pack(fill="x", pady=(0, 3))
                tk.Label(
                    row,
                    text=str(w.get("display_line") or ""),
                    bg="#131c2e",
                    fg=_FG_PRIMARY,
                    font=(self._font, 8),
                    anchor="w",
                ).pack(side="left", fill="x", expand=True)
                wid = str(w.get("watch_id") or "")
                if wid:
                    p_btn = tk.Label(
                        row,
                        text="暂停",
                        bg=_BG_BTN,
                        fg=_FG_SECONDARY,
                        font=(self._font, 7),
                        padx=5,
                        pady=1,
                        cursor="hand2",
                    )
                    p_btn.pack(side="right", padx=(3, 0))
                    p_btn.bind("<Button-1>", lambda _e, x=wid: self._trigger_pause_watch(x))

                    r_btn = tk.Label(
                        row,
                        text="续跑",
                        bg=_COLOR_OK_BG,
                        fg=_COLOR_GREEN,
                        font=(self._font, 7, "bold"),
                        padx=5,
                        pady=1,
                        cursor="hand2",
                    )
                    r_btn.pack(side="right")
                    r_btn.bind("<Button-1>", lambda _e, x=wid: self._trigger_run_watch(x))
        else:
            tk.Label(
                self.watches_frame,
                text="暂无托管续跑会话（点击下方打开会话续跑台）",
                bg="#131c2e",
                fg=_FG_MUTED,
                font=(self._font, 8),
                anchor="w",
            ).pack(anchor="w")

        if "refresh_interval" in snapshot:
            self._update_interval_pills(int(snapshot["refresh_interval"]))
        if "auto_start" in snapshot:
            self.launch_switch.set_state(bool(snapshot["auto_start"]))
        if "keep_awake" in snapshot:
            self.awake_switch.set_state(bool(snapshot["keep_awake"]))

        msg = snapshot.get("action_message")
        if msg is not None:
            self.show_banner(str(msg))
        elif self._visible:
            self._reposition()

    def schedule_apply(self, snapshot: dict[str, Any]) -> None:
        if not self._closed:
            try:
                self.root.after(0, self.apply_snapshot, snapshot)
            except Exception:
                pass

    def _reposition(self) -> None:
        self.root.update_idletasks()
        w = max(self.WIDTH, int(self.root.winfo_reqwidth()))
        h = max(320, int(self.root.winfo_reqheight()))
        _l, _t, right, bottom = _get_work_area(self.root)
        x = max(8, right - w - 12)
        y = max(8, bottom - h - 10)
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def show(self) -> None:
        if self._closed:
            return
        self._cancel_pending_hide()
        self._reposition()
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self._visible = True

    def hide(self) -> None:
        self._cancel_pending_hide()
        if self._visible:
            self._last_hidden_at = time.monotonic()
        self._visible = False
        try:
            self.root.withdraw()
        except Exception:
            pass

    def toggle(self) -> None:
        if self._visible:
            self.hide()
            return
        # Debounce: clicking the tray icon blurs & hides the popover right before WM_LBUTTONUP fires
        if (time.monotonic() - self._last_hidden_at) < 0.35:
            return
        self.show()

    def schedule_toggle(self) -> None:
        if not self._closed:
            try:
                self.root.after(0, self.toggle)
            except Exception:
                pass

    def schedule_quit(self) -> None:
        self._closed = True
        try:
            self.root.after(0, self.root.quit)
        except Exception:
            pass

    def _cancel_pending_hide(self) -> None:
        if self._hide_after_id is not None:
            try:
                self.root.after_cancel(self._hide_after_id)
            except Exception:
                pass
            self._hide_after_id = None

    def _on_focus_in(self, _event: Any) -> None:
        self._cancel_pending_hide()

    def _on_focus_out(self, _event: Any) -> None:
        if not self._visible or self._modal_open:
            return
        self._cancel_pending_hide()
        self._hide_after_id = self.root.after(140, self._check_focus_and_hide)

    def _check_focus_and_hide(self) -> None:
        self._hide_after_id = None
        if not self._visible:
            return
        try:
            if self.root.focus_displayof() is None:
                self.hide()
        except Exception:
            self.hide()

    def mainloop(self) -> None:
        self.root.mainloop()
        try:
            self.root.destroy()
        except Exception:
            pass
