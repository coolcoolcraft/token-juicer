"""L1 Probes: Official local CLI / JSON-RPC (`codex app-server` & `agy usage --json`)."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime
from typing import Any, Optional

from token_juicer.discovery import find_agy_binary, find_codex_binary
from token_juicer.models import PoolId
from token_juicer.probes.base import ProbeReading, parse_reset_hint
from token_juicer.rpc_utils import codex_app_server_rpc, run_subprocess


def parse_codex_rpc_response(payload: dict[str, Any], now: datetime) -> Optional[ProbeReading]:
    """Parse JSON-RPC result from `codex app-server` `account/rateLimits/read`."""
    result = payload.get("result", payload)
    if not isinstance(result, dict):
        return None
    rl = result.get("rateLimits") or result.get("rate_limits") or result
    if not isinstance(rl, dict):
        return None

    primary = rl.get("primary") or rl.get("fiveHour") or rl.get("session") or {}
    secondary = rl.get("secondary") or rl.get("weekly") or rl.get("sevenDay") or {}

    def _pct(d: dict[str, Any]) -> Optional[float]:
        for key in ("usedPercent", "used_percent"):
            if key in d and d[key] is not None:
                return max(0.0, min(100.0, float(d[key])))
        for key in ("remainingPercent", "remaining_percent"):
            if key in d and d[key] is not None:
                return max(0.0, min(100.0, 100.0 - float(d[key])))
        return None

    p_used = _pct(primary) if isinstance(primary, dict) else None
    s_used = _pct(secondary) if isinstance(secondary, dict) else None
    if p_used is None and s_used is None:
        return None

    p_reset = parse_reset_hint(
        primary.get("resetsAt") or primary.get("resetAt") or primary.get("resets_at"), now
    )
    s_reset = parse_reset_hint(
        secondary.get("resetsAt") or secondary.get("resetAt") or secondary.get("resets_at"), now
    )
    plan_type = rl.get("planType") or result.get("planType")
    note = "codex app-server account/rateLimits/read"
    if plan_type:
        note = f"{note} ({plan_type})"
    return ProbeReading(
        pool_id=PoolId.CODEX_5H,
        source="codex_rpc",
        primary_used_pct=p_used,
        primary_reset_at=p_reset,
        secondary_used_pct=s_used,
        secondary_reset_at=s_reset,
        raw_note=note,
    )


def probe_codex_rpc(now: datetime, timeout: int = 8) -> Optional[ProbeReading]:
    """Query local `codex app-server` JSON-RPC `account/rateLimits/read` via handshake."""
    binary = find_codex_binary()
    if not binary:
        return None
    msg = codex_app_server_rpc(
        [binary, "app-server"],
        method="account/rateLimits/read",
        params={},
        timeout=timeout,
    )
    if not msg:
        return None
    return parse_codex_rpc_response(msg, now)


def _parse_agy_command_groups(
    data: dict[str, Any], now: datetime
) -> list[ProbeReading]:
    """Parse real `agy usage --json` (`command.data.groups`) into per-pool ProbeReadings."""
    cmd = data.get("command")
    if not isinstance(cmd, dict):
        return []
    cmd_data = cmd.get("data")
    if not isinstance(cmd_data, dict):
        return []
    groups = cmd_data.get("groups")
    if not isinstance(groups, list) or not groups:
        return []

    def _valid_reset(raw_ts: Any) -> Optional[datetime]:
        dt = parse_reset_hint(raw_ts, now)
        if dt is None or dt.year <= 1970:
            return None
        if now.tzinfo is not None:
            return dt.astimezone(now.tzinfo)
        return dt

    readings: list[ProbeReading] = []
    for grp in groups:
        if not isinstance(grp, dict):
            continue
        name = str(grp.get("name") or "").strip()
        buckets = grp.get("buckets")
        if not name or not isinstance(buckets, list):
            continue

        p_used: Optional[float] = None
        p_reset: Optional[datetime] = None
        s_used: Optional[float] = None
        s_reset: Optional[datetime] = None
        p_rem: Optional[float] = None
        s_rem: Optional[float] = None
        has_3p_bucket = False

        for b in buckets:
            if not isinstance(b, dict):
                continue
            bid = str(b.get("id") or "").lower()
            if bid.startswith("3p"):
                has_3p_bucket = True
            win = str(b.get("window") or "").strip().lower()
            rem_frac = b.get("remaining_fraction")
            if rem_frac is None:
                continue
            rem_pct = round(max(0.0, min(100.0, float(rem_frac) * 100.0)), 2)
            used_pct = round(max(0.0, 100.0 - rem_pct), 2)
            reset_dt = _valid_reset(b.get("reset_time"))
            if win == "5h":
                p_rem = rem_pct
                p_used = used_pct
                p_reset = reset_dt
            elif win == "weekly":
                s_rem = rem_pct
                s_used = used_pct
                s_reset = reset_dt

        lname = name.lower()
        if "gemini" in lname:
            pool_id = PoolId.ANTIGRAVITY_GEMINI
        elif "claude" in lname or "gpt" in lname or has_3p_bucket:
            pool_id = PoolId.ANTIGRAVITY_3P
        else:
            continue

        if s_rem is not None and s_rem <= 0.0:
            effective_rem = 0.0
        elif p_rem is not None:
            effective_rem = p_rem
        elif s_rem is not None:
            effective_rem = s_rem
        else:
            continue

        readings.append(
            ProbeReading(
                pool_id=pool_id,
                source="agy_cli",
                primary_used_pct=p_used,
                primary_reset_at=p_reset,
                secondary_used_pct=s_used,
                secondary_reset_at=s_reset,
                model_groups={name: effective_rem},
                raw_note=f"agy usage --json ({name})",
            )
        )

    return readings


def parse_agy_usage_json(raw_json: str, now: datetime) -> list[ProbeReading]:
    """Parse stdout from `agy usage --json` into Antigravity ProbeReadings."""
    data = json.loads(raw_json)
    if not isinstance(data, dict):
        return []

    modern = _parse_agy_command_groups(data, now)
    if modern:
        return modern

    five_h = data.get("fiveHour") or data.get("five_hour") or data.get("primary") or {}
    weekly = data.get("weekly") or data.get("sevenDay") or data.get("secondary") or {}

    def _pct(d: Any) -> Optional[float]:
        if not isinstance(d, dict):
            return None
        for key in ("usedPercent", "used_percent"):
            if key in d and d[key] is not None:
                return max(0.0, min(100.0, float(d[key])))
        for key in ("remainingPercent", "remaining_percent"):
            if key in d and d[key] is not None:
                return max(0.0, min(100.0, 100.0 - float(d[key])))
        return None

    p_used = _pct(five_h)
    s_used = _pct(weekly)

    model_groups: dict[str, float] = {}
    groups = data.get("modelGroups") or data.get("model_groups") or data.get("models") or []
    if isinstance(groups, dict):
        for name, val in groups.items():
            if isinstance(val, dict):
                up = _pct(val)
                if up is not None:
                    model_groups[str(name)] = round(max(0.0, 100.0 - up), 2)
            elif isinstance(val, (int, float)):
                model_groups[str(name)] = round(max(0.0, min(100.0, float(val))), 2)
    elif isinstance(groups, list):
        for entry in groups:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or entry.get("group") or entry.get("id") or "")
            if not name:
                continue
            up = _pct(entry)
            if up is not None:
                model_groups[name] = round(max(0.0, 100.0 - up), 2)

    if p_used is None and s_used is None and not model_groups:
        return []

    p_reset = parse_reset_hint(
        five_h.get("resetAt") or five_h.get("resetsAt") if isinstance(five_h, dict) else None, now
    )
    s_reset = parse_reset_hint(
        weekly.get("resetAt") or weekly.get("resetsAt") if isinstance(weekly, dict) else None, now
    )
    return [
        ProbeReading(
            pool_id=PoolId.ANTIGRAVITY_GEMINI,
            source="agy_cli",
            primary_used_pct=p_used,
            primary_reset_at=p_reset,
            secondary_used_pct=s_used,
            secondary_reset_at=s_reset,
            model_groups=model_groups,
            raw_note="agy usage --json",
        )
    ]


def probe_agy_cli(now: datetime, timeout: int = 15) -> list[ProbeReading]:
    """Run `agy usage --json` if `agy` CLI is installed."""
    binary = find_agy_binary()
    if not binary:
        return []
    try:
        proc = run_subprocess(
            [binary, "usage", "--json"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return []
        return parse_agy_usage_json(proc.stdout, now)
    except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError):
        return []
