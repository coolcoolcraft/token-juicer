"""Configuration loader for TokenJuicer."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Optional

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
    codex_judge_model: str | None = None
    antigravity_judge_model: str | None = None
    judge_confidence_threshold: float = 0.85
    codex_bin: str | None = None
    agy_bin: str | None = None
    visible_pools: list[str] = Field(default_factory=list)
    language: str = "auto"
    codex_monthly_fee_usd: float | None = None
    codex_billing_day: int | None = None
    antigravity_monthly_fee_usd: float | None = None
    antigravity_billing_day: int | None = None
    provider_billing: dict[str, dict[str, Any]] = Field(default_factory=dict)
    auto_keep_awake_while_watching: bool = True

    def get_provider_billing(
        self, provider_id: str
    ) -> tuple[Optional[float], Optional[int]]:
        """Return (monthly_fee_usd, billing_day) for a provider, with legacy fallback."""
        legacy_fee: Optional[float] = None
        legacy_day: Optional[int] = None
        if provider_id == "codex":
            legacy_fee = self.codex_monthly_fee_usd
            legacy_day = self.codex_billing_day
        elif provider_id == "antigravity":
            legacy_fee = self.antigravity_monthly_fee_usd
            legacy_day = self.antigravity_billing_day

        entry = self.provider_billing.get(provider_id)
        if isinstance(entry, dict) and entry:
            raw_fee = entry.get("monthly_fee_usd")
            raw_day = entry.get("billing_day")
            fee = float(raw_fee) if raw_fee is not None else legacy_fee
            day = int(raw_day) if raw_day is not None else legacy_day
            return fee, day
        return legacy_fee, legacy_day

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

    def effective_visible_pools(self) -> list:
        """Return ordered list of PoolIds to display (empty config means all pools)."""
        all_pools = list(self.pool_specs().keys())
        if not self.visible_pools:
            return all_pools
        wanted = {str(x).strip() for x in self.visible_pools if str(x).strip()}
        filtered = [
            p
            for p in all_pools
            if (p.value if hasattr(p, "value") else str(p)) in wanted
        ]
        return filtered or all_pools

    def effective_language(self) -> str:
        """Return active UI language ('zh' or 'en'), resolving 'auto' from OS locale."""
        from token_juicer.i18n import resolve_language

        return resolve_language(self.language)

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

    def _write_toml_updates(self, updates: dict[str, object]) -> Path:
        """Merge flat key-value updates into config.toml without dropping other keys.

        Values set to None or empty string remove the corresponding key.
        """
        self.ensure_dirs()
        cfg_file = self.home_dir / "config.toml"
        raw: dict = {}
        if cfg_file.exists():
            with cfg_file.open("rb") as f:
                raw = tomllib.load(f)

        for key, val in updates.items():
            if val is None or val == "" or val == []:
                raw.pop(key, None)
            else:
                raw[key] = val

        lines: list[str] = []
        for k, v in raw.items():
            if isinstance(v, bool):
                lines.append(f"{k} = {'true' if v else 'false'}")
            elif isinstance(v, (int, float)):
                lines.append(f"{k} = {v}")
            elif isinstance(v, str):
                escaped = v.replace("\\", "\\\\").replace('"', '\\"')
                lines.append(f'{k} = "{escaped}"')
            elif isinstance(v, list):
                items = []
                for elem in v:
                    if isinstance(elem, str):
                        esc_e = elem.replace("\\", "\\\\").replace('"', '\\"')
                        items.append(f'"{esc_e}"')
                if items:
                    lines.append(f"{k} = [{', '.join(items)}]")
        cfg_file.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        return cfg_file

    def save_judge_settings(self) -> Path:
        """Persist judge settings into config.toml without dropping other keys."""
        return self._write_toml_updates(
            {
                "codex_judge_model": self.codex_judge_model,
                "antigravity_judge_model": self.antigravity_judge_model,
                "judge_confidence_threshold": float(self.judge_confidence_threshold),
            }
        )

    def save_binary_paths(self) -> Path:
        """Persist custom codex_bin / agy_bin overrides into config.toml."""
        return self._write_toml_updates(
            {
                "codex_bin": self.codex_bin,
                "agy_bin": self.agy_bin,
            }
        )

    def save_display_settings(self) -> Path:
        """Persist visible_pools preference into config.toml (all enabled -> omit key)."""
        all_ids = [
            p.value if hasattr(p, "value") else str(p)
            for p in self.pool_specs().keys()
        ]
        eff = [
            p.value if hasattr(p, "value") else str(p)
            for p in self.effective_visible_pools()
        ]
        stored = [] if eff == all_ids else eff
        self.visible_pools = stored
        return self._write_toml_updates({"visible_pools": stored})

    def save_billing_settings(self) -> Path:
        """Persist optional subscription fee & billing renewal day settings."""
        return self._write_toml_updates(
            {
                "codex_monthly_fee_usd": self.codex_monthly_fee_usd,
                "codex_billing_day": self.codex_billing_day,
                "antigravity_monthly_fee_usd": self.antigravity_monthly_fee_usd,
                "antigravity_billing_day": self.antigravity_billing_day,
            }
        )

    def save_language(self) -> Path:
        """Persist UI language preference ('auto' omits key, 'zh'/'en' saved)."""
        from token_juicer.i18n import normalize_language_setting

        norm = normalize_language_setting(self.language)
        self.language = norm
        return self._write_toml_updates({"language": None if norm == "auto" else norm})

    def save_keep_awake_settings(self) -> Path:
        """Persist auto_keep_awake_while_watching preference (default True omits key)."""
        val = bool(self.auto_keep_awake_while_watching)
        self.auto_keep_awake_while_watching = val
        return self._write_toml_updates(
            {"auto_keep_awake_while_watching": None if val else False}
        )
