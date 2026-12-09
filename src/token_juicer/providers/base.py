"""Provider plugin interface for TokenJuicer.

Each AI product (Codex, Antigravity, Claude Code, Cursor, etc.) implements
`ProviderPlugin` so probes, session discovery, execution drivers, and pool
specifications are self-contained and dynamically registered.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import TYPE_CHECKING, Optional

from token_juicer.drivers.base import BaseDriver
from token_juicer.models import PoolId, PoolSpec, SessionSnapshot
from token_juicer.probes.base import ProbeReading

if TYPE_CHECKING:
    from token_juicer.config import JuicerConfig


class ProviderPlugin(ABC):
    """Unified contract for an AI subscription / CLI product integration."""

    provider_id: str = ""
    display_name: str = ""
    capabilities: frozenset[str] = frozenset()

    @abstractmethod
    def pool_specs(self, config: "JuicerConfig") -> list[PoolSpec]:
        """Return declarative PoolSpec definitions owned by this provider."""

    @abstractmethod
    def create_drivers(
        self, config: "JuicerConfig", dry_run: bool = False
    ) -> dict[PoolId, BaseDriver]:
        """Instantiate execution/resume drivers for each pool owned by this provider."""

    @abstractmethod
    def probe(self, now: datetime) -> list[ProbeReading]:
        """Collect L1 quota telemetry readings for this provider's pools."""

    def list_sessions(
        self, limit: int = 20, cursor: Optional[str] = None
    ) -> dict:
        """Return {'sessions': list[ExternalSession], 'next_cursor': ..., 'has_more': bool}."""
        return {"sessions": [], "next_cursor": None, "has_more": False}

    def inspect_session(
        self, session_id: str, ssh_host: Optional[str] = None
    ) -> SessionSnapshot:
        """Inspect a session's real-time run state, last turn hash, and recent context."""
        return SessionSnapshot(session_id=session_id, provider=self.provider_id)

    def run_judge_prompt(
        self,
        prompt: str,
        model: str,
        json_schema: Optional[dict] = None,
        timeout: int = 30,
    ) -> Optional[str]:
        """Run a lightweight, read-only, single-turn supervisor judgement prompt."""
        return None

    def list_available_models(self) -> list[dict[str, str]]:
        """Return selectable models [{'id': ..., 'label': ...}] for judge configuration."""
        return []

    def doctor_checks(self) -> list[tuple[str, Optional[str], str, bool]]:
        """Return diagnostic rows: (component, status_or_path, hint, required)."""
        return []
