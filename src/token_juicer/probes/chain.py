"""2-tier ProbeChain orchestrator: Native CLI/RPC -> Local Ledger."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, Optional

from token_juicer.db import JuicerDB
from token_juicer.models import PoolId
from token_juicer.probes.antigravity_local import probe_antigravity_local
from token_juicer.probes.base import ProbeReading
from token_juicer.probes.native_cli import probe_agy_cli, probe_codex_rpc


def _probe_antigravity_dual(now: datetime) -> list[ProbeReading]:
    local_r = probe_antigravity_local(now)
    if local_r and all(r.secondary_used_pct is not None for r in local_r):
        return local_r
    cli_r = probe_agy_cli(now)
    if not local_r:
        return cli_r
    if not cli_r:
        return local_r
    merged: dict[PoolId, ProbeReading] = {r.pool_id: r for r in local_r}
    for cr in cli_r:
        existing = merged.get(cr.pool_id)
        if existing is None or (existing.secondary_used_pct is None and cr.secondary_used_pct is not None):
            merged[cr.pool_id] = cr
    return list(merged.values())


class ProbeChain:
    """Fetches real quota telemetry via L1 (native CLI/RPC or ProviderRegistry) -> L2 (local SQLite ledger)."""

    def __init__(
        self,
        codex_rpc_fn: Optional[Callable[[datetime], Optional[ProbeReading]]] = None,
        agy_cli_fn: Optional[Callable[[datetime], list[ProbeReading]]] = None,
        registry=None,
    ) -> None:
        self._custom_fns = codex_rpc_fn is not None or agy_cli_fn is not None
        self._codex_rpc_fn = codex_rpc_fn or probe_codex_rpc
        self._agy_cli_fn = agy_cli_fn or _probe_antigravity_dual
        self._registry = registry

    def collect(self, now: datetime) -> list[ProbeReading]:
        if not self._custom_fns and self._registry is not None:
            return self._registry.collect_probes(now)

        readings_by_pool: dict[PoolId, ProbeReading] = {}

        # L1: Native CLI / JSON-RPC probes for all 5h x 7d pools
        codex_r = self._codex_rpc_fn(now)
        if codex_r is not None:
            readings_by_pool[PoolId.CODEX_5H] = codex_r

        for agy_r in self._agy_cli_fn(now):
            readings_by_pool[agy_r.pool_id] = agy_r

        return list(readings_by_pool.values())

    def sync_pools(self, db: JuicerDB, now: Optional[datetime] = None) -> list[ProbeReading]:
        ts = now or datetime.now().astimezone()
        readings = self.collect(ts)

        for r in readings:
            pool = db.get_pool(r.pool_id)
            if pool is None:
                continue
            if r.primary_used_pct is not None:
                pool.window_used_units = round(
                    pool.window_capacity_units * (r.primary_used_pct / 100.0), 3
                )
            if r.primary_reset_at is not None:
                pool.window_reset_at = r.primary_reset_at
                if pool.window_type == "5h":
                    pool.window_started_at = r.primary_reset_at - timedelta(hours=5)
            if r.secondary_used_pct is not None and pool.weekly_capacity_units:
                pool.weekly_used_units = round(
                    pool.weekly_capacity_units * (r.secondary_used_pct / 100.0), 3
                )
            if r.secondary_reset_at is not None:
                pool.weekly_reset_at = r.secondary_reset_at
            if r.model_groups:
                pool.model_groups = r.model_groups
            pool.probe_source = r.source
            pool.last_probed_at = ts
            pool.updated_at = ts
            db.update_pool(pool)
            db.log_event(
                event_type="probe_sync",
                message=(
                    f"[{r.source}] primary={r.primary_used_pct}% "
                    f"weekly={r.secondary_used_pct}% groups={r.model_groups}"
                ),
                pool_id=r.pool_id,
                now=ts,
            )

        return readings
