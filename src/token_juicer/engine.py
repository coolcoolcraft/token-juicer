"""Core TokenJuicer orchestration engine."""

from __future__ import annotations

import random
import subprocess
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from token_juicer.config import JuicerConfig
from token_juicer.db import JuicerDB
from token_juicer.drivers import (
    AntigravityAPIDriver,
    BaseDriver,
    CodexCLIDriver,
    MockDriver,
)
from token_juicer.models import (
    GoalItem,
    PoolDecision,
    PoolEvaluation,
    PoolId,
    RecipeType,
    RunRecord,
    SessionSnapshot,
    SessionWatch,
    TaskPriority,
    TaskRecord,
    TaskStatus,
    WatchMode,
    WatchStatus,
)
from token_juicer.platform import get_platform
from token_juicer.probes import ProbeChain
from token_juicer.providers import ProviderRegistry, default_registry
from token_juicer.recipes import enqueue_recipe
from token_juicer.sandbox import HarvestResult, WorktreeSandbox
from token_juicer.scheduler import HumanActivityMonitor, evaluate_pool
from token_juicer.supervisor import evaluate_watch_step, extract_goal


class JuicerEngine:
    """Coordinates probes, dual-bucket scheduler, worktree sandbox, and drivers."""

    def __init__(
        self,
        config: JuicerConfig,
        db: Optional[JuicerDB] = None,
        dry_run: bool = False,
        drivers: Optional[dict[PoolId, BaseDriver]] = None,
        probe_chain: Optional[ProbeChain] = None,
        human_monitor: Optional[HumanActivityMonitor] = None,
        registry: Optional[ProviderRegistry] = None,
    ) -> None:
        self.config = config
        self.config.ensure_dirs()
        self.db = db or JuicerDB(config.db_path)
        self.dry_run = dry_run
        self.registry = registry or default_registry()
        self.probe_chain = probe_chain or ProbeChain(registry=self.registry)
        self.human_monitor = human_monitor or HumanActivityMonitor(
            idle_threshold_seconds=config.human_idle_threshold_seconds
        )
        if drivers is not None:
            self.drivers = drivers
        else:
            self.drivers = self.registry.build_drivers(config, dry_run=dry_run)

    def available_pools(self) -> set[PoolId]:
        return {pid for pid, drv in self.drivers.items() if drv.is_available()[0]}

    def sync_probes(self, now: Optional[datetime] = None) -> list:
        if self.dry_run:
            return []
        return self.probe_chain.sync_pools(self.db, now=now)

    def evaluate_all_pools(
        self,
        now: Optional[datetime] = None,
        human_active: Optional[bool] = None,
    ) -> list[PoolEvaluation]:
        ts = now or datetime.now().astimezone()
        is_active = self.human_monitor.is_human_active() if human_active is None else human_active
        evals: list[PoolEvaluation] = []
        for pool in self.db.list_pools():
            ev = evaluate_pool(pool, self.config, ts, human_active=is_active)
            self.db.update_pool(pool)
            evals.append(ev)
        return evals

    def fire_primer(
        self,
        pool_id: Optional[PoolId] = None,
        now: Optional[datetime] = None,
    ) -> list[dict]:
        """Fire minimal 5h window phase-alignment primer(s)."""
        ts = now or datetime.now().astimezone()
        targets = (
            [pool_id]
            if pool_id is not None
            else [PoolId.CODEX_5H, PoolId.ANTIGRAVITY_GEMINI, PoolId.ANTIGRAVITY_3P]
        )
        results: list[dict] = []
        for pid in targets:
            pool = self.db.get_pool(pid)
            if pool is None or pool.window_type != "5h":
                continue
            driver = self.drivers[pid]
            avail, avail_msg = driver.is_available()
            if not avail:
                results.append(
                    {"pool_id": pid.value, "ok": False, "output": "", "reason": avail_msg}
                )
                continue
            primer_tier = self.config.get_pool_spec(pid).light_model
            res = driver.execute(
                "PRIMER_PING: Reply with PONG only.",
                timeout=60,
                model_tier=primer_tier,
            )
            if res.ok:
                pool.window_started_at = ts
                pool.window_reset_at = ts + timedelta(hours=5)
                pool.window_used_units = min(
                    pool.window_capacity_units, pool.window_used_units + res.estimated_units
                )
                if pool.weekly_capacity_units is not None:
                    pool.weekly_used_units += res.estimated_units
                pool.last_primer_date = ts.strftime("%Y-%m-%d")
                pool.updated_at = ts
                self.db.update_pool(pool)
                self.db.log_event(
                    event_type="primer_fired",
                    message=(
                        f"早高峰开窗点火成功，5h 窗口将于 "
                        f"{pool.window_reset_at.strftime('%H:%M')} 重置"
                    ),
                    pool_id=pid,
                    now=ts,
                )
            results.append({"pool_id": pid.value, "ok": res.ok, "output": res.output})
        return results

    def tick(
        self,
        now: Optional[datetime] = None,
        human_active: Optional[bool] = None,
        run_probes: bool = True,
    ) -> list[dict]:
        """Execute one scheduler heartbeat cycle (strict concurrency=1 per pool)."""
        ts = now or datetime.now().astimezone()
        if run_probes and not self.dry_run:
            self.sync_probes(now=ts)

        evals = self.evaluate_all_pools(now=ts, human_active=human_active)
        actions: list[dict] = []

        for ev in evals:
            avail, avail_msg = self.drivers[ev.pool_id].is_available()
            if not avail:
                actions.append(
                    {
                        "pool_id": ev.pool_id.value,
                        "action": "driver_unavailable",
                        "decision": ev.decision.value,
                        "reason": avail_msg,
                    }
                )
                continue
            if not ev.can_execute:
                actions.append(
                    {
                        "pool_id": ev.pool_id.value,
                        "action": "skipped",
                        "decision": ev.decision.value,
                        "reason": ev.reason,
                    }
                )
                continue

            if ev.decision == PoolDecision.PRIMER:
                primer_res = self.fire_primer(pool_id=ev.pool_id, now=ts)
                actions.append(
                    {
                        "pool_id": ev.pool_id.value,
                        "action": "primer",
                        "decision": ev.decision.value,
                        "details": primer_res,
                    }
                )
                continue

            task = self.db.next_queued_task(ev.pool_id)
            if task is None:
                actions.append(
                    {
                        "pool_id": ev.pool_id.value,
                        "action": "idle_no_tasks",
                        "decision": ev.decision.value,
                    }
                )
                continue

            outcome = self._execute_task(task, ev, ts)
            actions.append(outcome)

        if (
            self.db.list_watches(status=WatchStatus.WAITING_RESET, limit=1)
            or self.db.list_watches(status=WatchStatus.OBSERVING, limit=1)
        ):
            actions.extend(self.check_watches(now=ts, run_probes=False))

        return actions

    def _notify(self, title: str, message: str) -> None:
        if self.dry_run:
            return
        get_platform().notify(title, message)

    def _notify_macos(self, title: str, message: str) -> None:
        self._notify(title, message)

    def _provider_for_pool(self, pool_id: PoolId):
        for plugin in self.registry.list_providers():
            if any(s.pool_id == pool_id for s in plugin.pool_specs(self.config)):
                return plugin
        return None

    def _judge_model_for_pool(self, pool_id: PoolId) -> Optional[str]:
        if pool_id == PoolId.CODEX_5H:
            return self.config.codex_judge_model
        if pool_id in (PoolId.ANTIGRAVITY_GEMINI, PoolId.ANTIGRAVITY_3P):
            return self.config.antigravity_judge_model
        return None

    def extract_session_goal(
        self,
        pool_id: PoolId,
        session_id: str,
        session_title: str,
        ssh_host: Optional[str] = None,
    ) -> tuple[str, list[GoalItem]]:
        plugin = self._provider_for_pool(pool_id)
        if plugin is None or self.dry_run:
            return extract_goal(session_title, "", None, None)
        snapshot = plugin.inspect_session(session_id, ssh_host=ssh_host)
        judge_model = self._judge_model_for_pool(pool_id)
        return extract_goal(
            session_title=session_title,
            recent_turns=snapshot.recent_turns,
            judge_fn=plugin.run_judge_prompt if judge_model else None,
            judge_model=judge_model,
        )

    def create_session_watch(
        self,
        pool_id: PoolId,
        provider: str,
        session_id: str,
        session_title: str,
        resume_prompt: str = "额度已重置，请基于当前进度继续完成刚才未完成的任务。",
        cwd: Optional[str] = None,
        model_override: Optional[str] = None,
        min_remaining_pct: float = 15.0,
        min_weekly_remaining_pct: float = 1.0,
        auto_repeat_on_limit: bool = True,
        max_resumes: int = 5,
        wait_for_next_reset: bool = False,
        ssh_host: Optional[str] = None,
        mode: WatchMode = WatchMode.SINGLE,
        goal_text: Optional[str] = None,
        goal_items: Optional[list[GoalItem]] = None,
        verify_cmd: Optional[str] = None,
        initial_status: WatchStatus = WatchStatus.WAITING_RESET,
        now: Optional[datetime] = None,
    ) -> SessionWatch:
        ts = now or datetime.now().astimezone()
        wait_until: Optional[datetime] = None
        if wait_for_next_reset:
            pool = self.db.get_pool(pool_id)
            if pool and pool.window_reset_at and pool.window_reset_at > ts:
                wait_until = pool.window_reset_at + timedelta(seconds=30)

        watch = SessionWatch(
            watch_id=f"w-{uuid.uuid4().hex[:8]}",
            pool_id=pool_id,
            provider=provider,
            session_id=session_id,
            session_title=session_title,
            cwd=cwd,
            model_override=model_override,
            resume_prompt=resume_prompt,
            status=initial_status,
            min_remaining_pct=min_remaining_pct,
            min_weekly_remaining_pct=min_weekly_remaining_pct,
            auto_repeat_on_limit=auto_repeat_on_limit,
            max_resumes=max_resumes,
            wait_until=wait_until,
            created_at=ts,
            updated_at=ts,
            ssh_host=ssh_host,
            mode=mode,
            goal_text=goal_text,
            goal_items=goal_items or [],
            goal_synced_at=ts,
            verify_cmd=verify_cmd,
        )
        self.db.create_watch(watch)
        self.db.log_event(
            event_type="watch_created",
            message=f"已托管会话续跑 `{watch.session_title}` ({watch.session_id[:8]}...) -> {pool_id.value} [{mode.value}]",
            pool_id=pool_id,
            now=ts,
        )
        return watch

    def quick_watch_latest_session(
        self,
        product: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> Optional[SessionWatch]:
        """Quickly watch the most recent unwatched active session with safe defaults."""
        from token_juicer.sessions import list_external_sessions, list_product_sessions

        prod = (product or "").strip().lower() or None
        if prod:
            candidates = list_product_sessions(prod, limit=10).get("sessions") or []
        else:
            candidates = list_external_sessions(limit=10)

        active_statuses = (
            WatchStatus.WAITING_RESET,
            WatchStatus.OBSERVING,
            WatchStatus.RUNNING,
        )
        active_keys = {
            (w.session_id, w.ssh_host or "")
            for w in self.db.list_watches(limit=200)
            if w.status in active_statuses
        }

        chosen = next(
            (s for s in candidates if (s.session_id, s.ssh_host or "") not in active_keys),
            None,
        )
        if chosen is None:
            return None

        return self.create_session_watch(
            pool_id=chosen.pool_id,
            provider=chosen.provider,
            session_id=chosen.session_id,
            session_title=chosen.title,
            cwd=chosen.cwd,
            min_remaining_pct=15.0,
            min_weekly_remaining_pct=1.0,
            wait_for_next_reset=False,
            ssh_host=chosen.ssh_host,
            mode=WatchMode.SINGLE,
            now=now,
        )

    def check_watches(
        self,
        now: Optional[datetime] = None,
        run_probes: bool = True,
        force_watch_id: Optional[str] = None,
    ) -> list[dict]:
        ts = now or datetime.now().astimezone()
        if run_probes and not self.dry_run:
            self.sync_probes(now=ts)

        if force_watch_id:
            single = self.db.get_watch(force_watch_id)
            watches = [single] if single is not None else []
        else:
            watches = self.db.list_watches(status=WatchStatus.WAITING_RESET, limit=50)
            watches.extend(self.db.list_watches(status=WatchStatus.OBSERVING, limit=50))

        actions: list[dict] = []
        for watch in watches:
            is_forced = force_watch_id == watch.watch_id
            driver = self.drivers[watch.pool_id]
            avail, avail_msg = driver.is_available()
            if not avail:
                actions.append(
                    {
                        "watch_id": watch.watch_id,
                        "pool_id": watch.pool_id.value,
                        "action": "driver_unavailable",
                        "reason": avail_msg,
                    }
                )
                continue

            pool = self.db.get_pool(watch.pool_id)
            assert pool is not None
            ev = evaluate_pool(pool, self.config, ts, human_active=False)
            self.db.update_pool(pool)

            prompt_to_send = watch.pending_next_prompt or watch.resume_prompt

            if not is_forced and watch.mode == WatchMode.AUTONOMOUS:
                plugin = self._provider_for_pool(watch.pool_id)
                if plugin is not None and not self.dry_run:
                    snapshot = plugin.inspect_session(watch.session_id, ssh_host=watch.ssh_host)
                else:
                    snapshot = SessionSnapshot(session_id=watch.session_id, provider=watch.provider)

                judge_model = self._judge_model_for_pool(watch.pool_id)
                judge_fn = (plugin.run_judge_prompt if (plugin and judge_model and not self.dry_run) else None)
                step = evaluate_watch_step(
                    watch=watch,
                    pool_eval=ev,
                    snapshot=snapshot,
                    config=self.config,
                    judge_fn=judge_fn,
                    judge_model=judge_model,
                    now=ts,
                )
                if step.goal_items is not None:
                    watch.goal_items = step.goal_items
                if step.judgement is not None:
                    watch.last_judgement = step.judgement
                if step.turn_hash_seen:
                    watch.last_judged_turn_hash = step.turn_hash_seen
                if step.user_activity_detected_at is not None:
                    watch.user_activity_detected_at = step.user_activity_detected_at
                if step.suggested_new_goals is not None:
                    watch.suggested_new_goals = step.suggested_new_goals

                if step.kind == "skip_running":
                    if step.goal_items is not None or step.judgement is not None or step.turn_hash_seen:
                        watch.updated_at = ts
                        self.db.update_watch(watch)
                    actions.append({
                        "watch_id": watch.watch_id,
                        "pool_id": watch.pool_id.value,
                        "action": "observing_running",
                        "reason": step.reason,
                    })
                    continue
                if step.kind == "human_takeover":
                    watch.status = WatchStatus.PAUSED
                    watch.last_error = step.reason
                    watch.updated_at = ts
                    self.db.update_watch(watch)
                    self.db.log_event(
                        event_type="watch_human_takeover",
                        message=f"真人已接管会话 {watch.session_title}，自动暂停托管",
                        pool_id=watch.pool_id,
                        now=ts,
                    )
                    self._notify("TokenJuicer 检测到真人接管", f"[{watch.pool_id.value}] {watch.session_title} 已自动暂停托管")
                    actions.append({
                        "watch_id": watch.watch_id,
                        "pool_id": watch.pool_id.value,
                        "action": "human_takeover",
                        "reason": step.reason,
                    })
                    continue
                if step.kind == "wait_quota":
                    watch.status = WatchStatus.WAITING_RESET
                    if ev.clamped_by_weekly and pool.weekly_reset_at and pool.weekly_reset_at > ts:
                        watch.wait_until = pool.weekly_reset_at + timedelta(seconds=60)
                    elif pool.window_reset_at and pool.window_reset_at > ts:
                        watch.wait_until = pool.window_reset_at + timedelta(seconds=30)
                    watch.last_error = step.reason
                    watch.updated_at = ts
                    self.db.update_watch(watch)
                    actions.append({
                        "watch_id": watch.watch_id,
                        "pool_id": watch.pool_id.value,
                        "action": "waiting_quota",
                        "reason": step.reason,
                    })
                    continue
                if step.kind == "done":
                    watch.status = WatchStatus.COMPLETED
                    watch.last_error = None
                    watch.wait_until = None
                    watch.pending_next_prompt = None
                    watch.suggested_new_goals = []
                    watch.user_activity_detected_at = None
                    watch.updated_at = ts
                    self.db.update_watch(watch)
                    self.db.log_event(
                        event_type="watch_completed",
                        message=f"自主托管目标全部完成: {watch.session_title} ({watch.watch_id})",
                        pool_id=watch.pool_id,
                        now=ts,
                    )
                    self._notify("TokenJuicer 托管任务全部完成", f"[{watch.pool_id.value}] {watch.session_title}")
                    actions.append({
                        "watch_id": watch.watch_id,
                        "pool_id": watch.pool_id.value,
                        "action": "watch_completed",
                        "reason": step.reason,
                    })
                    continue
                if step.kind == "needs_attention":
                    watch.status = WatchStatus.NEEDS_ATTENTION
                    watch.last_error = step.reason
                    watch.updated_at = ts
                    self.db.update_watch(watch)
                    self.db.log_event(
                        event_type="watch_needs_attention",
                        message=f"托管需人工确认 {watch.session_title}: {step.reason[:180]}",
                        pool_id=watch.pool_id,
                        now=ts,
                    )
                    self._notify("TokenJuicer 托管需人工确认", f"[{watch.pool_id.value}] {watch.session_title}: {step.reason[:80]}")
                    actions.append({
                        "watch_id": watch.watch_id,
                        "pool_id": watch.pool_id.value,
                        "action": "needs_attention",
                        "reason": step.reason,
                    })
                    continue
                if step.kind == "send_resume":
                    prompt_to_send = step.prompt_to_send or watch.resume_prompt
                    watch.pending_next_prompt = prompt_to_send
                    if step.no_progress_increment:
                        watch.consecutive_no_progress += 1
                    else:
                        watch.consecutive_no_progress = 0

            if not is_forced and watch.mode == WatchMode.SINGLE:
                weekly_below_threshold = (
                    ev.weekly_remaining_pct is not None
                    and (
                        ev.weekly_remaining_pct <= 0.0
                        or ev.weekly_remaining_pct < watch.min_weekly_remaining_pct
                    )
                )
                if ev.clamped_by_weekly or weekly_below_threshold:
                    est_weekly_wait = (
                        pool.weekly_reset_at + timedelta(seconds=60)
                        if pool.weekly_reset_at and pool.weekly_reset_at > ts
                        else None
                    )
                    if watch.wait_until is not None and est_weekly_wait is not None:
                        watch.wait_until = est_weekly_wait
                        watch.updated_at = ts
                        self.db.update_watch(watch)
                    actions.append(
                        {
                            "watch_id": watch.watch_id,
                            "pool_id": watch.pool_id.value,
                            "action": "waiting_weekly_reset",
                            "weekly_remaining_pct": ev.weekly_remaining_pct,
                            "min_weekly_remaining_pct": watch.min_weekly_remaining_pct,
                            "wait_until": (
                                watch.wait_until.isoformat()
                                if watch.wait_until
                                else (est_weekly_wait.isoformat() if est_weekly_wait else None)
                            ),
                        }
                    )
                    continue

                if ev.window_remaining_pct < watch.min_remaining_pct:
                    est_window_wait = (
                        pool.window_reset_at + timedelta(seconds=30)
                        if pool.window_reset_at and pool.window_reset_at > ts
                        else None
                    )
                    if watch.wait_until is not None and est_window_wait is not None:
                        watch.wait_until = est_window_wait
                        watch.updated_at = ts
                        self.db.update_watch(watch)
                    actions.append(
                        {
                            "watch_id": watch.watch_id,
                            "pool_id": watch.pool_id.value,
                            "action": "waiting_quota",
                            "remaining_pct": ev.window_remaining_pct,
                            "min_remaining_pct": watch.min_remaining_pct,
                            "wait_until": (
                                watch.wait_until.isoformat()
                                if watch.wait_until
                                else (est_window_wait.isoformat() if est_window_wait else None)
                            ),
                        }
                    )
                    continue

            if not is_forced and watch.status == WatchStatus.WAITING_RESET and watch.wait_until is not None and ts < watch.wait_until:
                fresh_full_reset = (
                    ev.window_remaining_pct >= 99.0
                    and (
                        pool.window_reset_at is None
                        or (pool.window_reset_at - ts) > timedelta(hours=4, minutes=45)
                    )
                )
                clearly_reset = fresh_full_reset or (
                    pool.window_reset_at is not None
                    and pool.window_reset_at > watch.wait_until + timedelta(minutes=30)
                    and ev.window_remaining_pct >= max(watch.min_remaining_pct, 80.0)
                )
                if not clearly_reset:
                    actions.append(
                        {
                            "watch_id": watch.watch_id,
                            "pool_id": watch.pool_id.value,
                            "action": "waiting_until",
                            "wait_until": watch.wait_until.isoformat(),
                        }
                    )
                    continue

            watch.status = WatchStatus.RUNNING
            watch.updated_at = ts
            self.db.update_watch(watch)

            res = driver.resume_session(
                session_id=watch.session_id,
                prompt=prompt_to_send,
                cwd=Path(watch.cwd) if watch.cwd else None,
                timeout=self.config.max_task_timeout_seconds,
                model_tier=watch.model_override,
                provider=watch.provider,
                session_title=watch.session_title,
                ssh_host=watch.ssh_host,
            )

            if res.resumed_session_id:
                watch.session_id = res.resumed_session_id
            if res.resumed_provider:
                watch.provider = res.resumed_provider

            if res.rate_limited:
                watch.resume_count += 1
                next_reset = (
                    res.parsed_reset_at
                    or pool.window_reset_at
                    or (ts + timedelta(minutes=30))
                ) + timedelta(seconds=30)
                pool.window_used_units = pool.window_capacity_units
                pool.window_reset_at = next_reset
                pool.cooldown_until = next_reset
                pool.updated_at = ts
                self.db.update_pool(pool)

                if watch.auto_repeat_on_limit and watch.resume_count < watch.max_resumes:
                    watch.status = WatchStatus.WAITING_RESET
                    watch.wait_until = next_reset
                    watch.last_error = (
                        f"再次触发限流，将于 {next_reset.strftime('%H:%M')} 自动续跑"
                    )
                else:
                    watch.status = WatchStatus.FAILED
                    watch.last_error = "达到最大自动续跑次数上限"
                watch.updated_at = ts
                self.db.update_watch(watch)
                self.db.log_event(
                    event_type="watch_rate_limited",
                    message=f"会话续跑 {watch.watch_id} 再次限流，状态: {watch.status.value}",
                    pool_id=watch.pool_id,
                    now=ts,
                )
                actions.append(
                    {
                        "watch_id": watch.watch_id,
                        "pool_id": watch.pool_id.value,
                        "action": "watch_rate_limited",
                        "status": watch.status.value,
                        "wait_until": watch.wait_until.isoformat() if watch.wait_until else None,
                    }
                )
            elif res.ok:
                watch.resume_count += 1
                watch.last_resumed_at = ts
                if watch.mode == WatchMode.AUTONOMOUS:
                    watch.status = WatchStatus.OBSERVING
                    ev_type = "watch_resumed_observing"
                    act_name = "watch_resumed_observing"
                else:
                    watch.status = WatchStatus.COMPLETED
                    ev_type = "watch_completed"
                    act_name = "watch_completed"
                output_body = (
                    f"[{res.resume_note}]\n{res.output}" if res.resume_note else res.output
                )
                watch.last_output = output_body[:2000]
                watch.last_error = None
                watch.wait_until = None
                watch.updated_at = ts
                self.db.update_watch(watch)

                if pool.window_type == "5h" and pool.window_reset_at is None:
                    pool.window_started_at = ts
                    pool.window_reset_at = ts + timedelta(hours=5)
                pool.window_used_units = min(
                    pool.window_capacity_units, pool.window_used_units + res.estimated_units
                )
                if pool.weekly_capacity_units is not None:
                    pool.weekly_used_units += res.estimated_units
                pool.updated_at = ts
                self.db.update_pool(pool)

                self.db.log_event(
                    event_type=ev_type,
                    message=f"会话续跑已投递 ({watch.mode.value}): {watch.session_title} ({watch.watch_id})",
                    pool_id=watch.pool_id,
                    now=ts,
                )
                if watch.status == WatchStatus.COMPLETED:
                    self._notify_macos(
                        "TokenJuicer 会话续跑完成",
                        f"[{watch.pool_id.value}] {watch.session_title}",
                    )
                actions.append(
                    {
                        "watch_id": watch.watch_id,
                        "pool_id": watch.pool_id.value,
                        "action": act_name,
                    }
                )
            elif res.busy:
                retry_at = ts + timedelta(seconds=90)
                watch.status = WatchStatus.WAITING_RESET
                watch.wait_until = retry_at
                watch.last_error = res.raw_stderr or "目标桌面会话正在生成中，稍后自动重试"
                watch.updated_at = ts
                self.db.update_watch(watch)
                actions.append(
                    {
                        "watch_id": watch.watch_id,
                        "pool_id": watch.pool_id.value,
                        "action": "waiting_desktop_idle",
                        "wait_until": retry_at.isoformat(),
                    }
                )
            else:
                watch.status = WatchStatus.FAILED
                watch.last_error = res.raw_stderr or f"Exit code {res.exit_code}"
                watch.updated_at = ts
                self.db.update_watch(watch)
                self.db.log_event(
                    event_type="watch_failed",
                    message=f"会话续跑失败 {watch.watch_id}: {watch.last_error[:200]}",
                    pool_id=watch.pool_id,
                    now=ts,
                )
                actions.append(
                    {
                        "watch_id": watch.watch_id,
                        "pool_id": watch.pool_id.value,
                        "action": "watch_failed",
                        "error": watch.last_error,
                    }
                )

        return actions

    def _execute_task(
        self, task: TaskRecord, ev: PoolEvaluation, now: datetime
    ) -> dict:
        pool = self.db.get_pool(ev.pool_id)
        assert pool is not None
        driver = self.drivers[ev.pool_id]

        task.status = TaskStatus.RUNNING
        task.started_at = now
        task.updated_at = now
        self.db.update_task(task)

        wt_ctx = None
        cwd: Optional[Path] = None
        started = time.monotonic()

        try:
            if task.repo_path:
                wt_ctx = WorktreeSandbox.create(Path(task.repo_path), task.task_id)
                cwd = wt_ctx.worktree_path
                task.branch_name = wt_ctx.branch_name
                task.worktree_path = str(wt_ctx.worktree_path)
                self.db.update_task(task)

            model_tier = task.model_tier or ev.recommended_model_tier
            if ev.allow_light_only:
                light_model = self.config.get_pool_spec(ev.pool_id).light_model
                if light_model:
                    model_tier = light_model

            res = driver.execute(
                prompt=task.prompt,
                cwd=cwd,
                timeout=self.config.max_task_timeout_seconds,
                model_tier=model_tier,
            )
            duration = round(time.monotonic() - started, 3)

            # Rate-limit auto-calibration + jitter cooldown
            if res.rate_limited:
                jitter = (
                    0
                    if self.config.jitter_max_seconds <= 0
                    else random.randint(
                        self.config.jitter_min_seconds, self.config.jitter_max_seconds
                    )
                )
                base_reset = res.parsed_reset_at or (now + timedelta(minutes=30))
                pool.window_used_units = pool.window_capacity_units
                pool.window_reset_at = base_reset
                pool.cooldown_until = base_reset + timedelta(seconds=jitter)
                pool.updated_at = now
                self.db.update_pool(pool)

                task.status = TaskStatus.DEFERRED
                task.error_message = f"Rate limited; deferred until {pool.cooldown_until.isoformat()}"
                task.updated_at = now
                self.db.update_task(task)

                if wt_ctx is not None:
                    WorktreeSandbox.discard(wt_ctx.repo_path, wt_ctx.branch_name, wt_ctx.worktree_path)
                    task.branch_name = None
                    task.worktree_path = None
                    self.db.update_task(task)

                self.db.record_run(
                    RunRecord(
                        run_id=f"r-{uuid.uuid4().hex[:8]}",
                        task_id=task.task_id,
                        pool_id=ev.pool_id,
                        driver_name=res.driver_name,
                        model_used=res.model_used,
                        status="rate_limited",
                        estimated_units=0.0,
                        duration_seconds=duration,
                        rate_limit_reset_at=base_reset,
                        raw_excerpt=res.raw_stderr[:1000],
                        created_at=now,
                    )
                )
                self.db.log_event(
                    event_type="rate_limit_calibrated",
                    message=(
                        f"捕获限流，已校准冷却至 {pool.cooldown_until.strftime('%H:%M:%S')} "
                        f"(含随机抖动 {jitter}s)，任务 {task.task_id} 已延后"
                    ),
                    pool_id=ev.pool_id,
                    task_id=task.task_id,
                    now=now,
                )
                return {
                    "pool_id": ev.pool_id.value,
                    "task_id": task.task_id,
                    "action": "deferred_rate_limit",
                    "cooldown_until": pool.cooldown_until.isoformat(),
                }

            # Update pool consumption ledger
            if pool.window_type == "5h" and pool.window_reset_at is None:
                pool.window_started_at = now
                pool.window_reset_at = now + timedelta(hours=5)
            pool.window_used_units = min(
                pool.window_capacity_units, pool.window_used_units + res.estimated_units
            )
            if pool.weekly_capacity_units is not None:
                pool.weekly_used_units += res.estimated_units
            pool.updated_at = now
            self.db.update_pool(pool)

            self.db.record_run(
                RunRecord(
                    run_id=f"r-{uuid.uuid4().hex[:8]}",
                    task_id=task.task_id,
                    pool_id=ev.pool_id,
                    driver_name=res.driver_name,
                    model_used=res.model_used,
                    status="success" if res.ok else "failed",
                    estimated_units=res.estimated_units,
                    duration_seconds=duration,
                    raw_excerpt=(res.output or res.raw_stderr)[:1000],
                    created_at=now,
                )
            )

            if not res.ok:
                task.status = TaskStatus.FAILED
                task.error_message = res.raw_stderr or f"Exit code {res.exit_code}"
                task.completed_at = now
                task.updated_at = now
                self.db.update_task(task)
                return {
                    "pool_id": ev.pool_id.value,
                    "task_id": task.task_id,
                    "action": "failed",
                    "error": task.error_message,
                }

            # Save markdown output asset into harvest dir
            out_file = self.config.harvest_dir / f"{task.task_id}.md"
            out_file.write_text(res.output, encoding="utf-8")
            task.output_path = str(out_file)
            task.output_preview = res.output[:1500]

            # Verification Gate & diff extraction if repo sandbox was used
            escalated_task_id: Optional[str] = None
            if wt_ctx is not None:
                summary, _ = WorktreeSandbox.extract_diff(wt_ctx.worktree_path)
                task.diff_summary = summary
                WorktreeSandbox.commit_worktree(
                    wt_ctx.worktree_path, f"juice({task.recipe.value}): {task.title}"
                )

                if task.test_cmd:
                    gate = WorktreeSandbox.run_verification_gate(
                        wt_ctx.worktree_path, task.test_cmd
                    )
                    task.test_passed = gate.passed
                    task.test_output = gate.output
                    if not gate.passed:
                        task.status = TaskStatus.FAILED
                        task.error_message = f"Verification gate failed (exit {gate.exit_code})"
                        task.completed_at = now
                        task.updated_at = now
                        self.db.update_task(task)

                        # Auto-escalation: unit_test_gen failed on antigravity_gemini -> escalate to codex_5h
                        if (
                            task.recipe == RecipeType.UNIT_TEST_GEN
                            and ev.pool_id == PoolId.ANTIGRAVITY_GEMINI
                            and task.parent_task_id is None
                        ):
                            esc_list = enqueue_recipe(
                                db=self.db,
                                recipe=RecipeType.UNIT_TEST_GEN,
                                title=f"[自动升级修复] {task.title}",
                                prompt=(
                                    f"前序由 Antigravity Gemini 池生成的单测未通过测试门禁。\n"
                                    f"请排查并修复以下失败输出：\n\n```\n{gate.output[-2500:]}\n```\n\n"
                                    f"原始任务：\n{task.prompt[:1000]}"
                                ),
                                target_pool=PoolId.CODEX_5H,
                                priority=TaskPriority.P1_PRESTAGE.value,
                                repo_path=task.repo_path,
                                test_cmd=task.test_cmd,
                                now=now,
                            )
                            esc_task = esc_list[0]
                            esc_task.parent_task_id = task.task_id
                            self.db.update_task(esc_task)
                            escalated_task_id = esc_task.task_id
                            self.db.log_event(
                                event_type="auto_escalated",
                                message=(
                                    f"单测任务 {task.task_id} 门禁未通过，"
                                    f"已自动升级至 codex_5h ({escalated_task_id})"
                                ),
                                pool_id=PoolId.CODEX_5H,
                                task_id=escalated_task_id,
                                now=now,
                            )
                        return {
                            "pool_id": ev.pool_id.value,
                            "task_id": task.task_id,
                            "action": "gate_failed",
                            "escalated_task_id": escalated_task_id,
                        }

            task.status = TaskStatus.HARVEST_READY
            task.completed_at = now
            task.updated_at = now
            self.db.update_task(task)
            self.db.log_event(
                event_type="harvest_ready",
                message=f"任务完成并进入收菜篮: {task.title}",
                pool_id=ev.pool_id,
                task_id=task.task_id,
                now=now,
            )
            return {
                "pool_id": ev.pool_id.value,
                "task_id": task.task_id,
                "action": "harvest_ready",
                "output_path": str(out_file),
            }
        except Exception as exc:
            task.status = TaskStatus.FAILED
            task.error_message = str(exc)[:1000]
            task.completed_at = now
            task.updated_at = now
            self.db.update_task(task)
            return {
                "pool_id": ev.pool_id.value,
                "task_id": task.task_id,
                "action": "error",
                "error": str(exc),
            }

    def harvest_task(self, task_id: str) -> HarvestResult:
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError(f"Task not found: {task_id}")
        now = datetime.now().astimezone()
        if task.repo_path and task.branch_name and task.worktree_path:
            result = WorktreeSandbox.harvest(
                Path(task.repo_path), task.branch_name, Path(task.worktree_path), title=task.title
            )
            if result.merged:
                task.status = TaskStatus.HARVESTED
                task.updated_at = now
                self.db.update_task(task)
                self.db.log_event(
                    event_type="harvested",
                    message=f"已收菜合并: {task.title}",
                    pool_id=task.target_pool,
                    task_id=task.task_id,
                    now=now,
                )
            return result

        task.status = TaskStatus.HARVESTED
        task.updated_at = now
        self.db.update_task(task)
        self.db.log_event(
            event_type="harvested",
            message=f"已确认收菜文档资产: {task.title}",
            pool_id=task.target_pool,
            task_id=task.task_id,
            now=now,
        )
        return HarvestResult(
            merged=True,
            message=f"已确认收菜，文档资产位于 `{task.output_path}`。",
        )

    def discard_task(self, task_id: str) -> None:
        task = self.db.get_task(task_id)
        if task is None:
            raise ValueError(f"Task not found: {task_id}")
        if task.repo_path and task.branch_name and task.worktree_path:
            WorktreeSandbox.discard(
                Path(task.repo_path), task.branch_name, Path(task.worktree_path)
            )
        now = datetime.now().astimezone()
        task.status = TaskStatus.DISCARDED
        task.updated_at = now
        self.db.update_task(task)
        self.db.log_event(
            event_type="discarded",
            message=f"已丢弃任务并清理工作树: {task.title}",
            pool_id=task.target_pool,
            task_id=task.task_id,
            now=now,
        )

    def ingest_inbox(self, now: Optional[datetime] = None) -> list[TaskRecord]:
        """Scan `~/.token_juicer/inbox/` for new `.md`/`.txt` files and enqueue refinery tasks."""
        ts = now or datetime.now().astimezone()
        existing_sources = {
            t.source_path for t in self.db.list_tasks(limit=500) if t.source_path
        }
        created: list[TaskRecord] = []
        for path in sorted(self.config.inbox_dir.iterdir()):
            if not path.is_file() or path.suffix.lower() not in {".md", ".txt"}:
                continue
            resolved = str(path.resolve())
            if resolved in existing_sources:
                continue
            content = path.read_text(encoding="utf-8", errors="ignore")
            tasks = enqueue_recipe(
                db=self.db,
                recipe=RecipeType.KNOWLEDGE_REFINERY,
                title=f"精炼资料: {path.stem}",
                prompt=f"请精炼文件 `{path.name}` 并提炼可执行洞察。",
                target_pool=PoolId.ANTIGRAVITY_GEMINI,
                priority=TaskPriority.P2_EVERGREEN.value,
                source_path=resolved,
                source_excerpt=content,
                now=ts,
            )
            created.extend(tasks)
        return created
