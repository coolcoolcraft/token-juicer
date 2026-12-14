"""Lightweight cross-platform system tray runner with macOS-aligned floating popover."""

from __future__ import annotations

import logging
import socket
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

import typer

from token_juicer.config import JuicerConfig
from token_juicer.engine import JuicerEngine
from token_juicer.i18n import normalize_language_setting, t
from token_juicer.models import PoolId, WatchStatus
from token_juicer.platform import PlatformAdapter, get_platform
from token_juicer.usage import (
    build_usage_report,
    format_compact_tokens,
    format_compact_usd,
)


def _format_tray_usage_line(
    pool_usage: Optional[dict[str, Any]],
    provider_usage: Optional[dict[str, Any]],
    *,
    lang: str = "zh",
) -> str:
    if not pool_usage:
        return ""
    w5 = pool_usage.get("window_5h") or {}
    w7 = pool_usage.get("window_7d") or {}
    t5 = int(w5.get("total_tokens") or 0)
    t7 = int(w7.get("total_tokens") or 0)
    parts: list[str] = []
    if t5 > 0:
        parts.append(
            f"5h {format_compact_tokens(t5)} ({format_compact_usd(float(w5.get('estimated_usd') or 0.0))})"
        )
    if t7 > 0:
        parts.append(
            f"7d {format_compact_tokens(t7)} ({format_compact_usd(float(w7.get('estimated_usd') or 0.0))})"
        )
    if provider_usage and provider_usage.get("payback_ratio") is not None:
        if provider_usage.get("is_paid_back"):
            parts.append(t("usage.paid_back_ratio", lang, ratio=float(provider_usage["payback_ratio"])))
        else:
            parts.append(t("usage.payback_pct", lang, pct=float(provider_usage.get("payback_pct") or 0.0)))
    return " · ".join(parts)


def _configure_tray_logger(home_dir: Path) -> logging.Logger:
    logger = logging.getLogger("token_juicer.tray")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    try:
        home_dir.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(home_dir / "tray.log", encoding="utf-8")
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        )
        logger.addHandler(handler)
    except OSError:
        pass
    return logger


def _fmt_countdown(seconds: Optional[int], five_hour: bool, *, lang: str = "zh") -> str:
    if seconds is None:
        return t("tray.not_started", lang)
    if seconds <= 0:
        return t("tray.resetting_soon", lang)
    if five_hour or seconds < 86400:
        h, rem = divmod(int(seconds), 3600)
        m = rem // 60
        return t("tray.reset_hm", lang, h=h, m=m)
    d, rem = divmod(int(seconds), 86400)
    h = rem // 3600
    return t("tray.reset_dh", lang, d=d, h=h)


_POOL_CARD_META: dict[PoolId, tuple[str, str]] = {
    PoolId.CODEX_5H: ("Codex", "OpenAI"),
    PoolId.ANTIGRAVITY_GEMINI: ("Antigravity Gemini", "Google"),
    PoolId.ANTIGRAVITY_3P: ("Antigravity Claude/GPT", "Google"),
}


def _pool_card_meta(
    pool_id: PoolId, config: Optional[JuicerConfig] = None
) -> tuple[str, str]:
    """Return (title, subtitle) for a pool, deriving from PoolSpec for new pools."""
    if pool_id in _POOL_CARD_META:
        return _POOL_CARD_META[pool_id]
    cfg = config or JuicerConfig()
    try:
        spec = cfg.get_pool_spec(pool_id)
    except Exception:
        spec = None
    if spec is not None:
        title = spec.display_name.split(" (")[0].strip() or (
            pool_id.value if hasattr(pool_id, "value") else str(pool_id)
        )
        subtitle = (spec.provider or "").strip().title()
        return (title, subtitle)
    pid_str = pool_id.value if hasattr(pool_id, "value") else str(pool_id)
    return (pid_str, "")

_WATCH_STATUS_KEYS: dict[str, str] = {
    "waiting_reset": "tray.watch.waiting_reset",
    "observing": "tray.watch.observing",
    "needs_attention": "tray.watch.needs_attention",
    "running": "tray.watch.running",
}


class TrayController:
    """Manages quota refresh, keep-awake toggle, popover state, and local Web dashboard."""

    def __init__(
        self,
        config: Optional[JuicerConfig] = None,
        engine: Optional[JuicerEngine] = None,
        platform: Optional[PlatformAdapter] = None,
        port: int = 8765,
        refresh_interval: int = 180,
        dry_run: bool = False,
        web_starter: Optional[Callable[[JuicerConfig, int, bool], None]] = None,
    ) -> None:
        self.config = config or JuicerConfig.load()
        self.engine = engine or JuicerEngine(self.config, dry_run=dry_run)
        self.platform = platform or get_platform()
        self.port = port
        self.refresh_interval = max(30, int(refresh_interval))
        self.dry_run = dry_run
        self._web_starter = web_starter
        self.keep_awake = False
        self._manual_keep_awake = False
        self._auto_keep_awake = False
        self.auto_start = self.platform.is_startup_enabled()
        self._web_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._logger = _configure_tray_logger(self.config.home_dir)
        lang = self.config.effective_language()
        self._pool_lines: list[str] = [t("tray.syncing", lang)]
        self._last_updated: Optional[str] = None
        self._last_avg_pct: Optional[float] = None
        self._last_snapshot: dict[str, Any] = {
            "updated_at": None,
            "pools": [],
            "watches": [],
            "refresh_interval": self.refresh_interval,
            "auto_start": self.auto_start,
            "keep_awake": self.keep_awake,
            "language": self.config.language,
            "effective_language": lang,
            "action_message": "",
        }

    @property
    def dashboard_url(self) -> str:
        # Use explicit 127.0.0.1 so Chrome on Windows never stalls on IPv6 ::1
        return f"http://127.0.0.1:{self.port}"

    def effective_language(self) -> str:
        return self.config.effective_language()

    def set_language(self, language: str) -> dict[str, Any]:
        norm = normalize_language_setting(language)
        with self._lock:
            self.config.language = norm
            self.config.save_language()
            lang = self.config.effective_language()
            return self._build_snapshot_locked(
                action_message=t("tray.msg.lang_changed", lang)
            )

    def _build_snapshot_locked(self, action_message: Optional[str] = None) -> dict[str, Any]:
        if (self.config.home_dir / "config.toml").is_file():
            try:
                fresh_cfg = JuicerConfig.load(self.config.home_dir)
                self.config.visible_pools = fresh_cfg.visible_pools
                self.config.codex_monthly_fee_usd = fresh_cfg.codex_monthly_fee_usd
                self.config.codex_billing_day = fresh_cfg.codex_billing_day
                self.config.antigravity_monthly_fee_usd = fresh_cfg.antigravity_monthly_fee_usd
                self.config.antigravity_billing_day = fresh_cfg.antigravity_billing_day
                self.config.language = fresh_cfg.language
                self.config.auto_keep_awake_while_watching = fresh_cfg.auto_keep_awake_while_watching
            except Exception:
                pass
        lang = self.config.effective_language()
        visible_set = set(self.config.effective_visible_pools())
        evals = [ev for ev in self.engine.evaluate_all_pools() if ev.pool_id in visible_set]
        pools = {p.pool_id: p for p in self.engine.db.list_pools()}
        usage_pools: dict[str, Any] = {}
        usage_providers: dict[str, Any] = {}
        try:
            usage_report = build_usage_report(
                self.engine.db, self.config, sync_logs=not self.dry_run
            )
            usage_pools = usage_report.get("pools") or {}
            usage_providers = usage_report.get("providers") or {}
        except Exception as exc:
            self._logger.debug("build_usage_report skipped: %s", exc)

        lines: list[str] = []
        pool_cards: list[dict[str, Any]] = []
        pcts: list[float] = []

        for ev in evals:
            p = pools.get(ev.pool_id)
            title, subtitle = _pool_card_meta(ev.pool_id, self.config)
            is_local = ev.probe_source == "local"
            eff_5h = 0.0 if ev.clamped_by_weekly else float(ev.window_remaining_pct)

            if is_local:
                st_label, st_level = t("tray.status.undetected", lang), "muted"
                lines.append(f"{title}: {st_label}")
            else:
                pcts.append(eff_5h)
                if ev.clamped_by_weekly:
                    st_label, st_level = t("tray.status.clamped", lang), "stop"
                elif eff_5h <= 0.0:
                    st_label, st_level = t("tray.status.exhausted", lang), "stop"
                elif eff_5h <= 25.0:
                    st_label, st_level = t("tray.status.low", lang), "warn"
                else:
                    st_label, st_level = t("tray.status.ok", lang), "ok"

                wk_str = (
                    f" / 7d:{ev.weekly_remaining_pct:.0f}%"
                    if ev.weekly_remaining_pct is not None
                    else ""
                )
                clamp = t("tray.tag.clamped", lang) if ev.clamped_by_weekly else ""
                lines.append(f"{title}: 5h {eff_5h:.0f}%{wk_str}{clamp}")

            p_usage = usage_pools.get(ev.pool_id.value)
            prov_key = p_usage.get("provider") if isinstance(p_usage, dict) else None
            usage_line = _format_tray_usage_line(
                p_usage,
                usage_providers.get(prov_key) if prov_key else None,
                lang=lang,
            )

            pool_cards.append(
                {
                    "pool_id": ev.pool_id.value,
                    "title": title,
                    "subtitle": subtitle,
                    "source_label": ev.probe_source,
                    "is_local_estimate": is_local,
                    "status_label": st_label,
                    "status_level": st_level,
                    "five_pct": None if is_local else eff_5h,
                    "five_reset": None if is_local else _fmt_countdown(ev.seconds_to_window_reset, five_hour=True, lang=lang),
                    "week_pct": None if is_local else ev.weekly_remaining_pct,
                    "week_reset": None if is_local else _fmt_countdown(ev.seconds_to_weekly_reset, five_hour=False, lang=lang),
                    "clamped": False if is_local else ev.clamped_by_weekly,
                    "usage_line": usage_line,
                }
            )

        active_watches: list[dict[str, Any]] = []
        has_auto_awake_watch = False
        for w in self.engine.db.list_watches(limit=20):
            if w.status in (WatchStatus.WAITING_RESET, WatchStatus.OBSERVING, WatchStatus.RUNNING):
                has_auto_awake_watch = True
            st_key = _WATCH_STATUS_KEYS.get(w.status.value)
            if not st_key:
                continue
            st_label_w = t(st_key, lang)
            short_title = (
                w.session_title[:18] + "…"
                if len(w.session_title) > 19
                else w.session_title
            )
            active_watches.append(
                {
                    "watch_id": w.watch_id,
                    "status": w.status.value,
                    "display_line": f"[{st_label_w}] {short_title}",
                }
            )

        if self.config.auto_keep_awake_while_watching and has_auto_awake_watch:
            if not self.keep_awake:
                if self.platform.start_keep_awake():
                    self.keep_awake = True
                    self._auto_keep_awake = True
        elif self._auto_keep_awake and not self._manual_keep_awake:
            self.platform.stop_keep_awake()
            self.keep_awake = False
            self._auto_keep_awake = False

        self._pool_lines = lines or [t("tray.no_pools", lang)]
        self._last_avg_pct = (sum(pcts) / len(pcts)) if pcts else None
        self._last_updated = datetime.now().strftime("%H:%M:%S")
        self._last_snapshot = {
            "updated_at": self._last_updated,
            "pools": pool_cards,
            "watches": active_watches,
            "refresh_interval": self.refresh_interval,
            "auto_start": self.auto_start,
            "keep_awake": self.keep_awake,
            "language": self.config.language,
            "effective_language": lang,
            "action_message": action_message if action_message is not None else "",
        }
        return dict(self._last_snapshot)

    def refresh_status(
        self,
        run_probes: bool = True,
        action_message: Optional[str] = None,
    ) -> list[str]:
        with self._lock:
            if run_probes and not self.dry_run:
                try:
                    self.engine.sync_probes()
                except Exception as exc:
                    self._logger.warning("sync_probes failed: %s", exc)
            self._build_snapshot_locked(action_message=action_message)
            return list(self._pool_lines)

    def get_popover_snapshot(self, action_message: Optional[str] = None) -> dict[str, Any]:
        with self._lock:
            snap = dict(self._last_snapshot)
            snap["refresh_interval"] = self.refresh_interval
            snap["auto_start"] = self.auto_start
            snap["keep_awake"] = self.keep_awake
            snap["language"] = self.config.language
            snap["effective_language"] = self.config.effective_language()
            if action_message is not None:
                snap["action_message"] = action_message
            return snap

    def avg_remaining_pct(self) -> Optional[float]:
        return self._last_avg_pct

    def pool_lines(self) -> list[str]:
        return list(self._pool_lines)

    def build_tooltip(self) -> str:
        lang = self.effective_language()
        status = " · ".join(self._pool_lines[:3])
        awake_tag = t("tray.tag.awake", lang) if self.keep_awake else ""
        return f"TokenJuicer{awake_tag}\n{status}"[:120]

    def set_refresh_interval(self, seconds: int) -> int:
        self.refresh_interval = max(30, int(seconds))
        return self.refresh_interval

    def toggle_keep_awake(self, enabled: Optional[bool] = None) -> bool:
        target = (not self.keep_awake) if enabled is None else enabled
        if target:
            ok = self.platform.start_keep_awake()
            self.keep_awake = ok
            self._manual_keep_awake = ok
            self._auto_keep_awake = False
        else:
            self.platform.stop_keep_awake()
            self.keep_awake = False
            self._manual_keep_awake = False
            self._auto_keep_awake = False
        return self.keep_awake

    def toggle_auto_start(self, enabled: Optional[bool] = None) -> bool:
        target = (not self.auto_start) if enabled is None else enabled
        self.auto_start = self.platform.set_startup_enabled(target)
        return self.auto_start

    def run_watch_tick(self, watch_id: Optional[str] = None) -> list[dict]:
        with self._lock:
            actions = self.engine.check_watches(force_watch_id=watch_id)
            lang = self.config.effective_language()
            self._build_snapshot_locked(
                action_message=t("tray.msg.tick_done", lang, count=len(actions))
            )
            return actions

    def pause_watch(self, watch_id: str) -> dict[str, Any]:
        with self._lock:
            lang = self.config.effective_language()
            w = self.engine.db.get_watch(watch_id)
            if w is not None:
                w.status = WatchStatus.PAUSED
                w.updated_at = datetime.now().astimezone()
                self.engine.db.update_watch(w)
                msg = t("tray.msg.paused", lang, title=w.session_title[:20])
            else:
                msg = t("tray.msg.watch_not_found", lang)
            return self._build_snapshot_locked(action_message=msg)

    def quick_watch_latest(self, product: Optional[str] = None) -> dict[str, Any]:
        with self._lock:
            lang = self.config.effective_language()
            watch = self.engine.quick_watch_latest_session(product=product)
            if watch is not None:
                title = (
                    watch.session_title[:20] + "…"
                    if len(watch.session_title) > 20
                    else watch.session_title
                )
                msg = t("tray.msg.quick_watch_ok", lang, title=title)
            else:
                msg = t("tray.msg.quick_watch_empty", lang)
            return self._build_snapshot_locked(action_message=msg)

    def check_updates(self, force: bool = True) -> dict:
        from token_juicer.updater import check_for_updates

        return check_for_updates(force=force)

    def apply_update(self, tag: Optional[str] = None) -> dict:
        from token_juicer.updater import apply_update

        return apply_update(tag=tag)

    def _is_port_open(self) -> bool:
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=0.25):
                return True
        except OSError:
            return False

    def _run_web_with_retry(self) -> None:
        assert self._web_starter is not None
        if self._is_port_open():
            self._logger.info(
                "Port %d is already serving; reusing existing local web server",
                self.port,
            )
            return
        for attempt in range(1, 4):
            if self._stop_event.is_set():
                return
            try:
                self._logger.info(
                    "Starting embedded web server on port %d (attempt %d)",
                    self.port,
                    attempt,
                )
                self._web_starter(self.config, self.port, self.dry_run)
                return
            except Exception:
                if self._is_port_open():
                    self._logger.info(
                        "Port %d became active externally; reusing existing web server",
                        self.port,
                    )
                    return
                self._logger.exception(
                    "Embedded web server crashed on attempt %d", attempt
                )
                if self._stop_event.wait(min(5.0, 1.5 * attempt)):
                    return

    def ensure_web_server(self) -> None:
        if self._web_thread is not None and self._web_thread.is_alive():
            return
        if self._web_starter is None:
            return
        self._web_thread = threading.Thread(
            target=self._run_web_with_retry,
            name="tj-web",
            daemon=True,
        )
        self._web_thread.start()

    def wait_for_web_ready(self, timeout: float = 4.0) -> bool:
        """Wait briefly until loopback TCP port is accepting connections."""
        deadline = time.monotonic() + max(0.2, timeout)
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.25):
                    return True
            except OSError:
                if self._stop_event.is_set():
                    return False
                time.sleep(0.12)
        return False

    def open_dashboard(self) -> None:
        self.ensure_web_server()
        if self._web_starter is not None:
            self.wait_for_web_ready(timeout=4.0)
        typer.launch(self.dashboard_url)

    def shutdown(self) -> None:
        self._stop_event.set()
        if self.keep_awake:
            self.platform.stop_keep_awake()
            self.keep_awake = False
        self._manual_keep_awake = False
        self._auto_keep_awake = False


def _render_juice_icon(avg_pct: Optional[float] = None, size: int = 64):
    """Render a crisp antialiased orange-yellow (橘黄色) tray/app icon via 4x supersampling."""
    from PIL import Image, ImageDraw

    scale = 4
    s = max(64, int(size) * scale)
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))

    # 1. Warm tangerine-gold vertical gradient rounded-square badge
    pad = int(round(s * 0.05))
    radius = int(round(s * 0.24))
    grad = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grad)
    top_rgb = (255, 184, 51)     # #ffb833 warm golden-amber top
    mid_rgb = (249, 132, 22)     # #f98416 vivid tangerine mid
    bot_rgb = (234, 88, 12)      # #ea580c rich orange bottom
    span = max(1, (s - 2 * pad))
    for y in range(pad, s - pad):
        t = (y - pad) / span
        if t < 0.55:
            u = t / 0.55
            r = int(round(top_rgb[0] + (mid_rgb[0] - top_rgb[0]) * u))
            g = int(round(top_rgb[1] + (mid_rgb[1] - top_rgb[1]) * u))
            b = int(round(top_rgb[2] + (mid_rgb[2] - top_rgb[2]) * u))
        else:
            u = (t - 0.55) / 0.45
            r = int(round(mid_rgb[0] + (bot_rgb[0] - mid_rgb[0]) * u))
            g = int(round(mid_rgb[1] + (bot_rgb[1] - mid_rgb[1]) * u))
            b = int(round(mid_rgb[2] + (bot_rgb[2] - mid_rgb[2]) * u))
        gdraw.line([(pad, y), (s - pad, y)], fill=(r, g, b, 255))

    mask = Image.new("L", (s, s), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.rounded_rectangle(
        [pad, pad, s - pad, s - pad],
        radius=radius,
        fill=255,
    )
    img.paste(grad, (0, 0), mask)

    draw = ImageDraw.Draw(img)
    # Subtle warm rim highlight
    draw.rounded_rectangle(
        [pad + scale, pad + scale, s - pad - scale, s - pad - scale],
        radius=max(4, radius - scale),
        outline=(255, 236, 179, 95),
        width=max(2, int(round(s * 0.015))),
    )

    # 2. Crisp white cocktail/juice glass emblem centered on the orange-yellow badge
    fg = (255, 255, 255, 255)
    liquid_fill = (255, 237, 179, 235)  # warm luminous citrus cream inside the glass
    sw = max(4, int(round(s * 0.068)))

    cx = int(round(s * 0.49))
    rim_y = int(round(s * 0.30))
    apex_y = int(round(s * 0.62))
    half_rim = int(round(s * 0.26))
    base_y = int(round(s * 0.80))
    base_half = int(round(s * 0.145))

    # Straw (drawn behind bowl rim)
    straw_x0 = cx + int(round(s * 0.03))
    straw_y0 = int(round(s * 0.45))
    straw_x1 = cx + int(round(s * 0.16))
    straw_y1 = int(round(s * 0.19))
    straw_x2 = cx + int(round(s * 0.26))
    draw.line(
        [(straw_x0, straw_y0), (straw_x1, straw_y1), (straw_x2, straw_y1)],
        fill=fg,
        width=max(3, int(round(sw * 0.85))),
        joint="curve",
    )

    # Dynamic liquid fill level inside the glass triangle
    frac = 0.72 if avg_pct is None else max(0.0, min(1.0, float(avg_pct) / 100.0))
    fill_frac = 0.42 + 0.44 * frac
    liq_y = int(round(apex_y - (apex_y - rim_y) * fill_frac))
    half_liq = max(4, int(round(half_rim * fill_frac)) - int(round(sw * 0.55)))
    draw.polygon(
        [(cx - half_liq, liq_y), (cx + half_liq, liq_y), (cx, apex_y - int(round(sw * 0.45)))],
        fill=liquid_fill,
    )

    # Glass bowl crisp outline (closed V + rim with rounded line joins)
    bowl_pts = [
        (cx - half_rim, rim_y),
        (cx + half_rim, rim_y),
        (cx, apex_y),
        (cx - half_rim, rim_y),
    ]
    draw.line(bowl_pts, fill=fg, width=sw, joint="curve")
    # Stem & base
    draw.line([(cx, apex_y), (cx, base_y)], fill=fg, width=sw)
    draw.line([(cx - base_half, base_y), (cx + base_half, base_y)], fill=fg, width=sw)
    # Round caps on base ends
    cap_r = sw // 2
    for bx in (cx - base_half, cx + base_half):
        draw.ellipse([bx - cap_r, base_y - cap_r, bx + cap_r, base_y + cap_r], fill=fg)

    # 3. Low-quota coral-red indicator dot (keeps brand icon orange-yellow)
    if avg_pct is not None and avg_pct <= 20.0:
        dot_r = int(round(s * 0.115))
        ring_r = int(round(s * 0.145))
        dx = s - pad - ring_r + int(round(s * 0.02))
        dy = pad + ring_r - int(round(s * 0.02))
        draw.ellipse([dx - ring_r, dy - ring_r, dx + ring_r, dy + ring_r], fill=(20, 21, 26, 255))
        draw.ellipse([dx - dot_r, dy - dot_r, dx + dot_r, dy + dot_r], fill=(239, 68, 68, 255))

    resample = getattr(Image, "Resampling", Image).LANCZOS
    return img.resize((int(size), int(size)), resample)


def run_tray(
    port: int = 8765,
    refresh_interval: int = 180,
    keep_awake: bool = False,
    dry_run: bool = False,
    web_starter: Optional[Callable[[JuicerConfig, int, bool], None]] = None,
) -> None:
    try:
        import pystray
    except ImportError as exc:
        raise RuntimeError(
            "未安装托盘可选依赖，请先执行：`uv sync --extra tray`"
        ) from exc

    controller = TrayController(
        port=port,
        refresh_interval=refresh_interval,
        dry_run=dry_run,
        web_starter=web_starter,
    )
    controller.ensure_web_server()
    if keep_awake:
        controller.toggle_keep_awake(True)
    # Load cached local state immediately so the tray icon appears without blocking
    controller.refresh_status(run_probes=False)

    icon_holder: dict[str, pystray.Icon] = {}
    popover_holder: dict[str, Any] = {}

    def _notify(title: str, message: str) -> None:
        ic = icon_holder.get("icon")
        try:
            if ic is not None:
                ic.notify(message, title)
                return
        except Exception:
            pass
        controller.platform.notify(title, message)

    def _notify_watch_actions(actions: list[dict]) -> None:
        lang = controller.effective_language()
        for act in actions:
            kind = act.get("action")
            wid = act.get("watch_id", "")
            if kind == "watch_completed":
                _notify(
                    t("tray.notify.watch_completed_title", lang),
                    t("tray.notify.watch_completed_body", lang, wid=wid),
                )
            elif kind == "watch_failed":
                _notify(
                    t("tray.notify.watch_failed_title", lang),
                    t("tray.notify.watch_failed_body", lang, wid=wid),
                )
            elif kind == "watch_rate_limited":
                _notify(
                    t("tray.notify.watch_limited_title", lang),
                    t("tray.notify.watch_limited_body", lang, wid=wid),
                )

    def _build_menu(has_popover: bool) -> pystray.Menu:
        lang = controller.effective_language()
        status_items = [
            pystray.MenuItem(line, None, enabled=False)
            for line in controller.pool_lines()
        ]
        def _async(fn: Callable[[], Any]) -> Callable[[Any, Any], None]:
            return lambda _icon, _item: threading.Thread(target=fn, daemon=True).start()

        primary_item = (
            pystray.MenuItem(
                t("tray.menu.show_panel", lang),
                lambda _icon, _item: popover_holder["popover"].schedule_toggle(),
                default=True,
            )
            if has_popover
            else pystray.MenuItem(
                t("tray.menu.open_web", lang),
                _async(controller.open_dashboard),
                default=True,
            )
        )
        items: list[Any] = [
            *status_items,
            pystray.Menu.SEPARATOR,
            primary_item,
        ]
        if has_popover:
            items.append(
                pystray.MenuItem(
                    t("tray.menu.open_web", lang),
                    _async(controller.open_dashboard),
                )
            )
        items.extend(
            [
                pystray.MenuItem(t("tray.menu.refresh", lang), _async(_on_refresh)),
                pystray.MenuItem(t("tray.menu.quick_watch", lang), _async(_on_quick_watch)),
                pystray.MenuItem(t("tray.menu.watch_tick", lang), _async(_on_watch_tick)),
                pystray.MenuItem(
                    t("tray.menu.keep_awake", lang),
                    _async(_on_toggle_awake),
                    checked=lambda _item: controller.keep_awake,
                ),
                pystray.MenuItem(
                    t("tray.menu.auto_start", lang),
                    _async(_on_toggle_auto_start),
                    checked=lambda _item: controller.auto_start,
                ),
                pystray.MenuItem(t("tray.menu.check_updates", lang), _async(lambda: _on_check_updates(None, None))),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(t("tray.menu.quit", lang), _on_quit),
            ]
        )
        return pystray.Menu(*items)

    ui_lock = threading.Lock()

    def _sync_icon_ui() -> None:
        with ui_lock:
            ic = icon_holder.get("icon")
            has_pop = "popover" in popover_holder
            if ic is not None:
                try:
                    ic.icon = _render_juice_icon(controller.avg_remaining_pct())
                    ic.title = controller.build_tooltip()
                    ic.menu = _build_menu(has_pop)
                    ic.update_menu()
                except Exception as exc:
                    controller._logger.warning("Failed to sync tray icon: %s", exc)
            pop = popover_holder.get("popover")
            if pop is not None:
                pop.schedule_apply(controller.get_popover_snapshot())

    def _on_refresh(_icon=None, _item=None) -> dict[str, Any]:
        lang = controller.effective_language()
        controller.refresh_status(
            run_probes=not dry_run,
            action_message=t("tray.msg.refreshed", lang),
        )
        _sync_icon_ui()
        return controller.get_popover_snapshot()

    def _on_watch_tick(_icon=None, _item=None) -> dict[str, Any]:
        actions = controller.run_watch_tick()
        _notify_watch_actions(actions)
        _sync_icon_ui()
        return controller.get_popover_snapshot()

    def _on_quick_watch(_icon=None, _item=None) -> dict[str, Any]:
        snap = controller.quick_watch_latest()
        _sync_icon_ui()
        return snap

    def _on_run_watch_now(watch_id: str) -> dict[str, Any]:
        actions = controller.run_watch_tick(watch_id=watch_id)
        _notify_watch_actions(actions)
        _sync_icon_ui()
        return controller.get_popover_snapshot()

    def _on_pause_watch(watch_id: str) -> dict[str, Any]:
        snap = controller.pause_watch(watch_id)
        _sync_icon_ui()
        return snap

    def _on_change_language(val: str) -> dict[str, Any]:
        snap = controller.set_language(val)
        _sync_icon_ui()
        return snap

    def _on_toggle_awake(_icon=None, _item=None) -> None:
        controller.toggle_keep_awake()
        _sync_icon_ui()

    def _on_toggle_auto_start(_icon=None, _item=None) -> None:
        controller.toggle_auto_start()
        _sync_icon_ui()

    def _prompt_update_confirm(current_ver: str, latest_ver: str) -> Optional[bool]:
        pop = popover_holder.get("popover")
        if pop is not None:
            return pop.prompt_update_choice(current_ver, latest_ver)
        if sys.platform.startswith("win"):
            try:
                import ctypes

                lang = controller.effective_language()
                body = t("tray.update.dialog_body", lang, latest=latest_ver, current=current_ver)
                title = t("tray.update.dialog_title", lang)
                # MB_YESNOCANCEL (0x3) | MB_ICONINFORMATION (0x40) | MB_TOPMOST (0x40000)
                res = ctypes.windll.user32.MessageBoxW(
                    0, body, title, 0x00040043
                )
                if res == 6:  # IDYES
                    return True
                if res == 7:  # IDNO
                    return False
                return None
            except Exception:
                pass
        return False

    def _on_check_updates_msg() -> str:
        lang = controller.effective_language()
        info = controller.check_updates(force=True)
        if info.get("has_update"):
            cur_v = str(info.get("current_version") or "")
            lat_v = str(info.get("latest_version") or "")
            lat_tag = str(info.get("latest_tag") or f"v{lat_v}")
            pop = popover_holder.get("popover")
            choice = _prompt_update_confirm(cur_v, lat_v)
            if choice is True:
                if pop is not None:
                    pop.schedule_banner(t("tray.msg.downloading_update", lang, ver=lat_v))
                res = controller.apply_update(tag=lat_tag)
                if res.get("ok"):
                    msg = str(res.get("message") or t("tray.msg.replacing_update", lang, ver=lat_v))
                    _notify(t("tray.notify.updating_title", lang), msg)
                    threading.Timer(0.6, _on_quit).start()
                    return msg
                err = str(res.get("error") or "GitHub Releases")
                return t("tray.msg.update_failed", lang, err=err)
            if choice is False:
                typer.launch(info["release_url"])
                return t("tray.msg.opened_release", lang, ver=lat_v)
            return t("tray.msg.update_cancelled", lang, ver=lat_v)
        if info.get("error"):
            return t("tray.msg.check_update_failed", lang)
        return t("tray.msg.up_to_date", lang, ver=info["current_version"])

    def _on_check_updates(_icon, _item) -> None:
        msg = _on_check_updates_msg()
        _notify("TokenJuicer", msg)

    def _on_quit(icon=None, _item=None) -> None:
        controller.shutdown()
        ic = icon or icon_holder.get("icon")
        if ic is not None:
            try:
                ic.stop()
            except Exception:
                pass
        pop = popover_holder.get("popover")
        if pop is not None:
            pop.schedule_quit()

    def _bg_loop() -> None:
        # Run initial live probe shortly after startup without blocking icon creation
        if not dry_run and not controller._stop_event.wait(0.8):
            try:
                controller.refresh_status(run_probes=True)
                _sync_icon_ui()
            except Exception as exc:
                controller._logger.warning("Initial live probe failed: %s", exc)
        while not controller._stop_event.wait(max(30, controller.refresh_interval)):
            try:
                controller.refresh_status(run_probes=not dry_run)
                actions = controller.run_watch_tick()
                _notify_watch_actions(actions)
            except Exception as exc:
                controller._logger.warning("Background refresh failed: %s", exc)
            _sync_icon_ui()

    threading.Thread(target=_bg_loop, name="tj-tray-refresh", daemon=True).start()

    # Try to initialize the macOS-aligned floating popover on the main thread
    popover = None
    try:
        from token_juicer.tray_popover import TrayPopover

        popover = TrayPopover(
            on_refresh=lambda: _on_refresh(),
            on_open_web=controller.open_dashboard,
            on_run_tick=lambda: _on_watch_tick(),
            on_quick_watch=lambda: _on_quick_watch(),
            on_run_watch_now=_on_run_watch_now,
            on_pause_watch=_on_pause_watch,
            on_toggle_awake=lambda val: (controller.toggle_keep_awake(val), _sync_icon_ui())[0],
            on_toggle_auto_start=lambda val: (controller.toggle_auto_start(val), _sync_icon_ui())[0],
            on_change_interval=lambda sec: controller.set_refresh_interval(sec),
            on_change_language=_on_change_language,
            on_check_updates=_on_check_updates_msg,
            on_quit=lambda: _on_quit(),
        )
        popover.apply_snapshot(controller.get_popover_snapshot())
        popover_holder["popover"] = popover
    except Exception as exc:
        controller._logger.warning("Floating popover unavailable, falling back to menu: %s", exc)

    tray_icon = pystray.Icon(
        "TokenJuicer",
        _render_juice_icon(controller.avg_remaining_pct()),
        controller.build_tooltip(),
        menu=_build_menu(popover is not None),
    )
    icon_holder["icon"] = tray_icon

    if popover is not None:
        # Run pystray in background thread while Tk owns the main UI thread
        threading.Thread(target=tray_icon.run, name="tj-pystray", daemon=True).start()
        popover.mainloop()
    else:
        tray_icon.run()
