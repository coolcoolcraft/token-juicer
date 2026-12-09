"""Cross-platform OS adapter interface for TokenJuicer."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional


class PlatformAdapter(ABC):
    """Encapsulates OS-specific primitives (idle detection, notifications, sleep inhibit, paths, services)."""

    name: str = "unknown"

    @abstractmethod
    def get_idle_seconds(self) -> Optional[float]:
        """Return seconds since last human keyboard/mouse input, or None if unavailable."""

    @abstractmethod
    def notify(self, title: str, message: str) -> bool:
        """Send a non-blocking desktop notification. Return True if dispatched."""

    @abstractmethod
    def start_keep_awake(self) -> bool:
        """Prevent system idle sleep while still allowing display lock/sleep."""

    @abstractmethod
    def stop_keep_awake(self) -> None:
        """Release any active keep-awake assertion."""

    @abstractmethod
    def codex_binary_candidates(self) -> tuple[Path, ...]:
        """Return OS-specific desktop-bundled or standard candidate paths for `codex`."""

    @abstractmethod
    def agy_binary_candidates(self) -> tuple[Path, ...]:
        """Return OS-specific standard candidate paths for `agy`."""

    @abstractmethod
    def antigravity_app_storage_path(self) -> Path:
        """Return the default Antigravity Desktop `app_storage.json` path."""

    @abstractmethod
    def codex_desktop_running(self) -> bool:
        """Return True if the ChatGPT/Codex desktop app is currently running."""

    @abstractmethod
    def render_service_config(
        self,
        project_dir: Path,
        uv_bin: str,
        interval_seconds: int = 120,
    ) -> tuple[str, Path, str]:
        """Return (config_text, suggested_path, install_hint) for background periodic scheduling."""

    def is_startup_enabled(self) -> bool:
        """Return True if desktop app/tray auto-start at login is enabled."""
        return False

    def set_startup_enabled(self, enabled: bool) -> bool:
        """Enable or disable desktop app/tray auto-start at login. Return resulting state."""
        return False
