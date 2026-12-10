"""Domain models for TokenJuicer."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class PoolId(str, Enum):
    CODEX_5H = "codex_5h"
    ANTIGRAVITY_GEMINI = "antigravity_gemini"
    ANTIGRAVITY_3P = "antigravity_3p"


class PoolSpec(BaseModel):
    """Declarative specification for a quota pool (decouples scheduler from hardcoded provider names)."""

    pool_id: PoolId
    provider: str
    display_name: str
    window_type: str = "5h"  # "5h" | "daily" | "monthly"
    window_capacity_units: float = 100.0
    weekly_capacity_units: Optional[float] = 700.0
    default_model: Optional[str] = None
    light_model: Optional[str] = None
    supports_light_throttle: bool = False


class RecipeType(str, Enum):
    CROSS_REVIEW = "cross_review"
    DUAL_PROTOTYPE = "dual_prototype"
    UNIT_TEST_GEN = "unit_test_gen"
    KNOWLEDGE_REFINERY = "knowledge_refinery"
    PRIMER_PING = "primer_ping"
    CUSTOM = "custom"


class TaskPriority(int, Enum):
    P1_PRESTAGE = 1
    P2_EVERGREEN = 2
    P3_FILLER = 3


class TaskStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    HARVEST_READY = "harvest_ready"
    HARVESTED = "harvested"
    DISCARDED = "discarded"
    FAILED = "failed"
    DEFERRED = "deferred"


class PoolDecision(str, Enum):
    PRIMER = "PRIMER"
    SPRINT = "SPRINT"
    NIGHT_RUN = "NIGHT_RUN"
    IDLE_FILL = "IDLE_FILL"
    RESERVED_FOR_HUMAN = "RESERVED_FOR_HUMAN"
    HUMAN_ACTIVE_YIELD = "HUMAN_ACTIVE_YIELD"
    WEEKLY_THROTTLED = "WEEKLY_THROTTLED"
    WEEKLY_HARD_STOP = "WEEKLY_HARD_STOP"
    COOLDOWN = "COOLDOWN"
    EXHAUSTED = "EXHAUSTED"


class WeeklyPaceMode(str, Enum):
    POUR_MODE = "POUR_MODE"
    NORMAL = "NORMAL"
    THROTTLE_LIGHT = "THROTTLE_LIGHT"
    HARD_STOP = "HARD_STOP"


class WatchStatus(str, Enum):
    WAITING_RESET = "waiting_reset"
    OBSERVING = "observing"
    RUNNING = "running"
    NEEDS_ATTENTION = "needs_attention"
    COMPLETED = "completed"
    PAUSED = "paused"
    FAILED = "failed"


class WatchMode(str, Enum):
    SINGLE = "single"
    AUTONOMOUS = "autonomous"


class SessionRunState(str, Enum):
    RUNNING = "running"
    IDLE = "idle"
    RATE_LIMITED = "rate_limited"
    NEEDS_APPROVAL = "needs_approval"
    UNKNOWN = "unknown"


class GoalItem(BaseModel):
    text: str
    done: bool = False


class WatchJudgement(BaseModel):
    turn_hash: str = ""
    decision: str = "WAIT_HUMAN"  # "CONTINUE" | "DONE" | "WAIT_HUMAN"
    confidence: float = 0.0
    reason: str = ""
    remaining_items: list[str] = Field(default_factory=list)
    completed_items: list[str] = Field(default_factory=list)
    new_user_goals: list[str] = Field(default_factory=list)
    next_prompt: Optional[str] = None
    model_used: Optional[str] = None
    judged_at: Optional[datetime] = None


class SessionSnapshot(BaseModel):
    session_id: str
    provider: str
    run_state: SessionRunState = SessionRunState.UNKNOWN
    last_turn_hash: str = ""
    last_user_at: Optional[datetime] = None
    recent_turns: str = ""
    error_text: Optional[str] = None
    raw_metadata: dict = Field(default_factory=dict)


class ExternalSession(BaseModel):
    provider: str  # "codex" | "agy_cli" | "antigravity_desktop"
    pool_id: PoolId
    session_id: str
    title: str
    cwd: Optional[str] = None
    model: Optional[str] = None
    updated_at: Optional[datetime] = None
    originator: Optional[str] = None
    ssh_host: Optional[str] = None
    ssh_label: Optional[str] = None


class SessionWatch(BaseModel):
    watch_id: str
    pool_id: PoolId
    provider: str
    session_id: str
    session_title: str
    cwd: Optional[str] = None
    model_override: Optional[str] = None
    resume_prompt: str = "额度已重置，请基于当前进度继续完成刚才未完成的任务。"
    mode: WatchMode = WatchMode.SINGLE
    goal_text: Optional[str] = None
    goal_items: list[GoalItem] = Field(default_factory=list)
    goal_synced_at: Optional[datetime] = None
    user_activity_detected_at: Optional[datetime] = None
    suggested_new_goals: list[str] = Field(default_factory=list)
    verify_cmd: Optional[str] = None
    pending_next_prompt: Optional[str] = None
    last_judged_turn_hash: Optional[str] = None
    last_judgement: Optional[WatchJudgement] = None
    consecutive_no_progress: int = 0
    status: WatchStatus = WatchStatus.WAITING_RESET
    min_remaining_pct: float = 15.0
    min_weekly_remaining_pct: float = 1.0
    auto_repeat_on_limit: bool = True
    max_resumes: int = 5
    resume_count: int = 0
    wait_until: Optional[datetime] = None
    last_output: Optional[str] = None
    last_error: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    last_resumed_at: Optional[datetime] = None
    ssh_host: Optional[str] = None


class PoolState(BaseModel):
    pool_id: PoolId
    display_name: str
    window_type: str  # "daily" or "5h"
    window_capacity_units: float
    window_used_units: float = 0.0
    window_started_at: Optional[datetime] = None
    window_reset_at: Optional[datetime] = None
    weekly_capacity_units: Optional[float] = None
    weekly_used_units: float = 0.0
    weekly_reset_at: Optional[datetime] = None
    cooldown_until: Optional[datetime] = None
    last_primer_date: Optional[str] = None  # YYYY-MM-DD
    probe_source: str = "local"  # "codex_rpc" | "agy_cli" | "local"
    last_probed_at: Optional[datetime] = None
    model_groups: dict[str, float] = Field(default_factory=dict)
    updated_at: Optional[datetime] = None


class PoolEvaluation(BaseModel):
    pool_id: PoolId
    decision: PoolDecision
    can_execute: bool
    weekly_pace: WeeklyPaceMode
    window_remaining_pct: float
    weekly_remaining_pct: Optional[float] = None
    seconds_to_window_reset: Optional[int] = None
    seconds_to_weekly_reset: Optional[int] = None
    reason: str
    allow_light_only: bool = False
    clamped_by_weekly: bool = False
    probe_source: str = "local"
    recommended_model_tier: Optional[str] = None


class TaskRecord(BaseModel):
    task_id: str
    title: str
    recipe: RecipeType
    target_pool: PoolId
    priority: int = TaskPriority.P2_EVERGREEN.value
    status: TaskStatus = TaskStatus.QUEUED
    prompt: str
    repo_path: Optional[str] = None
    test_cmd: Optional[str] = None
    model_tier: Optional[str] = None
    parent_task_id: Optional[str] = None
    group_id: Optional[str] = None
    source_path: Optional[str] = None
    branch_name: Optional[str] = None
    worktree_path: Optional[str] = None
    test_passed: Optional[bool] = None
    test_output: Optional[str] = None
    diff_summary: Optional[str] = None
    output_path: Optional[str] = None
    output_preview: Optional[str] = None
    error_message: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


class RunRecord(BaseModel):
    run_id: str
    task_id: str
    pool_id: PoolId
    driver_name: str
    model_used: str
    status: str  # "success" | "rate_limited" | "failed" | "timeout"
    estimated_units: float = 0.0
    duration_seconds: float = 0.0
    rate_limit_reset_at: Optional[datetime] = None
    raw_excerpt: Optional[str] = None
    created_at: datetime


class SchedulerEvent(BaseModel):
    event_id: int = 0
    pool_id: Optional[PoolId] = None
    task_id: Optional[str] = None
    event_type: str
    message: str
    created_at: datetime = Field(default_factory=datetime.now)
