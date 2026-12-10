"""OpenAI Codex (ChatGPT Plus) provider plugin."""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path
import select
import subprocess
import time
import tomllib
from typing import TYPE_CHECKING, Any, Optional

from token_juicer.discovery import describe_codex_binary, find_codex_binary
from token_juicer.drivers.base import BaseDriver
from token_juicer.drivers.codex_cli import (
    CodexCLIDriver,
    has_pending_queue_for_thread,
    parse_codex_jsonl_output,
)
from token_juicer.drivers.mock_driver import MockDriver
from token_juicer.models import PoolId, PoolSpec, SessionRunState, SessionSnapshot
from token_juicer.probes.base import ProbeReading, parse_reset_hint
from token_juicer.probes.native_cli import probe_codex_rpc
from token_juicer.providers.base import ProviderPlugin
from token_juicer.ssh_remote import build_ssh_cmd, find_codex_ssh_host

if TYPE_CHECKING:
    from token_juicer.config import JuicerConfig

_RATE_LIMIT_KEYWORDS = (
    "hit your usage limit",
    "rate limit",
    "too many requests",
    "429",
    "try again at",
)

_FALLBACK_CODEX_MODELS: list[dict[str, str]] = [
    {"id": "gpt-5.1-codex-mini", "label": "GPT-5.1 Codex Mini (轻量推荐)"},
    {"id": "gpt-5.4-mini", "label": "GPT-5.4 Mini (轻量)"},
    {"id": "gpt-5.3-codex", "label": "GPT-5.3 Codex"},
    {"id": "gpt-5.2-codex", "label": "GPT-5.2 Codex"},
    {"id": "gpt-5.1-codex", "label": "GPT-5.1 Codex"},
    {"id": "o4-mini", "label": "o4-mini (轻量)"},
]


def parse_codex_model_list(payload: dict[str, Any]) -> list[dict[str, str]]:
    """Parse JSON-RPC result from `codex app-server` `model/list`."""
    result = payload.get("result", payload)
    if not isinstance(result, dict):
        return []
    raw_items = result.get("data") or result.get("models") or []
    if not isinstance(raw_items, list):
        return []
    seen: set[str] = set()
    models: list[dict[str, str]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("model") or item.get("id") or item.get("slug") or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        label = str(item.get("displayName") or item.get("display_name") or item.get("name") or mid).strip()
        models.append({"id": mid, "label": label})
    return models


def _list_codex_models_rpc(cmd: list[str], timeout: int = 6) -> list[dict[str, str]]:
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
    except OSError:
        return []

    def _send(obj: dict[str, Any]) -> None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()

    try:
        _send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "clientInfo": {"name": "token-juicer", "version": "0.2.1"},
                    "capabilities": {},
                },
            }
        )
        deadline = time.monotonic() + timeout
        sent_list = False
        while time.monotonic() < deadline and proc.stdout is not None:
            remaining = max(0.05, min(0.5, deadline - time.monotonic()))
            readable, _, _ = select.select([proc.stdout], [], [], remaining)
            if not readable:
                if proc.poll() is not None:
                    break
                continue
            line = proc.stdout.readline()
            if not line:
                break
            text = line.strip()
            if not text.startswith("{"):
                continue
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == 1 and not sent_list:
                sent_list = True
                _send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "model/list",
                        "params": {"limit": 50},
                    }
                )
            elif msg.get("id") == 2:
                return parse_codex_model_list(msg)
        return []
    except (OSError, BrokenPipeError):
        return []
    finally:
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)


def _read_codex_thread(
    cmd: list[str], session_id: str, timeout: int = 8
) -> Optional[dict[str, Any]]:
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
    except OSError:
        return None

    def _send(obj: dict[str, Any]) -> None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()

    try:
        _send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "clientInfo": {"name": "token-juicer", "version": "0.2.1"},
                    "capabilities": {},
                },
            }
        )
        deadline = time.monotonic() + timeout
        sent_read = False
        while time.monotonic() < deadline and proc.stdout is not None:
            remaining = max(0.05, min(0.5, deadline - time.monotonic()))
            readable, _, _ = select.select([proc.stdout], [], [], remaining)
            if not readable:
                if proc.poll() is not None:
                    break
                continue
            line = proc.stdout.readline()
            if not line:
                break
            text = line.strip()
            if not text.startswith("{"):
                continue
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == 1 and not sent_read:
                sent_read = True
                _send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "thread/read",
                        "params": {"threadId": session_id, "includeTurns": True},
                    }
                )
            elif msg.get("id") == 2:
                res = msg.get("result")
                return res if isinstance(res, dict) else None
        return None
    except (OSError, BrokenPipeError):
        return None
    finally:
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)


_ACTIVE_STATUS_VALUES = frozenset(
    {"active", "inprogress", "in_progress", "running", "pending", "streaming", "started"}
)
_TERMINAL_TURN_STATUSES = frozenset(
    {"completed", "failed", "interrupted", "cancelled", "canceled", "aborted"}
)


def _extract_status_str(raw: Any) -> str:
    if isinstance(raw, dict):
        return str(raw.get("type") or raw.get("state") or raw.get("status") or "").lower().strip()
    return str(raw or "").lower().strip()


def parse_codex_thread_snapshot(
    session_id: str, payload: dict[str, Any]
) -> SessionSnapshot:
    thread = payload.get("thread") if isinstance(payload.get("thread"), dict) else payload
    turns = thread.get("turns") if isinstance(thread.get("turns"), list) else []
    run_state = SessionRunState.IDLE if turns else SessionRunState.UNKNOWN
    last_user_at: Optional[datetime] = None
    error_text: Optional[str] = None
    snippets: list[str] = []
    now = datetime.now().astimezone()

    # Check thread-level live status fields (e.g. {"type": "active"} or activeTurnId)
    thread_status = _extract_status_str(thread.get("status") or thread.get("state"))
    if (
        thread_status in _ACTIVE_STATUS_VALUES
        or bool(thread.get("activeTurn"))
        or bool(thread.get("activeTurnId"))
        or bool(thread.get("inProgress"))
    ):
        run_state = SessionRunState.RUNNING

    # If rollout JSONL file was modified within the last 30s, Codex Desktop is actively writing
    rollout_path = thread.get("path")
    if isinstance(rollout_path, str) and rollout_path.strip():
        try:
            p = Path(rollout_path)
            if p.is_file() and (time.time() - p.stat().st_mtime) < 30.0:
                run_state = SessionRunState.RUNNING
        except OSError:
            pass

    for idx, turn in enumerate(turns[-4:]):
        if not isinstance(turn, dict):
            continue
        is_last_turn = idx == len(turns[-4:]) - 1
        status = _extract_status_str(turn.get("status"))
        if status in _ACTIVE_STATUS_VALUES:
            run_state = SessionRunState.RUNNING
        err = turn.get("error")
        if err:
            err_msg = str(err.get("message") if isinstance(err, dict) else err)
            error_text = err_msg[:500]
            if any(k in err_msg.lower() for k in _RATE_LIMIT_KEYWORDS):
                run_state = SessionRunState.RATE_LIMITED

        items = turn.get("items") if isinstance(turn.get("items"), list) else []
        last_item_type = ""
        turn_users: list[str] = []
        turn_agents: list[str] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            itype = str(item.get("type") or "").lower()
            last_item_type = itype
            if _extract_status_str(item.get("status")) in _ACTIVE_STATUS_VALUES:
                run_state = SessionRunState.RUNNING
            text = ""
            if isinstance(item.get("text"), str):
                text = item["text"].strip()
            elif isinstance(item.get("content"), list):
                parts = [
                    str(p.get("text") or "")
                    for p in item["content"]
                    if isinstance(p, dict)
                ]
                text = " ".join(parts).strip()
            if not text:
                continue
            if "user" in itype:
                turn_users.append(text[:600])
                ts = parse_reset_hint(turn.get("updatedAt") or turn.get("createdAt"), now)
                if ts:
                    last_user_at = ts
            elif "agent" in itype or "assistant" in itype:
                turn_agents.append(text[:900])

        for u in turn_users:
            snippets.append(f"用户: {u}")
        if turn_agents:
            snippets.append(f"助手: {turn_agents[-1]}")

        if (
            is_last_turn
            and status not in _TERMINAL_TURN_STATUSES
            and last_item_type
            and any(k in last_item_type for k in ("command", "tool", "exec", "file", "mcp", "reason", "search"))
        ):
            run_state = SessionRunState.RUNNING

    recent_turns = "\n".join(snippets[-8:])[-3500:]
    turn_hash = (
        hashlib.sha256(recent_turns.encode("utf-8", errors="ignore")).hexdigest()[:16]
        if recent_turns
        else ""
    )
    return SessionSnapshot(
        session_id=session_id,
        provider="codex",
        run_state=run_state,
        last_turn_hash=turn_hash,
        last_user_at=last_user_at,
        recent_turns=recent_turns,
        error_text=error_text,
        raw_metadata={"turns_count": len(turns)},
    )


class CodexProvider(ProviderPlugin):
    provider_id = "codex"
    display_name = "Codex (ChatGPT Plus)"
    capabilities = frozenset(
        {"probe", "sessions", "execute", "resume_lockscreen", "ssh_remote", "inspect", "judge"}
    )

    def pool_specs(self, config: "JuicerConfig") -> list[PoolSpec]:
        return [
            PoolSpec(
                pool_id=PoolId.CODEX_5H,
                provider=self.provider_id,
                display_name="Codex 5h×7d 池 (ChatGPT Plus)",
                window_type="5h",
                window_capacity_units=100.0,
                weekly_capacity_units=700.0,
                default_model=None,
                light_model=None,
                supports_light_throttle=False,
            )
        ]

    def create_drivers(
        self, config: "JuicerConfig", dry_run: bool = False
    ) -> dict[PoolId, BaseDriver]:
        if dry_run:
            return {PoolId.CODEX_5H: MockDriver(PoolId.CODEX_5H)}
        return {PoolId.CODEX_5H: CodexCLIDriver()}

    def probe(self, now: datetime) -> list[ProbeReading]:
        reading = probe_codex_rpc(now)
        return [reading] if reading is not None else []

    def list_sessions(
        self, limit: int = 20, cursor: Optional[str] = None
    ) -> dict:
        from token_juicer.sessions import list_product_sessions

        return list_product_sessions("codex", limit=limit, cursor=cursor)

    def inspect_session(
        self, session_id: str, ssh_host: Optional[str] = None
    ) -> SessionSnapshot:
        if ssh_host:
            host = find_codex_ssh_host(ssh_host)
            if host is not None:
                remote_cmd = 'PATH="$HOME/.local/bin:/usr/local/bin:$PATH" codex app-server'
                payload = _read_codex_thread(build_ssh_cmd(host, remote_cmd), session_id)
                if payload:
                    return parse_codex_thread_snapshot(session_id, payload)
            return SessionSnapshot(session_id=session_id, provider="codex")

        pending_queue = has_pending_queue_for_thread(session_id)
        binary = find_codex_binary()
        if not binary:
            return SessionSnapshot(
                session_id=session_id,
                provider="codex",
                run_state=SessionRunState.RUNNING if pending_queue else SessionRunState.UNKNOWN,
                raw_metadata={"pending_queue": pending_queue},
            )
        payload = _read_codex_thread([binary, "app-server"], session_id)
        if not payload:
            return SessionSnapshot(
                session_id=session_id,
                provider="codex",
                run_state=SessionRunState.RUNNING if pending_queue else SessionRunState.UNKNOWN,
                raw_metadata={"pending_queue": pending_queue},
            )
        snap = parse_codex_thread_snapshot(session_id, payload)
        if pending_queue:
            snap.run_state = SessionRunState.RUNNING
            snap.raw_metadata["pending_queue"] = True
        return snap

    def run_judge_prompt(
        self,
        prompt: str,
        model: str,
        json_schema: Optional[dict] = None,
        timeout: int = 30,
    ) -> Optional[str]:
        binary = find_codex_binary()
        if not binary or not model.strip():
            return None
        cmd = [
            binary,
            "exec",
            "--sandbox",
            "read-only",
            "--skip-git-repo-check",
            "--json",
            "-m",
            model.strip(),
            "-c",
            'model_reasoning_effort="low"',
            prompt,
        ]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if proc.returncode != 0:
            return None
        return parse_codex_jsonl_output(proc.stdout)

    def list_available_models(self) -> list[dict[str, str]]:
        binary = find_codex_binary()
        if binary:
            rpc_models = _list_codex_models_rpc([binary, "app-server"])
            if rpc_models:
                return rpc_models
        models = list(_FALLBACK_CODEX_MODELS)
        cfg_path = Path.home() / ".codex" / "config.toml"
        if cfg_path.is_file():
            try:
                raw = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
                configured = str(raw.get("model") or "").strip()
                if configured and all(m["id"] != configured for m in models):
                    models.insert(0, {"id": configured, "label": f"{configured} (当前默认)"})
            except (OSError, tomllib.TOMLDecodeError):
                pass
        return models

    def doctor_checks(self) -> list[tuple[str, Optional[str], str, bool]]:
        codex_bin = find_codex_binary()
        return [
            (
                "codex (ChatGPT Plus)",
                describe_codex_binary(codex_bin) if codex_bin else None,
                "安装 ChatGPT/Codex 桌面端，或 `npm i -g @openai/codex && codex login`",
                True,
            )
        ]
