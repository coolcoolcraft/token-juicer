"""Window-aligned local token usage scanner, offline pricing, and billing cycle payback."""

from __future__ import annotations

import calendar
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from token_juicer.config import JuicerConfig
from token_juicer.db import JuicerDB
from token_juicer.models import PoolId, PoolState


# Offline reference API pricing in USD per 1M tokens:
# (fresh_input, cached_input_read, cache_write, output)
# Prices reflect public list rates; used strictly for subscription payback estimation.
_MODEL_PRICING_RULES: tuple[tuple[str, tuple[float, float, float, float]], ...] = (
    # OpenAI Codex / GPT-5 / GPT-6 / o-series
    ("gpt-5.4-mini", (0.75, 0.075, 0.75, 4.50)),
    ("gpt-5.4", (2.50, 0.25, 2.50, 15.00)),
    ("gpt-5.3-codex", (1.75, 0.175, 1.75, 14.00)),
    ("gpt-5.2-codex", (1.75, 0.175, 1.75, 14.00)),
    ("gpt-5.1-codex-mini", (0.25, 0.025, 0.25, 2.00)),
    ("gpt-5.1-codex", (1.25, 0.125, 1.25, 10.00)),
    ("gpt-5-mini", (0.25, 0.025, 0.25, 2.00)),
    ("gpt-5-nano", (0.05, 0.005, 0.05, 0.40)),
    ("gpt-5", (1.25, 0.125, 1.25, 10.00)),
    ("gpt-6", (2.50, 0.25, 2.50, 15.00)),
    ("codex-mini", (1.50, 0.375, 1.50, 6.00)),
    ("codex-auto-review", (1.75, 0.175, 1.75, 14.00)),
    ("o4-mini", (1.10, 0.275, 1.10, 4.40)),
    ("o3-mini", (1.10, 0.55, 1.10, 4.40)),
    ("o3", (2.00, 0.50, 2.00, 8.00)),
    ("gpt-4.1-mini", (0.40, 0.10, 0.40, 1.60)),
    ("gpt-4.1", (2.00, 0.50, 2.00, 8.00)),
    ("gpt-4o-mini", (0.15, 0.075, 0.15, 0.60)),
    ("gpt-4o", (2.50, 1.25, 2.50, 10.00)),
    # Google Gemini (including Antigravity codenames)
    ("gemini-4-neon", (2.00, 0.20, 2.00, 12.00)),
    ("gemini-4-carbon", (1.25, 0.125, 1.25, 10.00)),
    ("gemini-4-hydrogen", (0.30, 0.03, 0.30, 2.50)),
    ("gemini-3-pro", (2.00, 0.20, 2.00, 12.00)),
    ("gemini-3-flash", (0.30, 0.03, 0.30, 2.50)),
    ("gemini-2.5-pro", (1.25, 0.125, 1.25, 10.00)),
    ("gemini-2.5-flash", (0.30, 0.03, 0.30, 2.50)),
    ("gemini-2.0-flash", (0.10, 0.025, 0.10, 0.40)),
    # Anthropic Claude (e.g. via Antigravity 3P pool)
    ("claude-opus-4", (15.00, 1.50, 18.75, 75.00)),
    ("claude-sonnet-5", (3.00, 0.30, 3.75, 15.00)),
    ("claude-sonnet-4", (3.00, 0.30, 3.75, 15.00)),
    ("claude-3-7-sonnet", (3.00, 0.30, 3.75, 15.00)),
    ("claude-3-5-sonnet", (3.00, 0.30, 3.75, 15.00)),
    ("claude-haiku", (0.80, 0.08, 1.00, 4.00)),
)

_DEFAULT_PRICING_BY_PROVIDER: dict[str, tuple[float, float, float, float]] = {
    "codex": (1.75, 0.175, 1.75, 14.00),
    "antigravity": (1.25, 0.125, 1.25, 10.00),
}


def lookup_model_pricing(
    model: str, provider: str = "codex"
) -> tuple[float, float, float, float]:
    """Return (fresh_input, cached_read, cache_write, output) USD per 1M tokens."""
    norm = (model or "").strip().lower()
    if norm:
        for prefix, rates in _MODEL_PRICING_RULES:
            if norm == prefix or norm.startswith(prefix):
                return rates
        if "opus" in norm:
            return (15.00, 1.50, 18.75, 75.00)
        if "sonnet" in norm or "claude" in norm:
            return (3.00, 0.30, 3.75, 15.00)
        if "haiku" in norm:
            return (0.80, 0.08, 1.00, 4.00)
        if "flash" in norm or "mini" in norm or "hydrogen" in norm:
            return (0.30, 0.03, 0.30, 2.50)
        if "gemini" in norm:
            return (1.25, 0.125, 1.25, 10.00)
        if "gpt" in norm or "codex" in norm:
            return (1.75, 0.175, 1.75, 14.00)
    return _DEFAULT_PRICING_BY_PROVIDER.get(provider, (1.50, 0.15, 1.50, 10.00))


def estimate_cost_usd(
    *,
    model: str,
    provider: str,
    fresh_input_tokens: int,
    cached_input_tokens: int,
    cache_write_tokens: int,
    output_tokens: int,
) -> float:
    """Compute reference API cost in USD from token counts."""
    r_in, r_cache_r, r_cache_w, r_out = lookup_model_pricing(model, provider)
    usd = (
        max(0, fresh_input_tokens) * r_in
        + max(0, cached_input_tokens) * r_cache_r
        + max(0, cache_write_tokens) * r_cache_w
        + max(0, output_tokens) * r_out
    ) / 1_000_000.0
    return round(usd, 6)


def _clamp_day(year: int, month: int, day: int) -> int:
    return max(1, min(day, calendar.monthrange(year, month)[1]))


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + delta
    return total // 12, (total % 12) + 1


@dataclass(frozen=True)
class BillingCycleWindow:
    start: datetime
    end: datetime
    label: str
    is_custom_cycle: bool
    days_remaining: Optional[int]


def compute_billing_cycle(
    now: datetime, billing_day: Optional[int]
) -> BillingCycleWindow:
    """Compute the active billing cycle [start, end) from an optional renewal day (1..31).

    When `billing_day` is unset, falls back to a rolling 30-day window.
    """
    local_now = now if now.tzinfo is not None else now.replace(tzinfo=datetime.now().astimezone().tzinfo)
    if billing_day is None or not (1 <= int(billing_day) <= 31):
        start = local_now - timedelta(days=30)
        return BillingCycleWindow(
            start=start,
            end=local_now,
            label="近 30 天",
            is_custom_cycle=False,
            days_remaining=None,
        )

    bday = int(billing_day)
    tz = local_now.tzinfo
    this_month_anchor = datetime(
        local_now.year,
        local_now.month,
        _clamp_day(local_now.year, local_now.month, bday),
        0,
        0,
        0,
        tzinfo=tz,
    )
    if local_now >= this_month_anchor:
        start = this_month_anchor
        ny, nm = _shift_month(local_now.year, local_now.month, 1)
        end = datetime(ny, nm, _clamp_day(ny, nm, bday), 0, 0, 0, tzinfo=tz)
    else:
        py, pm = _shift_month(local_now.year, local_now.month, -1)
        start = datetime(py, pm, _clamp_day(py, pm, bday), 0, 0, 0, tzinfo=tz)
        end = this_month_anchor

    rem_secs = max(0.0, (end - local_now).total_seconds())
    days_rem = max(0, int((rem_secs + 86399) // 86400))
    label = f"本周期 {start.month}/{start.day}–{end.month}/{end.day}"
    return BillingCycleWindow(
        start=start,
        end=end,
        label=label,
        is_custom_cycle=True,
        days_remaining=days_rem,
    )


def resolve_pool_windows(
    pool: Optional[PoolState], now: datetime
) -> tuple[tuple[datetime, datetime], tuple[datetime, datetime]]:
    """Return ((win5h_start, win5h_end), (win7d_start, win7d_end)) aligned to pool resets."""
    local_now = now if now.tzinfo is not None else now.replace(tzinfo=datetime.now().astimezone().tzinfo)

    w5_start = local_now - timedelta(hours=5)
    w5_end = local_now
    if pool is not None:
        if pool.window_reset_at is not None:
            reset_5 = pool.window_reset_at.astimezone(local_now.tzinfo) if pool.window_reset_at.tzinfo else pool.window_reset_at.replace(tzinfo=local_now.tzinfo)
            if reset_5 > local_now:
                w5_start = reset_5 - timedelta(hours=5)
                w5_end = reset_5
        elif pool.window_started_at is not None:
            started = pool.window_started_at.astimezone(local_now.tzinfo) if pool.window_started_at.tzinfo else pool.window_started_at.replace(tzinfo=local_now.tzinfo)
            if timedelta(0) <= (local_now - started) <= timedelta(hours=6):
                w5_start = started
                w5_end = local_now

    w7_start = local_now - timedelta(days=7)
    w7_end = local_now
    if pool is not None and pool.weekly_reset_at is not None:
        reset_7 = pool.weekly_reset_at.astimezone(local_now.tzinfo) if pool.weekly_reset_at.tzinfo else pool.weekly_reset_at.replace(tzinfo=local_now.tzinfo)
        if reset_7 > local_now:
            w7_start = reset_7 - timedelta(days=7)
            w7_end = reset_7

    return (w5_start, w5_end), (w7_start, w7_end)


def _parse_iso_utc(raw: Any, fallback_mtime: float) -> str:
    """Normalize a timestamp string to UTC ISO-8601 (YYYY-MM-DDTHH:MM:SS.ffffffZ) for lexical SQL sorting."""
    if isinstance(raw, str) and raw.strip():
        txt = raw.strip()
        try:
            if txt.endswith("Z"):
                dt = datetime.fromisoformat(txt[:-1] + "+00:00")
            else:
                dt = datetime.fromisoformat(txt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        except ValueError:
            pass
    elif isinstance(raw, (int, float)) and raw > 0:
        sec = float(raw) / 1000.0 if raw > 1e12 else float(raw)
        return datetime.fromtimestamp(sec, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return datetime.fromtimestamp(fallback_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _dt_to_utc_key(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _safe_int(val: Any) -> int:
    try:
        return max(0, int(val or 0))
    except (TypeError, ValueError):
        return 0


def _route_antigravity_pool(model: str) -> str:
    low = (model or "").strip().lower()
    if not low or "gemini" in low:
        return PoolId.ANTIGRAVITY_GEMINI.value
    return PoolId.ANTIGRAVITY_3P.value


def scan_codex_file(
    path: Path,
    *,
    start_offset: int = 0,
    last_model: Optional[str] = None,
    last_total: Optional[dict[str, int]] = None,
) -> tuple[list[dict[str, Any]], int, Optional[str], Optional[dict[str, int]]]:
    """Incrementally parse a Codex rollout JSONL file from `start_offset`."""
    events: list[dict[str, Any]] = []
    cur_model = last_model or "codex-unknown"
    prev_total = dict(last_total) if isinstance(last_total, dict) else None
    mtime = path.stat().st_mtime
    file_key = str(path)

    with path.open("rb") as fh:
        if start_offset > 0:
            fh.seek(start_offset)
        while True:
            raw_bytes = fh.readline()
            if not raw_bytes:
                break
            # Fast pre-filter before decoding/JSON parsing (crucial for 40MB+ rollouts)
            if b'"token_count"' not in raw_bytes and b'"turn_context"' not in raw_bytes:
                continue
            try:
                obj = json.loads(raw_bytes.decode("utf-8", errors="ignore"))
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue

            ev_type = obj.get("type")
            payload = obj.get("payload")
            if not isinstance(payload, dict):
                continue

            if ev_type == "turn_context":
                m = str(payload.get("model") or "").strip()
                if m:
                    cur_model = m
                continue

            if ev_type != "event_msg" or payload.get("type") != "token_count":
                continue

            info = payload.get("info")
            if not isinstance(info, dict):
                continue

            tot = info.get("total_token_usage") if isinstance(info.get("total_token_usage"), dict) else None
            last_u = info.get("last_token_usage") if isinstance(info.get("last_token_usage"), dict) else None

            d_in = d_cache_r = d_cache_w = d_out = d_reason = 0
            if tot is not None:
                cur_tot = {
                    "input": _safe_int(tot.get("input_tokens")),
                    "cached": _safe_int(tot.get("cached_input_tokens")),
                    "cache_write": _safe_int(tot.get("cache_write_input_tokens")),
                    "output": _safe_int(tot.get("output_tokens")),
                    "reasoning": _safe_int(tot.get("reasoning_output_tokens")),
                }
                if prev_total is not None and (
                    cur_tot["input"] >= prev_total.get("input", 0)
                    and cur_tot["output"] >= prev_total.get("output", 0)
                ):
                    d_in = cur_tot["input"] - prev_total.get("input", 0)
                    d_cache_r = max(0, cur_tot["cached"] - prev_total.get("cached", 0))
                    d_cache_w = max(0, cur_tot["cache_write"] - prev_total.get("cache_write", 0))
                    d_out = cur_tot["output"] - prev_total.get("output", 0)
                    d_reason = max(0, cur_tot["reasoning"] - prev_total.get("reasoning", 0))
                elif last_u is not None:
                    d_in = _safe_int(last_u.get("input_tokens"))
                    d_cache_r = _safe_int(last_u.get("cached_input_tokens"))
                    d_cache_w = _safe_int(last_u.get("cache_write_input_tokens"))
                    d_out = _safe_int(last_u.get("output_tokens"))
                    d_reason = _safe_int(last_u.get("reasoning_output_tokens"))
                else:
                    d_in = cur_tot["input"]
                    d_cache_r = cur_tot["cached"]
                    d_cache_w = cur_tot["cache_write"]
                    d_out = cur_tot["output"]
                    d_reason = cur_tot["reasoning"]
                prev_total = cur_tot
            elif last_u is not None:
                d_in = _safe_int(last_u.get("input_tokens"))
                d_cache_r = _safe_int(last_u.get("cached_input_tokens"))
                d_cache_w = _safe_int(last_u.get("cache_write_input_tokens"))
                d_out = _safe_int(last_u.get("output_tokens"))
                d_reason = _safe_int(last_u.get("reasoning_output_tokens"))

            if d_in == 0 and d_out == 0 and d_cache_r == 0 and d_cache_w == 0:
                continue

            # OpenAI input_tokens includes cached_input_tokens
            if d_cache_r + d_cache_w <= d_in:
                fresh_in = d_in - d_cache_r - d_cache_w
            else:
                fresh_in = max(0, d_in - d_cache_r)

            cost = estimate_cost_usd(
                model=cur_model,
                provider="codex",
                fresh_input_tokens=fresh_in,
                cached_input_tokens=d_cache_r,
                cache_write_tokens=d_cache_w,
                output_tokens=d_out,
            )
            events.append(
                {
                    "file_path": file_key,
                    "provider": "codex",
                    "pool_id": PoolId.CODEX_5H.value,
                    "model": cur_model,
                    "ts": _parse_iso_utc(obj.get("timestamp"), mtime),
                    "fresh_input_tokens": fresh_in,
                    "cached_input_tokens": d_cache_r,
                    "cache_write_tokens": d_cache_w,
                    "output_tokens": d_out,
                    "reasoning_tokens": d_reason,
                    "estimated_usd": cost,
                }
            )
        new_offset = fh.tell()

    return events, new_offset, cur_model, prev_total


def scan_antigravity_file(
    path: Path,
    *,
    start_offset: int = 0,
    last_model: Optional[str] = None,
) -> tuple[list[dict[str, Any]], int, Optional[str]]:
    """Incrementally parse an Antigravity `transcript.jsonl` file from `start_offset`."""
    events: list[dict[str, Any]] = []
    cur_model = last_model or "gemini-unknown"
    mtime = path.stat().st_mtime
    file_key = str(path)

    with path.open("rb") as fh:
        if start_offset > 0:
            fh.seek(start_offset)
        while True:
            raw_bytes = fh.readline()
            if not raw_bytes:
                break
            if (
                b'"input_tokens"' not in raw_bytes
                and b'"output_tokens"' not in raw_bytes
                and b'"cache_read_tokens"' not in raw_bytes
                and b'"model"' not in raw_bytes
            ):
                continue
            try:
                obj = json.loads(raw_bytes.decode("utf-8", errors="ignore"))
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue

            m = str(obj.get("model") or "").strip()
            if m:
                cur_model = m

            in_tok = _safe_int(obj.get("input_tokens"))
            cache_r = _safe_int(obj.get("cache_read_tokens"))
            cache_w = _safe_int(obj.get("cache_write_tokens") or obj.get("cache_creation_tokens"))
            out_tok = _safe_int(obj.get("output_tokens"))
            reason_tok = _safe_int(obj.get("reasoning_tokens") or obj.get("thinking_tokens"))

            if in_tok == 0 and out_tok == 0 and cache_r == 0 and cache_w == 0:
                continue

            fresh_in = (in_tok - cache_r) if cache_r <= in_tok else in_tok
            pool_id = _route_antigravity_pool(cur_model)
            cost = estimate_cost_usd(
                model=cur_model,
                provider="antigravity",
                fresh_input_tokens=fresh_in,
                cached_input_tokens=cache_r,
                cache_write_tokens=cache_w,
                output_tokens=out_tok,
            )
            events.append(
                {
                    "file_path": file_key,
                    "provider": "antigravity",
                    "pool_id": pool_id,
                    "model": cur_model,
                    "ts": _parse_iso_utc(obj.get("created_at") or obj.get("timestamp"), mtime),
                    "fresh_input_tokens": fresh_in,
                    "cached_input_tokens": cache_r,
                    "cache_write_tokens": cache_w,
                    "output_tokens": out_tok,
                    "reasoning_tokens": reason_tok,
                    "estimated_usd": cost,
                }
            )
        new_offset = fh.tell()

    return events, new_offset, cur_model


def sync_local_token_usage(
    db: JuicerDB,
    *,
    codex_sessions_dir: Optional[Path] = None,
    antigravity_brain_dir: Optional[Path] = None,
    lookback_days: int = 65,
) -> dict[str, int]:
    """Incrementally scan Codex & Antigravity local logs into SQLite."""
    codex_dir = codex_sessions_dir or (Path.home() / ".codex" / "sessions")
    agy_dir = antigravity_brain_dir or (Path.home() / ".gemini" / "antigravity" / "brain")
    cutoff_mtime = (datetime.now().timestamp() - lookback_days * 86400) if lookback_days > 0 else 0.0

    scanned_files = 0
    new_events = 0

    candidates: list[tuple[str, Path]] = []
    if codex_dir.is_dir():
        for p in codex_dir.rglob("*.jsonl"):
            try:
                if p.is_file() and p.stat().st_mtime >= cutoff_mtime:
                    candidates.append(("codex", p))
            except OSError:
                continue

    if agy_dir.is_dir():
        for p in agy_dir.glob("*/.system_generated/logs/transcript.jsonl"):
            try:
                if p.is_file() and p.stat().st_mtime >= cutoff_mtime:
                    candidates.append(("antigravity", p))
            except OSError:
                continue

    for provider, path in candidates:
        try:
            st = path.stat()
        except OSError:
            continue
        file_key = str(path)
        prev = db.get_usage_file_state(file_key)
        if prev is not None and abs(prev["mtime"] - st.st_mtime) < 1e-6 and prev["size"] == st.st_size:
            continue

        # If file shrank/rewrote, reset offset & purge prior events for this file
        reset_file = prev is None or st.st_size < prev["byte_offset"]
        if reset_file:
            if prev is not None:
                db.delete_usage_events_for_file(file_key)
            start_offset = 0
            last_model = None
            last_total = None
        else:
            start_offset = prev["byte_offset"]
            last_model = prev["last_model"]
            last_total = json.loads(prev["last_total_json"]) if prev["last_total_json"] else None

        try:
            if provider == "codex":
                evs, new_off, new_model, new_total = scan_codex_file(
                    path,
                    start_offset=start_offset,
                    last_model=last_model,
                    last_total=last_total,
                )
            else:
                evs, new_off, new_model = scan_antigravity_file(
                    path,
                    start_offset=start_offset,
                    last_model=last_model,
                )
                new_total = None
        except OSError:
            continue

        if evs:
            db.insert_usage_events(evs)
            new_events += len(evs)
        db.upsert_usage_file_state(
            file_path=file_key,
            provider=provider,
            mtime=st.st_mtime,
            size=st.st_size,
            byte_offset=new_off,
            last_model=new_model,
            last_total_json=json.dumps(new_total) if new_total is not None else None,
        )
        scanned_files += 1

    return {"scanned_files": scanned_files, "new_events": new_events}


def _build_window_bucket(
    rows: list[dict[str, Any]],
    *,
    start: datetime,
    end: datetime,
    label: Optional[str] = None,
) -> dict[str, Any]:
    fresh_in = sum(r["fresh_input_tokens"] for r in rows)
    cached_in = sum(r["cached_input_tokens"] for r in rows)
    cache_w = sum(r["cache_write_tokens"] for r in rows)
    out_tok = sum(r["output_tokens"] for r in rows)
    reason_tok = sum(r["reasoning_tokens"] for r in rows)
    total_usd = round(sum(r["estimated_usd"] for r in rows), 4)
    total_input = fresh_in + cached_in + cache_w
    total_tokens = total_input + out_tok
    cache_hit_rate = round((cached_in / total_input) * 100.0, 1) if total_input > 0 else 0.0

    models = []
    for r in rows:
        m_total = r["fresh_input_tokens"] + r["cached_input_tokens"] + r["cache_write_tokens"] + r["output_tokens"]
        if m_total <= 0:
            continue
        models.append(
            {
                "model": r["model"],
                "total_tokens": m_total,
                "fresh_input_tokens": r["fresh_input_tokens"],
                "cached_input_tokens": r["cached_input_tokens"],
                "cache_write_tokens": r["cache_write_tokens"],
                "output_tokens": r["output_tokens"],
                "reasoning_tokens": r["reasoning_tokens"],
                "estimated_usd": round(r["estimated_usd"], 4),
                "share_pct": round((m_total / total_tokens) * 100.0, 1) if total_tokens > 0 else 0.0,
            }
        )
    models.sort(key=lambda x: (x["estimated_usd"], x["total_tokens"]), reverse=True)

    return {
        "label": label,
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "total_tokens": total_tokens,
        "fresh_input_tokens": fresh_in,
        "cached_input_tokens": cached_in,
        "cache_write_tokens": cache_w,
        "output_tokens": out_tok,
        "reasoning_tokens": reason_tok,
        "cache_hit_rate": cache_hit_rate,
        "estimated_usd": total_usd,
        "models": models,
    }


def build_usage_report(
    db: JuicerDB,
    config: JuicerConfig,
    *,
    now: Optional[datetime] = None,
    sync_logs: bool = True,
    codex_sessions_dir: Optional[Path] = None,
    antigravity_brain_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Build window-aligned (5h, 7d, billing cycle) usage & payback report."""
    ts_now = now or datetime.now().astimezone()
    scan_stats = {"scanned_files": 0, "new_events": 0}
    if sync_logs:
        scan_stats = sync_local_token_usage(
            db,
            codex_sessions_dir=codex_sessions_dir,
            antigravity_brain_dir=antigravity_brain_dir,
        )

    pools_by_id = {p.pool_id: p for p in db.list_pools()}
    cycles = {
        "codex": compute_billing_cycle(ts_now, config.codex_billing_day),
        "antigravity": compute_billing_cycle(ts_now, config.antigravity_billing_day),
    }

    pool_provider_map = {
        PoolId.CODEX_5H: "codex",
        PoolId.ANTIGRAVITY_GEMINI: "antigravity",
        PoolId.ANTIGRAVITY_3P: "antigravity",
    }

    pools_out: dict[str, Any] = {}
    for pid, provider_id in pool_provider_map.items():
        pool = pools_by_id.get(pid)
        (w5_start, w5_end), (w7_start, w7_end) = resolve_pool_windows(pool, ts_now)
        cyc = cycles[provider_id]

        rows_5h = db.aggregate_usage_by_model(
            pool_id=pid.value,
            start_utc=_dt_to_utc_key(w5_start),
            end_utc=_dt_to_utc_key(w5_end),
        )
        rows_7d = db.aggregate_usage_by_model(
            pool_id=pid.value,
            start_utc=_dt_to_utc_key(w7_start),
            end_utc=_dt_to_utc_key(w7_end),
        )
        rows_cyc = db.aggregate_usage_by_model(
            pool_id=pid.value,
            start_utc=_dt_to_utc_key(cyc.start),
            end_utc=_dt_to_utc_key(cyc.end),
        )

        pools_out[pid.value] = {
            "pool_id": pid.value,
            "provider": provider_id,
            "window_5h": _build_window_bucket(rows_5h, start=w5_start, end=w5_end, label="5h 窗口"),
            "window_7d": _build_window_bucket(rows_7d, start=w7_start, end=w7_end, label="7d 周限"),
            "cycle": _build_window_bucket(rows_cyc, start=cyc.start, end=cyc.end, label=cyc.label),
        }

    provider_meta = (
        ("codex", "Codex (OpenAI)", config.codex_monthly_fee_usd, config.codex_billing_day),
        ("antigravity", "Antigravity (Google)", config.antigravity_monthly_fee_usd, config.antigravity_billing_day),
    )
    providers_out: dict[str, Any] = {}
    for provider_id, display_name, fee_usd, bday in provider_meta:
        cyc = cycles[provider_id]
        rows_prov = db.aggregate_usage_by_model(
            provider=provider_id,
            start_utc=_dt_to_utc_key(cyc.start),
            end_utc=_dt_to_utc_key(cyc.end),
        )
        bucket = _build_window_bucket(rows_prov, start=cyc.start, end=cyc.end, label=cyc.label)
        est_usd = bucket["estimated_usd"]
        fee = float(fee_usd) if (fee_usd is not None and float(fee_usd) > 0) else None
        payback_ratio = round(est_usd / fee, 2) if fee is not None else None
        payback_pct = round((est_usd / fee) * 100.0, 1) if fee is not None else None
        net_usd = round(est_usd - fee, 2) if fee is not None else None
        is_paid_back = (est_usd >= fee) if fee is not None else None

        providers_out[provider_id] = {
            "provider_id": provider_id,
            "display_name": display_name,
            "billing_day": bday,
            "monthly_fee_usd": fee,
            "cycle_label": cyc.label,
            "cycle_start": cyc.start.isoformat(),
            "cycle_end": cyc.end.isoformat(),
            "is_custom_cycle": cyc.is_custom_cycle,
            "days_remaining": cyc.days_remaining,
            "total_tokens": bucket["total_tokens"],
            "fresh_input_tokens": bucket["fresh_input_tokens"],
            "cached_input_tokens": bucket["cached_input_tokens"],
            "output_tokens": bucket["output_tokens"],
            "cache_hit_rate": bucket["cache_hit_rate"],
            "estimated_usd": est_usd,
            "payback_ratio": payback_ratio,
            "payback_pct": payback_pct,
            "net_value_usd": net_usd,
            "is_paid_back": is_paid_back,
            "models": bucket["models"],
        }

    return {
        "now": ts_now.isoformat(),
        "scan": scan_stats,
        "pools": pools_out,
        "providers": providers_out,
    }


def format_compact_tokens(n: int) -> str:
    """Format token counts cleanly (e.g. 1.2M, 420K, 850)."""
    val = max(0, int(n))
    if val >= 1_000_000_000:
        return f"{val / 1_000_000_000:.2f}B"
    if val >= 1_000_000:
        return f"{val / 1_000_000:.1f}M"
    if val >= 1_000:
        return f"{val / 1_000:.0f}K" if val >= 10_000 else f"{val / 1_000:.1f}K"
    return str(val)


def format_compact_usd(usd: float) -> str:
    val = max(0.0, float(usd))
    if val >= 100.0:
        return f"${val:.1f}"
    return f"${val:.2f}"
