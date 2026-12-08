"""Official OpenAI Codex CLI driver (`codex exec`)."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Optional

from token_juicer.ax_bridge import send_desktop_resume
from token_juicer.discovery import describe_codex_binary, find_codex_binary
from token_juicer.drivers.base import BaseDriver, DriverResult
from token_juicer.models import PoolId
from token_juicer.scheduler import parse_rate_limit_reset

RATE_LIMIT_MARKERS = (
    "hit your usage limit",
    "rate limit",
    "too many requests",
    "429",
    "try again at",
)

ACTIVE_WRITER_MARKERS = (
    "already has an active writer",
    "thread-store conflict",
)


def parse_codex_jsonl_thread_id(stdout: str) -> Optional[str]:
    """Extract the thread/session UUID from `codex exec --json` JSONL output."""
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        tid = obj.get("thread_id") or obj.get("session_id")
        if isinstance(tid, str) and tid.strip():
            return tid.strip()
        thread = obj.get("thread")
        if isinstance(thread, dict) and isinstance(thread.get("id"), str) and thread["id"].strip():
            return thread["id"].strip()
    return None


def parse_codex_jsonl_output(stdout: str) -> str:
    """Extract the final agent message text from `codex exec --json` JSONL output."""
    messages: list[str] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        item = obj.get("item")
        if isinstance(item, dict) and item.get("type") == "agent_message":
            text = str(item.get("text") or "").strip()
            if text:
                messages.append(text)
        elif obj.get("type") in ("message", "agent_message") and obj.get("text"):
            messages.append(str(obj["text"]).strip())
    return "\n\n".join(messages) if messages else stdout.strip()


class CodexCLIDriver(BaseDriver):
    name = "codex_cli"
    pool_id = PoolId.CODEX_5H

    def is_available(self) -> tuple[bool, str]:
        binary = find_codex_binary()
        if binary:
            return True, f"已就绪 ({describe_codex_binary(binary)})"
        return False, "未检测到 ChatGPT/Codex 桌面端或 codex CLI（安装 ChatGPT 桌面端或执行 `npm i -g @openai/codex`）"

    def execute(
        self,
        prompt: str,
        cwd: Optional[Path] = None,
        timeout: int = 900,
        model_tier: Optional[str] = None,
    ) -> DriverResult:
        binary = find_codex_binary()
        if not binary:
            return DriverResult(
                ok=False,
                output="",
                driver_name=self.name,
                exit_code=127,
                raw_stderr="codex CLI not installed",
            )
        cmd = [binary, "exec", "--sandbox", "workspace-write"]
        if model_tier:
            cmd.extend(["-m", model_tier])
        cmd.append(prompt)

        try:
            proc = subprocess.run(
                cmd,
                cwd=str(cwd) if cwd else None,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return DriverResult(
                ok=False,
                output="",
                driver_name=self.name,
                model_used=model_tier or "codex-default",
                exit_code=124,
                raw_stderr=f"Timed out after {timeout}s",
            )

        combined = f"{proc.stdout}\n{proc.stderr}"
        is_rl = any(m in combined.lower() for m in RATE_LIMIT_MARKERS) and proc.returncode != 0
        reset_at = parse_rate_limit_reset(combined, datetime.now().astimezone()) if is_rl else None
        return DriverResult(
            ok=proc.returncode == 0,
            output=proc.stdout.strip(),
            driver_name=self.name,
            model_used=model_tier or "codex-default",
            rate_limited=is_rl,
            parsed_reset_at=reset_at,
            estimated_units=8.0,
            exit_code=proc.returncode,
            raw_stderr=proc.stderr.strip()[:2000],
        )

    def _run_codex_session_cmd(
        self,
        binary: str,
        subcommand: str,
        session_id: str,
        prompt: str,
        cwd: Optional[Path],
        timeout: int,
        model_tier: Optional[str],
    ) -> tuple[Optional[subprocess.CompletedProcess[str]], Optional[DriverResult]]:
        cmd = [binary, "exec", subcommand, "--skip-git-repo-check", "--json"]
        if subcommand == "fork":
            cmd.extend(["--thread-source", "vscode"])
        if model_tier:
            cmd.extend(["-m", model_tier])
        cmd.extend([session_id, prompt])
        run_cwd = str(cwd) if (cwd is not None and cwd.exists()) else None
        try:
            proc = subprocess.run(
                cmd,
                cwd=run_cwd,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            return proc, None
        except subprocess.TimeoutExpired:
            return None, DriverResult(
                ok=False,
                output="",
                driver_name=self.name,
                model_used=model_tier or "codex-default",
                exit_code=124,
                raw_stderr=f"Timed out after {timeout}s",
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
    ) -> DriverResult:
        desktop_fallback_reason = ""
        if provider in (None, "codex") and session_title:
            ax = send_desktop_resume(
                "codex",
                session_title=session_title,
                prompt=prompt,
                session_id=session_id,
            )
            if ax.ok:
                win_label = ax.window_title or session_title
                sid_tag = f" · id={ax.verified_session_id[:8]}" if ax.verified_session_id else ""
                return DriverResult(
                    ok=True,
                    output=f"已直接向 Codex 桌面端原会话「{win_label}」发送续跑指令（{ax.mode}{sid_tag}），请在桌面端查看实时生成进度。",
                    driver_name="codex_desktop_ax",
                    model_used="desktop",
                    estimated_units=8.0,
                    exit_code=0,
                    resume_note=f"桌面端原会话直连发送完成（{win_label}）",
                )
            if ax.busy:
                return DriverResult(
                    ok=False,
                    output="",
                    driver_name="codex_desktop_ax",
                    model_used="desktop",
                    exit_code=1,
                    busy=True,
                    raw_stderr=ax.error,
                )
            if ax.permission_denied or ax.session_mismatch:
                return DriverResult(
                    ok=False,
                    output="",
                    driver_name="codex_desktop_ax",
                    model_used="desktop",
                    exit_code=1,
                    raw_stderr=ax.error,
                )
            if ax.screen_locked:
                desktop_fallback_reason = "锁屏/熄屏夜间模式"
            elif ax.session_not_found:
                desktop_fallback_reason = "桌面侧栏未展开该会话"
            # Fall through cleanly to headless CLI resume/fork!

        binary = find_codex_binary()
        if not binary:
            return DriverResult(
                ok=False,
                output="",
                driver_name=self.name,
                exit_code=127,
                raw_stderr="codex CLI not installed",
            )

        proc, timeout_res = self._run_codex_session_cmd(
            binary, "resume", session_id, prompt, cwd, timeout, model_tier
        )
        if timeout_res is not None:
            return timeout_res
        assert proc is not None

        combined = f"{proc.stdout}\n{proc.stderr}"
        resume_note: Optional[str] = None
        new_thread_id: Optional[str] = None

        if proc.returncode != 0 and any(m in combined.lower() for m in ACTIVE_WRITER_MARKERS):
            fork_proc, fork_timeout = self._run_codex_session_cmd(
                binary, "fork", session_id, prompt, cwd, timeout, model_tier
            )
            if fork_timeout is not None:
                return fork_timeout
            assert fork_proc is not None
            proc = fork_proc
            combined = f"{proc.stdout}\n{proc.stderr}"
            new_thread_id = parse_codex_jsonl_thread_id(proc.stdout)
            if proc.returncode == 0:
                short_id = f" ({new_thread_id[:8]})" if new_thread_id else ""
                prefix = f"[{desktop_fallback_reason}] " if desktop_fallback_reason else ""
                resume_note = (
                    f"{prefix}原会话存在桌面写锁，已通过桌面可见 fork 继承上下文续跑{short_id}"
                )
        elif proc.returncode == 0 and desktop_fallback_reason:
            resume_note = f"[{desktop_fallback_reason}] 已通过无头 CLI 原会话续跑"

        is_rl = any(m in combined.lower() for m in RATE_LIMIT_MARKERS) and proc.returncode != 0
        reset_at = parse_rate_limit_reset(combined, datetime.now().astimezone()) if is_rl else None
        return DriverResult(
            ok=proc.returncode == 0,
            output=parse_codex_jsonl_output(proc.stdout),
            driver_name=self.name,
            model_used=model_tier or "codex-default",
            rate_limited=is_rl,
            parsed_reset_at=reset_at,
            estimated_units=8.0,
            exit_code=proc.returncode,
            raw_stderr=proc.stderr.strip()[:2000],
            resumed_session_id=new_thread_id,
            resume_note=resume_note,
        )
