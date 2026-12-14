"""Product-agnostic autonomous session supervisor (L0/L1/L2 decision funnel)."""

from __future__ import annotations

import json
import shlex
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

from token_juicer.config import JuicerConfig
from token_juicer.rpc_utils import run_subprocess
from token_juicer.ssh_remote import build_ssh_cmd, resolve_ssh_host
from token_juicer.models import (
    GoalItem,
    PoolEvaluation,
    SessionRunState,
    SessionSnapshot,
    SessionWatch,
    WatchJudgement,
    WatchMode,
    WatchStatus,
)

JudgeCallable = Callable[[str, str, Optional[dict]], Optional[str]]

GOAL_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "goal_summary": {"type": "string"},
        "items": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
    "required": ["goal_summary", "items"],
    "additionalProperties": False,
}

JUDGE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["CONTINUE", "DONE", "WAIT_HUMAN"]},
        "confidence": {"type": "number"},
        "reason": {"type": "string"},
        "completed_items": {"type": "array", "items": {"type": "string"}},
        "remaining_items": {"type": "array", "items": {"type": "string"}},
        "new_user_goals": {"type": "array", "items": {"type": "string"}},
        "next_prompt": {"type": "string"},
    },
    "required": [
        "decision",
        "confidence",
        "reason",
        "completed_items",
        "remaining_items",
        "new_user_goals",
        "next_prompt",
    ],
    "additionalProperties": False,
}


@dataclass
class SupervisorAction:
    kind: str  # "skip_running" | "human_takeover" | "wait_quota" | "send_resume" | "done" | "needs_attention"
    reason: str = ""
    prompt_to_send: Optional[str] = None
    judgement: Optional[WatchJudgement] = None
    goal_items: Optional[list[GoalItem]] = None
    turn_hash_seen: Optional[str] = None
    no_progress_increment: bool = False
    user_activity_detected_at: Optional[datetime] = None
    suggested_new_goals: Optional[list[str]] = None


def _parse_json_object(raw: Optional[str]) -> Optional[dict]:
    if not raw:
        return None
    text = raw.strip()
    if text.startswith("```"):
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
        text = "\n".join(lines).strip()
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                obj = json.loads(text[start : end + 1])
                return obj if isinstance(obj, dict) else None
            except json.JSONDecodeError:
                return None
        return None


def extract_goal(
    session_title: str,
    recent_turns: str,
    judge_fn: Optional[JudgeCallable],
    judge_model: Optional[str],
) -> tuple[str, list[GoalItem]]:
    """Extract a concise Goal Anchor checklist from recent conversation turns."""
    fallback_text = session_title.strip() or "完成当前会话中未完成的全部任务"
    if not recent_turns.strip() or not judge_fn or not judge_model:
        return fallback_text, [GoalItem(text=fallback_text, done=False)]

    prompt = (
        "你是任务目标提炼助手。请以【最近对话】中最后 1~2 轮「用户」明确下达的任务指令为核心锚点，"
        "提炼出当前阶段尚未彻底收尾的核心任务清单（1~5条，简明扼要，不要编造未提及的需求，忽略已完成的历史阶段，也不要把助手礼貌询问的顺便优化算作目标）。\n"
        "请只输出严格 JSON：{\"goal_summary\": \"一句话总结\", \"items\": [\"待办1\", \"待办2\"]}\n\n"
        f"会话标题：{session_title}\n"
        f"最近对话：\n{recent_turns[-3000:]}"
    )
    raw = judge_fn(prompt, judge_model, GOAL_SCHEMA)
    parsed = _parse_json_object(raw)
    if not parsed:
        return fallback_text, [GoalItem(text=fallback_text, done=False)]

    summary = str(parsed.get("goal_summary") or fallback_text).strip()
    raw_items = parsed.get("items") or []
    items = [
        GoalItem(text=str(x).strip(), done=False)
        for x in raw_items
        if isinstance(x, str) and x.strip()
    ][:6]
    if not items:
        items = [GoalItem(text=summary, done=False)]
    return summary, items


def _quota_gate_reason(
    watch: SessionWatch, pool_eval: PoolEvaluation
) -> Optional[tuple[str, str]]:
    """Return ('waiting_weekly_reset' | 'waiting_quota', reason) if target pool quota is insufficient."""
    weekly_below = pool_eval.weekly_remaining_pct is not None and (
        pool_eval.weekly_remaining_pct <= 0.0
        or pool_eval.weekly_remaining_pct < watch.min_weekly_remaining_pct
    )
    if pool_eval.clamped_by_weekly or weekly_below:
        return (
            "waiting_weekly_reset",
            f"7d 周剩余额度 {pool_eval.weekly_remaining_pct or 0:.0f}% 低于阈值 {watch.min_weekly_remaining_pct:.0f}%",
        )
    if pool_eval.window_remaining_pct < watch.min_remaining_pct:
        return (
            "waiting_quota",
            f"5h 剩余额度 {pool_eval.window_remaining_pct:.0f}% 低于阈值 {watch.min_remaining_pct:.0f}%",
        )
    return None


_SSH_TRANSPORT_ERROR_MARKERS = (
    "connection timed out",
    "permission denied",
    "could not resolve hostname",
    "connection refused",
    "no route to host",
    "operation timed out",
    "host key verification failed",
)


def _run_verify_cmd(
    cwd: Optional[str],
    verify_cmd: str,
    ssh_host: Optional[str] = None,
    provider: Optional[str] = None,
) -> tuple[bool, str]:
    if ssh_host:
        remote_cmd = f"cd {shlex.quote(cwd)} && {verify_cmd}" if cwd else verify_cmd
        host = resolve_ssh_host(ssh_host, provider=provider)
        try:
            proc = run_subprocess(
                build_ssh_cmd(host, remote_cmd, connect_timeout=8),
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except OSError:
            return True, ""
        except subprocess.TimeoutExpired as exc:
            return False, str(exc)[:400]
        stderr_low = (proc.stderr or "").lower()
        if proc.returncode == 255 and any(
            marker in stderr_low for marker in _SSH_TRANSPORT_ERROR_MARKERS
        ):
            return True, ""
        out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        return proc.returncode == 0, out[-1200:]

    if not cwd:
        return True, ""
    cwd_path = Path(cwd)
    if not cwd_path.is_dir():
        return True, ""
    try:
        proc = run_subprocess(
            verify_cmd,
            shell=True,
            cwd=str(cwd_path),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        out = (proc.stdout + "\n" + proc.stderr).strip()
        return proc.returncode == 0, out[-1200:]
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)[:400]


def _git_diff_stat(
    cwd: Optional[str],
    ssh_host: Optional[str] = None,
    provider: Optional[str] = None,
) -> str:
    if ssh_host:
        if not cwd:
            return ""
        host = resolve_ssh_host(ssh_host, provider=provider)
        remote_cmd = f"git -C {shlex.quote(cwd)} diff --stat"
        try:
            proc = run_subprocess(
                build_ssh_cmd(host, remote_cmd, connect_timeout=4),
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()[-600:]
        except (OSError, subprocess.TimeoutExpired):
            pass
        return ""

    if not cwd:
        return ""
    cwd_path = Path(cwd)
    if not cwd_path.is_dir():
        return ""
    try:
        proc = run_subprocess(
            ["git", "diff", "--stat"],
            cwd=str(cwd_path),
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()[-600:]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""


def _sync_goal_items(
    existing: list[GoalItem], completed_items: list[str]
) -> list[GoalItem]:
    if not existing or not completed_items:
        return existing
    done_lower = [c.strip().lower() for c in completed_items if c.strip()]
    updated: list[GoalItem] = []
    for item in existing:
        is_done = item.done or any(
            d in item.text.lower() or item.text.lower() in d for d in done_lower
        )
        updated.append(GoalItem(text=item.text, done=is_done))
    return updated


def _is_after(a: Optional[datetime], b: Optional[datetime], margin_seconds: int = 5) -> bool:
    if a is None or b is None:
        return False
    if (a.tzinfo is None) != (b.tzinfo is None):
        a_cmp = a.replace(tzinfo=None)
        b_cmp = b.replace(tzinfo=None)
    else:
        a_cmp = a
        b_cmp = b
    return a_cmp > b_cmp + timedelta(seconds=margin_seconds)


def _dedupe_new_goals(existing: list[GoalItem], candidates: list[str]) -> list[str]:
    existing_lower = [g.text.strip().lower() for g in existing if g.text.strip()]
    seen: list[str] = []
    out: list[str] = []
    for raw in candidates:
        text = str(raw).strip()
        if not text:
            continue
        low = text.lower()
        if any(e == low or e in low or low in e for e in existing_lower):
            continue
        if any(s == low or s in low or low in s for s in seen):
            continue
        seen.append(low)
        out.append(text)
    return out[:6]


def evaluate_watch_step(
    watch: SessionWatch,
    pool_eval: PoolEvaluation,
    snapshot: SessionSnapshot,
    config: JuicerConfig,
    judge_fn: Optional[JudgeCallable],
    judge_model: Optional[str],
    now: datetime,
) -> SupervisorAction:
    """Decide the next state-machine action for a single watch."""
    # L0.1 Never interrupt an actively running session
    if snapshot.run_state == SessionRunState.RUNNING:
        return SupervisorAction(kind="skip_running", reason="会话仍在运行中")

    # L0.2 Yield immediately if a human sent a new message after last resume or last goal sync
    ack_anchor = watch.goal_synced_at or watch.created_at
    takeover_anchor = (
        watch.last_resumed_at
        if watch.last_resumed_at is not None and _is_after(watch.last_resumed_at, ack_anchor, 0)
        else ack_anchor
    )
    if snapshot.last_user_at is not None and _is_after(snapshot.last_user_at, takeover_anchor, 5):
        return SupervisorAction(
            kind="human_takeover",
            reason="检测到真人在托管后发送了新消息，已自动暂停等待确认是否更新目标",
            user_activity_detected_at=snapshot.last_user_at,
        )

    # L0.3 Approval / interactive gate
    if snapshot.run_state == SessionRunState.NEEDS_APPROVAL:
        return SupervisorAction(
            kind="needs_attention",
            reason="会话正在等待人工授权或确认，已暂停自动推进",
        )

    # L0.4 Session itself ended with a rate-limit error -> wait for target pool quota
    if snapshot.run_state == SessionRunState.RATE_LIMITED:
        if watch.resume_count >= watch.max_resumes:
            return SupervisorAction(
                kind="needs_attention",
                reason=f"已达到最大自动续跑次数上限 ({watch.max_resumes})",
            )
        return SupervisorAction(
            kind="wait_quota",
            reason=snapshot.error_text or "会话因限流中断，等待目标额度池恢复",
        )

    # L0.5 Hard resume count limit
    if watch.resume_count >= watch.max_resumes:
        return SupervisorAction(
            kind="needs_attention",
            reason=f"已达到最大自动续跑次数上限 ({watch.max_resumes})",
        )

    # L0.6 Target pool quota check (never cross-pool)
    quota_block = _quota_gate_reason(watch, pool_eval)
    if quota_block is not None:
        return SupervisorAction(kind="wait_quota", reason=quota_block[1])

    # Single-shot mode OR waiting_reset state: send pending/configured prompt directly
    if watch.mode == WatchMode.SINGLE or watch.status == WatchStatus.WAITING_RESET:
        prompt = (watch.pending_next_prompt or watch.resume_prompt).strip()
        return SupervisorAction(
            kind="send_resume",
            reason="额度已满足条件，触发续跑",
            prompt_to_send=prompt,
            turn_hash_seen=snapshot.last_turn_hash or None,
        )

    # Autonomous OBSERVING loop: grace period right after delivering a resume prompt
    if (
        watch.last_resumed_at is not None
        and (now - watch.last_resumed_at) < timedelta(seconds=45)
    ):
        return SupervisorAction(
            kind="skip_running",
            reason="刚刚投递续跑指令，等待会话接收并开始执行",
        )

    # Edge-trigger only when a NEW turn hash appears
    if not snapshot.last_turn_hash or snapshot.last_turn_hash == watch.last_judged_turn_hash:
        return SupervisorAction(
            kind="skip_running",
            reason="等待会话产生新的回复后再评审",
        )

    # L0.7 No-progress circuit breaker
    if watch.consecutive_no_progress >= 2:
        return SupervisorAction(
            kind="needs_attention",
            reason="连续两轮未检测到实质进展，已熔断等待人工确认",
        )

    # L1 Objective verification command if configured
    if watch.verify_cmd:
        passed, out = _run_verify_cmd(
            watch.cwd,
            watch.verify_cmd,
            ssh_host=watch.ssh_host,
            provider=watch.provider,
        )
        if not passed:
            fix_prompt = (
                f"验证命令 `{watch.verify_cmd}` 未通过，请排查并修复以下错误后继续完成剩余目标：\n\n"
                f"```\n{out}\n```"
            )
            return SupervisorAction(
                kind="send_resume",
                reason=f"客观验证 `{watch.verify_cmd}` 未通过，自动推进修复",
                prompt_to_send=fix_prompt,
                turn_hash_seen=snapshot.last_turn_hash,
                no_progress_increment=False,
            )

    # L2 Semantic Judge (Fail-Closed: unconfigured or low confidence -> NEEDS_ATTENTION)
    if not judge_fn or not judge_model:
        return SupervisorAction(
            kind="needs_attention",
            reason="会话已停止，但未配置 L2 裁判模型，请人工确认或配置轻量裁判模型",
            turn_hash_seen=snapshot.last_turn_hash,
        )

    diff_stat = _git_diff_stat(watch.cwd, ssh_host=watch.ssh_host, provider=watch.provider)
    goal_lines = (
        "\n".join(
            f"- [{'x' if g.done else ' '}] {g.text}" for g in watch.goal_items
        )
        if watch.goal_items
        else (watch.goal_text or watch.session_title)
    )
    judge_prompt = (
        "你是严格的任务监工裁判。请仅根据下方提供的【托管目标】、【工作区 git diff 摘要】和【会话最近对话】进行判断，严禁调用任何本地文件、git 或终端命令去检查当前目录（目标会话可能位于其他目录或远程 SSH 主机）。\n"
        "决策规则（宁可保守，绝不画蛇添足）：\n"
        "- DONE：当前【托管目标】已全部完成（若助手只是礼貌性问要不要做目标之外的顺便优化/文档，也算 DONE）。\n"
        "- CONTINUE：目标中仍有明确未完成项，助手只是做完一部分就总结停下。\n"
        "- WAIT_HUMAN：需要人工拍板、授权、补充外部信息，或连续无进展/你拿不准。\n"
        "- new_user_goals：仅当最近对话中【用户本人】明确提出了不在【托管目标】清单里的新需求时才填写，绝不把助手主动建议的扩展项算作新目标，否则留空数组 []。\n"
        "请只输出严格 JSON（不要 markdown 代码块或多余文字），必须包含以下全部字段：\n"
        '{"decision": "CONTINUE|DONE|WAIT_HUMAN", "confidence": 0.92, "reason": "简短中文理由", '
        '"completed_items": ["已完成目标原文"], "remaining_items": ["未完成目标原文"], '
        '"new_user_goals": [], '
        '"next_prompt": "若为 CONTINUE 则给出发给助手的下一步具体指令，否则留空字符串"}\n'
        "其中 confidence 为 0.0 到 1.0 之间的小数（例如非常确定给 0.9~0.98）。\n\n"
        f"【托管目标】\n{goal_lines}\n\n"
        f"【上一轮托管发送的指令】\n{watch.pending_next_prompt or watch.resume_prompt}\n\n"
        f"【工作区 git diff 摘要】\n{diff_stat or '无/未检测'}\n\n"
        f"【会话最近对话】\n{snapshot.recent_turns[-3000:]}"
    )

    raw = judge_fn(judge_prompt, judge_model, JUDGE_SCHEMA)
    parsed = _parse_json_object(raw)
    if not parsed:
        # Retry once on transient timeout / malformed output
        raw = judge_fn(judge_prompt, judge_model, JUDGE_SCHEMA)
        parsed = _parse_json_object(raw)
    if not parsed:
        fail_reason = (
            "L2 裁判调用超时或无响应，已保守暂停（点恢复可重试）"
            if raw is None
            else "L2 裁判输出无法解析为 JSON，已保守暂停等待人工确认"
        )
        return SupervisorAction(
            kind="needs_attention",
            reason=fail_reason,
            turn_hash_seen=None,
        )

    decision = str(parsed.get("decision") or "WAIT_HUMAN").upper().strip()
    try:
        confidence = float(parsed.get("confidence") or 0.0)
        if confidence > 1.0 and confidence <= 100.0:
            confidence = confidence / 100.0
        confidence = max(0.0, min(1.0, confidence))
    except (TypeError, ValueError):
        confidence = 0.0
    reason = str(parsed.get("reason") or "").strip() or "无"
    completed_items = [
        str(x) for x in (parsed.get("completed_items") or []) if isinstance(x, str)
    ]
    remaining_items = [
        str(x) for x in (parsed.get("remaining_items") or []) if isinstance(x, str)
    ]
    raw_new_goals = [
        str(x) for x in (parsed.get("new_user_goals") or []) if isinstance(x, str)
    ]
    new_user_goals = _dedupe_new_goals(watch.goal_items, raw_new_goals)
    next_prompt = str(parsed.get("next_prompt") or "").strip()

    judgement = WatchJudgement(
        turn_hash=snapshot.last_turn_hash,
        decision=decision,
        confidence=confidence,
        reason=reason,
        completed_items=completed_items,
        remaining_items=remaining_items,
        new_user_goals=new_user_goals,
        next_prompt=next_prompt or None,
        model_used=judge_model,
        judged_at=now,
    )
    updated_goals = _sync_goal_items(watch.goal_items, completed_items)

    if decision == "DONE" and new_user_goals:
        return SupervisorAction(
            kind="needs_attention",
            reason=(
                f"原定目标已完成，但检测到对话中新增了 {len(new_user_goals)} 项用户目标，"
                "请确认是否采纳并继续托管"
            ),
            judgement=judgement,
            goal_items=updated_goals,
            turn_hash_seen=snapshot.last_turn_hash,
            suggested_new_goals=new_user_goals,
        )

    if decision == "DONE":
        return SupervisorAction(
            kind="done",
            reason=reason,
            judgement=judgement,
            goal_items=updated_goals,
            turn_hash_seen=snapshot.last_turn_hash,
        )

    if decision == "CONTINUE" and confidence >= config.judge_confidence_threshold:
        final_prompt = next_prompt or (
            f"请继续完成以下剩余目标（全部完成后再收尾）：\n"
            + "\n".join(f"- {r}" for r in remaining_items)
            if remaining_items
            else watch.resume_prompt
        )
        return SupervisorAction(
            kind="send_resume",
            reason=reason,
            prompt_to_send=final_prompt,
            judgement=judgement,
            goal_items=updated_goals,
            turn_hash_seen=snapshot.last_turn_hash,
            no_progress_increment=(not diff_stat and not completed_items),
            suggested_new_goals=new_user_goals or None,
        )

    return SupervisorAction(
        kind="needs_attention",
        reason=(
            f"裁判建议人工介入 ({decision}, 置信度 {confidence:.2f}): {reason}"
        ),
        judgement=judgement,
        goal_items=updated_goals,
        turn_hash_seen=snapshot.last_turn_hash,
        suggested_new_goals=new_user_goals or None,
    )
