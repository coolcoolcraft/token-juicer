"""Base interface for TokenJuicer execution drivers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from token_juicer.models import PoolId


@dataclass
class DriverResult:
    ok: bool
    output: str
    driver_name: str
    model_used: str = "default"
    rate_limited: bool = False
    parsed_reset_at: Optional[datetime] = None
    estimated_units: float = 1.0
    exit_code: int = 0
    raw_stderr: str = ""
    resumed_session_id: Optional[str] = None
    resumed_provider: Optional[str] = None
    resume_note: Optional[str] = None
    busy: bool = False


class BaseDriver(ABC):
    name: str
    pool_id: PoolId

    @abstractmethod
    def is_available(self) -> tuple[bool, str]:
        """Return (available, human-readable status)."""

    @abstractmethod
    def execute(
        self,
        prompt: str,
        cwd: Optional[Path] = None,
        timeout: int = 900,
        model_tier: Optional[str] = None,
    ) -> DriverResult:
        """Execute a single isolated prompt."""

    def resume_session(
        self,
        session_id: str,
        prompt: str,
        cwd: Optional[Path] = None,
        timeout: int = 900,
        model_tier: Optional[str] = None,
        provider: Optional[str] = None,
        session_title: Optional[str] = None,
        ssh_host: Optional[str] = None,
    ) -> DriverResult:
        """Resume an existing external session by id with a continuation prompt."""
        return self.execute(prompt=prompt, cwd=cwd, timeout=timeout, model_tier=model_tier)
