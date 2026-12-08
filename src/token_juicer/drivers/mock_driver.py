"""Deterministic dry-run / demo driver so TokenJuicer works out of the box."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

from token_juicer.drivers.base import BaseDriver, DriverResult
from token_juicer.models import PoolId
from token_juicer.scheduler import parse_rate_limit_reset


class MockDriver(BaseDriver):
    """Simulates driver execution safely in dry-run or test mode."""

    def __init__(
        self,
        pool_id: PoolId,
        simulate_rate_limit_text: Optional[str] = None,
        write_worktree_file: bool = True,
    ) -> None:
        self.pool_id = pool_id
        self.name = f"mock_{pool_id.value}"
        self.simulate_rate_limit_text = simulate_rate_limit_text
        self.write_worktree_file = write_worktree_file

    def is_available(self) -> tuple[bool, str]:
        return True, f"Dry-Run 演练模式 ({self.name})"

    def execute(
        self,
        prompt: str,
        cwd: Optional[Path] = None,
        timeout: int = 900,
        model_tier: Optional[str] = None,
    ) -> DriverResult:
        if self.simulate_rate_limit_text:
            from token_juicer.scheduler import parse_rate_limit_reset

            reset_at = parse_rate_limit_reset(
                self.simulate_rate_limit_text, datetime.now().astimezone()
            )
            return DriverResult(
                ok=False,
                output="",
                driver_name=self.name,
                model_used=model_tier or "mock",
                rate_limited=True,
                parsed_reset_at=reset_at,
                estimated_units=0.0,
                exit_code=429,
                raw_stderr=self.simulate_rate_limit_text,
            )

        if "PRIMER_PING" in prompt:
            return DriverResult(
                ok=True,
                output="PONG (5h window primed)",
                driver_name=self.name,
                model_used=model_tier or "mock-primer",
                estimated_units=0.5,
                exit_code=0,
            )

        # If running inside an isolated Git Worktree, produce a clean non-destructive note
        if cwd is not None and self.write_worktree_file:
            artifact_file = cwd / f"JUICER_NOTE_{self.pool_id.value}.md"
            artifact_file.write_text(
                f"# TokenJuicer Dry-Run Output ({self.pool_id.value})\n\n"
                f"- Model tier: `{model_tier or 'default'}`\n"
                f"- Generated at: `{datetime.now().astimezone().isoformat()}`\n\n"
                f"## Prompt Excerpt\n\n{prompt[:400]}\n",
                encoding="utf-8",
            )

        summary = (
            f"# 🍹 TokenJuicer 产出报告 ({self.pool_id.value})\n\n"
            f"- **驱动**: `{self.name}` (dry-run)\n"
            f"- **模型档位**: `{model_tier or 'default'}`\n"
            f"- **核心提炼**:\n"
            f"  1. 已在隔离环境中完成任务解析与结构化整理。\n"
            f"  2. 未触碰主工作区，待你在早安收菜台审阅确认。\n\n"
            f"## 原始任务指令\n\n> {prompt[:500]}\n"
        )
        units = 6.0 if self.pool_id == PoolId.ANTIGRAVITY_GEMINI else 8.0
        return DriverResult(
            ok=True,
            output=summary,
            driver_name=self.name,
            model_used=model_tier or "mock-default",
            estimated_units=units,
            exit_code=0,
        )

    def resume_session(
        self,
        session_id: str,
        prompt: str,
        cwd: Optional[Path] = None,
        timeout: int = 900,
        model_tier: Optional[str] = None,
        provider: Optional[str] = None,
        session_title: Optional[str] = None,
        ssh_host: Optional[str] = None,
    ) -> DriverResult:
        if self.simulate_rate_limit_text:
            reset_at = parse_rate_limit_reset(
                self.simulate_rate_limit_text, datetime.now().astimezone()
            )
            return DriverResult(
                ok=False,
                output="",
                driver_name=self.name,
                model_used=model_tier or "mock",
                rate_limited=True,
                parsed_reset_at=reset_at,
                estimated_units=0.0,
                exit_code=429,
                raw_stderr=self.simulate_rate_limit_text,
            )
        units = 6.0 if self.pool_id == PoolId.ANTIGRAVITY_GEMINI else 8.0
        return DriverResult(
            ok=True,
            output=(
                f"# 🍹 断点续跑完成 ({self.pool_id.value})\n\n"
                f"- **会话 ID**: `{session_id}`\n"
                f"- **续跑指令**: {prompt[:200]}\n"
            ),
            driver_name=self.name,
            model_used=model_tier or "mock-resume",
            estimated_units=units,
            exit_code=0,
        )
