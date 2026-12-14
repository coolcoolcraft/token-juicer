"""SQLite persistence layer for TokenJuicer."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from token_juicer.models import (
    GoalItem,
    PoolId,
    PoolState,
    RecipeType,
    RunRecord,
    SchedulerEvent,
    SessionWatch,
    TaskRecord,
    TaskStatus,
    WatchJudgement,
    WatchMode,
    WatchStatus,
)


def _dt_to_str(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt is not None else None


def _str_to_dt(val: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(val) if val else None


def _next_midnight(now: datetime) -> datetime:
    tomorrow = now.date() + timedelta(days=1)
    return datetime.combine(tomorrow, datetime.min.time(), tzinfo=now.tzinfo)


class JuicerDB:
    """Thread-safe SQLite store for pools, tasks, runs, and scheduler events."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(db_path), timeout=15.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._init_schema()
            self._migrate_legacy_pools()
            self._seed_pools()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS pools (
                pool_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                window_type TEXT NOT NULL,
                window_capacity_units REAL NOT NULL,
                window_used_units REAL NOT NULL DEFAULT 0.0,
                window_started_at TEXT,
                window_reset_at TEXT,
                weekly_capacity_units REAL,
                weekly_used_units REAL NOT NULL DEFAULT 0.0,
                weekly_reset_at TEXT,
                cooldown_until TEXT,
                last_primer_date TEXT,
                probe_source TEXT NOT NULL DEFAULT 'local',
                last_probed_at TEXT,
                model_groups_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                recipe TEXT NOT NULL,
                target_pool TEXT NOT NULL,
                priority INTEGER NOT NULL DEFAULT 2,
                status TEXT NOT NULL DEFAULT 'queued',
                prompt TEXT NOT NULL,
                repo_path TEXT,
                test_cmd TEXT,
                model_tier TEXT,
                parent_task_id TEXT,
                group_id TEXT,
                source_path TEXT,
                branch_name TEXT,
                worktree_path TEXT,
                test_passed INTEGER,
                test_output TEXT,
                diff_summary TEXT,
                output_path TEXT,
                output_preview TEXT,
                error_message TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                started_at TEXT,
                completed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                pool_id TEXT NOT NULL,
                driver_name TEXT NOT NULL,
                model_used TEXT NOT NULL,
                status TEXT NOT NULL,
                estimated_units REAL NOT NULL DEFAULT 0.0,
                duration_seconds REAL NOT NULL DEFAULT 0.0,
                rate_limit_reset_at TEXT,
                raw_excerpt TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                pool_id TEXT,
                task_id TEXT,
                event_type TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS session_watches (
                watch_id TEXT PRIMARY KEY,
                pool_id TEXT NOT NULL,
                provider TEXT NOT NULL,
                session_id TEXT NOT NULL,
                session_title TEXT NOT NULL,
                cwd TEXT,
                model_override TEXT,
                resume_prompt TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'waiting_reset',
                min_remaining_pct REAL NOT NULL DEFAULT 15.0,
                min_weekly_remaining_pct REAL NOT NULL DEFAULT 1.0,
                auto_repeat_on_limit INTEGER NOT NULL DEFAULT 1,
                max_resumes INTEGER NOT NULL DEFAULT 5,
                resume_count INTEGER NOT NULL DEFAULT 0,
                wait_until TEXT,
                last_output TEXT,
                last_error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_resumed_at TEXT,
                ssh_host TEXT
            );

            CREATE TABLE IF NOT EXISTS token_usage_files (
                file_path TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                mtime REAL NOT NULL,
                size INTEGER NOT NULL,
                byte_offset INTEGER NOT NULL DEFAULT 0,
                last_model TEXT,
                last_total_json TEXT,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS token_usage_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_path TEXT NOT NULL,
                provider TEXT NOT NULL,
                pool_id TEXT NOT NULL,
                model TEXT NOT NULL,
                ts TEXT NOT NULL,
                fresh_input_tokens INTEGER NOT NULL DEFAULT 0,
                cached_input_tokens INTEGER NOT NULL DEFAULT 0,
                cache_write_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                reasoning_tokens INTEGER NOT NULL DEFAULT 0,
                estimated_usd REAL NOT NULL DEFAULT 0.0
            );

            CREATE INDEX IF NOT EXISTS idx_usage_pool_ts ON token_usage_events(pool_id, ts);
            CREATE INDEX IF NOT EXISTS idx_usage_provider_ts ON token_usage_events(provider, ts);
            CREATE INDEX IF NOT EXISTS idx_usage_file ON token_usage_events(file_path);
            """
        )
        cols = {
            r["name"]
            for r in self._conn.execute("PRAGMA table_info(session_watches)").fetchall()
        }
        watch_migrations = (
            ("ssh_host", "TEXT"),
            ("min_weekly_remaining_pct", "REAL NOT NULL DEFAULT 1.0"),
            ("mode", "TEXT NOT NULL DEFAULT 'single'"),
            ("goal_text", "TEXT"),
            ("goal_items_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("goal_synced_at", "TEXT"),
            ("user_activity_detected_at", "TEXT"),
            ("suggested_new_goals_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("verify_cmd", "TEXT"),
            ("pending_next_prompt", "TEXT"),
            ("last_judged_turn_hash", "TEXT"),
            ("last_judgement_json", "TEXT"),
            ("consecutive_no_progress", "INTEGER NOT NULL DEFAULT 0"),
        )
        for col_name, col_def in watch_migrations:
            if col_name not in cols:
                self._conn.execute(
                    f"ALTER TABLE session_watches ADD COLUMN {col_name} {col_def}"
                )
        self._conn.commit()

    def _migrate_legacy_pools(self) -> None:
        valid_ids = tuple(p.value for p in PoolId)
        placeholders = ",".join("?" for _ in valid_ids)
        self._conn.execute(
            f"DELETE FROM pools WHERE pool_id NOT IN ({placeholders})", valid_ids
        )
        for old_id, new_id in (
            ("antigravity_5h", PoolId.ANTIGRAVITY_GEMINI.value),
            ("gemini_daily", PoolId.ANTIGRAVITY_GEMINI.value),
        ):
            for tbl, col in (("tasks", "target_pool"), ("runs", "pool_id"), ("events", "pool_id")):
                self._conn.execute(
                    f"UPDATE {tbl} SET {col} = ? WHERE {col} = ?",
                    (new_id, old_id),
                )
        for pid, new_name in (
            (PoolId.CODEX_5H.value, "Codex 5h×7d 池 (OpenAI)"),
            (PoolId.ANTIGRAVITY_GEMINI.value, "Antigravity Gemini 5h×7d 池 (Google)"),
            (PoolId.ANTIGRAVITY_3P.value, "Antigravity Claude/GPT 5h×7d 池 (Google)"),
        ):
            self._conn.execute(
                "UPDATE pools SET display_name = ? WHERE pool_id = ? AND (display_name LIKE '%ChatGPT Plus%' OR display_name LIKE '%Google AI Pro%')",
                (new_name, pid),
            )
        self._conn.commit()

    def _seed_pools(self) -> None:
        now = datetime.now().astimezone()
        week_reset = now + timedelta(days=7)
        defaults = [
            PoolState(
                pool_id=PoolId.CODEX_5H,
                display_name="Codex 5h×7d 池 (OpenAI)",
                window_type="5h",
                window_capacity_units=100.0,
                window_started_at=None,
                window_reset_at=None,
                weekly_capacity_units=700.0,
                weekly_used_units=0.0,
                weekly_reset_at=week_reset,
                updated_at=now,
            ),
            PoolState(
                pool_id=PoolId.ANTIGRAVITY_GEMINI,
                display_name="Antigravity Gemini 5h×7d 池 (Google)",
                window_type="5h",
                window_capacity_units=100.0,
                window_started_at=None,
                window_reset_at=None,
                weekly_capacity_units=700.0,
                weekly_used_units=0.0,
                weekly_reset_at=week_reset,
                updated_at=now,
            ),
            PoolState(
                pool_id=PoolId.ANTIGRAVITY_3P,
                display_name="Antigravity Claude/GPT 5h×7d 池 (Google)",
                window_type="5h",
                window_capacity_units=100.0,
                window_started_at=None,
                window_reset_at=None,
                weekly_capacity_units=700.0,
                weekly_used_units=0.0,
                weekly_reset_at=week_reset,
                updated_at=now,
            ),
        ]
        for p in defaults:
            existing = self.get_pool(p.pool_id)
            if existing is None:
                self._conn.execute(
                    """
                    INSERT INTO pools (
                        pool_id, display_name, window_type, window_capacity_units,
                        window_used_units, window_started_at, window_reset_at,
                        weekly_capacity_units, weekly_used_units, weekly_reset_at,
                        cooldown_until, last_primer_date, probe_source,
                        last_probed_at, model_groups_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        p.pool_id.value,
                        p.display_name,
                        p.window_type,
                        p.window_capacity_units,
                        p.window_used_units,
                        _dt_to_str(p.window_started_at),
                        _dt_to_str(p.window_reset_at),
                        p.weekly_capacity_units,
                        p.weekly_used_units,
                        _dt_to_str(p.weekly_reset_at),
                        _dt_to_str(p.cooldown_until),
                        p.last_primer_date,
                        p.probe_source,
                        _dt_to_str(p.last_probed_at),
                        json.dumps(p.model_groups, ensure_ascii=False),
                        _dt_to_str(p.updated_at),
                    ),
                )
        self._conn.commit()

    def _row_to_pool(self, row: sqlite3.Row) -> PoolState:
        return PoolState(
            pool_id=PoolId(row["pool_id"]),
            display_name=row["display_name"],
            window_type=row["window_type"],
            window_capacity_units=row["window_capacity_units"],
            window_used_units=row["window_used_units"],
            window_started_at=_str_to_dt(row["window_started_at"]),
            window_reset_at=_str_to_dt(row["window_reset_at"]),
            weekly_capacity_units=row["weekly_capacity_units"],
            weekly_used_units=row["weekly_used_units"],
            weekly_reset_at=_str_to_dt(row["weekly_reset_at"]),
            cooldown_until=_str_to_dt(row["cooldown_until"]),
            last_primer_date=row["last_primer_date"],
            probe_source=row["probe_source"] or "local",
            last_probed_at=_str_to_dt(row["last_probed_at"]),
            model_groups=json.loads(row["model_groups_json"] or "{}"),
            updated_at=_str_to_dt(row["updated_at"]),
        )

    def get_pool(self, pool_id: PoolId) -> Optional[PoolState]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM pools WHERE pool_id = ?", (pool_id.value,)
            ).fetchone()
            return self._row_to_pool(row) if row else None

    def list_pools(self) -> list[PoolState]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM pools ORDER BY pool_id").fetchall()
            order = [PoolId.CODEX_5H, PoolId.ANTIGRAVITY_GEMINI, PoolId.ANTIGRAVITY_3P]
            by_id = {PoolId(r["pool_id"]): self._row_to_pool(r) for r in rows}
            return [by_id[p] for p in order if p in by_id]

    def update_pool(self, pool: PoolState) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE pools SET
                    display_name = ?,
                    window_type = ?,
                    window_capacity_units = ?,
                    window_used_units = ?,
                    window_started_at = ?,
                    window_reset_at = ?,
                    weekly_capacity_units = ?,
                    weekly_used_units = ?,
                    weekly_reset_at = ?,
                    cooldown_until = ?,
                    last_primer_date = ?,
                    probe_source = ?,
                    last_probed_at = ?,
                    model_groups_json = ?,
                    updated_at = ?
                WHERE pool_id = ?
                """,
                (
                    pool.display_name,
                    pool.window_type,
                    pool.window_capacity_units,
                    pool.window_used_units,
                    _dt_to_str(pool.window_started_at),
                    _dt_to_str(pool.window_reset_at),
                    pool.weekly_capacity_units,
                    pool.weekly_used_units,
                    _dt_to_str(pool.weekly_reset_at),
                    _dt_to_str(pool.cooldown_until),
                    pool.last_primer_date,
                    pool.probe_source,
                    _dt_to_str(pool.last_probed_at),
                    json.dumps(pool.model_groups, ensure_ascii=False),
                    _dt_to_str(pool.updated_at or datetime.now().astimezone()),
                    pool.pool_id.value,
                ),
            )
            self._conn.commit()

    def _row_to_task(self, row: sqlite3.Row) -> TaskRecord:
        tp = row["test_passed"]
        return TaskRecord(
            task_id=row["task_id"],
            title=row["title"],
            recipe=RecipeType(row["recipe"]),
            target_pool=PoolId(row["target_pool"]),
            priority=row["priority"],
            status=TaskStatus(row["status"]),
            prompt=row["prompt"],
            repo_path=row["repo_path"],
            test_cmd=row["test_cmd"],
            model_tier=row["model_tier"],
            parent_task_id=row["parent_task_id"],
            group_id=row["group_id"],
            source_path=row["source_path"],
            branch_name=row["branch_name"],
            worktree_path=row["worktree_path"],
            test_passed=None if tp is None else bool(tp),
            test_output=row["test_output"],
            diff_summary=row["diff_summary"],
            output_path=row["output_path"],
            output_preview=row["output_preview"],
            error_message=row["error_message"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            started_at=_str_to_dt(row["started_at"]),
            completed_at=_str_to_dt(row["completed_at"]),
        )

    def create_task(self, task: TaskRecord) -> TaskRecord:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO tasks (
                    task_id, title, recipe, target_pool, priority, status, prompt,
                    repo_path, test_cmd, model_tier, parent_task_id, group_id,
                    source_path, branch_name, worktree_path, test_passed,
                    test_output, diff_summary, output_path, output_preview,
                    error_message, created_at, updated_at, started_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task.task_id,
                    task.title,
                    task.recipe.value,
                    task.target_pool.value,
                    task.priority,
                    task.status.value,
                    task.prompt,
                    task.repo_path,
                    task.test_cmd,
                    task.model_tier,
                    task.parent_task_id,
                    task.group_id,
                    task.source_path,
                    task.branch_name,
                    task.worktree_path,
                    None if task.test_passed is None else int(task.test_passed),
                    task.test_output,
                    task.diff_summary,
                    task.output_path,
                    task.output_preview,
                    task.error_message,
                    _dt_to_str(task.created_at),
                    _dt_to_str(task.updated_at),
                    _dt_to_str(task.started_at),
                    _dt_to_str(task.completed_at),
                ),
            )
            self._conn.commit()
            return task

    def get_task(self, task_id: str) -> Optional[TaskRecord]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
            return self._row_to_task(row) if row else None

    def list_tasks(
        self,
        status: Optional[TaskStatus] = None,
        pool_id: Optional[PoolId] = None,
        limit: int = 100,
    ) -> list[TaskRecord]:
        with self._lock:
            clauses: list[str] = []
            params: list = []
            if status is not None:
                clauses.append("status = ?")
                params.append(status.value)
            if pool_id is not None:
                clauses.append("target_pool = ?")
                params.append(pool_id.value)
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            sql = f"SELECT * FROM tasks {where} ORDER BY priority ASC, created_at DESC LIMIT ?"
            params.append(limit)
            rows = self._conn.execute(sql, params).fetchall()
            return [self._row_to_task(r) for r in rows]

    def next_queued_task(self, pool_id: PoolId) -> Optional[TaskRecord]:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM tasks
                WHERE target_pool = ? AND status IN ('queued', 'deferred')
                ORDER BY priority ASC, created_at ASC
                LIMIT 1
                """,
                (pool_id.value,),
            ).fetchone()
            return self._row_to_task(row) if row else None

    def update_task(self, task: TaskRecord) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE tasks SET
                    title = ?, recipe = ?, target_pool = ?, priority = ?, status = ?,
                    prompt = ?, repo_path = ?, test_cmd = ?, model_tier = ?,
                    parent_task_id = ?, group_id = ?, source_path = ?,
                    branch_name = ?, worktree_path = ?, test_passed = ?,
                    test_output = ?, diff_summary = ?, output_path = ?,
                    output_preview = ?, error_message = ?, updated_at = ?,
                    started_at = ?, completed_at = ?
                WHERE task_id = ?
                """,
                (
                    task.title,
                    task.recipe.value,
                    task.target_pool.value,
                    task.priority,
                    task.status.value,
                    task.prompt,
                    task.repo_path,
                    task.test_cmd,
                    task.model_tier,
                    task.parent_task_id,
                    task.group_id,
                    task.source_path,
                    task.branch_name,
                    task.worktree_path,
                    None if task.test_passed is None else int(task.test_passed),
                    task.test_output,
                    task.diff_summary,
                    task.output_path,
                    task.output_preview,
                    task.error_message,
                    _dt_to_str(task.updated_at),
                    _dt_to_str(task.started_at),
                    _dt_to_str(task.completed_at),
                    task.task_id,
                ),
            )
            self._conn.commit()

    def record_run(self, run: RunRecord) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO runs (
                    run_id, task_id, pool_id, driver_name, model_used, status,
                    estimated_units, duration_seconds, rate_limit_reset_at,
                    raw_excerpt, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run.run_id,
                    run.task_id,
                    run.pool_id.value,
                    run.driver_name,
                    run.model_used,
                    run.status,
                    run.estimated_units,
                    run.duration_seconds,
                    _dt_to_str(run.rate_limit_reset_at),
                    run.raw_excerpt,
                    _dt_to_str(run.created_at),
                ),
            )
            self._conn.commit()

    def list_runs(self, limit: int = 50) -> list[RunRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [
                RunRecord(
                    run_id=r["run_id"],
                    task_id=r["task_id"],
                    pool_id=PoolId(r["pool_id"]),
                    driver_name=r["driver_name"],
                    model_used=r["model_used"],
                    status=r["status"],
                    estimated_units=r["estimated_units"],
                    duration_seconds=r["duration_seconds"],
                    rate_limit_reset_at=_str_to_dt(r["rate_limit_reset_at"]),
                    raw_excerpt=r["raw_excerpt"],
                    created_at=datetime.fromisoformat(r["created_at"]),
                )
                for r in rows
            ]

    def _row_to_watch(self, row: sqlite3.Row) -> SessionWatch:
        keys = set(row.keys())
        raw_items = json.loads(row["goal_items_json"] or "[]") if "goal_items_json" in keys else []
        goal_items = [GoalItem(**item) for item in raw_items if isinstance(item, dict)]
        raw_suggested = (
            json.loads(row["suggested_new_goals_json"] or "[]")
            if "suggested_new_goals_json" in keys
            else []
        )
        suggested_new_goals = [
            str(x).strip() for x in raw_suggested if isinstance(x, str) and str(x).strip()
        ]
        raw_judgement = row["last_judgement_json"] if "last_judgement_json" in keys else None
        last_judgement = (
            WatchJudgement.model_validate_json(raw_judgement)
            if raw_judgement
            else None
        )
        raw_mode = row["mode"] if "mode" in keys and row["mode"] else "single"
        return SessionWatch(
            watch_id=row["watch_id"],
            pool_id=PoolId(row["pool_id"]),
            provider=row["provider"],
            session_id=row["session_id"],
            session_title=row["session_title"],
            cwd=row["cwd"],
            model_override=row["model_override"],
            resume_prompt=row["resume_prompt"],
            mode=WatchMode(raw_mode),
            goal_text=row["goal_text"] if "goal_text" in keys else None,
            goal_items=goal_items,
            goal_synced_at=_str_to_dt(row["goal_synced_at"]) if "goal_synced_at" in keys else None,
            user_activity_detected_at=_str_to_dt(row["user_activity_detected_at"]) if "user_activity_detected_at" in keys else None,
            suggested_new_goals=suggested_new_goals,
            verify_cmd=row["verify_cmd"] if "verify_cmd" in keys else None,
            pending_next_prompt=row["pending_next_prompt"] if "pending_next_prompt" in keys else None,
            last_judged_turn_hash=row["last_judged_turn_hash"] if "last_judged_turn_hash" in keys else None,
            last_judgement=last_judgement,
            consecutive_no_progress=int(row["consecutive_no_progress"]) if "consecutive_no_progress" in keys and row["consecutive_no_progress"] is not None else 0,
            status=WatchStatus(row["status"]),
            min_remaining_pct=float(row["min_remaining_pct"]),
            min_weekly_remaining_pct=(
                float(row["min_weekly_remaining_pct"])
                if "min_weekly_remaining_pct" in keys
                and row["min_weekly_remaining_pct"] is not None
                else 1.0
            ),
            auto_repeat_on_limit=bool(row["auto_repeat_on_limit"]),
            max_resumes=int(row["max_resumes"]),
            resume_count=int(row["resume_count"]),
            wait_until=_str_to_dt(row["wait_until"]),
            last_output=row["last_output"],
            last_error=row["last_error"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            last_resumed_at=_str_to_dt(row["last_resumed_at"]),
            ssh_host=row["ssh_host"] if "ssh_host" in keys else None,
        )

    def create_watch(self, watch: SessionWatch) -> SessionWatch:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO session_watches (
                    watch_id, pool_id, provider, session_id, session_title, cwd,
                    model_override, resume_prompt, mode, goal_text, goal_items_json,
                    goal_synced_at, user_activity_detected_at, suggested_new_goals_json,
                    verify_cmd, pending_next_prompt, last_judged_turn_hash,
                    last_judgement_json, consecutive_no_progress, status,
                    min_remaining_pct, min_weekly_remaining_pct, auto_repeat_on_limit,
                    max_resumes, resume_count, wait_until, last_output, last_error,
                    created_at, updated_at, last_resumed_at, ssh_host
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    watch.watch_id,
                    watch.pool_id.value,
                    watch.provider,
                    watch.session_id,
                    watch.session_title,
                    watch.cwd,
                    watch.model_override,
                    watch.resume_prompt,
                    watch.mode.value,
                    watch.goal_text,
                    json.dumps([g.model_dump() for g in watch.goal_items], ensure_ascii=False),
                    _dt_to_str(watch.goal_synced_at),
                    _dt_to_str(watch.user_activity_detected_at),
                    json.dumps(watch.suggested_new_goals, ensure_ascii=False),
                    watch.verify_cmd,
                    watch.pending_next_prompt,
                    watch.last_judged_turn_hash,
                    watch.last_judgement.model_dump_json() if watch.last_judgement else None,
                    watch.consecutive_no_progress,
                    watch.status.value,
                    watch.min_remaining_pct,
                    watch.min_weekly_remaining_pct,
                    int(watch.auto_repeat_on_limit),
                    watch.max_resumes,
                    watch.resume_count,
                    _dt_to_str(watch.wait_until),
                    watch.last_output,
                    watch.last_error,
                    _dt_to_str(watch.created_at),
                    _dt_to_str(watch.updated_at),
                    _dt_to_str(watch.last_resumed_at),
                    watch.ssh_host,
                ),
            )
            self._conn.commit()
            return watch

    def get_watch(self, watch_id: str) -> Optional[SessionWatch]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM session_watches WHERE watch_id = ?", (watch_id,)
            ).fetchone()
            return self._row_to_watch(row) if row else None

    def list_watches(
        self, status: Optional[WatchStatus] = None, limit: int = 50
    ) -> list[SessionWatch]:
        with self._lock:
            if status is not None:
                rows = self._conn.execute(
                    "SELECT * FROM session_watches WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                    (status.value, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM session_watches ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [self._row_to_watch(r) for r in rows]

    def update_watch(self, watch: SessionWatch) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE session_watches SET
                    pool_id = ?, provider = ?, session_id = ?, session_title = ?,
                    cwd = ?, model_override = ?, resume_prompt = ?, mode = ?,
                    goal_text = ?, goal_items_json = ?, goal_synced_at = ?,
                    user_activity_detected_at = ?, suggested_new_goals_json = ?,
                    verify_cmd = ?, pending_next_prompt = ?, last_judged_turn_hash = ?,
                    last_judgement_json = ?, consecutive_no_progress = ?, status = ?,
                    min_remaining_pct = ?, min_weekly_remaining_pct = ?,
                    auto_repeat_on_limit = ?, max_resumes = ?,
                    resume_count = ?, wait_until = ?, last_output = ?, last_error = ?,
                    updated_at = ?, last_resumed_at = ?, ssh_host = ?
                WHERE watch_id = ?
                """,
                (
                    watch.pool_id.value,
                    watch.provider,
                    watch.session_id,
                    watch.session_title,
                    watch.cwd,
                    watch.model_override,
                    watch.resume_prompt,
                    watch.mode.value,
                    watch.goal_text,
                    json.dumps([g.model_dump() for g in watch.goal_items], ensure_ascii=False),
                    _dt_to_str(watch.goal_synced_at),
                    _dt_to_str(watch.user_activity_detected_at),
                    json.dumps(watch.suggested_new_goals, ensure_ascii=False),
                    watch.verify_cmd,
                    watch.pending_next_prompt,
                    watch.last_judged_turn_hash,
                    watch.last_judgement.model_dump_json() if watch.last_judgement else None,
                    watch.consecutive_no_progress,
                    watch.status.value,
                    watch.min_remaining_pct,
                    watch.min_weekly_remaining_pct,
                    int(watch.auto_repeat_on_limit),
                    watch.max_resumes,
                    watch.resume_count,
                    _dt_to_str(watch.wait_until),
                    watch.last_output,
                    watch.last_error,
                    _dt_to_str(watch.updated_at),
                    _dt_to_str(watch.last_resumed_at),
                    watch.ssh_host,
                    watch.watch_id,
                ),
            )
            self._conn.commit()

    def delete_watch(self, watch_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM session_watches WHERE watch_id = ?", (watch_id,)
            )
            self._conn.commit()
            return cur.rowcount > 0

    def log_event(
        self,
        event_type: str,
        message: str,
        pool_id: Optional[PoolId] = None,
        task_id: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> None:
        with self._lock:
            ts = now or datetime.now().astimezone()
            self._conn.execute(
                "INSERT INTO events (pool_id, task_id, event_type, message, created_at) VALUES (?, ?, ?, ?, ?)",
                (
                    pool_id.value if pool_id else None,
                    task_id,
                    event_type,
                    message,
                    _dt_to_str(ts),
                ),
            )
            self._conn.commit()

    def list_events(self, limit: int = 40) -> list[SchedulerEvent]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM events ORDER BY event_id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [
                SchedulerEvent(
                    event_id=r["event_id"],
                    pool_id=PoolId(r["pool_id"]) if r["pool_id"] else None,
                    task_id=r["task_id"],
                    event_type=r["event_type"],
                    message=r["message"],
                    created_at=datetime.fromisoformat(r["created_at"]),
                )
                for r in rows
            ]

    def get_usage_file_state(self, file_path: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM token_usage_files WHERE file_path = ?", (file_path,)
            ).fetchone()
            return dict(row) if row else None

    def upsert_usage_file_state(
        self,
        *,
        file_path: str,
        provider: str,
        mtime: float,
        size: int,
        byte_offset: int,
        last_model: Optional[str],
        last_total_json: Optional[str],
    ) -> None:
        with self._lock:
            now_str = datetime.now().astimezone().isoformat()
            self._conn.execute(
                """
                INSERT INTO token_usage_files (
                    file_path, provider, mtime, size, byte_offset, last_model, last_total_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(file_path) DO UPDATE SET
                    provider = excluded.provider,
                    mtime = excluded.mtime,
                    size = excluded.size,
                    byte_offset = excluded.byte_offset,
                    last_model = excluded.last_model,
                    last_total_json = excluded.last_total_json,
                    updated_at = excluded.updated_at
                """,
                (file_path, provider, mtime, size, byte_offset, last_model, last_total_json, now_str),
            )
            self._conn.commit()

    def delete_usage_events_for_file(self, file_path: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM token_usage_events WHERE file_path = ?", (file_path,))
            self._conn.commit()

    def insert_usage_events(self, events: list[dict]) -> None:
        if not events:
            return
        with self._lock:
            self._conn.executemany(
                """
                INSERT INTO token_usage_events (
                    file_path, provider, pool_id, model, ts,
                    fresh_input_tokens, cached_input_tokens, cache_write_tokens,
                    output_tokens, reasoning_tokens, estimated_usd
                ) VALUES (
                    :file_path, :provider, :pool_id, :model, :ts,
                    :fresh_input_tokens, :cached_input_tokens, :cache_write_tokens,
                    :output_tokens, :reasoning_tokens, :estimated_usd
                )
                """,
                events,
            )
            self._conn.commit()

    def aggregate_usage_by_model(
        self,
        *,
        start_utc: str,
        end_utc: str,
        pool_id: Optional[str] = None,
        provider: Optional[str] = None,
    ) -> list[dict]:
        with self._lock:
            clauses = ["ts >= ?", "ts <= ?"]
            params: list = [start_utc, end_utc]
            if pool_id is not None:
                clauses.append("pool_id = ?")
                params.append(pool_id)
            if provider is not None:
                clauses.append("provider = ?")
                params.append(provider)
            where = " AND ".join(clauses)
            rows = self._conn.execute(
                f"""
                SELECT
                    model,
                    SUM(fresh_input_tokens) AS fresh_input_tokens,
                    SUM(cached_input_tokens) AS cached_input_tokens,
                    SUM(cache_write_tokens) AS cache_write_tokens,
                    SUM(output_tokens) AS output_tokens,
                    SUM(reasoning_tokens) AS reasoning_tokens,
                    SUM(estimated_usd) AS estimated_usd
                FROM token_usage_events
                WHERE {where}
                GROUP BY model
                """,
                params,
            ).fetchall()
            return [
                {
                    "model": str(r["model"]),
                    "fresh_input_tokens": int(r["fresh_input_tokens"] or 0),
                    "cached_input_tokens": int(r["cached_input_tokens"] or 0),
                    "cache_write_tokens": int(r["cache_write_tokens"] or 0),
                    "output_tokens": int(r["output_tokens"] or 0),
                    "reasoning_tokens": int(r["reasoning_tokens"] or 0),
                    "estimated_usd": float(r["estimated_usd"] or 0.0),
                }
                for r in rows
            ]
