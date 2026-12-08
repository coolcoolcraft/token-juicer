"""Registry for TokenJuicer provider plugins."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from token_juicer.drivers.base import BaseDriver
from token_juicer.models import PoolId, PoolSpec
from token_juicer.probes.base import ProbeReading
from token_juicer.providers.antigravity import AntigravityProvider
from token_juicer.providers.base import ProviderPlugin
from token_juicer.providers.codex import CodexProvider

if TYPE_CHECKING:
    from token_juicer.config import JuicerConfig


class ProviderRegistry:
    """Holds registered ProviderPlugin instances and aggregates specs, drivers, and probes."""

    def __init__(self, providers: Optional[list[ProviderPlugin]] = None) -> None:
        self._providers: dict[str, ProviderPlugin] = {}
        for p in providers or []:
            self.register(p)

    def register(self, plugin: ProviderPlugin) -> None:
        if not plugin.provider_id:
            raise ValueError("ProviderPlugin must define a non-empty provider_id")
        self._providers[plugin.provider_id] = plugin

    def get(self, provider_id: str) -> Optional[ProviderPlugin]:
        return self._providers.get(provider_id)

    def list_providers(self) -> list[ProviderPlugin]:
        return list(self._providers.values())

    def all_pool_specs(self, config: "JuicerConfig") -> dict[PoolId, PoolSpec]:
        specs: dict[PoolId, PoolSpec] = {}
        for plugin in self._providers.values():
            for spec in plugin.pool_specs(config):
                specs[spec.pool_id] = spec
        return specs

    def build_drivers(
        self, config: "JuicerConfig", dry_run: bool = False
    ) -> dict[PoolId, BaseDriver]:
        drivers: dict[PoolId, BaseDriver] = {}
        for plugin in self._providers.values():
            drivers.update(plugin.create_drivers(config, dry_run=dry_run))
        return drivers

    def collect_probes(self, now: datetime) -> list[ProbeReading]:
        readings: dict[PoolId, ProbeReading] = {}
        for plugin in self._providers.values():
            for r in plugin.probe(now):
                readings[r.pool_id] = r
        return list(readings.values())


_DEFAULT_REGISTRY: Optional[ProviderRegistry] = None


def default_registry() -> ProviderRegistry:
    """Return the process-wide default ProviderRegistry with built-in providers."""
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        _DEFAULT_REGISTRY = ProviderRegistry(
            [
                CodexProvider(),
                AntigravityProvider(),
            ]
        )
    return _DEFAULT_REGISTRY
