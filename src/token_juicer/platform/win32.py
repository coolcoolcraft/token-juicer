"""Windows (win32) platform adapter."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

from token_juicer.platform.base import PlatformAdapter
from token_juicer.rpc_utils import subprocess_creationflags

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def discover_windows_apps_codex(
    windows_apps_dir: Optional[Path] = None,
    allow_powershell: bool = True,
) -> list[Path]:
    """Discover `codex.exe` bundled inside Microsoft Store Appx (`OpenAI.Codex_*`)."""
    found: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            found.append(p)

    program_files = os.environ.get("ProgramFiles") or r"C:\Program Files"
    apps_root = windows_apps_dir or (Path(program_files) / "WindowsApps")

    # 1. Direct glob scan (works when WindowsApps is traversable; sorted newest version first)
    try:
        if apps_root.is_dir():
            matches = sorted(
                apps_root.glob("OpenAI.Codex_*"),
                key=lambda p: p.name,
                reverse=True,
            )
            for pkg_dir in matches:
                for rel in (
                    Path("app") / "resources" / "codex.exe",
                    Path("app") / "resources" / "codex-cli" / "bin" / "codex.exe",
                    Path("resources") / "codex.exe",
                ):
                    cand = pkg_dir / rel
                    if cand.is_file():
                        _add(cand)
    except OSError:
        # WindowsApps directory often denies ListDirectory to non-elevated users
        pass

    # 2. PowerShell Get-AppxPackage fallback (reads Appx InstallLocation without listing WindowsApps)
    if not found and allow_powershell and sys.platform.startswith("win"):
        run_kwargs: dict = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": 4,
            "check": False,
        }
        flags = subprocess_creationflags()
        if flags:
            run_kwargs["creationflags"] = flags
        try:
            res = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    "(Get-AppxPackage 'OpenAI.Codex*' | Sort-Object Version -Descending | Select-Object -ExpandProperty InstallLocation)",
                ],
                **run_kwargs,
            )
            if res.returncode == 0:
                for raw_line in res.stdout.splitlines():
                    loc = raw_line.strip()
                    if not loc:
                        continue
                    pkg_dir = Path(loc)
                    for rel in (
                        Path("app") / "resources" / "codex.exe",
                        Path("app") / "resources" / "codex-cli" / "bin" / "codex.exe",
                        Path("resources") / "codex.exe",
                    ):
                        cand = pkg_dir / rel
                        if cand.is_file():
                            _add(cand)
        except (OSError, subprocess.TimeoutExpired):
            pass

    return found


def discover_windows_registry_install_dirs(keywords: tuple[str, ...]) -> list[Path]:
    """Scan Windows Uninstall registry keys to find custom install directories (e.g., D:\\...)."""
    if not sys.platform.startswith("win"):
        return []
    try:
        import winreg  # type: ignore[import-not-found]
    except ImportError:
        return []

    found: list[Path] = []
    seen: set[str] = set()
    hives = (
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    for hive, subkey in hives:
        try:
            with winreg.OpenKey(hive, subkey) as root:
                count = winreg.QueryInfoKey(root)[0]
                for idx in range(count):
                    try:
                        name = winreg.EnumKey(root, idx)
                        with winreg.OpenKey(root, name) as item:
                            display = ""
                            try:
                                display = str(winreg.QueryValueEx(item, "DisplayName")[0] or "")
                            except OSError:
                                pass
                            hay = f"{name} {display}".lower()
                            if not any(k in hay for k in keywords):
                                continue
                            for val_name in ("InstallLocation", "DisplayIcon"):
                                try:
                                    raw = str(winreg.QueryValueEx(item, val_name)[0] or "").strip().strip('"')
                                    if not raw:
                                        continue
                                    if val_name == "DisplayIcon" and "," in raw:
                                        raw = raw.split(",", 1)[0].strip().strip('"')
                                    p = Path(raw)
                                    target_dir = p.parent if p.is_file() else p
                                    key = str(target_dir).lower()
                                    if target_dir.is_dir() and key not in seen:
                                        seen.add(key)
                                        found.append(target_dir)
                                except OSError:
                                    continue
                    except OSError:
                        continue
        except OSError:
            continue
    return found


def _windows_registry_path_entries() -> list[Path]:
    """Read live User + Machine PATH from Windows registry (catches post-launch PATH edits)."""
    if not sys.platform.startswith("win"):
        return []
    try:
        import winreg  # type: ignore[import-not-found]
    except ImportError:
        return []
    dirs: list[Path] = []
    seen: set[str] = set()
    sources = (
        (winreg.HKEY_CURRENT_USER, r"Environment"),
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
    )
    for hive, subkey in sources:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                raw, _ = winreg.QueryValueEx(key, "Path")
                for part in str(raw or "").split(";"):
                    expanded = os.path.expandvars(part.strip().strip('"'))
                    if not expanded:
                        continue
                    low = expanded.lower()
                    if low not in seen:
                        seen.add(low)
                        dirs.append(Path(expanded))
        except OSError:
            continue
    return dirs


def _windows_pkg_manager_candidates(cmd_name: str) -> list[Path]:
    """Return candidate paths across npm, Scoop, Chocolatey, Volta, pnpm, Bun, and nvm."""
    home = Path.home()
    local_app = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
    roaming_app = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
    prog_data = Path(os.environ.get("ProgramData") or r"C:\ProgramData")
    cands: list[Path] = []
    for base in (
        roaming_app / "npm",
        home / "scoop" / "shims",
        prog_data / "chocolatey" / "bin",
        local_app / "Volta" / "bin",
        local_app / "pnpm",
        home / ".bun" / "bin",
        home / ".local" / "bin",
    ):
        cands.append(base / f"{cmd_name}.exe")
        cands.append(base / f"{cmd_name}.cmd")
    nvm_root = roaming_app / "nvm"
    try:
        if nvm_root.is_dir():
            for ver in sorted(nvm_root.iterdir(), reverse=True):
                if ver.is_dir():
                    cands.append(ver / f"{cmd_name}.exe")
                    cands.append(ver / f"{cmd_name}.cmd")
    except OSError:
        pass
    for reg_dir in _windows_registry_path_entries():
        cands.append(reg_dir / f"{cmd_name}.exe")
        cands.append(reg_dir / f"{cmd_name}.cmd")
    return cands


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


class WindowsPlatform(PlatformAdapter):
    name = "win32"

    def __init__(self) -> None:
        self._keep_awake_active = False
        self._appx_codex_cache: Optional[tuple[Path, ...]] = None
        self._reg_codex_cache: Optional[tuple[Path, ...]] = None
        self._reg_agy_cache: Optional[tuple[Path, ...]] = None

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
        run_kwargs: dict = {
            "capture_output": True,
            "timeout": 5,
            "check": False,
        }
        flags = subprocess_creationflags()
        if flags:
            run_kwargs["creationflags"] = flags
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                **run_kwargs,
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
        prog_files = Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
        fast: list[Path] = [
            *_windows_pkg_manager_candidates("codex"),
            local_app / "Programs" / "Codex" / "resources" / "codex.exe",
            local_app / "Programs" / "Codex" / "resources" / "codex-cli" / "bin" / "codex.exe",
            local_app / "Programs" / "ChatGPT" / "resources" / "codex.exe",
            local_app / "Programs" / "ChatGPT" / "resources" / "codex-cli" / "bin" / "codex.exe",
            prog_files / "Codex" / "resources" / "codex.exe",
            prog_files / "ChatGPT" / "resources" / "codex-cli" / "bin" / "codex.exe",
        ]
        # Skip PowerShell Appx / Uninstall registry scans if a fast candidate already exists
        if any(p.is_file() for p in fast):
            return tuple(fast)
        if self._appx_codex_cache is None:
            self._appx_codex_cache = tuple(discover_windows_apps_codex())
        if self._reg_codex_cache is None:
            reg_bins: list[Path] = []
            for d in discover_windows_registry_install_dirs(("codex", "chatgpt")):
                for rel in (
                    Path("codex.exe"),
                    Path("resources") / "codex.exe",
                    Path("app") / "resources" / "codex.exe",
                    Path("resources") / "codex-cli" / "bin" / "codex.exe",
                ):
                    reg_bins.append(d / rel)
            self._reg_codex_cache = tuple(reg_bins)
        return (
            *fast,
            *self._appx_codex_cache,
            *self._reg_codex_cache,
        )

    def agy_binary_candidates(self) -> tuple[Path, ...]:
        home = Path.home()
        local_app = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        prog_files = Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
        fast: list[Path] = [
            local_app / "Programs" / "Antigravity" / "bin" / "agy.exe",
            local_app / "Programs" / "Antigravity" / "bin" / "agy.cmd",
            local_app / "Programs" / "Antigravity IDE" / "bin" / "agy.exe",
            local_app / "Programs" / "Antigravity IDE" / "bin" / "agy.cmd",
            prog_files / "Antigravity" / "bin" / "agy.exe",
            prog_files / "Antigravity IDE" / "bin" / "agy.exe",
            *_windows_pkg_manager_candidates("agy"),
        ]
        if any(p.is_file() for p in fast):
            return tuple(fast)
        if self._reg_agy_cache is None:
            reg_bins: list[Path] = []
            for d in discover_windows_registry_install_dirs(("antigravity", "agy")):
                for rel in (
                    Path("agy.exe"),
                    Path("agy.cmd"),
                    Path("bin") / "agy.exe",
                    Path("bin") / "agy.cmd",
                    Path("resources") / "bin" / "agy.exe",
                ):
                    reg_bins.append(d / rel)
            self._reg_agy_cache = tuple(reg_bins)
        return (
            *fast,
            *self._reg_agy_cache,
        )

    def antigravity_app_storage_path(self) -> Path:
        roaming_app = Path(
            os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")
        )
        return roaming_app / "Antigravity" / "app_storage.json"

    def codex_desktop_running(self) -> bool:
        run_kwargs: dict = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": 4,
            "check": False,
        }
        flags = subprocess_creationflags()
        if flags:
            run_kwargs["creationflags"] = flags
        try:
            res = subprocess.run(["tasklist", "/NH"], **run_kwargs)
        except (OSError, subprocess.TimeoutExpired):
            return False
        if res.returncode != 0:
            return False
        lowered = res.stdout.lower()
        return "chatgpt.exe" in lowered or "codex.exe" in lowered or "openai.codex" in lowered

    def render_service_config(
        self,
        project_dir: Path,
        uv_bin: str,
        interval_seconds: int = 120,
    ) -> tuple[str, Path, str]:
        minutes = max(1, interval_seconds // 60)
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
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
