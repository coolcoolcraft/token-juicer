"""Google Antigravity provider plugin."""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time
from typing import TYPE_CHECKING, Optional

from token_juicer.agy_sidecar import (
    get_metadata_via_remote_sidecar,
    get_metadata_via_sidecar,
    remote_sidecar_alive,
    sidecar_alive,
)
from token_juicer.discovery import find_agy_binary
from token_juicer.drivers.antigravity_api import AntigravityAPIDriver
from token_juicer.drivers.base import BaseDriver
from token_juicer.drivers.mock_driver import MockDriver
from token_juicer.models import PoolId, PoolSpec, SessionRunState, SessionSnapshot
from token_juicer.probes.antigravity_local import probe_antigravity_local
from token_juicer.probes.base import ProbeReading
from token_juicer.probes.native_cli import probe_agy_cli
from token_juicer.providers.base import ProviderPlugin
from token_juicer.rpc_utils import run_subprocess
from token_juicer.sessions import (
    extract_antigravity_transcript_details,
    fetch_remote_antigravity_transcript_details,
)

if TYPE_CHECKING:
    from token_juicer.config import JuicerConfig

_RATE_LIMIT_MARKERS = (
    "rate limit exceeded",
    "hit your usage limit",
    "quota exceeded",
    "resource_exhausted",
    "too many requests",
    "limit reached",
)

_FALLBACK_ANTIGRAVITY_MODELS: list[dict[str, str]] = [
    {"id": "gemini-4-hydrogen-low", "label": "Gemini 4 Hydrogen (Low)"},
    {"id": "gemini-4-hydrogen-medium", "label": "Gemini 4 Hydrogen (Medium)"},
    {"id": "gemini-4-carbon-medium", "label": "Gemini 4 Carbon (Medium)"},
    {"id": "gemini-4-neon-high", "label": "Gemini 4 Neon (High)"},
    {"id": "claude-sonnet-4-6", "label": "Claude Sonnet 4.6"},
]

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_GLUED_MODEL_RE = re.compile(r"^([a-z0-9][a-z0-9._-]*)([A-Z].*)$")


def parse_agy_models_output(raw: str) -> list[dict[str, str]]:
    """Parse `agy models` output across legacy TSV, multi-space, glued (agy 1.5.18+), and JSON formats."""
    cleaned = _ANSI_ESCAPE_RE.sub("", raw or "").strip()
    if not cleaned:
        return []

    if cleaned.startswith(("{", "[")):
        try:
            parsed = json.loads(cleaned)
            rows = parsed if isinstance(parsed, list) else (parsed.get("models") or parsed.get("data") or [])
            out: list[dict[str, str]] = []
            for row in rows:
                if isinstance(row, dict):
                    mid = str(row.get("id") or row.get("model") or row.get("name") or "").strip()
                    lbl = str(row.get("label") or row.get("displayName") or row.get("display_name") or mid).strip()
                    if mid:
                        out.append({"id": mid, "label": lbl or mid})
                elif isinstance(row, str) and row.strip():
                    out.append({"id": row.strip(), "label": row.strip()})
            if out:
                return out
        except ValueError:
            pass

    items: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("-", "=", "#")):
            continue
        low = line.lower()
        if low.startswith(("model", "available", "id ", "id\t")):
            continue

        mid, lbl = "", ""
        if "\t" in line:
            parts = [p.strip() for p in line.split("\t") if p.strip()]
            if len(parts) >= 2:
                mid, lbl = parts[0], parts[1]
        elif re.search(r"\s{2,}", line):
            parts = re.split(r"\s{2,}", line, maxsplit=1)
            mid, lbl = parts[0].strip(), parts[1].strip()
        else:
            m = _GLUED_MODEL_RE.match(line)
            if m:
                mid, lbl = m.group(1).strip(), m.group(2).strip()
            elif re.fullmatch(r"[a-z0-9][a-z0-9._-]+", line):
                mid, lbl = line, line

        if mid and mid not in seen:
            seen.add(mid)
            items.append({"id": mid, "label": lbl or mid})
    return items


def parse_antigravity_metadata_state(meta: Optional[dict]) -> SessionRunState:
    if not isinstance(meta, dict) or not meta:
        return SessionRunState.UNKNOWN
    for bool_key in ("isRunning", "is_running", "isGenerating", "is_generating", "running", "active"):
        if meta.get(bool_key) is True:
            return SessionRunState.RUNNING
    state_obj = meta.get("state") if isinstance(meta.get("state"), dict) else {}
    conv_obj = meta.get("conversation") if isinstance(meta.get("conversation"), dict) else {}
    conv_state = conv_obj.get("state") if isinstance(conv_obj.get("state"), dict) else {}
    raw_state = str(
        meta.get("runState")
        or meta.get("run_state")
        or meta.get("cascadeStatus")
        or meta.get("cascade_status")
        or state_obj.get("runState")
        or state_obj.get("run_state")
        or state_obj.get("status")
        or conv_state.get("runState")
        or conv_state.get("status")
        or meta.get("status")
        or ""
    ).upper()
    if any(k in raw_state for k in ("APPROVAL", "PERMISSION", "WAITING_FOR_USER")):
        return SessionRunState.NEEDS_APPROVAL
    if any(k in raw_state for k in ("RUNNING", "GENERATING", "ACTIVE", "IN_PROGRESS", "STREAMING", "EXECUTING", "PENDING")):
        return SessionRunState.RUNNING
    if "IDLE" in raw_state or "DONE" in raw_state or "COMPLETED" in raw_state:
        return SessionRunState.IDLE
    return SessionRunState.UNKNOWN


class AntigravityProvider(ProviderPlugin):
    provider_id = "antigravity"
    display_name = "Antigravity (Google)"
    capabilities = frozenset(
        {"probe", "sessions", "execute", "resume_lockscreen", "ssh_remote", "sidecar", "inspect", "judge"}
    )

    def pool_specs(self, config: "JuicerConfig") -> list[PoolSpec]:
        return [
            PoolSpec(
                pool_id=PoolId.ANTIGRAVITY_GEMINI,
                provider=self.provider_id,
                display_name="Antigravity Gemini 5h×7d 池 (Google)",
                window_type="5h",
                window_capacity_units=100.0,
                weekly_capacity_units=700.0,
                default_model=config.antigravity_gemini_model,
                light_model=config.antigravity_gemini_light_model,
                supports_light_throttle=True,
            ),
            PoolSpec(
                pool_id=PoolId.ANTIGRAVITY_3P,
                provider=self.provider_id,
                display_name="Antigravity Claude/GPT 5h×7d 池 (Google)",
                window_type="5h",
                window_capacity_units=100.0,
                weekly_capacity_units=700.0,
                default_model=config.antigravity_3p_model,
                light_model=config.antigravity_3p_light_model,
                supports_light_throttle=True,
            ),
        ]

    def create_drivers(
        self, config: "JuicerConfig", dry_run: bool = False
    ) -> dict[PoolId, BaseDriver]:
        if dry_run:
            return {
                PoolId.ANTIGRAVITY_GEMINI: MockDriver(PoolId.ANTIGRAVITY_GEMINI),
                PoolId.ANTIGRAVITY_3P: MockDriver(PoolId.ANTIGRAVITY_3P),
            }
        return {
            PoolId.ANTIGRAVITY_GEMINI: AntigravityAPIDriver(
                PoolId.ANTIGRAVITY_GEMINI,
                default_model=config.antigravity_gemini_model,
            ),
            PoolId.ANTIGRAVITY_3P: AntigravityAPIDriver(
                PoolId.ANTIGRAVITY_3P,
                default_model=config.antigravity_3p_model,
            ),
        }

    def probe(self, now: datetime) -> list[ProbeReading]:
        local_readings = probe_antigravity_local(now)
        if local_readings and all(r.secondary_used_pct is not None for r in local_readings):
            return local_readings
        cli_readings = probe_agy_cli(now)
        if not local_readings:
            return cli_readings
        if not cli_readings:
            return local_readings
        # Merge: prefer CLI reading per pool when it provides 7d weekly data missing from local GetUserStatus
        merged: dict[PoolId, ProbeReading] = {r.pool_id: r for r in local_readings}
        for cr in cli_readings:
            existing = merged.get(cr.pool_id)
            if existing is None or (existing.secondary_used_pct is None and cr.secondary_used_pct is not None):
                merged[cr.pool_id] = cr
        return list(merged.values())

    def list_sessions(
        self, limit: int = 20, cursor: Optional[str] = None
    ) -> dict:
        from token_juicer.sessions import list_product_sessions

        return list_product_sessions("antigravity", limit=limit, cursor=cursor)

    def inspect_session(
        self, session_id: str, ssh_host: Optional[str] = None
    ) -> SessionSnapshot:
        recent_turns = ""
        last_user_at: Optional[datetime] = None
        meta: Optional[dict] = None
        run_state = SessionRunState.UNKNOWN

        if not ssh_host:
            recent_turns, last_user_at = extract_antigravity_transcript_details(session_id)
            if sidecar_alive():
                meta = get_metadata_via_sidecar(session_id)
                run_state = parse_antigravity_metadata_state(meta)
            # If local transcript.jsonl was written within the last 30s, Antigravity is actively streaming
            transcript_path = (
                Path.home()
                / ".gemini"
                / "antigravity"
                / "brain"
                / session_id.strip()
                / ".system_generated"
                / "logs"
                / "transcript.jsonl"
            )
            try:
                if transcript_path.is_file() and (time.time() - transcript_path.stat().st_mtime) < 30.0:
                    run_state = SessionRunState.RUNNING
            except OSError:
                pass
            if run_state == SessionRunState.UNKNOWN and recent_turns:
                run_state = SessionRunState.IDLE
        else:
            recent_turns, remote_age, last_user_at = fetch_remote_antigravity_transcript_details(
                ssh_host, session_id
            )
            if remote_sidecar_alive(ssh_host):
                meta = get_metadata_via_remote_sidecar(ssh_host, session_id)
                run_state = parse_antigravity_metadata_state(meta)
            if remote_age is not None and remote_age < 30.0:
                run_state = SessionRunState.RUNNING
            if run_state == SessionRunState.UNKNOWN and recent_turns:
                run_state = SessionRunState.IDLE

        if run_state != SessionRunState.RUNNING and recent_turns:
            lower_tail = recent_turns[-800:].lower()
            if any(m in lower_tail for m in _RATE_LIMIT_MARKERS):
                run_state = SessionRunState.RATE_LIMITED

        turn_hash = (
            hashlib.sha256(recent_turns.encode("utf-8", errors="ignore")).hexdigest()[:16]
            if recent_turns
            else ""
        )
        return SessionSnapshot(
            session_id=session_id,
            provider="antigravity",
            run_state=run_state,
            last_turn_hash=turn_hash,
            last_user_at=last_user_at,
            recent_turns=recent_turns,
            raw_metadata=meta or {},
        )

    def run_judge_prompt(
        self,
        prompt: str,
        model: str,
        json_schema: Optional[dict] = None,
        timeout: int = 60,
    ) -> Optional[str]:
        binary = find_agy_binary()
        model_id = model.strip()
        if not binary or not model_id:
            return None

        def _build_cmd(include_effort: bool) -> list[str]:
            cmd = [
                binary,
                "-p",
                prompt,
                "--model",
                model_id,
            ]
            if include_effort:
                cmd.extend(["--effort", "low"])
            cmd.extend(
                [
                    "--disable-slash-commands",
                    "--sandbox",
                    "--output-format",
                    "json",
                    "--print-timeout",
                    f"{int(timeout)}s",
                ]
            )
            if json_schema is not None:
                cmd.extend(["--json-schema", json.dumps(json_schema, ensure_ascii=False)])
            return cmd

        has_effort_suffix = any(
            model_id.lower().endswith(sfx)
            for sfx in ("-minimal", "-low", "-medium", "-high", "-max")
        )
        try:
            with tempfile.TemporaryDirectory(prefix="tj-judge-") as tmp_dir:
                proc = run_subprocess(
                    _build_cmd(include_effort=not has_effort_suffix),
                    cwd=tmp_dir,
                    capture_output=True,
                    text=True,
                    timeout=timeout + 5,
                    check=False,
                )
                if (
                    proc.returncode != 0
                    and not has_effort_suffix
                    and "conflicts with --effort" in (proc.stderr + proc.stdout).lower()
                ):
                    proc = run_subprocess(
                        _build_cmd(include_effort=False),
                        cwd=tmp_dir,
                        capture_output=True,
                        text=True,
                        timeout=timeout + 5,
                        check=False,
                    )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if proc.returncode != 0:
            return None
        raw = proc.stdout.strip()
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                if parsed.get("structured_output") is not None:
                    return json.dumps(parsed["structured_output"], ensure_ascii=False)
                if parsed.get("response"):
                    return str(parsed["response"]).strip()
        except json.JSONDecodeError:
            pass
        return raw

    def list_available_models(self) -> list[dict[str, str]]:
        binary = find_agy_binary()
        if not binary:
            return list(_FALLBACK_ANTIGRAVITY_MODELS)
        try:
            proc = run_subprocess(
                [binary, "models"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return list(_FALLBACK_ANTIGRAVITY_MODELS)
        if proc.returncode != 0:
            return list(_FALLBACK_ANTIGRAVITY_MODELS)
        items = parse_agy_models_output(proc.stdout)
        return items if items else list(_FALLBACK_ANTIGRAVITY_MODELS)

    def doctor_checks(self) -> list[tuple[str, Optional[str], str, bool]]:
        import sys

        agy_bin = find_agy_binary()
        if sys.platform.startswith("win"):
            hint = "可选：开着 Antigravity 桌面端/IDE 即可免 CLI 读水位；安装 agy CLI 可支持离线探针"
        elif sys.platform == "darwin":
            hint = "可选（免 CLI 已支持本地探针）：brew install --cask antigravity-cli"
        else:
            hint = "可选：开着 Antigravity 客户端即可免 CLI 读水位，或安装 agy CLI"
        return [
            (
                "agy CLI (可选 · 离线探针与裁判模型)",
                agy_bin,
                hint,
                False,
            )
        ]
