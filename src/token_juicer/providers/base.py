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
from token_juicer.models import PoolId, PoolSpec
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

    def doctor_checks(self) -> list[tuple[str, Optional[str], str, bool]]:
        """Return diagnostic rows: (component, status_or_path, hint, required)."""
        return []
