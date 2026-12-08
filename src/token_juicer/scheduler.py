"""Dual-bucket (5h x 7d / daily) scheduler with weekly exhaustion clamping."""

from __future__ import annotations

import re
import subprocess
import sys
from datetime import datetime, timedelta
from typing import Optional

from token_juicer.config import JuicerConfig
from token_juicer.models import (
    PoolDecision,
    PoolEvaluation,
    PoolId,
    PoolState,
    WeeklyPaceMode,
)


class HumanActivityMonitor:
    """Detects whether the human is actively using macOS keyboard/mouse."""

    def __init__(self, idle_threshold_seconds: int = 180) -> None:
        self.idle_threshold_seconds = idle_threshold_seconds

    def get_idle_seconds(self) -> Optional[float]:
        if sys.platform != "darwin":
            return None
        try:
            proc = subprocess.run(
                ["ioreg", "-c", "IOHIDSystem"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            match = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', proc.stdout)
            if not match:
                return None
            return int(match.group(1)) / 1_000_000_000.0
        except (subprocess.TimeoutExpired, OSError, ValueError):
            return None

    def is_human_active(self) -> bool:
        idle = self.get_idle_seconds()
        if idle is None:
            return False
        return idle < self.idle_threshold_seconds


def parse_rate_limit_reset(text: str, now: datetime) -> Optional[datetime]:
    """Parse Codex/Google rate-limit messages into a concrete reset datetime."""
    if not text:
        return None

    # 1. ISO-8601 timestamp anywhere in text
    iso_match = re.search(
        r"(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)",
        text,
    )
    if iso_match:
        raw = iso_match.group(1).replace(" ", "T").replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(raw)
            if dt.tzinfo is None and now.tzinfo is not None:
                dt = dt.replace(tzinfo=now.tzinfo)
            return dt
        except ValueError:
            pass

    # 2. Codex CLI style: "Try again at Dec 8, 2026 2:30 PM" or "Dec 8, 2026, 2:30 PM"
    mdy = re.search(
        r"(?:try again at|resets? at)\s+([A-Z][a-z]{2,8}\s+\d{1,2},?\s+\d{4},?\s+\d{1,2}:\d{2}\s*(?:AM|PM))",
        text,
        re.IGNORECASE,
    )
    if mdy:
        cleaned = re.sub(r",", "", mdy.group(1))
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        for fmt in ("%b %d %Y %I:%M %p", "%B %d %Y %I:%M %p"):
            try:
                dt = datetime.strptime(cleaned, fmt)
                return dt.replace(tzinfo=now.tzinfo)
            except ValueError:
                continue

    # 3. Relative durations: "in 2 hours 15 minutes", "in 45m", "retry after 300s"
    rel_block = re.search(
        r"(?:in|after)\s+((?:\d+\s*(?:hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\s*,?\s*)+)",
        text,
        re.IGNORECASE,
    )
    if rel_block:
        seg = rel_block.group(1)
        hm = re.search(r"(\d+)\s*(?:hours?|hrs?|h)\b", seg, re.IGNORECASE)
        mm = re.search(r"(\d+)\s*(?:minutes?|mins?|m)\b", seg, re.IGNORECASE)
        sm = re.search(r"(\d+)\s*(?:seconds?|secs?|s)\b", seg, re.IGNORECASE)
        hours = int(hm.group(1)) if hm else 0
        mins = int(mm.group(1)) if mm else 0
        secs = int(sm.group(1)) if sm else 0
        if hours or mins or secs:
            return now + timedelta(hours=hours, minutes=mins, seconds=secs)

    # 4. Time of day: "Try again at 14:30" or "resets at 2:30 PM"
    tod = re.search(
        r"(?:try again at|resets? at)\s+(\d{1,2}:\d{2}(?:\s*(?:AM|PM))?)",
        text,
        re.IGNORECASE,
    )
    if tod:
        raw_t = re.sub(r"\s+", " ", tod.group(1).strip().upper())
        for fmt in ("%H:%M", "%I:%M %p", "%I:%M%p"):
            try:
                parsed_t = datetime.strptime(raw_t, fmt).time()
                candidate = datetime.combine(now.date(), parsed_t, tzinfo=now.tzinfo)
                if candidate <= now:
                    candidate += timedelta(days=1)
                return candidate
            except ValueError:
                continue

    return None


def rollover_expired_windows(pool: PoolState, now: datetime) -> bool:
    """Reset expired daily, 5h, cooldown, or weekly windows in-place. Returns True if mutated."""
    changed = False

    if pool.cooldown_until is not None and now >= pool.cooldown_until:
        pool.cooldown_until = None
        changed = True

    if pool.window_type == "daily":
        if pool.window_reset_at is None or now >= pool.window_reset_at:
            tomorrow = now.date() + timedelta(days=1)
            pool.window_used_units = 0.0
            pool.window_started_at = now
            pool.window_reset_at = datetime.combine(tomorrow, datetime.min.time(), tzinfo=now.tzinfo)
            changed = True
    elif pool.window_type == "5h":
        if pool.window_reset_at is not None and now >= pool.window_reset_at:
            pool.window_used_units = 0.0
            pool.window_started_at = None
            pool.window_reset_at = None
            changed = True

    if pool.weekly_capacity_units is not None:
        if pool.weekly_reset_at is None or now >= pool.weekly_reset_at:
            pool.weekly_used_units = 0.0
            pool.weekly_reset_at = now + timedelta(days=7)
            changed = True

    return changed


def evaluate_weekly_pace(
    pool: PoolState, config: JuicerConfig, now: datetime
) -> WeeklyPaceMode:
    """Compute weekly budget pace mode to protect 7-day caps."""
    if not pool.weekly_capacity_units or pool.weekly_capacity_units <= 0:
        return WeeklyPaceMode.NORMAL

    remaining_units = max(0.0, pool.weekly_capacity_units - pool.weekly_used_units)
    remaining_pct = (remaining_units / pool.weekly_capacity_units) * 100.0

    if remaining_pct <= 0.0:
        return WeeklyPaceMode.HARD_STOP

    reset_at = pool.weekly_reset_at or (now + timedelta(days=7))
    hours_left = max(0.0, (reset_at - now).total_seconds() / 3600.0)

    # Final pour window (e.g. last 24h before weekly reset) with surplus remaining
    if hours_left <= config.weekly_pour_hours and remaining_pct > 10.0:
        return WeeklyPaceMode.POUR_MODE

    if remaining_pct <= 10.0:
        return WeeklyPaceMode.HARD_STOP

    # Dynamic linear pace check across 7-day (168h) cycle
    elapsed_fraction = max(0.0, min(1.0, (168.0 - hours_left) / 168.0))
    used_pct = 100.0 - remaining_pct
    ideal_used_pct = elapsed_fraction * 100.0

    # Hard reserve guardrail before final pour window
    min_reserve_needed = (1.0 - elapsed_fraction) * config.weekly_human_reserve_pct
    if remaining_pct < min_reserve_needed:
        return WeeklyPaceMode.HARD_STOP

    if used_pct > ideal_used_pct + 15.0:
        return WeeklyPaceMode.THROTTLE_LIGHT

    return WeeklyPaceMode.NORMAL


def _is_in_primer_window(config: JuicerConfig, now: datetime) -> bool:
    if not config.morning_primer_enabled:
        return False
    if config.primer_weekdays_only and now.weekday() >= 5:
        return False
    try:
        hh, mm = [int(x) for x in config.morning_primer_time.split(":", 1)]
    except ValueError:
        hh, mm = 6, 30
    start = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    end = start + timedelta(minutes=20)
    return start <= now <= end


def _select_antigravity_tier(
    pool: PoolState, config: JuicerConfig, weekly_pace: WeeklyPaceMode
) -> Optional[str]:
    if pool.pool_id == PoolId.ANTIGRAVITY_GEMINI:
        return (
            config.antigravity_gemini_light_model
            if weekly_pace == WeeklyPaceMode.THROTTLE_LIGHT
            else config.antigravity_gemini_model
        )
    if pool.pool_id == PoolId.ANTIGRAVITY_3P:
        return (
            config.antigravity_3p_light_model
            if weekly_pace == WeeklyPaceMode.THROTTLE_LIGHT
            else config.antigravity_3p_model
        )
    return None


def evaluate_pool(
    pool: PoolState,
    config: JuicerConfig,
    now: datetime,
    human_active: bool = False,
) -> PoolEvaluation:
    """Evaluate a pool's current scheduling decision with exhaustion clamping."""
    rollover_expired_windows(pool, now)

    raw_window_rem_pct = max(
        0.0,
        min(100.0, ((pool.window_capacity_units - pool.window_used_units) / pool.window_capacity_units) * 100.0),
    )
    weekly_rem_pct: Optional[float] = None
    if pool.weekly_capacity_units and pool.weekly_capacity_units > 0:
        weekly_rem_pct = max(
            0.0,
            min(
                100.0,
                ((pool.weekly_capacity_units - pool.weekly_used_units) / pool.weekly_capacity_units)
                * 100.0,
            ),
        )

    sec_to_win = (
        max(0, int((pool.window_reset_at - now).total_seconds()))
        if pool.window_reset_at is not None
        else None
    )
    sec_to_week = (
        max(0, int((pool.weekly_reset_at - now).total_seconds()))
        if pool.weekly_reset_at is not None
        else None
    )

    weekly_pace = evaluate_weekly_pace(pool, config, now)
    rec_tier = _select_antigravity_tier(pool, config, weekly_pace)

    # Weekly Exhaustion Clamping: if 7d weekly pool is exhausted (<= 0%),
    # clamp 5h availability to 0% even if the 5h slot reports 99%-100% remaining.
    if weekly_rem_pct is not None and weekly_rem_pct <= 0.0:
        return PoolEvaluation(
            pool_id=pool.pool_id,
            decision=PoolDecision.WEEKLY_HARD_STOP,
            can_execute=False,
            weekly_pace=WeeklyPaceMode.HARD_STOP,
            window_remaining_pct=0.0,
            weekly_remaining_pct=0.0,
            seconds_to_window_reset=sec_to_win,
            seconds_to_weekly_reset=sec_to_week,
            reason="周配额已归零，已触发周耗尽钳位（5h 槽位强制钳位 0%）",
            clamped_by_weekly=True,
            probe_source=pool.probe_source,
            recommended_model_tier=rec_tier,
        )

    # Cooldown check (calibrated after 429 / usage limit)
    if pool.cooldown_until is not None and now < pool.cooldown_until:
        rem_cd = int((pool.cooldown_until - now).total_seconds())
        return PoolEvaluation(
            pool_id=pool.pool_id,
            decision=PoolDecision.COOLDOWN,
            can_execute=False,
            weekly_pace=weekly_pace,
            window_remaining_pct=round(raw_window_rem_pct, 2),
            weekly_remaining_pct=round(weekly_rem_pct, 2) if weekly_rem_pct is not None else None,
            seconds_to_window_reset=sec_to_win,
            seconds_to_weekly_reset=sec_to_week,
            reason=f"限流冷却中（剩余 {rem_cd // 60}m {rem_cd % 60}s）",
            probe_source=pool.probe_source,
            recommended_model_tier=rec_tier,
        )

    # 5h pools (Codex 5h, Antigravity Gemini 5h, Antigravity Claude/GPT 5h)
    if weekly_pace == WeeklyPaceMode.HARD_STOP:
        return PoolEvaluation(
            pool_id=pool.pool_id,
            decision=PoolDecision.WEEKLY_HARD_STOP,
            can_execute=False,
            weekly_pace=weekly_pace,
            window_remaining_pct=round(raw_window_rem_pct, 2),
            weekly_remaining_pct=round(weekly_rem_pct, 2) if weekly_rem_pct is not None else None,
            seconds_to_window_reset=sec_to_win,
            seconds_to_weekly_reset=sec_to_week,
            reason="已触达 7 天周配额安全保护线，暂停后台榨汁以保留真人额度",
            probe_source=pool.probe_source,
            recommended_model_tier=rec_tier,
        )

    if raw_window_rem_pct <= 0.0:
        return PoolEvaluation(
            pool_id=pool.pool_id,
            decision=PoolDecision.EXHAUSTED,
            can_execute=False,
            weekly_pace=weekly_pace,
            window_remaining_pct=0.0,
            weekly_remaining_pct=round(weekly_rem_pct, 2) if weekly_rem_pct is not None else None,
            seconds_to_window_reset=sec_to_win,
            seconds_to_weekly_reset=sec_to_week,
            reason="当前 5h 窗口已耗尽，等待窗口重置",
            probe_source=pool.probe_source,
            recommended_model_tier=rec_tier,
        )

    # Morning Phase Primer (06:30–06:50 when no active 5h window yet today)
    today_str = now.strftime("%Y-%m-%d")
    if (
        _is_in_primer_window(config, now)
        and pool.window_reset_at is None
        and pool.last_primer_date != today_str
    ):
        return PoolEvaluation(
            pool_id=pool.pool_id,
            decision=PoolDecision.PRIMER,
            can_execute=True,
            weekly_pace=weekly_pace,
            window_remaining_pct=round(raw_window_rem_pct, 2),
            weekly_remaining_pct=round(weekly_rem_pct, 2) if weekly_rem_pct is not None else None,
            seconds_to_window_reset=sec_to_win,
            seconds_to_weekly_reset=sec_to_week,
            reason=f"命中 {config.morning_primer_time} 早高峰相位对齐窗口，执行极简开窗点火",
            probe_source=pool.probe_source,
            recommended_model_tier=rec_tier,
        )

    # Last-Minute Sprint (< 45 min left & >= 20% unused)
    if (
        sec_to_win is not None
        and sec_to_win <= config.last_minute_sprint_mins * 60
        and raw_window_rem_pct >= config.last_minute_min_remaining_pct
    ):
        return PoolEvaluation(
            pool_id=pool.pool_id,
            decision=PoolDecision.SPRINT,
            can_execute=True,
            weekly_pace=weekly_pace,
            window_remaining_pct=round(raw_window_rem_pct, 2),
            weekly_remaining_pct=round(weekly_rem_pct, 2) if weekly_rem_pct is not None else None,
            seconds_to_window_reset=sec_to_win,
            seconds_to_weekly_reset=sec_to_week,
            reason=f"临期冲刺：距 5h 重置仅剩 {sec_to_win // 60} 分钟且剩余 {raw_window_rem_pct:.0f}%，解锁保留水位",
            allow_light_only=(weekly_pace == WeeklyPaceMode.THROTTLE_LIGHT),
            probe_source=pool.probe_source,
            recommended_model_tier=rec_tier,
        )

    is_work_hours = config.work_hours_start <= now.hour < config.work_hours_end

    if is_work_hours and human_active:
        return PoolEvaluation(
            pool_id=pool.pool_id,
            decision=PoolDecision.HUMAN_ACTIVE_YIELD,
            can_execute=False,
            weekly_pace=weekly_pace,
            window_remaining_pct=round(raw_window_rem_pct, 2),
            weekly_remaining_pct=round(weekly_rem_pct, 2) if weekly_rem_pct is not None else None,
            seconds_to_window_reset=sec_to_win,
            seconds_to_weekly_reset=sec_to_week,
            reason="检测到真人正在活跃操作，5h 池后台任务立即避让",
            probe_source=pool.probe_source,
            recommended_model_tier=rec_tier,
        )

    if weekly_pace == WeeklyPaceMode.THROTTLE_LIGHT:
        if pool.pool_id in (PoolId.ANTIGRAVITY_GEMINI, PoolId.ANTIGRAVITY_3P):
            return PoolEvaluation(
                pool_id=pool.pool_id,
                decision=PoolDecision.NIGHT_RUN if not is_work_hours else PoolDecision.IDLE_FILL,
                can_execute=True,
                weekly_pace=weekly_pace,
                window_remaining_pct=round(raw_window_rem_pct, 2),
                weekly_remaining_pct=round(weekly_rem_pct, 2) if weekly_rem_pct is not None else None,
                seconds_to_window_reset=sec_to_win,
                seconds_to_weekly_reset=sec_to_week,
                reason=f"周消耗偏快，已降档为 {rec_tier} 轻量执行",
                allow_light_only=True,
                probe_source=pool.probe_source,
                recommended_model_tier=rec_tier,
            )
        return PoolEvaluation(
            pool_id=pool.pool_id,
            decision=PoolDecision.WEEKLY_THROTTLED,
            can_execute=False,
            weekly_pace=weekly_pace,
            window_remaining_pct=round(raw_window_rem_pct, 2),
            weekly_remaining_pct=round(weekly_rem_pct, 2) if weekly_rem_pct is not None else None,
            seconds_to_window_reset=sec_to_win,
            seconds_to_weekly_reset=sec_to_week,
            reason="周消耗高于线性配速线，暂停 Codex 非临期后台榨汁",
            probe_source=pool.probe_source,
            recommended_model_tier=rec_tier,
        )

    if not is_work_hours:
        return PoolEvaluation(
            pool_id=pool.pool_id,
            decision=PoolDecision.NIGHT_RUN,
            can_execute=True,
            weekly_pace=weekly_pace,
            window_remaining_pct=round(raw_window_rem_pct, 2),
            weekly_remaining_pct=round(weekly_rem_pct, 2) if weekly_rem_pct is not None else None,
            seconds_to_window_reset=sec_to_win,
            seconds_to_weekly_reset=sec_to_week,
            reason=(
                "周重置前 24h 倾泻模式（POUR_MODE）"
                if weekly_pace == WeeklyPaceMode.POUR_MODE
                else "非工作时段无人满窗，允许执行异步任务"
            ),
            probe_source=pool.probe_source,
            recommended_model_tier=rec_tier,
        )

    # Work hours + human idle: enforce interactive reserve
    if raw_window_rem_pct > config.interactive_reserve_pct:
        return PoolEvaluation(
            pool_id=pool.pool_id,
            decision=PoolDecision.IDLE_FILL,
            can_execute=True,
            weekly_pace=weekly_pace,
            window_remaining_pct=round(raw_window_rem_pct, 2),
            weekly_remaining_pct=round(weekly_rem_pct, 2) if weekly_rem_pct is not None else None,
            seconds_to_window_reset=sec_to_win,
            seconds_to_weekly_reset=sec_to_week,
            reason=f"工作时段空闲且水位 ({raw_window_rem_pct:.0f}%) 高于保留线 ({config.interactive_reserve_pct:.0f}%)",
            probe_source=pool.probe_source,
            recommended_model_tier=rec_tier,
        )

    return PoolEvaluation(
        pool_id=pool.pool_id,
        decision=PoolDecision.RESERVED_FOR_HUMAN,
        can_execute=False,
        weekly_pace=weekly_pace,
        window_remaining_pct=round(raw_window_rem_pct, 2),
        weekly_remaining_pct=round(weekly_rem_pct, 2) if weekly_rem_pct is not None else None,
        seconds_to_window_reset=sec_to_win,
        seconds_to_weekly_reset=sec_to_week,
        reason=f"已触及白天真人保留水位（{config.interactive_reserve_pct:.0f}%），留给实时交互",
        probe_source=pool.probe_source,
        recommended_model_tier=rec_tier,
    )
