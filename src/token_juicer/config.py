"""Configuration loader for TokenJuicer."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

from pydantic import BaseModel, Field


def default_home_dir() -> Path:
    env_home = os.environ.get("TOKEN_JUICER_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".token_juicer").resolve()


class JuicerConfig(BaseModel):
    home_dir: Path = Field(default_factory=default_home_dir)
    morning_primer_enabled: bool = True
    morning_primer_time: str = "06:30"
    primer_weekdays_only: bool = True
    work_hours_start: int = 9
    work_hours_end: int = 22
    interactive_reserve_pct: float = 50.0
    last_minute_sprint_mins: int = 45
    last_minute_min_remaining_pct: float = 20.0
    weekly_human_reserve_pct: float = 70.0
    weekly_pour_hours: int = 24
    human_idle_threshold_seconds: int = 180
    jitter_min_seconds: int = 180
    jitter_max_seconds: int = 900
    max_task_timeout_seconds: int = 900
    antigravity_gemini_model: str = "gemini-4-carbon-medium"
    antigravity_gemini_light_model: str = "gemini-4-carbon-low"
    antigravity_3p_model: str = "claude-sonnet-5-5-medium"
    antigravity_3p_light_model: str = "claude-sonnet-5-5-low"

    @property
    def db_path(self) -> Path:
        return self.home_dir / "juicer.db"

    @property
    def inbox_dir(self) -> Path:
        return self.home_dir / "inbox"

    @property
    def harvest_dir(self) -> Path:
        return self.home_dir / "harvest"

    @property
    def reports_dir(self) -> Path:
        return self.home_dir / "reports"

    def ensure_dirs(self) -> None:
        for d in (self.home_dir, self.inbox_dir, self.harvest_dir, self.reports_dir):
            d.mkdir(parents=True, exist_ok=True)

    def pool_specs(self) -> dict:
        """Return declarative PoolSpec mapping aggregated from registered providers."""
        from token_juicer.providers import default_registry

        return default_registry().all_pool_specs(self)

    def get_pool_spec(self, pool_id):
        return self.pool_specs()[pool_id]

    @classmethod
    def load(cls, home_dir: Path | None = None) -> "JuicerConfig":
        base = home_dir.expanduser().resolve() if home_dir else default_home_dir()
        cfg_file = base / "config.toml"
        data: dict = {"home_dir": base}
        if cfg_file.exists():
            with cfg_file.open("rb") as f:
                raw = tomllib.load(f)
            data.update(raw)
            data["home_dir"] = base
        cfg = cls(**data)
        cfg.ensure_dirs()
        return cfg
