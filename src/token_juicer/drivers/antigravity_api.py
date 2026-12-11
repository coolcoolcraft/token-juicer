"""Official Antigravity driver (`agy -p` CLI with ConversationService HTTP fallback)."""

from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

import httpx

from token_juicer.agy_sidecar import (
    remote_sidecar_alive,
    send_via_remote_sidecar,
    send_via_sidecar,
    sidecar_alive,
)
from token_juicer.discovery import find_agy_binary
from token_juicer.drivers.base import BaseDriver, DriverResult
from token_juicer.models import PoolId
from token_juicer.rpc_utils import run_subprocess
from token_juicer.scheduler import parse_rate_limit_reset
from token_juicer.sessions import extract_antigravity_transcript_context

RATE_LIMIT_MARKERS = ("rate limit", "quota", "429", "resource_exhausted", "limit reached")


class AntigravityAPIDriver(BaseDriver):
    def __init__(
        self,
        pool_id: PoolId = PoolId.ANTIGRAVITY_GEMINI,
        default_model: str = "gemini-4-carbon-medium",
    ) -> None:
        self.pool_id = pool_id
        self.default_model = default_model
        self.name = f"agy_{pool_id.value}"

    def _endpoint_and_headers(self) -> tuple[Optional[str], dict[str, str]]:
        addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
        csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
        if not addr or not csrf:
            return None, {}
        return f"http://{addr}/product.v1.ConversationService", {
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        }

    def is_available(self) -> tuple[bool, str]:
        agy_bin = find_agy_binary()
        if agy_bin:
            return True, f"已就绪 (agy CLI: {agy_bin})"
        base, _ = self._endpoint_and_headers()
        if base:
            return True, "已就绪 (Antigravity Local API)"
        if sidecar_alive():
            return True, "已就绪 (Antigravity Sidecar 续跑桥)"
        return False, "执行通道未就绪（不影响水位探针；如需自动续跑请启用续跑桥或安装 agy CLI）"

    def _execute_cli(
        self,
        binary: str,
        prompt: str,
        cwd: Optional[Path],
        timeout: int,
        tier: str,
    ) -> DriverResult:
        cmd = [binary, "-p", prompt, "--model", tier, "--output-format", "text"]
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
                model_used=tier,
                exit_code=124,
                raw_stderr=f"Timed out after {timeout}s",
            )

        combined = f"{proc.stdout}\n{proc.stderr}"
        is_rl = any(m in combined.lower() for m in RATE_LIMIT_MARKERS) and proc.returncode != 0
        reset_at = parse_rate_limit_reset(combined, datetime.now().astimezone()) if is_rl else None
        units = 6.0 if self.pool_id == PoolId.ANTIGRAVITY_GEMINI else 8.0
        return DriverResult(
            ok=proc.returncode == 0,
            output=proc.stdout.strip(),
            driver_name=self.name,
            model_used=tier,
            rate_limited=is_rl,
            parsed_reset_at=reset_at,
            estimated_units=units,
            exit_code=proc.returncode,
            raw_stderr=proc.stderr.strip()[:2000],
        )

    def execute(
        self,
        prompt: str,
        cwd: Optional[Path] = None,
        timeout: int = 900,
        model_tier: Optional[str] = None,
    ) -> DriverResult:
        tier = model_tier or self.default_model
        agy_bin = find_agy_binary()
        if agy_bin:
            return self._execute_cli(agy_bin, prompt, cwd, timeout, tier)

        base, headers = self._endpoint_and_headers()
        if not base:
            return DriverResult(
                ok=False,
                output="",
                driver_name=self.name,
                model_used=tier,
                exit_code=1,
                raw_stderr="Neither agy CLI nor ANTIGRAVITY_LS_ADDRESS/CSRF_TOKEN available",
            )

        full_prompt = f"[Working Directory: {cwd}]\n\n{prompt}" if cwd else prompt
        payload: dict = {
            "title": "TokenJuicer Task",
            "model": tier,
            "tags": ["token-juicer"],
            "prompt": [{"text": full_prompt}],
        }
        project_id = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
        if project_id:
            payload["projectId"] = project_id

        started = time.monotonic()
        try:
            with httpx.Client(timeout=30.0) as client:
                resp = client.post(
                    f"{base}/CreateConversation", headers=headers, json=payload
                )
                if resp.status_code == 429 or "quota" in resp.text.lower():
                    return DriverResult(
                        ok=False,
                        output="",
                        driver_name=self.name,
                        model_used=tier,
                        rate_limited=True,
                        parsed_reset_at=parse_rate_limit_reset(
                            resp.text, datetime.now().astimezone()
                        ),
                        exit_code=resp.status_code,
                        raw_stderr=resp.text[:1000],
                    )
                resp.raise_for_status()
                conv = resp.json().get("conversation", {})
                conv_id = conv.get("id")
                if not conv_id:
                    return DriverResult(
                        ok=False,
                        output="",
                        driver_name=self.name,
                        model_used=tier,
                        exit_code=1,
                        raw_stderr="CreateConversation returned no conversation id",
                    )

                # Poll GetConversation until RUN_STATE_IDLE or timeout
                summary = ""
                while time.monotonic() - started < timeout:
                    time.sleep(2.0)
                    poll = client.post(
                        f"{base}/GetConversation",
                        headers=headers,
                        json={"conversationId": conv_id},
                    )
                    poll.raise_for_status()
                    state = poll.json().get("state", {})
                    summary = state.get("summary", summary)
                    run_state = state.get("runState", "")
                    if run_state == "RUN_STATE_IDLE":
                        return DriverResult(
                            ok=True,
                            output=f"Antigravity 会话完成 (id={conv_id})\n\n摘要：{summary}",
                            driver_name=self.name,
                            model_used=tier,
                            estimated_units=5.0 if tier == "flash" else 12.0,
                            exit_code=0,
                        )
                    if run_state == "RUN_STATE_CANCELLING":
                        return DriverResult(
                            ok=False,
                            output=summary,
                            driver_name=self.name,
                            model_used=tier,
                            exit_code=1,
                            raw_stderr="Conversation cancelled",
                        )

                return DriverResult(
                    ok=False,
                    output=summary,
                    driver_name=self.name,
                    model_used=tier,
                    exit_code=124,
                    raw_stderr=f"Timed out waiting for conversation {conv_id}",
                )
        except httpx.HTTPError as exc:
            return DriverResult(
                ok=False,
                output="",
                driver_name=self.name,
                model_used=tier,
                exit_code=1,
                raw_stderr=str(exc)[:1000],
            )

    def _run_agy_json(
        self,
        cmd: list[str],
        cwd: Optional[Path],
        timeout: int,
        tier: str,
        resume_note: Optional[str] = None,
        resumed_provider: Optional[str] = None,
    ) -> DriverResult:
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
        except subprocess.TimeoutExpired:
            return DriverResult(
                ok=False,
                output="",
                driver_name=self.name,
                model_used=tier,
                exit_code=124,
                raw_stderr=f"Timed out after {timeout}s",
            )
        combined = f"{proc.stdout}\n{proc.stderr}"
        is_rl = any(m in combined.lower() for m in RATE_LIMIT_MARKERS) and proc.returncode != 0
        reset_at = parse_rate_limit_reset(combined, datetime.now().astimezone()) if is_rl else None
        out_text = proc.stdout.strip()
        new_sid: Optional[str] = None
        try:
            parsed = json.loads(out_text)
            if isinstance(parsed, dict):
                if parsed.get("response"):
                    out_text = str(parsed["response"]).strip()
                elif parsed.get("result"):
                    out_text = str(parsed["result"]).strip()
                for key in ("session_id", "conversation_id", "conversationId", "sessionId"):
                    val = parsed.get(key)
                    if isinstance(val, str) and val.strip():
                        new_sid = val.strip()
                        break
        except json.JSONDecodeError:
            pass
        units = 6.0 if self.pool_id == PoolId.ANTIGRAVITY_GEMINI else 8.0
        return DriverResult(
            ok=proc.returncode == 0,
            output=out_text,
            driver_name=self.name,
            model_used=tier,
            rate_limited=is_rl,
            parsed_reset_at=reset_at,
            estimated_units=units,
            exit_code=proc.returncode,
            raw_stderr=proc.stderr.strip()[:2000],
            resumed_session_id=new_sid,
            resumed_provider=resumed_provider if new_sid else None,
            resume_note=resume_note if proc.returncode == 0 else None,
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
        tier = model_tier or self.default_model
        if ssh_host:
            if remote_sidecar_alive(ssh_host):
                sent = send_via_remote_sidecar(ssh_host, session_id, prompt, model=model_tier)
                if sent.ok:
                    label = session_title or session_id[:8]
                    note = (
                        f"已通过 SSH ({ssh_host}) 官方 Sidecar 精确投递到远程原会话"
                        f"「{label}」({session_id[:8]})"
                    )
                    return DriverResult(
                        ok=True,
                        output=note,
                        driver_name="antigravity_ssh_sidecar",
                        model_used="desktop-ssh",
                        estimated_units=6.0,
                        exit_code=0,
                        resume_note=note,
                    )
                return DriverResult(
                    ok=False,
                    output="",
                    driver_name="antigravity_ssh_sidecar",
                    model_used="desktop-ssh",
                    exit_code=1,
                    raw_stderr=sent.error,
                )
            return DriverResult(
                ok=False,
                output="",
                driver_name="antigravity_ssh_sidecar",
                model_used="desktop-ssh",
                exit_code=1,
                raw_stderr=(
                    f"远程主机 {ssh_host} 的 TokenJuicer Sidecar 未运行："
                    f"请先执行 `uv run juicer sidecar-install --ssh {ssh_host}` "
                    "并在该 SSH 窗口左侧 Automations 面板启用「TokenJuicer 续跑桥」。"
                ),
            )

        agy_bin = find_agy_binary()
        if provider == "agy_cli" and agy_bin:
            cmd = [
                agy_bin,
                "--resume",
                session_id,
                "-p",
                prompt,
                "--model",
                tier,
                "--output-format",
                "json",
            ]
            return self._run_agy_json(cmd, cwd, timeout, tier)

        if provider in (None, "antigravity_desktop"):
            fallback_reason = ""
            if sidecar_alive():
                sent = send_via_sidecar(session_id, prompt, model=model_tier)
                if sent.ok:
                    label = session_title or session_id[:8]
                    note = f"已通过官方 Sidecar 以用户身份精确投递到桌面端原会话「{label}」({session_id[:8]})"
                    return DriverResult(
                        ok=True,
                        output=note,
                        driver_name="antigravity_sidecar",
                        model_used="desktop",
                        estimated_units=6.0,
                        exit_code=0,
                        resume_note=note,
                    )
                fallback_reason = f"Sidecar 投递失败: {sent.error}"
            else:
                fallback_reason = "TokenJuicer Sidecar 未运行（请在 Antigravity Automations 面板启用）"
        else:
            fallback_reason = ""

        context_excerpt = extract_antigravity_transcript_context(session_id)
        if context_excerpt:
            wrapped = (
                f"[续跑桌面端会话 ID: {session_id}]\n"
                f"以下是该会话最近几轮对话上下文：\n"
                f"---\n{context_excerpt}\n---\n\n"
                f"请基于上述进度继续执行以下指令：\n{prompt}"
            )
            note = f"[{fallback_reason}] 已自动提取 Antigravity 桌面端上下文并在 agy 会话中续跑" if fallback_reason else "已自动提取 Antigravity 桌面端上下文并在 agy 会话中续跑"
        else:
            wrapped = (
                f"[续跑参考会话 ID: {session_id}]\n\n"
                f"请延续该任务上下文执行以下指令：\n{prompt}"
            )
            note = "已在 agy 会话中接续执行"

        if agy_bin:
            cmd = [
                agy_bin,
                "-p",
                wrapped,
                "--model",
                tier,
                "--output-format",
                "json",
            ]
            return self._run_agy_json(
                cmd,
                cwd,
                timeout,
                tier,
                resume_note=note,
                resumed_provider="agy_cli",
            )

        return self.execute(prompt=wrapped, cwd=cwd, timeout=timeout, model_tier=tier)
