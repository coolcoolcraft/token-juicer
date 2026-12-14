"""Window-aligned local token usage scanner, LiteLLM-aligned pricing, and billing cycle payback."""

from __future__ import annotations

import calendar
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from token_juicer.config import JuicerConfig
from token_juicer.db import JuicerDB
from token_juicer.i18n import t
from token_juicer.models import PoolId, PoolState

LITELLM_PRICING_URL = (
    "https://raw.githubusercontent.com/BerriAI/litellm/main/"
    "model_prices_and_context_window.json"
)
LITELLM_CACHE_FILENAME = "litellm_pricing_cache.json"
LITELLM_CACHE_TTL_SECONDS = 24 * 3600
TIERED_THRESHOLD_TOKENS = 200_000

_PROVIDER_PREFIXES: tuple[str, ...] = (
    "",
    "openai/",
    "anthropic/",
    "gemini/",
    "google/",
    "vertex_ai/",
    "openrouter/openai/",
    "openrouter/anthropic/",
    "openrouter/google/",
    "azure/",
)

_EFFORT_SUFFIX_RE = re.compile(
    r"-(?:low|medium|high|xhigh|minimal|thinking|preview|latest)$"
)


@dataclass(frozen=True)
class ModelPricing:
    """Reference API pricing in USD per 1M tokens (including >200K tiered rates)."""

    input_per_m: float
    cache_read_per_m: float
    cache_write_per_m: float
    output_per_m: float
    input_above_200k_per_m: Optional[float] = None
    cache_read_above_200k_per_m: Optional[float] = None
    cache_write_above_200k_per_m: Optional[float] = None
    output_above_200k_per_m: Optional[float] = None

    def base_tuple(self) -> tuple[float, float, float, float]:
        return (
            self.input_per_m,
            self.cache_read_per_m,
            self.cache_write_per_m,
            self.output_per_m,
        )

    def to_compact_dict(self) -> dict[str, float]:
        out: dict[str, float] = {
            "in": self.input_per_m,
            "cr": self.cache_read_per_m,
            "cw": self.cache_write_per_m,
            "out": self.output_per_m,
        }
        if self.input_above_200k_per_m is not None:
            out["in_200k"] = self.input_above_200k_per_m
        if self.cache_read_above_200k_per_m is not None:
            out["cr_200k"] = self.cache_read_above_200k_per_m
        if self.cache_write_above_200k_per_m is not None:
            out["cw_200k"] = self.cache_write_above_200k_per_m
        if self.output_above_200k_per_m is not None:
            out["out_200k"] = self.output_above_200k_per_m
        return out

    @classmethod
    def from_compact_dict(cls, raw: dict[str, Any]) -> Optional["ModelPricing"]:
        try:
            r_in = float(raw["in"])
            r_out = float(raw["out"])
            r_cr = float(raw.get("cr", r_in))
            r_cw = float(raw.get("cw", r_in))
        except (KeyError, TypeError, ValueError):
            return None
        if r_in < 0 or r_out < 0 or r_cr < 0 or r_cw < 0:
            return None

        def _opt_float(key: str) -> Optional[float]:
            val = raw.get(key)
            if val is None:
                return None
            try:
                f = float(val)
                return f if f >= 0 else None
            except (TypeError, ValueError):
                return None

        return cls(
            input_per_m=r_in,
            cache_read_per_m=r_cr,
            cache_write_per_m=r_cw,
            output_per_m=r_out,
            input_above_200k_per_m=_opt_float("in_200k"),
            cache_read_above_200k_per_m=_opt_float("cr_200k"),
            cache_write_above_200k_per_m=_opt_float("cw_200k"),
            output_above_200k_per_m=_opt_float("out_200k"),
        )


@dataclass(frozen=True)
class PricingCatalog:
    """Loaded pricing catalog (LiteLLM live/cached or offline built-in)."""

    models: dict[str, ModelPricing]
    source: str  # "litellm_live" | "litellm_cache" | "offline_builtin"
    updated_at: Optional[str] = None

    def metadata(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "models_loaded": len(self.models),
            "updated_at": self.updated_at,
            "tiered_200k_enabled": True,
        }


# Offline reference API pricing in USD per 1M tokens.
# Used when LiteLLM pricing JSON is unavailable or for internal codename models
# not yet listed upstream (e.g. Antigravity gemini-4-* codenames).
_OFFLINE_PRICING_RULES: tuple[tuple[str, ModelPricing], ...] = (
    # OpenAI Codex / GPT-5 / GPT-6 / o-series
    ("gpt-5.4-mini", ModelPricing(0.75, 0.075, 0.75, 4.50)),
    ("gpt-5.4", ModelPricing(2.50, 0.25, 2.50, 15.00, 5.00, 0.50, 5.00, 22.50)),
    ("gpt-5.3-codex", ModelPricing(1.75, 0.175, 1.75, 14.00)),
    ("gpt-5.2-codex", ModelPricing(1.75, 0.175, 1.75, 14.00)),
    ("gpt-5.1-codex-mini", ModelPricing(0.25, 0.025, 0.25, 2.00)),
    ("gpt-5.1-codex", ModelPricing(1.25, 0.125, 1.25, 10.00)),
    ("gpt-5-mini", ModelPricing(0.25, 0.025, 0.25, 2.00)),
    ("gpt-5-nano", ModelPricing(0.05, 0.005, 0.05, 0.40)),
    ("gpt-5", ModelPricing(1.25, 0.125, 1.25, 10.00)),
    ("gpt-6", ModelPricing(2.50, 0.25, 2.50, 15.00, 5.00, 0.50, 5.00, 22.50)),
    ("codex-mini", ModelPricing(1.50, 0.375, 1.50, 6.00)),
    ("codex-auto-review", ModelPricing(1.75, 0.175, 1.75, 14.00)),
    ("o4-mini", ModelPricing(1.10, 0.275, 1.10, 4.40)),
    ("o3-mini", ModelPricing(1.10, 0.55, 1.10, 4.40)),
    ("o3", ModelPricing(2.00, 0.50, 2.00, 8.00)),
    ("gpt-4.1-mini", ModelPricing(0.40, 0.10, 0.40, 1.60)),
    ("gpt-4.1", ModelPricing(2.00, 0.50, 2.00, 8.00)),
    ("gpt-4o-mini", ModelPricing(0.15, 0.075, 0.15, 0.60)),
    ("gpt-4o", ModelPricing(2.50, 1.25, 2.50, 10.00)),
    # Google Gemini (including Antigravity codenames)
    ("gemini-4-neon", ModelPricing(2.00, 0.20, 2.00, 12.00, 4.00, 0.40, 4.00, 18.00)),
    ("gemini-4-carbon", ModelPricing(1.25, 0.125, 1.25, 10.00, 2.50, 0.25, 2.50, 15.00)),
    ("gemini-4-hydrogen", ModelPricing(0.30, 0.03, 0.30, 2.50)),
    ("gemini-3-pro", ModelPricing(2.00, 0.20, 2.00, 12.00, 4.00, 0.40, 4.00, 18.00)),
    ("gemini-3-flash", ModelPricing(0.30, 0.03, 0.30, 2.50)),
    ("gemini-2.5-pro", ModelPricing(1.25, 0.125, 1.25, 10.00, 2.50, 0.25, 2.50, 15.00)),
    ("gemini-2.5-flash", ModelPricing(0.30, 0.03, 0.30, 2.50)),
    ("gemini-2.0-flash", ModelPricing(0.10, 0.025, 0.10, 0.40)),
    # Anthropic Claude (e.g. via Antigravity 3P pool)
    ("claude-opus-4", ModelPricing(15.00, 1.50, 18.75, 75.00, 30.00, 3.00, 37.50, 112.50)),
    ("claude-sonnet-5", ModelPricing(3.00, 0.30, 3.75, 15.00, 6.00, 0.60, 7.50, 22.50)),
    ("claude-sonnet-4", ModelPricing(3.00, 0.30, 3.75, 15.00, 6.00, 0.60, 7.50, 22.50)),
    ("claude-3-7-sonnet", ModelPricing(3.00, 0.30, 3.75, 15.00)),
    ("claude-3-5-sonnet", ModelPricing(3.00, 0.30, 3.75, 15.00)),
    ("claude-haiku", ModelPricing(0.80, 0.08, 1.00, 4.00)),
)

_DEFAULT_PRICING_BY_PROVIDER: dict[str, ModelPricing] = {
    "codex": ModelPricing(1.25, 0.125, 1.25, 10.00),  # aligns with gpt-5 baseline
    "antigravity": ModelPricing(1.25, 0.125, 1.25, 10.00, 2.50, 0.25, 2.50, 15.00),
}

_MEMORY_CATALOG_CACHE: dict[str, tuple[float, PricingCatalog]] = {}
_MEMORY_CATALOG_TTL_SECONDS = 300.0


def parse_litellm_pricing_json(raw: dict[str, Any]) -> dict[str, ModelPricing]:
    """Extract chat/completion model pricing (per 1M tokens) from LiteLLM's JSON."""
    parsed: dict[str, ModelPricing] = {}
    if not isinstance(raw, dict):
        return parsed

    for model_key, entry in raw.items():
        if not isinstance(model_key, str) or model_key == "sample_spec":
            continue
        if not isinstance(entry, dict):
            continue
        mode = str(entry.get("mode") or "").lower()
        if mode and mode not in ("chat", "completion", "responses"):
            continue

        raw_in = entry.get("input_cost_per_token")
        raw_out = entry.get("output_cost_per_token")
        if raw_in is None and raw_out is None:
            continue
        try:
            in_per_m = round(float(raw_in or 0.0) * 1_000_000.0, 6)
            out_per_m = round(float(raw_out or 0.0) * 1_000_000.0, 6)
        except (TypeError, ValueError):
            continue
        if in_per_m < 0 or out_per_m < 0 or (in_per_m == 0 and out_per_m == 0):
            continue

        def _per_m(field: str, fallback: Optional[float] = None) -> Optional[float]:
            val = entry.get(field)
            if val is None:
                return fallback
            try:
                f = round(float(val) * 1_000_000.0, 6)
                return f if f >= 0 else fallback
            except (TypeError, ValueError):
                return fallback

        cr_per_m = _per_m("cache_read_input_token_cost", in_per_m)
        cw_per_m = _per_m("cache_creation_input_token_cost", in_per_m)
        in_200k = _per_m("input_cost_per_token_above_200k_tokens")
        cr_200k = _per_m("cache_read_input_token_cost_above_200k_tokens")
        cw_200k = _per_m("cache_creation_input_token_cost_above_200k_tokens")
        out_200k = _per_m("output_cost_per_token_above_200k_tokens")

        key_norm = model_key.strip().lower()
        if not key_norm:
            continue
        parsed[key_norm] = ModelPricing(
            input_per_m=in_per_m,
            cache_read_per_m=cr_per_m if cr_per_m is not None else in_per_m,
            cache_write_per_m=cw_per_m if cw_per_m is not None else in_per_m,
            output_per_m=out_per_m,
            input_above_200k_per_m=in_200k,
            cache_read_above_200k_per_m=cr_200k,
            cache_write_above_200k_per_m=cw_200k,
            output_above_200k_per_m=out_200k,
        )
    return parsed


def _read_pricing_disk_cache(cache_path: Path) -> Optional[tuple[float, PricingCatalog]]:
    if not cache_path.is_file():
        return None
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    raw_models = payload.get("models")
    if not isinstance(raw_models, dict) or not raw_models:
        return None

    models: dict[str, ModelPricing] = {}
    for k, v in raw_models.items():
        if isinstance(k, str) and isinstance(v, dict):
            spec = ModelPricing.from_compact_dict(v)
            if spec is not None:
                models[k] = spec
    if not models:
        return None

    try:
        fetched_ts = float(payload.get("fetched_at_ts") or cache_path.stat().st_mtime)
    except (OSError, TypeError, ValueError):
        fetched_ts = 0.0
    updated_at = str(payload.get("updated_at") or "") or None
    return fetched_ts, PricingCatalog(
        models=models,
        source="litellm_cache",
        updated_at=updated_at,
    )


def _write_pricing_disk_cache(
    cache_path: Path, models: dict[str, ModelPricing], fetched_ts: float, updated_at: str
) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "source": "litellm",
            "fetched_at_ts": fetched_ts,
            "updated_at": updated_at,
            "models": {k: v.to_compact_dict() for k, v in models.items()},
        }
        tmp_path = cache_path.with_suffix(".tmp")
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        tmp_path.replace(cache_path)
    except OSError:
        pass


def _fetch_litellm_pricing_raw(timeout: float = 4.0) -> Optional[dict[str, Any]]:
    from token_juicer.updater import _build_ssl_context

    req = urllib.request.Request(
        LITELLM_PRICING_URL,
        headers={
            "Accept": "application/json",
            "User-Agent": "TokenJuicer-PricingSync",
        },
    )
    try:
        with urllib.request.urlopen(
            req, timeout=timeout, context=_build_ssl_context()
        ) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
            return raw if isinstance(raw, dict) else None
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return None


def load_litellm_pricing_catalog(
    cache_dir: Optional[Path] = None,
    *,
    allow_network: bool = True,
    ttl_seconds: float = LITELLM_CACHE_TTL_SECONDS,
    timeout: float = 4.0,
) -> PricingCatalog:
    """Load LiteLLM pricing catalog with 24h disk cache and silent offline fallback."""
    base_dir = cache_dir or (Path.home() / ".token_juicer")
    cache_key = str(base_dir)
    now_ts = time.time()

    mem = _MEMORY_CATALOG_CACHE.get(cache_key)
    if mem is not None and (now_ts - mem[0]) < _MEMORY_CATALOG_TTL_SECONDS:
        if not allow_network or mem[1].source != "offline_builtin":
            return mem[1]

    cache_path = base_dir / LITELLM_CACHE_FILENAME
    disk_cached = _read_pricing_disk_cache(cache_path)
    if disk_cached is not None:
        fetched_ts, catalog = disk_cached
        if (now_ts - fetched_ts) < ttl_seconds or not allow_network:
            _MEMORY_CATALOG_CACHE[cache_key] = (now_ts, catalog)
            return catalog

    if allow_network:
        raw = _fetch_litellm_pricing_raw(timeout=timeout)
        if raw is not None:
            models = parse_litellm_pricing_json(raw)
            if models:
                updated_at = datetime.now(timezone.utc).isoformat()
                _write_pricing_disk_cache(cache_path, models, now_ts, updated_at)
                catalog = PricingCatalog(
                    models=models,
                    source="litellm_live",
                    updated_at=updated_at,
                )
                _MEMORY_CATALOG_CACHE[cache_key] = (now_ts, catalog)
                return catalog

    if disk_cached is not None:
        _MEMORY_CATALOG_CACHE[cache_key] = (now_ts, disk_cached[1])
        return disk_cached[1]

    fallback = PricingCatalog(models={}, source="offline_builtin", updated_at=None)
    _MEMORY_CATALOG_CACHE[cache_key] = (now_ts, fallback)
    return fallback


def _is_boundary_prefix(text: str, prefix: str) -> bool:
    if text == prefix:
        return True
    if not text.startswith(prefix):
        return False
    nxt = text[len(prefix)]
    return nxt in ("-", ".", "/", "@", ":", "_")


def _lookup_in_catalog(
    norm: str, catalog: Optional[PricingCatalog]
) -> Optional[ModelPricing]:
    if not catalog or not catalog.models or not norm:
        return None
    models = catalog.models

    # Build candidate normalized names (exact first, then effort-suffix stripped)
    candidates = [norm]
    stripped = _EFFORT_SUFFIX_RE.sub("", norm)
    if stripped and stripped != norm:
        candidates.append(stripped)
    # Handle dot/hyphen equivalence for Claude versions (e.g. claude-sonnet-4.5 <-> claude-sonnet-4-5)
    for c in list(candidates):
        if "claude" in c and "." in c:
            alt = c.replace(".", "-")
            if alt not in candidates:
                candidates.append(alt)

    # 1. Exact match (bare or provider-prefixed)
    for cand in candidates:
        for pref in _PROVIDER_PREFIXES:
            hit = models.get(f"{pref}{cand}")
            if hit is not None:
                return hit

    # 2. Longest boundary-prefix match (matching ccusage/tokscale fallback)
    best_len = 0
    best_hit: Optional[ModelPricing] = None
    for cand in candidates:
        for pref in _PROVIDER_PREFIXES:
            full_cand = f"{pref}{cand}"
            for key, spec in models.items():
                if len(key) <= best_len:
                    continue
                if _is_boundary_prefix(full_cand, key) or _is_boundary_prefix(key, full_cand):
                    # Prefer keys that are prefixes of our candidate (versioned model -> base entry)
                    if _is_boundary_prefix(full_cand, key):
                        best_len = len(key)
                        best_hit = spec
    return best_hit


def lookup_model_pricing_spec(
    model: str,
    provider: str = "codex",
    catalog: Optional[PricingCatalog] = None,
) -> ModelPricing:
    """Resolve full ModelPricing (including >200K tiers) following ccusage/LiteLLM order."""
    norm = (model or "").strip().lower()
    if norm:
        hit = _lookup_in_catalog(norm, catalog)
        if hit is not None:
            return hit

        # Offline built-in table (longest boundary-prefix match)
        best_len = 0
        best_spec: Optional[ModelPricing] = None
        for prefix, spec in _OFFLINE_PRICING_RULES:
            if _is_boundary_prefix(norm, prefix) and len(prefix) > best_len:
                best_len = len(prefix)
                best_spec = spec
        if best_spec is not None:
            return best_spec

        # Family heuristics for unseen variants / internal codenames
        if "opus" in norm:
            return ModelPricing(15.00, 1.50, 18.75, 75.00, 30.00, 3.00, 37.50, 112.50)
        if "sonnet" in norm or "claude" in norm:
            return ModelPricing(3.00, 0.30, 3.75, 15.00, 6.00, 0.60, 7.50, 22.50)
        if "haiku" in norm:
            return ModelPricing(0.80, 0.08, 1.00, 4.00)
        if "flash" in norm or "mini" in norm or "hydrogen" in norm:
            return ModelPricing(0.30, 0.03, 0.30, 2.50)
        if "gemini" in norm:
            return ModelPricing(1.25, 0.125, 1.25, 10.00, 2.50, 0.25, 2.50, 15.00)
        if "gpt" in norm or "codex" in norm:
            return ModelPricing(1.25, 0.125, 1.25, 10.00)

    return _DEFAULT_PRICING_BY_PROVIDER.get(
        provider, ModelPricing(1.25, 0.125, 1.25, 10.00)
    )


def lookup_model_pricing(
    model: str,
    provider: str = "codex",
    catalog: Optional[PricingCatalog] = None,
) -> tuple[float, float, float, float]:
    """Return base (fresh_input, cached_read, cache_write, output) USD per 1M tokens."""
    return lookup_model_pricing_spec(model, provider, catalog=catalog).base_tuple()


def _tiered_bucket_cost(
    tokens: int,
    base_per_m: float,
    above_200k_per_m: Optional[float],
    threshold: int = TIERED_THRESHOLD_TOKENS,
) -> float:
    """Compute ccusage-style split-tier cost for a single token bucket."""
    tok = max(0, int(tokens))
    if tok <= 0:
        return 0.0
    if above_200k_per_m is not None and tok > threshold:
        base_tok = threshold
        over_tok = tok - threshold
        return (base_tok * base_per_m + over_tok * above_200k_per_m) / 1_000_000.0
    return (tok * base_per_m) / 1_000_000.0


def estimate_cost_usd(
    *,
    model: str,
    provider: str,
    fresh_input_tokens: int,
    cached_input_tokens: int,
    cache_write_tokens: int,
    output_tokens: int,
    catalog: Optional[PricingCatalog] = None,
) -> float:
    """Compute reference API cost in USD with cache discounts and >200K tiered rates."""
    spec = lookup_model_pricing_spec(model, provider, catalog=catalog)
    usd = (
        _tiered_bucket_cost(
            fresh_input_tokens, spec.input_per_m, spec.input_above_200k_per_m
        )
        + _tiered_bucket_cost(
            cached_input_tokens,
            spec.cache_read_per_m,
            spec.cache_read_above_200k_per_m,
        )
        + _tiered_bucket_cost(
            cache_write_tokens,
            spec.cache_write_per_m,
            spec.cache_write_above_200k_per_m,
        )
        + _tiered_bucket_cost(
            output_tokens, spec.output_per_m, spec.output_above_200k_per_m
        )
    )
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
    now: datetime, billing_day: Optional[int], *, lang: str = "zh"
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
            label=t("usage.last_30d", lang),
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
    label = t(
        "usage.cycle_range",
        lang,
        sm=start.month,
        sd=start.day,
        em=end.month,
        ed=end.day,
    )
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
    pricing_catalog: Optional[PricingCatalog] = None,
) -> tuple[list[dict[str, Any]], int, Optional[str], Optional[dict[str, int]]]:
    """Incrementally parse a Codex rollout JSONL file from `start_offset`."""
    events: list[dict[str, Any]] = []
    cur_model = last_model or "gpt-5"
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
                    # On first event (or forked subagent session), prefer last_token_usage
                    # so copied parent cumulative history is not double-counted.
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

            # OpenAI input_tokens includes cached_input_tokens; defensively clamp
            # cached_input_tokens <= input_tokens (matching ccusage/tokenmeter).
            d_cache_r = min(d_cache_r, d_in)
            d_cache_w = min(d_cache_w, max(0, d_in - d_cache_r))
            fresh_in = max(0, d_in - d_cache_r - d_cache_w)

            # Note: reasoning_output_tokens is already included inside OpenAI output_tokens;
            # store separately for visibility without double-billing.
            cost = estimate_cost_usd(
                model=cur_model,
                provider="codex",
                fresh_input_tokens=fresh_in,
                cached_input_tokens=d_cache_r,
                cache_write_tokens=d_cache_w,
                output_tokens=d_out,
                catalog=pricing_catalog,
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
    pricing_catalog: Optional[PricingCatalog] = None,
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
            cache_w = _safe_int(
                obj.get("cache_write_tokens") or obj.get("cache_creation_tokens")
            )
            out_tok = _safe_int(obj.get("output_tokens"))
            reason_tok = _safe_int(
                obj.get("reasoning_tokens") or obj.get("thinking_tokens")
            )

            if in_tok == 0 and out_tok == 0 and cache_r == 0 and cache_w == 0:
                continue

            # Defensively clamp cache_read_tokens <= input_tokens
            cache_r = min(cache_r, in_tok)
            fresh_in = max(0, in_tok - cache_r)
            pool_id = _route_antigravity_pool(cur_model)
            cost = estimate_cost_usd(
                model=cur_model,
                provider="antigravity",
                fresh_input_tokens=fresh_in,
                cached_input_tokens=cache_r,
                cache_write_tokens=cache_w,
                output_tokens=out_tok,
                catalog=pricing_catalog,
            )
            events.append(
                {
                    "file_path": file_key,
                    "provider": "antigravity",
                    "pool_id": pool_id,
                    "model": cur_model,
                    "ts": _parse_iso_utc(
                        obj.get("created_at") or obj.get("timestamp"), mtime
                    ),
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
    pricing_catalog: Optional[PricingCatalog] = None,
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
                    pricing_catalog=pricing_catalog,
                )
            else:
                evs, new_off, new_model = scan_antigravity_file(
                    path,
                    start_offset=start_offset,
                    last_model=last_model,
                    pricing_catalog=pricing_catalog,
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
    pricing_catalog: Optional[PricingCatalog] = None,
    allow_network_pricing: Optional[bool] = None,
) -> dict[str, Any]:
    """Build window-aligned (5h, 7d, billing cycle) usage & payback report."""
    ts_now = now or datetime.now().astimezone()
    allow_net = sync_logs if allow_network_pricing is None else allow_network_pricing
    catalog = pricing_catalog or load_litellm_pricing_catalog(
        cache_dir=config.home_dir,
        allow_network=allow_net,
    )

    scan_stats = {"scanned_files": 0, "new_events": 0}
    if sync_logs:
        scan_stats = sync_local_token_usage(
            db,
            codex_sessions_dir=codex_sessions_dir,
            antigravity_brain_dir=antigravity_brain_dir,
            pricing_catalog=catalog,
        )

    lang = config.effective_language()
    pools_by_id = {p.pool_id: p for p in db.list_pools()}
    codex_fee, codex_bday = config.get_provider_billing("codex")
    agy_fee, agy_bday = config.get_provider_billing("antigravity")
    cycles = {
        "codex": compute_billing_cycle(ts_now, codex_bday, lang=lang),
        "antigravity": compute_billing_cycle(ts_now, agy_bday, lang=lang),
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
            "window_5h": _build_window_bucket(rows_5h, start=w5_start, end=w5_end, label=t("usage.win_5h", lang)),
            "window_7d": _build_window_bucket(rows_7d, start=w7_start, end=w7_end, label=t("usage.win_7d", lang)),
            "cycle": _build_window_bucket(rows_cyc, start=cyc.start, end=cyc.end, label=cyc.label),
        }

    provider_meta = (
        ("codex", "Codex (OpenAI)", codex_fee, codex_bday),
        ("antigravity", "Antigravity (Google)", agy_fee, agy_bday),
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
        "pricing": catalog.metadata(),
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
