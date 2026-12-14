"""Modern Windows 11 Fluent Dark floating system-tray popover UI with warm tangerine accents."""

from __future__ import annotations

import sys
import threading
import time
from typing import Any, Callable, Optional

from token_juicer.i18n import t
from token_juicer.tray_theme import (
    _ACCENT,
    _ACCENT_FG,
    _ACCENT_HOVER,
    _BG_BTN,
    _BG_BTN_BORDER,
    _BG_BTN_HOVER,
    _BG_CARD,
    _BG_CARD_BORDER,
    _BG_CARD_SUB,
    _BG_DIVIDER,
    _BG_OUTER,
    _BG_ROOT,
    _BG_TRACK,
    _COLOR_AMBER,
    _COLOR_GREEN,
    _COLOR_RED,
    _FG_MUTED,
    _FG_PRIMARY,
    _FG_SECONDARY,
    _PILL_ERR_BG,
    _PILL_NEUTRAL_BG,
    _PILL_OK_BG,
    _PILL_WARN_BG,
    _SOURCE_LABEL_KEYS,
    _ProgressBar,
    _RoundedBadge,
    _RoundedButton,
    _RoundedCard,
    _SegmentedControl,
    _ToggleSwitch,
    _apply_windows_dwm_style,
    _draw_rounded_rect,
    _enable_windows_dpi_awareness,
    _get_work_area,
    _pct_color,
)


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

        # Meters container (hidden when pool is not detected / unprobed)
        self.meters_frame = tk.Frame(frame, bg=_BG_CARD)
        self.meters_frame.pack(fill="x")

        # 5h row
        r5 = tk.Frame(self.meters_frame, bg=_BG_CARD)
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

        self.five_bar = _ProgressBar(self.meters_frame, width=320, height=7)
        self.five_bar.canvas.pack(fill="x")

        # 7d row
        r7 = tk.Frame(self.meters_frame, bg=_BG_CARD)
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

        self.week_bar = _ProgressBar(self.meters_frame, width=320, height=7)
        self.week_bar.canvas.pack(fill="x")

        # Undetected placeholder hint (shown instead of fake 100% bars when unprobed)
        self.undetected_lbl = tk.Label(
            frame,
            text="",
            bg=_BG_CARD,
            fg=_FG_MUTED,
            font=(font_family, 8),
            anchor="w",
        )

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
            if self.source_pill.canvas.winfo_ismapped():
                self.source_pill.canvas.pack_forget()
            self.status_pill.configure_pill(
                str(data.get("status_label") or t("tray.status.undetected", lang)),
                _PILL_NEUTRAL_BG,
                _FG_MUTED,
            )
            if self.meters_frame.winfo_ismapped():
                self.meters_frame.pack_forget()
            self.undetected_lbl.config(text=t("popover.undetected_hint", lang))
            if not self.undetected_lbl.winfo_ismapped():
                self.undetected_lbl.pack(fill="x", pady=(6, 0))
        else:
            src_key = _SOURCE_LABEL_KEYS.get(raw_src)
            src_text = t(src_key, lang) if src_key else raw_src
            self.source_pill.configure_pill(src_text, _PILL_NEUTRAL_BG, _FG_SECONDARY)
            if not self.source_pill.canvas.winfo_ismapped():
                self.source_pill.canvas.pack(
                    side="left", padx=(0, 5), before=self.status_pill.canvas
                )

            st_level = str(data.get("status_level") or "ok")
            if st_level == "stop":
                st_bg, st_fg = _PILL_ERR_BG, _COLOR_RED
            elif st_level == "warn":
                st_bg, st_fg = _PILL_WARN_BG, _COLOR_AMBER
            elif st_level == "muted":
                st_bg, st_fg = _PILL_NEUTRAL_BG, _FG_MUTED
            else:
                st_bg, st_fg = _PILL_OK_BG, _COLOR_GREEN
            self.status_pill.configure_pill(str(data.get("status_label") or ""), st_bg, st_fg)

            if self.undetected_lbl.winfo_ismapped():
                self.undetected_lbl.pack_forget()
            if not self.meters_frame.winfo_ismapped():
                self.meters_frame.pack(fill="x")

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
        on_quick_watch: Optional[Callable[[], dict[str, Any]]] = None,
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
        self._on_quick_watch = on_quick_watch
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

        watch_hdr = tk.Frame(watch_box, bg=_BG_CARD_SUB)
        watch_hdr.pack(fill="x", pady=(0, 4))

        self.watch_title_lbl = tk.Label(
            watch_hdr,
            text=t("popover.label.watches", lang),
            bg=_BG_CARD_SUB,
            fg=_FG_PRIMARY,
            font=(self._font, 9, "bold"),
            anchor="w",
        )
        self.watch_title_lbl.pack(side="left")

        self.quick_watch_btn = _RoundedButton(
            watch_hdr,
            t("popover.btn.quick_watch", lang),
            self._trigger_quick_watch,
            self._font,
            parent_bg=_BG_CARD_SUB,
            variant="secondary",
            font_size=7,
            height=20,
            pad_x=8,
            radius=6,
        )
        self.quick_watch_btn.canvas.pack(side="right")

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
        self.quick_watch_btn.set_text(t("popover.btn.quick_watch", lang))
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

    def _trigger_quick_watch(self) -> None:
        if self._on_quick_watch is not None:
            self._run_async(self._on_quick_watch, t("tray.msg.quick_watching", self._lang))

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
