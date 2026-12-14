"""Fluent Dark theme palette, DPI/DWM helpers, and Canvas drawing primitives for TrayPopover."""

from __future__ import annotations

import ctypes
import sys
from typing import Any, Callable, Optional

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
