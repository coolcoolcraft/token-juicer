"""OpenAI Codex (ChatGPT Plus) provider plugin."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from token_juicer.discovery import describe_codex_binary, find_codex_binary
from token_juicer.drivers.base import BaseDriver
from token_juicer.drivers.codex_cli import CodexCLIDriver
from token_juicer.drivers.mock_driver import MockDriver
from token_juicer.models import PoolId, PoolSpec
from token_juicer.probes.base import ProbeReading
from token_juicer.probes.native_cli import probe_codex_rpc
from token_juicer.providers.base import ProviderPlugin

if TYPE_CHECKING:
    from token_juicer.config import JuicerConfig


class CodexProvider(ProviderPlugin):
    provider_id = "codex"
    display_name = "Codex (ChatGPT Plus)"
    capabilities = frozenset(
        {"probe", "sessions", "execute", "resume_lockscreen", "ssh_remote"}
    )

    def pool_specs(self, config: "JuicerConfig") -> list[PoolSpec]:
        return [
            PoolSpec(
                pool_id=PoolId.CODEX_5H,
                provider=self.provider_id,
                display_name="Codex 5h×7d 池 (ChatGPT Plus)",
                window_type="5h",
                window_capacity_units=100.0,
                weekly_capacity_units=700.0,
                default_model=None,
                light_model=None,
                supports_light_throttle=False,
            )
        ]

    def create_drivers(
        self, config: "JuicerConfig", dry_run: bool = False
    ) -> dict[PoolId, BaseDriver]:
        if dry_run:
            return {PoolId.CODEX_5H: MockDriver(PoolId.CODEX_5H)}
        return {PoolId.CODEX_5H: CodexCLIDriver()}

    def probe(self, now: datetime) -> list[ProbeReading]:
        reading = probe_codex_rpc(now)
        return [reading] if reading is not None else []

    def list_sessions(
        self, limit: int = 20, cursor: Optional[str] = None
    ) -> dict:
        from token_juicer.sessions import list_product_sessions

        return list_product_sessions("codex", limit=limit, cursor=cursor)

    def doctor_checks(self) -> list[tuple[str, Optional[str], str, bool]]:
        codex_bin = find_codex_binary()
        return [
            (
                "codex (ChatGPT Plus)",
                describe_codex_binary(codex_bin) if codex_bin else None,
                "安装 ChatGPT/Codex 桌面端，或 `npm i -g @openai/codex && codex login`",
                True,
            )
        ]
