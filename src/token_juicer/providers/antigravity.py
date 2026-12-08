"""Google Antigravity (Google AI Pro) provider plugin."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from token_juicer.discovery import find_agy_binary
from token_juicer.drivers.antigravity_api import AntigravityAPIDriver
from token_juicer.drivers.base import BaseDriver
from token_juicer.drivers.mock_driver import MockDriver
from token_juicer.models import PoolId, PoolSpec
from token_juicer.probes.base import ProbeReading
from token_juicer.probes.native_cli import probe_agy_cli
from token_juicer.providers.base import ProviderPlugin

if TYPE_CHECKING:
    from token_juicer.config import JuicerConfig


class AntigravityProvider(ProviderPlugin):
    provider_id = "antigravity"
    display_name = "Antigravity (Google AI Pro)"
    capabilities = frozenset(
        {"probe", "sessions", "execute", "resume_lockscreen", "ssh_remote", "sidecar"}
    )

    def pool_specs(self, config: "JuicerConfig") -> list[PoolSpec]:
        return [
            PoolSpec(
                pool_id=PoolId.ANTIGRAVITY_GEMINI,
                provider=self.provider_id,
                display_name="Antigravity Gemini 5h×7d 池 (Google AI Pro)",
                window_type="5h",
                window_capacity_units=100.0,
                weekly_capacity_units=700.0,
                default_model=config.antigravity_gemini_model,
                light_model=config.antigravity_gemini_light_model,
                supports_light_throttle=True,
            ),
            PoolSpec(
                pool_id=PoolId.ANTIGRAVITY_3P,
                provider=self.provider_id,
                display_name="Antigravity Claude/GPT 5h×7d 池 (Google AI Pro)",
                window_type="5h",
                window_capacity_units=100.0,
                weekly_capacity_units=700.0,
                default_model=config.antigravity_3p_model,
                light_model=config.antigravity_3p_light_model,
                supports_light_throttle=True,
            ),
        ]

    def create_drivers(
        self, config: "JuicerConfig", dry_run: bool = False
    ) -> dict[PoolId, BaseDriver]:
        if dry_run:
            return {
                PoolId.ANTIGRAVITY_GEMINI: MockDriver(PoolId.ANTIGRAVITY_GEMINI),
                PoolId.ANTIGRAVITY_3P: MockDriver(PoolId.ANTIGRAVITY_3P),
            }
        return {
            PoolId.ANTIGRAVITY_GEMINI: AntigravityAPIDriver(
                PoolId.ANTIGRAVITY_GEMINI,
                default_model=config.antigravity_gemini_model,
            ),
            PoolId.ANTIGRAVITY_3P: AntigravityAPIDriver(
                PoolId.ANTIGRAVITY_3P,
                default_model=config.antigravity_3p_model,
            ),
        }

    def probe(self, now: datetime) -> list[ProbeReading]:
        return probe_agy_cli(now)

    def list_sessions(
        self, limit: int = 20, cursor: Optional[str] = None
    ) -> dict:
        from token_juicer.sessions import list_product_sessions

        return list_product_sessions("antigravity", limit=limit, cursor=cursor)

    def doctor_checks(self) -> list[tuple[str, Optional[str], str, bool]]:
        agy_bin = find_agy_binary()
        return [
            (
                "agy CLI (Google AI Pro · 双池探针与执行)",
                agy_bin,
                "安装 Antigravity CLI（macOS: `brew install --cask antigravity-cli`）",
                True,
            )
        ]
