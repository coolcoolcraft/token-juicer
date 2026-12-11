"""Modern Windows 11 Fluent Dark floating system-tray popover UI with warm tangerine accents."""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from typing import Any, Callable, Optional

from token_juicer.i18n import t

# Warm Obsidian & Tangerine palette (aligned with the orange-yellow TokenJuicer brand icon)
_BG_OUTER = "#2d3140"
_BG_ROOT = "#14151a"
_BG_CARD = "#1c1e26"
_BG_CARD_SUB = "#181a22"
_BG_CARD_BORDER = "#2a2d3a"
_BG_DIVIDER = "#232633"
_BG_TRACK = "#272a37"

_BG_BTN = "#232633"
_BG_BTN_HOVER = "#2e3244"
_BG_BTN_BORDER = "#333749"

_ACCENT = "#f59e0b"         # Warm tangerine-gold (橘黄色主色)
_ACCENT_HOVER = "#fbbf24"
_ACCENT_FG = "#14151a"

_FG_PRIMARY = "#f4f4f6"
_FG_SECONDARY = "#9ca3af"
_FG_MUTED = "#6b7280"

_COLOR_GREEN = "#22c55e"
_COLOR_AMBER = "#f59e0b"
_COLOR_RED = "#ef4444"

_PILL_NEUTRAL_BG = "#252836"
_PILL_OK_BG = "#142e23"
_PILL_WARN_BG = "#332611"
_PILL_ERR_BG = "#36181e"

_SOURCE_LABEL_KEYS: dict[str, str] = {
    "codex_rpc": "tray.src.codex_rpc",
    "codex_cli": "tray.src.codex_cli",
    "antigravity_local": "tray.src.antigravity_local",
    "antigravity_api": "tray.src.antigravity_api",
    "agy_cli": "tray.src.agy_cli",
    "local": "tray.src.local",
}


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


def _apply_windows_dwm_style(root: Any) -> None:
    """Apply Windows 11 native DWM rounded corners, dark frame, and subtle border."""
    if not sys.platform.startswith("win"):
        return
    try:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        if not hwnd:
            return
        dwmapi = ctypes.windll.dwmapi
        # DWMWA_USE_IMMERSIVE_DARK_MODE (20) = 1
        dark = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        # DWMWA_WINDOW_CORNER_PREFERENCE (33) = DWMWCP_ROUND (2)
        pref = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        # DWMWA_BORDER_COLOR (34) = #2d3140 in COLORREF (0x00BBGGRR)
        border = ctypes.c_uint32(0x0040312D)
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border), ctypes.sizeof(border))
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


def _draw_rounded_rect(
    canvas: Any,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    *,
    fill: str,
    outline: str = "",
    width: float = 1.0,
) -> int:
    """Draw a smooth rounded rectangle on a Tkinter Canvas."""
    r = max(0.0, min(float(radius), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(
        pts,
        smooth=True,
        splinesteps=24,
        fill=fill,
        outline=outline,
        width=width if outline else 0,
    )


class _RoundedCard:
    """Canvas-backed rounded card container with 1px hairline border and auto-sizing."""

    def __init__(
        self,
        parent: Any,
        *,
        bg: str = _BG_CARD,
        parent_bg: str = _BG_ROOT,
        border: str = _BG_CARD_BORDER,
        radius: int = 12,
        pad_x: int = 12,
        pad_y: int = 10,
    ) -> None:
        import tkinter as tk

        self._bg = bg
        self._border = border
        self._radius = radius
        self._pad_x = pad_x
        self._pad_y = pad_y
        self._w = 340
        self._h = 80

        self.canvas = tk.Canvas(
            parent,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            height=self._h,
        )
        self.frame = tk.Frame(self.canvas, bg=bg)
        self._win_id = self.canvas.create_window(
            pad_x,
            pad_y,
            window=self.frame,
            anchor="nw",
        )
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self.frame.bind("<Configure>", self._on_inner_resize)

    def _on_canvas_resize(self, event: Any) -> None:
        w = int(getattr(event, "width", 0) or 0)
        if w >= 60:
            self._w = w
            inner_w = max(40, w - self._pad_x * 2)
            self.canvas.itemconfigure(self._win_id, width=inner_w)
            self._redraw()

    def _on_inner_resize(self, event: Any) -> None:
        h = int(getattr(event, "height", 0) or 0)
        if h >= 10:
            total_h = h + self._pad_y * 2
            if total_h != self._h:
                self._h = total_h
                self.canvas.configure(height=total_h)
            self._redraw()

    def _redraw(self) -> None:
        c = self.canvas
        c.delete("card_bg")
        w, h = self._w, self._h
        if w < 10 or h < 10:
            return
        item = _draw_rounded_rect(
            c,
            1,
            1,
            w - 1,
            h - 1,
            self._radius,
            fill=self._bg,
            outline=self._border,
            width=1,
        )
        c.addtag_withtag("card_bg", item)
        c.tag_lower("card_bg")


class _RoundedBadge:
    """Compact rounded status/source pill rendered cleanly on a Tkinter Canvas."""

    def __init__(
        self,
        parent: Any,
        font_family: str,
        *,
        parent_bg: str = _BG_CARD,
        font_size: int = 8,
        bold: bool = False,
        height: int = 20,
        pad_x: int = 8,
    ) -> None:
        import tkinter as tk
        import tkinter.font as tkfont

        self._font = (font_family, font_size, "bold" if bold else "normal")
        self._tk_font = tkfont.Font(family=font_family, size=font_size, weight="bold" if bold else "normal")
        self._h = height
        self._pad_x = pad_x
        self._text = ""
        self._bg = _PILL_NEUTRAL_BG
        self._fg = _FG_SECONDARY
        self._w = 40

        self.canvas = tk.Canvas(
            parent,
            width=self._w,
            height=self._h,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
        )

    def configure_pill(self, text: str, bg: str, fg: str) -> None:
        self._text = text
        self._bg = bg
        self._fg = fg
        if not text:
            self._w = 1
            self.canvas.configure(width=1)
            self.canvas.delete("all")
            return
        tw = self._tk_font.measure(text)
        self._w = max(28, tw + self._pad_x * 2)
        self.canvas.configure(width=self._w)
        c = self.canvas
        c.delete("all")
        _draw_rounded_rect(c, 0, 0, self._w, self._h, self._h / 2.0, fill=self._bg)
        c.create_text(
            self._w / 2.0,
            self._h / 2.0,
            text=self._text,
            fill=self._fg,
            font=self._font,
            anchor="center",
        )


class _RoundedButton:
    """Smooth Canvas-backed rounded button with hover states."""

    def __init__(
        self,
        parent: Any,
        text: str,
        command: Callable[[], None],
        font_family: str,
        *,
        parent_bg: str = _BG_ROOT,
        variant: str = "secondary",  # "primary" | "secondary" | "ghost" | "ok"
        font_size: int = 9,
        height: int = 30,
        pad_x: int = 12,
        radius: int = 8,
    ) -> None:
        import tkinter as tk
        import tkinter.font as tkfont

        self._text = text
        self._command = command
        self._variant = variant
        self._parent_bg = parent_bg
        self._h = height
        self._pad_x = pad_x
        self._r = radius
        self._hovered = False

        bold = variant in ("primary", "ok")
        self._font = (font_family, font_size, "bold" if bold else "normal")
        self._tk_font = tkfont.Font(family=font_family, size=font_size, weight="bold" if bold else "normal")
        self._w = max(height + 8, self._tk_font.measure(text) + pad_x * 2)

        self.canvas = tk.Canvas(
            parent,
            width=self._w,
            height=self._h,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.canvas.bind("<Enter>", self._on_enter)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<Button-1>", self._on_click)
        self._draw()

    def _colors(self) -> tuple[str, str, str]:
        if self._variant == "primary":
            return (_ACCENT_HOVER if self._hovered else _ACCENT), "", _ACCENT_FG
        if self._variant == "ok":
            return ("#1b3f2f" if self._hovered else _PILL_OK_BG), "", _COLOR_GREEN
        if self._variant == "ghost":
            if self._hovered:
                return _BG_BTN, "", _FG_PRIMARY
            return self._parent_bg, "", _FG_SECONDARY
        return (_BG_BTN_HOVER if self._hovered else _BG_BTN), _BG_BTN_BORDER, _FG_PRIMARY

    def _draw(self) -> None:
        c = self.canvas
        c.delete("all")
        fill, outline, fg = self._colors()
        _draw_rounded_rect(
            c,
            1 if outline else 0,
            1 if outline else 0,
            self._w - (1 if outline else 0),
            self._h - (1 if outline else 0),
            self._r,
            fill=fill,
            outline=outline,
            width=1,
        )
        c.create_text(
            self._w / 2.0,
            self._h / 2.0,
            text=self._text,
            fill=fg,
            font=self._font,
            anchor="center",
        )

    def _on_enter(self, _e: Any) -> None:
        self._hovered = True
        self._draw()

    def _on_leave(self, _e: Any) -> None:
        self._hovered = False
        self._draw()

    def set_text(self, text: str) -> None:
        self._text = text
        self._w = max(self._h + 8, self._tk_font.measure(text) + self._pad_x * 2)
        self.canvas.configure(width=self._w)
        self._draw()

    def pack(self, **kwargs: Any) -> None:
        self.canvas.pack(**kwargs)

    def _on_click(self, _e: Any) -> None:
        self._command()


class _SegmentedControl:
    """Rounded segmented pill bar for option selection."""

    def __init__(
        self,
        parent: Any,
        options: list[tuple[Any, str]],
        font_family: str,
        *,
        on_select: Callable[[Any], None],
        initial: Any = 180,
        seg_w: int = 42,
    ) -> None:
        import tkinter as tk

        self._options = options
        self._on_select = on_select
        self._selected = initial
        self._hover_idx: Optional[int] = None
        self._font = (font_family, 8)
        self._font_bold = (font_family, 8, "bold")
        self._seg_w = seg_w
        self._h = 26
        self._w = self._seg_w * len(options) + 6

        self.canvas = tk.Canvas(
            parent,
            width=self._w,
            height=self._h,
            bg=_BG_ROOT,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<Button-1>", self._on_click)
        self._draw()

    def _index_at(self, x: int) -> Optional[int]:
        idx = (x - 3) // self._seg_w
        if 0 <= idx < len(self._options):
            return int(idx)
        return None

    def set_value(self, value: Any) -> None:
        self._selected = value
        self._draw()

    def set_options(self, options: list[tuple[Any, str]]) -> None:
        self._options = options
        self._w = self._seg_w * len(options) + 6
        self.canvas.configure(width=self._w)
        self._draw()

    def _draw(self) -> None:
        c = self.canvas
        c.delete("all")
        _draw_rounded_rect(
            c, 1, 1, self._w - 1, self._h - 1, 8, fill=_BG_CARD, outline=_BG_CARD_BORDER, width=1
        )
        for i, (val, label) in enumerate(self._options):
            x1 = 3 + i * self._seg_w
            x2 = x1 + self._seg_w
            is_sel = val == self._selected
            if is_sel:
                _draw_rounded_rect(c, x1, 3, x2, self._h - 3, 6, fill=_ACCENT)
                fg, font = _ACCENT_FG, self._font_bold
            elif self._hover_idx == i:
                _draw_rounded_rect(c, x1, 3, x2, self._h - 3, 6, fill=_BG_BTN)
                fg, font = _FG_PRIMARY, self._font
            else:
                fg, font = _FG_SECONDARY, self._font
            c.create_text(
                (x1 + x2) / 2.0,
                self._h / 2.0,
                text=label,
                fill=fg,
                font=font,
                anchor="center",
            )

    def _on_motion(self, event: Any) -> None:
        idx = self._index_at(int(getattr(event, "x", -1)))
        if idx != self._hover_idx:
            self._hover_idx = idx
            self._draw()

    def _on_leave(self, _event: Any) -> None:
        if self._hover_idx is not None:
            self._hover_idx = None
            self._draw()

    def _on_click(self, event: Any) -> None:
        idx = self._index_at(int(getattr(event, "x", -1)))
        if idx is not None:
            val = self._options[idx][0]
            self._selected = val
            self._draw()
            self._on_select(val)


class _ProgressBar:
    """Rounded capsule progress bar rendered on a Tkinter Canvas (HiDPI auto-resizing)."""

    def __init__(self, parent: Any, width: int = 316, height: int = 7) -> None:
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
        r = h / 2.0
        # Track
        c.create_oval(0, 0, h, h, fill=_BG_TRACK, outline="")
        c.create_oval(w - h, 0, w, h, fill=_BG_TRACK, outline="")
        c.create_rectangle(r, 0, w - r, h, fill=_BG_TRACK, outline="")
        # Fill
        clamped = max(0.0, min(1.0, float(self._fraction)))
        if clamped > 0.0:
            fw = max(h, int(round(w * clamped)))
            c.create_oval(0, 0, h, h, fill=self._color, outline="")
            c.create_oval(fw - h, 0, fw, h, fill=self._color, outline="")
            if fw > h:
                c.create_rectangle(r, 0, fw - r, h, fill=self._color, outline="")


class _ToggleSwitch:
    """Warm tangerine-accented pill toggle switch rendered on a Tkinter Canvas."""

    def __init__(
        self,
        parent: Any,
        initial: bool = False,
        on_toggle: Optional[Callable[[bool], None]] = None,
    ) -> None:
        import tkinter as tk

        self._state = bool(initial)
        self._on_toggle = on_toggle
        self._w = 36
        self._h = 20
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
        bg = _ACCENT if self._state else "#2e3242"
        r = h / 2.0
        c.create_oval(0, 0, h, h, fill=bg, outline="")
        c.create_oval(w - h, 0, w, h, fill=bg, outline="")
        c.create_rectangle(r, 0, w - r, h, fill=bg, outline="")
        pad = 3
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
    """Rounded quota pool card with clean typography and capsule progress meters."""

    def __init__(self, parent: Any, font_family: str) -> None:
        import tkinter as tk

        self.card = _RoundedCard(
            parent,
            bg=_BG_CARD,
            parent_bg=_BG_ROOT,
            border=_BG_CARD_BORDER,
            radius=12,
            pad_x=12,
            pad_y=10,
        )
        self.outer = self.card.canvas
        frame = self.card.frame

        # Header row: Title + Subtitle (left) | Source pill + Status pill (right)
        top = tk.Frame(frame, bg=_BG_CARD)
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
            fg=_FG_MUTED,
            font=(font_family, 8),
            anchor="w",
        )
        self.sub_lbl.pack(side="left", padx=(6, 0))

        right = tk.Frame(top, bg=_BG_CARD)
        right.pack(side="right")
        self.source_pill = _RoundedBadge(
            right, font_family, parent_bg=_BG_CARD, font_size=7, bold=False, height=19, pad_x=7
        )
        self.source_pill.canvas.pack(side="left", padx=(0, 5))
        self.status_pill = _RoundedBadge(
            right, font_family, parent_bg=_BG_CARD, font_size=7, bold=True, height=19, pad_x=7
        )
        self.status_pill.canvas.pack(side="left")

        # 5h row
        r5 = tk.Frame(frame, bg=_BG_CARD)
        r5.pack(fill="x", pady=(8, 3))
        self.five_lbl = tk.Label(
            r5,
            text=t("popover.label.win_5h", "zh"),
            bg=_BG_CARD,
            fg=_FG_SECONDARY,
            font=(font_family, 8),
        )
        self.five_lbl.pack(side="left")
        self.five_reset_lbl = tk.Label(
            r5,
            text=f"· {t('tray.not_started', 'zh')}",
            bg=_BG_CARD,
            fg=_FG_MUTED,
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
        self.five_pct_lbl.pack(side="right", padx=(0, 4))

        self.five_bar = _ProgressBar(frame, width=320, height=7)
        self.five_bar.canvas.pack(fill="x")

        # 7d row
        r7 = tk.Frame(frame, bg=_BG_CARD)
        r7.pack(fill="x", pady=(7, 3))
        self.week_lbl = tk.Label(
            r7,
            text=t("popover.label.win_7d", "zh"),
            bg=_BG_CARD,
            fg=_FG_SECONDARY,
            font=(font_family, 8),
        )
        self.week_lbl.pack(side="left")
        self.week_reset_lbl = tk.Label(
            r7,
            text=f"· {t('tray.not_started', 'zh')}",
            bg=_BG_CARD,
            fg=_FG_MUTED,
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
        self.week_pct_lbl.pack(side="right", padx=(0, 4))

        self.week_bar = _ProgressBar(frame, width=320, height=7)
        self.week_bar.canvas.pack(fill="x")

        # Compact token usage & payback summary line (shown only when data exists)
        self.usage_lbl = tk.Label(
            frame,
            text="",
            bg=_BG_CARD,
            fg=_FG_SECONDARY,
            font=(font_family, 8),
            anchor="w",
        )

    def apply(self, data: dict[str, Any], *, lang: str = "zh") -> None:
        self.five_lbl.config(text=t("popover.label.win_5h", lang))
        self.week_lbl.config(text=t("popover.label.win_7d", lang))
        self.title_lbl.config(text=str(data.get("title") or ""))
        self.sub_lbl.config(text=str(data.get("subtitle") or ""))

        is_local = bool(data.get("is_local_estimate"))
        raw_src = str(data.get("source_label") or "")
        if is_local:
            src_text = t("tray.src.local", lang)
        else:
            src_key = _SOURCE_LABEL_KEYS.get(raw_src)
            src_text = t(src_key, lang) if src_key else raw_src
        self.source_pill.configure_pill(
            src_text,
            _PILL_WARN_BG if is_local else _PILL_NEUTRAL_BG,
            _COLOR_AMBER if is_local else _FG_SECONDARY,
        )

        st_level = str(data.get("status_level") or "ok")
        if st_level == "stop":
            st_bg, st_fg = _PILL_ERR_BG, _COLOR_RED
        elif st_level == "warn":
            st_bg, st_fg = _PILL_WARN_BG, _COLOR_AMBER
        else:
            st_bg, st_fg = _PILL_OK_BG, _COLOR_GREEN
        self.status_pill.configure_pill(str(data.get("status_label") or ""), st_bg, st_fg)

        not_started = t("tray.not_started", lang)
        five_pct = data.get("five_pct")
        self.five_pct_lbl.config(
            text=f"{float(five_pct):.0f}%" if five_pct is not None else "--"
        )
        self.five_reset_lbl.config(text=f"· {data.get('five_reset') or not_started}")
        self.five_bar.set_value(
            (float(five_pct) / 100.0) if five_pct is not None else 0.0,
            _pct_color(float(five_pct) if five_pct is not None else None),
        )

        wk_pct = data.get("week_pct")
        self.week_pct_lbl.config(
            text=f"{float(wk_pct):.0f}%" if wk_pct is not None else "--"
        )
        self.week_reset_lbl.config(text=f"· {data.get('week_reset') or not_started}")
        self.week_bar.set_value(
            (float(wk_pct) / 100.0) if wk_pct is not None else 0.0,
            _pct_color(float(wk_pct) if wk_pct is not None else None),
        )

        usage_line = str(data.get("usage_line") or "").strip()
        if usage_line:
            paid_off = ("已回本" in usage_line) or ("Paid off" in usage_line)
            self.usage_lbl.config(
                text=usage_line,
                fg=_COLOR_AMBER if paid_off else _FG_SECONDARY,
            )
            if not self.usage_lbl.winfo_ismapped():
                self.usage_lbl.pack(fill="x", pady=(6, 0))
        elif self.usage_lbl.winfo_ismapped():
            self.usage_lbl.pack_forget()


class TrayPopover:
    """Floating Windows 11 dark popover panel with warm tangerine brand styling."""

    WIDTH = 376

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
        on_change_language: Optional[Callable[[str], dict[str, Any]]] = None,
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
        self._on_change_language = on_change_language
        self._on_check_updates = on_check_updates
        self._on_quit = on_quit

        self._font = "Microsoft YaHei UI" if sys.platform.startswith("win") else "Helvetica"
        self._visible = False
        self._closed = False
        self._modal_open = False
        self._dwm_applied = False
        self._hide_after_id: Optional[str] = None
        self._last_hidden_at: float = 0.0
        self._current_interval = 180
        self._lang = "zh"
        self._lang_setting = "auto"
        self._logo_photo: Any = None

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

    def _build_logo(self, parent: Any) -> Any:
        tk = self._tk
        try:
            from PIL import ImageTk
            from token_juicer.tray import _render_juice_icon

            pil_img = _render_juice_icon(avg_pct=85.0, size=28)
            self._logo_photo = ImageTk.PhotoImage(pil_img)
            return tk.Label(parent, image=self._logo_photo, bg=_BG_ROOT, bd=0, highlightthickness=0)
        except Exception:
            c = tk.Canvas(parent, width=28, height=28, bg=_BG_ROOT, highlightthickness=0, bd=0)
            _draw_rounded_rect(c, 1, 1, 27, 27, 7, fill=_ACCENT)
            c.create_line(15, 13, 19, 6, 22, 6, fill="#ffffff", width=1.8, capstyle="round")
            c.create_polygon(8, 9, 20, 9, 14, 17, outline="#ffffff", fill="#fde68a", width=1.6)
            c.create_line(14, 17, 14, 22, fill="#ffffff", width=1.8)
            c.create_line(10, 22, 18, 22, fill="#ffffff", width=1.8)
            return c

    def _build_ui(self) -> None:
        tk = self._tk
        lang = self._lang
        body = tk.Frame(self.root, bg=_BG_ROOT, padx=14, pady=13)
        body.pack(fill="both", expand=True, padx=1, pady=1)

        # 1. Header
        header = tk.Frame(body, bg=_BG_ROOT)
        header.pack(fill="x")
        self._build_logo(header).pack(side="left", padx=(0, 9))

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
            text=t("popover.syncing", lang),
            bg=_BG_ROOT,
            fg=_FG_MUTED,
            font=(self._font, 8),
            anchor="w",
        )
        self.updated_lbl.pack(anchor="w")

        self.refresh_btn = _RoundedButton(
            header,
            t("popover.btn.refresh", lang),
            self._trigger_refresh,
            self._font,
            parent_bg=_BG_ROOT,
            variant="secondary",
            font_size=8,
            height=26,
            pad_x=11,
            radius=7,
        )
        self.refresh_btn.canvas.pack(side="right", pady=(2, 0))

        # Divider 1
        tk.Frame(body, bg=_BG_DIVIDER, height=1).pack(fill="x", pady=(10, 10))

        # 2. Quota Pool Cards container (dynamically shows 1..3 visible pools)
        self.cards_container = tk.Frame(body, bg=_BG_ROOT)
        self.cards_container.pack(fill="x")
        self.cards: list[_PoolCard] = []
        for idx in range(3):
            card = _PoolCard(self.cards_container, self._font)
            card.outer.pack(fill="x", pady=(0, 8 if idx < 2 else 0))
            self.cards.append(card)

        # 3. Active Watches Card
        watch_card = _RoundedCard(
            body,
            bg=_BG_CARD_SUB,
            parent_bg=_BG_ROOT,
            border=_BG_CARD_BORDER,
            radius=12,
            pad_x=12,
            pad_y=9,
        )
        watch_card.canvas.pack(fill="x", pady=(9, 0))
        watch_box = watch_card.frame

        self.watch_title_lbl = tk.Label(
            watch_box,
            text=t("popover.label.watches", lang),
            bg=_BG_CARD_SUB,
            fg=_FG_PRIMARY,
            font=(self._font, 9, "bold"),
            anchor="w",
        )
        self.watch_title_lbl.pack(anchor="w", pady=(0, 4))

        self.watches_frame = tk.Frame(watch_box, bg=_BG_CARD_SUB)
        self.watches_frame.pack(fill="x")

        # 4. Action banner (optional status feedback)
        self.banner_lbl = tk.Label(
            body,
            text="",
            bg=_BG_ROOT,
            fg=_COLOR_AMBER,
            font=(self._font, 8),
            anchor="w",
            wraplength=self.WIDTH - 32,
            justify="left",
        )

        # Divider 2
        self._div2 = tk.Frame(body, bg=_BG_DIVIDER, height=1)
        self._div2.pack(fill="x", pady=(10, 9))

        # 5. Settings rows
        row_int = tk.Frame(body, bg=_BG_ROOT)
        row_int.pack(fill="x", pady=(0, 8))
        self.refresh_lbl = tk.Label(
            row_int,
            text=t("popover.label.auto_refresh", lang),
            bg=_BG_ROOT,
            fg=_FG_SECONDARY,
            font=(self._font, 9),
        )
        self.refresh_lbl.pack(side="left")

        self.interval_seg = _SegmentedControl(
            row_int,
            self._interval_options(lang),
            self._font,
            on_select=self._select_interval,
            initial=self._current_interval,
        )
        self.interval_seg.canvas.pack(side="right")

        row_lang = tk.Frame(body, bg=_BG_ROOT)
        row_lang.pack(fill="x", pady=(0, 8))
        self.lang_lbl = tk.Label(
            row_lang,
            text=t("popover.label.language", lang),
            bg=_BG_ROOT,
            fg=_FG_SECONDARY,
            font=(self._font, 9),
        )
        self.lang_lbl.pack(side="left")
        self.lang_seg = _SegmentedControl(
            row_lang,
            self._lang_options(lang),
            self._font,
            on_select=self._select_language,
            initial=self._lang_setting,
            seg_w=54,
        )
        self.lang_seg.canvas.pack(side="right")

        row_launch = tk.Frame(body, bg=_BG_ROOT)
        row_launch.pack(fill="x", pady=(0, 8))
        self.launch_lbl = tk.Label(
            row_launch,
            text=t("popover.label.auto_start", lang),
            bg=_BG_ROOT,
            fg=_FG_SECONDARY,
            font=(self._font, 9),
        )
        self.launch_lbl.pack(side="left")
        self.launch_switch = _ToggleSwitch(
            row_launch, initial=False, on_toggle=self._handle_auto_start
        )
        self.launch_switch.canvas.pack(side="right")

        row_awake = tk.Frame(body, bg=_BG_ROOT)
        row_awake.pack(fill="x")
        self.awake_lbl = tk.Label(
            row_awake,
            text=t("popover.label.keep_awake", lang),
            bg=_BG_ROOT,
            fg=_FG_SECONDARY,
            font=(self._font, 9),
        )
        self.awake_lbl.pack(side="left")
        self.awake_switch = _ToggleSwitch(
            row_awake, initial=False, on_toggle=self._handle_awake
        )
        self.awake_switch.canvas.pack(side="right")

        # Divider 3
        tk.Frame(body, bg=_BG_DIVIDER, height=1).pack(fill="x", pady=(10, 10))

        # 6. Footer action bar
        footer = tk.Frame(body, bg=_BG_ROOT)
        footer.pack(fill="x")

        self.open_web_btn = _RoundedButton(
            footer,
            t("popover.btn.open_web", lang),
            self._handle_open_web,
            self._font,
            parent_bg=_BG_ROOT,
            variant="primary",
            font_size=9,
            height=30,
            pad_x=13,
            radius=8,
        )
        self.open_web_btn.pack(side="left")

        self.check_resume_btn = _RoundedButton(
            footer,
            t("popover.btn.check_resume", lang),
            self._trigger_watch_tick,
            self._font,
            parent_bg=_BG_ROOT,
            variant="secondary",
            font_size=9,
            height=30,
            pad_x=11,
            radius=8,
        )
        self.check_resume_btn.pack(side="left", padx=(7, 0))

        self.quit_btn = _RoundedButton(
            footer,
            t("popover.btn.quit", lang),
            self._handle_quit,
            self._font,
            parent_bg=_BG_ROOT,
            variant="ghost",
            font_size=8,
            height=28,
            pad_x=9,
            radius=7,
        )
        self.quit_btn.pack(side="right")

        self.update_btn = _RoundedButton(
            footer,
            t("popover.btn.update", lang),
            self._trigger_check_updates,
            self._font,
            parent_bg=_BG_ROOT,
            variant="ghost",
            font_size=8,
            height=28,
            pad_x=9,
            radius=7,
        )
        self.update_btn.pack(side="right", padx=(0, 2))

    @staticmethod
    def _interval_options(lang: str) -> list[tuple[int, str]]:
        return [
            (60, t("popover.interval.1m", lang)),
            (180, t("popover.interval.3m", lang)),
            (300, t("popover.interval.5m", lang)),
            (900, t("popover.interval.15m", lang)),
        ]

    @staticmethod
    def _lang_options(lang: str) -> list[tuple[str, str]]:
        return [
            ("auto", t("popover.lang.auto", lang)),
            ("zh", t("popover.lang.zh", lang)),
            ("en", t("popover.lang.en", lang)),
        ]

    def _reapply_language(self, lang: str) -> None:
        self._lang = lang
        self.refresh_btn.set_text(t("popover.btn.refresh", lang))
        self.watch_title_lbl.config(text=t("popover.label.watches", lang))
        self.refresh_lbl.config(text=t("popover.label.auto_refresh", lang))
        self.interval_seg.set_options(self._interval_options(lang))
        self.lang_lbl.config(text=t("popover.label.language", lang))
        self.lang_seg.set_options(self._lang_options(lang))
        self.launch_lbl.config(text=t("popover.label.auto_start", lang))
        self.awake_lbl.config(text=t("popover.label.keep_awake", lang))
        self.open_web_btn.set_text(t("popover.btn.open_web", lang))
        self.check_resume_btn.set_text(t("popover.btn.check_resume", lang))
        self.update_btn.set_text(t("popover.btn.update", lang))
        self.quit_btn.set_text(t("popover.btn.quit", lang))

    def _select_interval(self, seconds: int) -> None:
        self._current_interval = seconds
        self._on_change_interval(seconds)
        self.show_banner(t("tray.msg.interval_changed", self._lang, mins=seconds // 60))

    def _select_language(self, lang_setting: str) -> None:
        self._lang_setting = str(lang_setting)
        if self._on_change_language:
            self._run_async(lambda: self._on_change_language(self._lang_setting), "")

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
        if busy_msg:
            self.show_banner(busy_msg)

        def _worker() -> None:
            try:
                snap = fn()
            except Exception as exc:
                snap = {"action_message": t("tray.msg.action_failed", self._lang, err=exc)}
            self.schedule_apply(snap)

        threading.Thread(target=_worker, daemon=True).start()

    def _trigger_refresh(self) -> None:
        self._run_async(self._on_refresh, t("tray.msg.refreshing", self._lang))

    def _trigger_watch_tick(self) -> None:
        self._run_async(self._on_run_tick, t("tray.msg.checking_watches", self._lang))

    def _trigger_run_watch(self, watch_id: str) -> None:
        self._run_async(
            lambda: self._on_run_watch_now(watch_id),
            t("tray.msg.running_watch", self._lang),
        )

    def _trigger_pause_watch(self, watch_id: str) -> None:
        self._run_async(
            lambda: self._on_pause_watch(watch_id),
            t("tray.msg.pausing_watch", self._lang),
        )

    def _trigger_check_updates(self) -> None:
        self.show_banner(t("tray.msg.checking_updates", self._lang))

        def _worker() -> None:
            try:
                msg = self._on_check_updates()
            except Exception as exc:
                msg = t("tray.msg.update_failed", self._lang, err=exc)
            self.schedule_banner(msg)

        threading.Thread(target=_worker, daemon=True).start()

    def show_banner(self, message: str) -> None:
        if message:
            self.banner_lbl.config(text=message)
            if not self.banner_lbl.winfo_ismapped():
                self.banner_lbl.pack(fill="x", pady=(7, 0), before=self._div2)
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
                msg = t(
                    "tray.update.dialog_body",
                    self._lang,
                    latest=latest_ver,
                    current=current_ver,
                )
                result["choice"] = messagebox.askyesnocancel(
                    t("tray.update.dialog_title", self._lang),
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
        eff_lang = str(snapshot.get("effective_language") or self._lang)
        if eff_lang != self._lang:
            self._reapply_language(eff_lang)
        if "language" in snapshot:
            self._lang_setting = str(snapshot["language"] or "auto")
            self.lang_seg.set_value(self._lang_setting)

        lang = self._lang
        updated = snapshot.get("updated_at")
        if updated:
            self.updated_lbl.config(text=t("popover.updated_at", lang, time=updated))

        pools = snapshot.get("pools") or []
        visible_count = min(len(pools), len(self.cards))
        for idx, card in enumerate(self.cards):
            if idx < visible_count:
                card.apply(pools[idx], lang=lang)
                card.outer.pack_forget()
                card.outer.pack(fill="x", pady=(0, 8 if idx < visible_count - 1 else 0))
            else:
                card.outer.pack_forget()

        # Rebuild watches list
        for child in self.watches_frame.winfo_children():
            child.destroy()

        watches = snapshot.get("watches") or []
        if watches:
            for w in watches[:4]:
                row = tk.Frame(self.watches_frame, bg=_BG_CARD_SUB)
                row.pack(fill="x", pady=(0, 4))
                tk.Label(
                    row,
                    text=str(w.get("display_line") or ""),
                    bg=_BG_CARD_SUB,
                    fg=_FG_PRIMARY,
                    font=(self._font, 8),
                    anchor="w",
                ).pack(side="left", fill="x", expand=True)
                wid = str(w.get("watch_id") or "")
                if wid:
                    _RoundedButton(
                        row,
                        t("popover.btn.pause", lang),
                        lambda x=wid: self._trigger_pause_watch(x),
                        self._font,
                        parent_bg=_BG_CARD_SUB,
                        variant="secondary",
                        font_size=7,
                        height=20,
                        pad_x=7,
                        radius=6,
                    ).pack(side="right", padx=(4, 0))
                    _RoundedButton(
                        row,
                        t("popover.btn.resume_now", lang),
                        lambda x=wid: self._trigger_run_watch(x),
                        self._font,
                        parent_bg=_BG_CARD_SUB,
                        variant="ok",
                        font_size=7,
                        height=20,
                        pad_x=7,
                        radius=6,
                    ).pack(side="right")
        else:
            tk.Label(
                self.watches_frame,
                text=t("popover.label.empty_watches", lang),
                bg=_BG_CARD_SUB,
                fg=_FG_MUTED,
                font=(self._font, 8),
                anchor="w",
            ).pack(anchor="w")

        if "refresh_interval" in snapshot:
            self._current_interval = int(snapshot["refresh_interval"])
            self.interval_seg.set_value(self._current_interval)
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
        h = max(360, int(self.root.winfo_reqheight()))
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
        if not self._dwm_applied:
            _apply_windows_dwm_style(self.root)
            self._dwm_applied = True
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
