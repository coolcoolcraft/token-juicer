"""Linux platform adapter."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Optional

from token_juicer.platform.base import PlatformAdapter


class LinuxPlatform(PlatformAdapter):
    name = "linux"

    def __init__(self) -> None:
        self._inhibit_proc: Optional[subprocess.Popen] = None

    def get_idle_seconds(self) -> Optional[float]:
        try:
            proc = subprocess.run(
                ["xprintidle"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip().isdigit():
                return int(proc.stdout.strip()) / 1000.0
        except (OSError, subprocess.TimeoutExpired, ValueError):
            pass
        return None

    def notify(self, title: str, message: str) -> bool:
        try:
            res = subprocess.run(
                ["notify-send", title[:80], message[:180]],
                capture_output=True,
                timeout=3,
                check=False,
            )
            return res.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def start_keep_awake(self) -> bool:
        self.stop_keep_awake()
        try:
            self._inhibit_proc = subprocess.Popen(
                [
                    "systemd-inhibit",
                    "--what=idle:sleep",
                    "--who=TokenJuicer",
                    "--why=Overnight quota watch",
                    "sleep",
                    "infinity",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except OSError:
            self._inhibit_proc = None
            return False

    def stop_keep_awake(self) -> None:
        proc = self._inhibit_proc
        self._inhibit_proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                except OSError:
                    pass

    def codex_binary_candidates(self) -> tuple[Path, ...]:
        home = Path.home()
        return (
            home / ".local" / "bin" / "codex",
            Path("/usr/local/bin/codex"),
        )

    def agy_binary_candidates(self) -> tuple[Path, ...]:
        home = Path.home()
        return (
            home / ".local" / "bin" / "agy",
            Path("/usr/local/bin/agy"),
        )

    def antigravity_app_storage_path(self) -> Path:
        xdg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
        return xdg / "Antigravity" / "app_storage.json"

    def codex_desktop_running(self) -> bool:
        try:
            res = subprocess.run(
                ["pgrep", "-f", "codex"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return res.returncode == 0 and bool(res.stdout.strip())

    def render_service_config(
        self,
        project_dir: Path,
        uv_bin: str,
        interval_seconds: int = 120,
    ) -> tuple[str, Path, str]:
        unit = f"""[Unit]
Description=TokenJuicer periodic quota check and session auto-resume

[Service]
Type=oneshot
WorkingDirectory={project_dir}
ExecStart={uv_bin} run juicer tick --respect-human

# Pair with a systemd user timer:
# [Timer]
# OnBootSec=60s
# OnUnitActiveSec={interval_seconds}s
# [Install]
# WantedBy=timers.target
"""
        target = Path.home() / ".config" / "systemd" / "user" / "tokenjuicer.service"
        hint = "systemctl --user daemon-reload && systemctl --user enable --now tokenjuicer.timer"
        return unit, target, hint
