"""Standalone GUI entry point for Windows TokenJuicer.exe (system tray + embedded Web)."""

from __future__ import annotations

from token_juicer.cli import web
from token_juicer.tray import run_tray


def main() -> None:
    run_tray(
        port=8765,
        refresh_interval=180,
        keep_awake=False,
        dry_run=False,
        web_starter=lambda _cfg, port, dry_run: web(port=port, dry_run=dry_run),
    )


if __name__ == "__main__":
    main()
