"""macOS (darwin) platform adapter."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Optional

from token_juicer.platform.base import PlatformAdapter


def _darwin_login_shell_which(cmd_name: str) -> Optional[Path]:
    """Resolve a CLI from the user's login shell PATH (for Finder/launchd GUI launches)."""
    import os

    shell = os.environ.get("SHELL") or "/bin/zsh"
    try:
        res = subprocess.run(
            [shell, "-lc", f"command -v {cmd_name}"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if res.returncode == 0:
            for line in reversed(res.stdout.splitlines()):
                p = Path(line.strip())
                if p.is_file():
                    return p
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def _darwin_mdfind_app_bundles(names: tuple[str, ...]) -> list[Path]:
    """Use Spotlight (mdfind) to locate .app bundles installed in non-standard folders."""
    found: list[Path] = []
    for name in names:
        try:
            res = subprocess.run(
                ["mdfind", f"kMDItemFSName == '{name}' && kMDItemContentType == 'com.apple.application-bundle'"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    p = Path(line.strip())
                    if p.is_dir():
                        found.append(p)
        except (OSError, subprocess.TimeoutExpired):
            pass
    return found


def _darwin_node_manager_bins(cmd_name: str) -> list[Path]:
    """Return candidate paths across Homebrew, Volta, Bun, pnpm, mise, asdf, and nvm."""
    home = Path.home()
    paths: list[Path] = [
        Path("/opt/homebrew/bin") / cmd_name,
        Path("/usr/local/bin") / cmd_name,
        home / ".local" / "bin" / cmd_name,
        home / ".volta" / "bin" / cmd_name,
        home / ".bun" / "bin" / cmd_name,
        home / "Library" / "pnpm" / cmd_name,
        home / ".local" / "share" / "pnpm" / cmd_name,
        home / ".asdf" / "shims" / cmd_name,
        home / ".local" / "share" / "mise" / "shims" / cmd_name,
    ]
    nvm_dir = home / ".nvm" / "versions" / "node"
    try:
        if nvm_dir.is_dir():
            for ver in sorted(nvm_dir.iterdir(), reverse=True):
                cand = ver / "bin" / cmd_name
                if cand.is_file():
                    paths.append(cand)
    except OSError:
        pass
    return paths


class DarwinPlatform(PlatformAdapter):
    name = "darwin"

    def __init__(self) -> None:
        self._caffeinate_proc: Optional[subprocess.Popen] = None
        self._dynamic_codex_cache: Optional[tuple[Path, ...]] = None
        self._dynamic_agy_cache: Optional[tuple[Path, ...]] = None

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
        import os

        home = Path.home()
        static = [
            Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"),
            home / "Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
            Path("/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex"),
            Path("/Applications/Codex.app/Contents/Resources/codex"),
            home / "Applications/Codex.app/Contents/Resources/codex-cli/bin/codex",
            home / "Applications/Codex.app/Contents/Resources/codex",
            *_darwin_node_manager_bins("codex"),
        ]
        # Skip slow login-shell / Spotlight probes if a fast static binary already exists
        if any(p.is_file() and os.access(p, os.X_OK) for p in static):
            return tuple(static)
        if self._dynamic_codex_cache is None:
            dyn: list[Path] = []
            sh_found = _darwin_login_shell_which("codex")
            if sh_found:
                dyn.append(sh_found)
            for app in _darwin_mdfind_app_bundles(("Codex.app", "ChatGPT.app")):
                for rel in ("Contents/Resources/codex-cli/bin/codex", "Contents/Resources/codex"):
                    cand = app / rel
                    if cand.is_file():
                        dyn.append(cand)
            self._dynamic_codex_cache = tuple(dyn)
        return tuple([*static, *self._dynamic_codex_cache])

    def agy_binary_candidates(self) -> tuple[Path, ...]:
        import os

        static = _darwin_node_manager_bins("agy")
        if any(p.is_file() and os.access(p, os.X_OK) for p in static):
            return tuple(static)
        if self._dynamic_agy_cache is None:
            sh_found = _darwin_login_shell_which("agy")
            self._dynamic_agy_cache = (sh_found,) if sh_found else ()
        return tuple([*static, *self._dynamic_agy_cache])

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
