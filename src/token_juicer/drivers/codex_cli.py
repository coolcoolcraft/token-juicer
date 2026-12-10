"""Official OpenAI Codex CLI driver (`codex exec`)."""

from __future__ import annotations

import json
import os
import re
import shlex
import sqlite3
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from token_juicer.discovery import describe_codex_binary, find_codex_binary
from token_juicer.drivers.base import BaseDriver, DriverResult
from token_juicer.models import PoolId
from token_juicer.platform import get_platform
from token_juicer.rpc_utils import run_subprocess, sqlite_readonly_uri
from token_juicer.scheduler import parse_rate_limit_reset
from token_juicer.ssh_remote import SSHHostConfig, build_ssh_cmd, find_codex_ssh_host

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


_QUEUED_RE = re.compile(r"Queued message ([0-9a-fA-F-]{36})")


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))


def codex_desktop_running() -> bool:
    """True when the ChatGPT/Codex desktop app (which consumes `codex queue`) is running."""
    return get_platform().codex_desktop_running()


def parse_queued_message_id(text: str) -> Optional[str]:
    m = _QUEUED_RE.search(text or "")
    return m.group(1) if m else None


def queue_item_pending(message_id: str, db_path: Optional[Path] = None) -> Optional[bool]:
    """True if the queued item is still waiting, False once consumed, None if unknown."""
    target = db_path or (codex_home() / "queue_1.sqlite")
    if not target.is_file():
        return None
    try:
        conn = sqlite3.connect(sqlite_readonly_uri(target), uri=True, timeout=2.0)
        try:
            row = conn.execute(
                "SELECT 1 FROM queued_items WHERE id = ? LIMIT 1", (message_id,)
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    return row is not None


def has_pending_queue_for_thread(session_id: str, db_path: Optional[Path] = None) -> bool:
    """True if Codex Desktop still has an unconsumed queued message for `session_id`."""
    if not session_id:
        return False
    target = db_path or (codex_home() / "queue_1.sqlite")
    if not target.is_file():
        return False
    try:
        conn = sqlite3.connect(sqlite_readonly_uri(target), uri=True, timeout=2.0)
        try:
            cols = [
                str(r[1])
                for r in conn.execute("PRAGMA table_info(queued_items)").fetchall()
            ]
            thread_col = next(
                (c for c in ("thread_id", "threadId", "session_id", "conversation_id") if c in cols),
                None,
            )
            if not thread_col:
                return False
            row = conn.execute(
                f"SELECT 1 FROM queued_items WHERE {thread_col} = ? LIMIT 1",
                (session_id,),
            ).fetchone()
            return row is not None
        finally:
            conn.close()
    except sqlite3.Error:
        return False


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
            proc = run_subprocess(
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
            proc = run_subprocess(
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

    def _queue_resume(
        self,
        binary: str,
        session_id: str,
        prompt: str,
        consume_wait: float = 45.0,
        poll_interval: float = 1.5,
    ) -> Optional[DriverResult]:
        """Deliver via `codex queue`; return None when the queue path is unusable."""
        try:
            proc = run_subprocess(
                [binary, "queue", "--thread", session_id, "--message", prompt, "--resume"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        combined = f"{proc.stdout}\n{proc.stderr}"
        message_id = parse_queued_message_id(combined)
        if proc.returncode != 0 or not message_id:
            return None

        consumed = False
        deadline = time.monotonic() + consume_wait
        while time.monotonic() < deadline:
            pending = queue_item_pending(message_id)
            if pending is False:
                consumed = True
                break
            if pending is None:
                break
            time.sleep(poll_interval)

        short = session_id[:8]
        if consumed:
            note = f"已通过 codex queue 精确投递到原会话 {short}，桌面端已接收并开始执行"
        else:
            note = f"已通过 codex queue 入队原会话 {short}，桌面端空闲后自动执行"
        return DriverResult(
            ok=True,
            output=note,
            driver_name="codex_queue",
            model_used="desktop",
            estimated_units=8.0,
            exit_code=0,
            resume_note=note,
        )

    def _resume_ssh(
        self,
        ssh_host: str,
        session_id: str,
        prompt: str,
        timeout: int,
        model_tier: Optional[str],
    ) -> DriverResult:
        host = find_codex_ssh_host(ssh_host) or SSHHostConfig(
            hostname=ssh_host, display_name=ssh_host
        )
        path_prefix = 'PATH="$HOME/.local/bin:/usr/local/bin:$PATH"'
        queue_cmd = (
            f"{path_prefix} codex queue --thread {shlex.quote(session_id)} "
            f"--message {shlex.quote(prompt)} --resume"
        )
        try:
            proc = run_subprocess(
                build_ssh_cmd(host, queue_cmd),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            combined = f"{proc.stdout}\n{proc.stderr}"
            if proc.returncode == 0 and parse_queued_message_id(combined):
                note = (
                    f"已通过 SSH ({host.display_name}) codex queue "
                    f"精确投递到远程原会话 {session_id[:8]}"
                )
                return DriverResult(
                    ok=True,
                    output=note,
                    driver_name="codex_ssh_queue",
                    model_used="desktop-ssh",
                    estimated_units=8.0,
                    exit_code=0,
                    resume_note=note,
                )
        except (OSError, subprocess.TimeoutExpired):
            pass

        # Fallback: remote `codex exec resume` over SSH
        model_flag = f"-m {shlex.quote(model_tier)} " if model_tier else ""
        exec_cmd = (
            f"{path_prefix} codex exec resume --skip-git-repo-check --json "
            f"{model_flag}{shlex.quote(session_id)} {shlex.quote(prompt)}"
        )
        try:
            proc = run_subprocess(
                build_ssh_cmd(host, exec_cmd),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return DriverResult(
                ok=False,
                output="",
                driver_name="codex_ssh_exec",
                model_used=model_tier or "codex-default",
                exit_code=124,
                raw_stderr=f"SSH codex exec timed out after {timeout}s",
            )
        combined = f"{proc.stdout}\n{proc.stderr}"
        is_rl = any(m in combined.lower() for m in RATE_LIMIT_MARKERS) and proc.returncode != 0
        reset_at = parse_rate_limit_reset(combined, datetime.now().astimezone()) if is_rl else None
        return DriverResult(
            ok=proc.returncode == 0,
            output=parse_codex_jsonl_output(proc.stdout),
            driver_name="codex_ssh_exec",
            model_used=model_tier or "codex-default",
            rate_limited=is_rl,
            parsed_reset_at=reset_at,
            estimated_units=8.0,
            exit_code=proc.returncode,
            raw_stderr=proc.stderr.strip()[:2000],
            resume_note=(
                f"已通过 SSH ({host.display_name}) 远程 CLI 续跑完成"
                if proc.returncode == 0
                else None
            ),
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
        if ssh_host:
            return self._resume_ssh(ssh_host, session_id, prompt, timeout, model_tier)

        desktop_fallback_reason = ""
        binary = find_codex_binary()
        if not binary:
            return DriverResult(
                ok=False,
                output="",
                driver_name=self.name,
                exit_code=127,
                raw_stderr="codex CLI not installed",
            )

        # Primary path: official `codex queue` — delivered by exact thread UUID into the
        # original session and consumed by the running desktop app. No GUI, works while locked.
        if codex_desktop_running():
            queued = self._queue_resume(binary, session_id, prompt)
            if queued is not None:
                return queued
            desktop_fallback_reason = "codex queue 不可用"
        else:
            desktop_fallback_reason = "桌面端未运行"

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
