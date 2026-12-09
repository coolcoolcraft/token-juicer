"""Windows (win32) platform adapter."""

from __future__ import annotations

import ctypes
import os
import subprocess
from pathlib import Path
from typing import Optional

from token_juicer.platform.base import PlatformAdapter

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


class WindowsPlatform(PlatformAdapter):
    name = "win32"

    def __init__(self) -> None:
        self._keep_awake_active = False

    def get_idle_seconds(self) -> Optional[float]:
        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return None
        try:
            lii = _LASTINPUTINFO()
            lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
            if not windll.user32.GetLastInputInfo(ctypes.byref(lii)):
                return None
            tick = windll.kernel32.GetTickCount()
            elapsed_ms = (tick - lii.dwTime) & 0xFFFFFFFF
            return elapsed_ms / 1000.0
        except (AttributeError, OSError):
            return None

    def notify(self, title: str, message: str) -> bool:
        safe_title = title.replace("'", "''")[:80]
        safe_msg = message.replace("'", "''")[:180]
        ps_script = (
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
            "ContentType = WindowsRuntime] | Out-Null; "
            "$template = [Windows.UI.Notifications.ToastTemplateType]::ToastText02; "
            "$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent($template); "
            "$nodes = $xml.GetElementsByTagName('text'); "
            f"$nodes.Item(0).AppendChild($xml.CreateTextNode('{safe_title}')) | Out-Null; "
            f"$nodes.Item(1).AppendChild($xml.CreateTextNode('{safe_msg}')) | Out-Null; "
            "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml); "
            "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('TokenJuicer').Show($toast)"
        )
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                capture_output=True,
                timeout=5,
                check=False,
            )
            return res.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def start_keep_awake(self) -> bool:
        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return False
        try:
            # Prevents system sleep while still allowing display turn-off and lock screen.
            prev = windll.kernel32.SetThreadExecutionState(
                ES_CONTINUOUS | ES_SYSTEM_REQUIRED
            )
            self._keep_awake_active = bool(prev)
            return self._keep_awake_active
        except (AttributeError, OSError):
            return False

    def stop_keep_awake(self) -> None:
        if not self._keep_awake_active:
            return
        windll = getattr(ctypes, "windll", None)
        self._keep_awake_active = False
        if windll is not None:
            try:
                windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
            except (AttributeError, OSError):
                pass

    def codex_binary_candidates(self) -> tuple[Path, ...]:
        home = Path.home()
        local_app = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        roaming_app = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
        return (
            roaming_app / "npm" / "codex.cmd",
            roaming_app / "npm" / "codex.exe",
            local_app / "Programs" / "Codex" / "resources" / "codex-cli" / "bin" / "codex.exe",
            local_app / "Programs" / "ChatGPT" / "resources" / "codex-cli" / "bin" / "codex.exe",
            home / ".local" / "bin" / "codex.exe",
        )

    def agy_binary_candidates(self) -> tuple[Path, ...]:
        home = Path.home()
        local_app = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        roaming_app = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
        return (
            local_app / "Programs" / "Antigravity" / "bin" / "agy.exe",
            local_app / "Programs" / "Antigravity" / "bin" / "agy.cmd",
            roaming_app / "npm" / "agy.cmd",
            home / ".local" / "bin" / "agy.exe",
        )

    def antigravity_app_storage_path(self) -> Path:
        roaming_app = Path(
            os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")
        )
        return roaming_app / "Antigravity" / "app_storage.json"

    def codex_desktop_running(self) -> bool:
        try:
            res = subprocess.run(
                ["tasklist", "/NH"],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        if res.returncode != 0:
            return False
        lowered = res.stdout.lower()
        return "chatgpt.exe" in lowered or "codex.exe" in lowered

    def render_service_config(
        self,
        project_dir: Path,
        uv_bin: str,
        interval_seconds: int = 120,
    ) -> tuple[str, Path, str]:
        minutes = max(1, interval_seconds // 60)
        xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>TokenJuicer periodic quota check and session auto-resume</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <Repetition>
        <Interval>PT{minutes}M</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
    </LogonTrigger>
  </Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <Hidden>true</Hidden>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{uv_bin}</Command>
      <Arguments>run juicer tick --respect-human</Arguments>
      <WorkingDirectory>{project_dir}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""
        target = Path.home() / ".token_juicer" / "tokenjuicer-task.xml"
        hint = f'schtasks /Create /TN "TokenJuicerAgent" /XML "{target}" /F'
        return xml, target, hint

    def _startup_command(self) -> str:
        import sys

        if getattr(sys, "frozen", False):
            return f'"{sys.executable}"'
        return f'"{sys.executable}" -m token_juicer.cli tray'

    def is_startup_enabled(self) -> bool:
        try:
            import winreg  # type: ignore[import-not-found]
        except ImportError:
            return False
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_READ,
            ) as key:
                val, _ = winreg.QueryValueEx(key, "TokenJuicer")
                return bool(val)
        except OSError:
            return False

    def set_startup_enabled(self, enabled: bool) -> bool:
        try:
            import winreg  # type: ignore[import-not-found]
        except ImportError:
            return False
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                if enabled:
                    winreg.SetValueEx(
                        key, "TokenJuicer", 0, winreg.REG_SZ, self._startup_command()
                    )
                    return True
                try:
                    winreg.DeleteValue(key, "TokenJuicer")
                except FileNotFoundError:
                    pass
                return False
        except OSError:
            return self.is_startup_enabled()
