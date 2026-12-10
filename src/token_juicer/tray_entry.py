"""Standalone GUI entry point for Windows TokenJuicer.exe (system tray + embedded Web)."""

from __future__ import annotations

from token_juicer.cli import configure_stdio_utf8, serve_web_server
from token_juicer.rpc_utils import acquire_windows_single_instance_mutex
from token_juicer.tray import run_tray
from token_juicer.tray_popover import _enable_windows_dpi_awareness


def main() -> None:
    configure_stdio_utf8()
    _enable_windows_dpi_awareness()
    if not acquire_windows_single_instance_mutex():
        return
    run_tray(
        port=8765,
        refresh_interval=180,
        keep_awake=False,
        dry_run=False,
        web_starter=lambda cfg, port, dry_run: serve_web_server(
            cfg, port=port, dry_run=dry_run, quiet=True
        ),
    )


if __name__ == "__main__":
    main()
