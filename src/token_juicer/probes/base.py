"""Base schema and time-parsing helpers for quota telemetry probes."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Optional

from pydantic import BaseModel, Field

from token_juicer.models import PoolId


class ProbeReading(BaseModel):
    pool_id: PoolId
    source: str  # "codex_rpc" | "agy_cli" | "local"
    primary_used_pct: Optional[float] = None  # 0.0 - 100.0
    primary_reset_at: Optional[datetime] = None
    secondary_used_pct: Optional[float] = None  # 0.0 - 100.0 (weekly)
    secondary_reset_at: Optional[datetime] = None
    model_groups: dict[str, float] = Field(default_factory=dict)  # group -> remaining_pct
    raw_note: Optional[str] = None


def parse_reset_hint(value: Any, now: datetime) -> Optional[datetime]:
    """Parse ISO timestamps, epoch seconds, or relative strings like 'in 2h 15m'."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        if value > 1e12:
            value = value / 1000.0
        return datetime.fromtimestamp(value, tz=now.tzinfo)
    text = str(value).strip()
    if not text:
        return None
    # ISO-8601
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None and now.tzinfo is not None:
            dt = dt.replace(tzinfo=now.tzinfo)
        return dt
    except ValueError:
        pass
    # Relative: "in 2h 15m", "resets in 45m", "3 hours 10 minutes"
    hm = re.search(r"(\d+)\s*(?:h|hr|hrs|hour|hours)\b", text, re.IGNORECASE)
    mm = re.search(r"(\d+)\s*(?:m|min|mins|minute|minutes)\b", text, re.IGNORECASE)
    sm = re.search(r"(\d+)\s*(?:s|sec|secs|second|seconds)\b", text, re.IGNORECASE)
    dm = re.search(r"(\d+)\s*(?:d|day|days)\b", text, re.IGNORECASE)
    if dm or hm or mm or sm:
        days = int(dm.group(1)) if dm else 0
        hours = int(hm.group(1)) if hm else 0
        mins = int(mm.group(1)) if mm else 0
        secs = int(sm.group(1)) if sm else 0
        return now + timedelta(days=days, hours=hours, minutes=mins, seconds=secs)
    return None
