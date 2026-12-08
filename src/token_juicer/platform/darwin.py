"""macOS (darwin) platform adapter."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Optional

from token_juicer.platform.base import PlatformAdapter


class DarwinPlatform(PlatformAdapter):
    name = "darwin"

    def __init__(self) -> None:
        self._caffeinate_proc: Optional[subprocess.Popen] = None

    def get_idle_seconds(self) -> Optional[float]:
        try:
            proc = subprocess.run(
                ["ioreg", "-c", "IOHIDSystem"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            match = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', proc.stdout)
            if not match:
                return None
            return int(match.group(1)) / 1_000_000_000.0
        except (subprocess.TimeoutExpired, OSError, ValueError):
            return None

    def notify(self, title: str, message: str) -> bool:
        safe_title = title.replace('"', "'")[:80]
        safe_msg = message.replace('"', "'")[:180]
        try:
            res = subprocess.run(
                [
                    "osascript",
                    "-e",
                    f'display notification "{safe_msg}" with title "{safe_title}"',
                ],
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
            # -i: prevent idle sleep, -s: prevent system sleep on AC; display may still sleep/lock.
            self._caffeinate_proc = subprocess.Popen(
                ["/usr/bin/caffeinate", "-i", "-s"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except OSError:
            self._caffeinate_proc = None
            return False

    def stop_keep_awake(self) -> None:
        proc = self._caffeinate_proc
        self._caffeinate_proc = None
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
            Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"),
            home / "Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
            Path("/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex"),
            Path("/Applications/Codex.app/Contents/Resources/codex"),
            home / "Applications/Codex.app/Contents/Resources/codex-cli/bin/codex",
            home / "Applications/Codex.app/Contents/Resources/codex",
        )

    def agy_binary_candidates(self) -> tuple[Path, ...]:
        home = Path.home()
        return (
            Path("/opt/homebrew/bin/agy"),
            Path("/usr/local/bin/agy"),
            home / ".local/bin/agy",
        )

    def antigravity_app_storage_path(self) -> Path:
        return Path.home() / "Library" / "Application Support" / "Antigravity" / "app_storage.json"

    def codex_desktop_running(self) -> bool:
        try:
            res = subprocess.run(
                ["pgrep", "-f", "ChatGPT.app/Contents/MacOS/ChatGPT"],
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
        home_dir = str(Path.home())
        env_path = f"/opt/homebrew/bin:/usr/local/bin:{home_dir}/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.tokenjuicer.agent</string>
  <key>WorkingDirectory</key>
  <string>{project_dir}</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>{env_path}</string>
    <key>HOME</key>
    <string>{home_dir}</string>
  </dict>
  <key>ProgramArguments</key>
  <array>
    <string>{uv_bin}</string>
    <string>run</string>
    <string>juicer</string>
    <string>tick</string>
    <string>--respect-human</string>
  </array>
  <key>StartInterval</key>
  <integer>{interval_seconds}</integer>
  <key>StandardOutPath</key>
  <string>/tmp/tokenjuicer.out.log</string>
  <key>StandardErrorPath</key>
  <string>/tmp/tokenjuicer.err.log</string>
</dict>
</plist>
"""
        target = Path.home() / "Library" / "LaunchAgents" / "com.tokenjuicer.agent.plist"
        hint = f"launchctl load -w {target}"
        return plist, target, hint
