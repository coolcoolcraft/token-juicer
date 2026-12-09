"""Lightweight cross-platform system tray runner (primary desktop shell for Windows)."""

from __future__ import annotations

import threading
from typing import Callable, Optional

import typer

from token_juicer.config import JuicerConfig
from token_juicer.engine import JuicerEngine
from token_juicer.platform import PlatformAdapter, get_platform


class TrayController:
    """Manages quota refresh, keep-awake toggle, and local Web dashboard for the tray UI."""

    def __init__(
        self,
        config: Optional[JuicerConfig] = None,
        engine: Optional[JuicerEngine] = None,
        platform: Optional[PlatformAdapter] = None,
        port: int = 8765,
        dry_run: bool = False,
        web_starter: Optional[Callable[[JuicerConfig, int, bool], None]] = None,
    ) -> None:
        self.config = config or JuicerConfig.load()
        self.engine = engine or JuicerEngine(self.config, dry_run=dry_run)
        self.platform = platform or get_platform()
        self.port = port
        self.dry_run = dry_run
        self._web_starter = web_starter
        self.keep_awake = False
        self.auto_start = self.platform.is_startup_enabled()
        self._web_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._pool_lines: list[str] = ["正在同步水位..."]

    @property
    def dashboard_url(self) -> str:
        return f"http://localhost:{self.port}"

    def refresh_status(self, run_probes: bool = True) -> list[str]:
        with self._lock:
            if run_probes and not self.dry_run:
                self.engine.sync_probes()
            evals = self.engine.evaluate_all_pools()
            pools = {p.pool_id: p for p in self.engine.db.list_pools()}
            lines: list[str] = []
            for ev in evals:
                p = pools.get(ev.pool_id)
                label = p.display_name.split(" (")[0] if p else ev.pool_id.value
                wk = (
                    f" / 7d:{ev.weekly_remaining_pct:.0f}%"
                    if ev.weekly_remaining_pct is not None
                    else ""
                )
                clamp = " [周钳位]" if ev.clamped_by_weekly else ""
                lines.append(f"{label}: 5h {ev.window_remaining_pct:.0f}%{wk}{clamp}")
            self._pool_lines = lines or ["暂无已配置的算力池"]
            return list(self._pool_lines)

    def pool_lines(self) -> list[str]:
        return list(self._pool_lines)

    def build_tooltip(self) -> str:
        status = " · ".join(self._pool_lines[:3])
        awake_tag = " [过夜值守中]" if self.keep_awake else ""
        return f"TokenJuicer{awake_tag}\n{status}"[:120]

    def toggle_keep_awake(self, enabled: Optional[bool] = None) -> bool:
        target = (not self.keep_awake) if enabled is None else enabled
        if target:
            ok = self.platform.start_keep_awake()
            self.keep_awake = ok
        else:
            self.platform.stop_keep_awake()
            self.keep_awake = False
        return self.keep_awake

    def toggle_auto_start(self, enabled: Optional[bool] = None) -> bool:
        target = (not self.auto_start) if enabled is None else enabled
        self.auto_start = self.platform.set_startup_enabled(target)
        return self.auto_start

    def run_watch_tick(self) -> list[dict]:
        with self._lock:
            return self.engine.check_watches()

    def check_updates(self, force: bool = True) -> dict:
        from token_juicer.updater import check_for_updates

        return check_for_updates(force=force)

    def ensure_web_server(self) -> None:
        if self._web_thread is not None and self._web_thread.is_alive():
            return
        if self._web_starter is None:
            return
        self._web_thread = threading.Thread(
            target=self._web_starter,
            args=(self.config, self.port, self.dry_run),
            name="tj-web",
            daemon=True,
        )
        self._web_thread.start()

    def open_dashboard(self) -> None:
        self.ensure_web_server()
        typer.launch(self.dashboard_url)

    def shutdown(self) -> None:
        self._stop_event.set()
        if self.keep_awake:
            self.platform.stop_keep_awake()
            self.keep_awake = False


def _render_juice_icon():
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    fg = (255, 255, 255, 255)
    accent = (255, 168, 38, 255)
    draw.line([(34, 28), (46, 8), (54, 8)], fill=fg, width=4)
    draw.polygon([(12, 18), (50, 18), (31, 40)], outline=fg, width=4)
    draw.polygon([(20, 26), (42, 26), (31, 38)], fill=accent)
    draw.line([(31, 40), (31, 56)], fill=fg, width=4)
    draw.line([(20, 56), (42, 56)], fill=fg, width=4)
    return img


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
        dry_run=dry_run,
        web_starter=web_starter,
    )
    controller.ensure_web_server()
    if keep_awake:
        controller.toggle_keep_awake(True)
    controller.refresh_status(run_probes=not dry_run)

    icon_holder: dict[str, pystray.Icon] = {}

    def _build_menu() -> pystray.Menu:
        status_items = [
            pystray.MenuItem(line, None, enabled=False)
            for line in controller.pool_lines()
        ]
        return pystray.Menu(
            *status_items,
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "打开会话续跑台 (Web)",
                lambda _icon, _item: controller.open_dashboard(),
                default=True,
            ),
            pystray.MenuItem("立即刷新水位", _on_refresh),
            pystray.MenuItem("立即检查续跑", _on_watch_tick),
            pystray.MenuItem(
                "过夜值守（防休眠·照常锁屏）",
                _on_toggle_awake,
                checked=lambda _item: controller.keep_awake,
            ),
            pystray.MenuItem(
                "开机自启",
                _on_toggle_auto_start,
                checked=lambda _item: controller.auto_start,
            ),
            pystray.MenuItem("检查更新", _on_check_updates),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", _on_quit),
        )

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
        for act in actions:
            kind = act.get("action")
            wid = act.get("watch_id", "")
            if kind == "watch_completed":
                _notify("TokenJuicer · 续跑完成", f"托管会话 {wid} 已自动续跑完成")
            elif kind == "watch_failed":
                _notify("TokenJuicer · 续跑失败", f"托管会话 {wid} 续跑失败，请打开控制台查看")
            elif kind == "watch_rate_limited":
                _notify("TokenJuicer · 再次限流", f"托管会话 {wid} 触发限流，已等待下次重置")

    def _sync_icon_ui() -> None:
        ic = icon_holder.get("icon")
        if ic is not None:
            ic.title = controller.build_tooltip()
            ic.menu = _build_menu()
            ic.update_menu()

    def _on_refresh(_icon, _item) -> None:
        controller.refresh_status(run_probes=not dry_run)
        _sync_icon_ui()

    def _on_watch_tick(_icon, _item) -> None:
        actions = controller.run_watch_tick()
        _notify_watch_actions(actions)
        controller.refresh_status(run_probes=False)
        _sync_icon_ui()

    def _on_toggle_awake(_icon, _item) -> None:
        controller.toggle_keep_awake()
        _sync_icon_ui()

    def _on_toggle_auto_start(_icon, _item) -> None:
        controller.toggle_auto_start()
        _sync_icon_ui()

    def _on_check_updates(_icon, _item) -> None:
        info = controller.check_updates(force=True)
        if info.get("has_update"):
            _notify(
                "TokenJuicer 发现新版本",
                f"最新版本 v{info['latest_version']}（当前 v{info['current_version']}），正在打开发布页",
            )
            typer.launch(info["release_url"])
        elif info.get("error"):
            _notify("TokenJuicer", "检查更新失败，请稍后重试")
        else:
            _notify("TokenJuicer", f"当前已是最新版本 (v{info['current_version']})")

    def _on_quit(icon, _item) -> None:
        controller.shutdown()
        icon.stop()

    def _bg_loop() -> None:
        while not controller._stop_event.wait(max(30, refresh_interval)):
            try:
                controller.refresh_status(run_probes=not dry_run)
                actions = controller.run_watch_tick()
                _notify_watch_actions(actions)
            except Exception:
                pass
            _sync_icon_ui()

    threading.Thread(target=_bg_loop, name="tj-tray-refresh", daemon=True).start()

    tray_icon = pystray.Icon(
        "TokenJuicer",
        _render_juice_icon(),
        controller.build_tooltip(),
        menu=_build_menu(),
    )
    icon_holder["icon"] = tray_icon
    tray_icon.run()
