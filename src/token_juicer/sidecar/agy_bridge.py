#!/usr/bin/env python3
"""TokenJuicer Antigravity sidecar bridge (standalone, stdlib only, Python 3.9+).

Runs as an official Antigravity sidecar (managed by the desktop app). It watches a
request directory and delivers each request into the ORIGINAL desktop conversation
with the documented `agentapi send-message --as-user <conversation_id> <text>`.
`--as-user` is only permitted for sidecars, so this must run under Antigravity.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

POLL_SECONDS = 2.0
SEND_TIMEOUT = 60


def exchange_dir() -> Path:
    env_dir = os.environ.get("ANTIGRAVITY_EXECUTABLE_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    return Path.home() / ".gemini" / "antigravity" / "sidecar_data" / "token-juicer" / "data"


def _run_cmd(cmd: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "check": False,
    }
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return subprocess.run(cmd, **kwargs)


def find_agentapi() -> str:
    found = shutil.which("agentapi")
    if found:
        return found
    bin_dir = Path.home() / ".gemini" / "antigravity" / "bin"
    if sys.platform.startswith("win"):
        for name in ("agentapi.exe", "agentapi.cmd", "agentapi.bat", "agentapi"):
            cand = bin_dir / name
            if cand.is_file():
                return str(cand)
        return str(bin_dir / "agentapi.exe")
    return str(bin_dir / "agentapi")


def handle_request(agentapi: str, req_file: Path, results_dir: Path) -> None:
    req_id = req_file.stem
    result = {"ok": False, "request_id": req_id, "ts": time.time()}
    try:
        req = json.loads(req_file.read_text(encoding="utf-8"))
        action = str(req.get("action") or "send_message").strip()
        cid = str(req.get("conversation_id") or "").strip()
        prompt = str(req.get("prompt") or "")
        model = str(req.get("model") or "").strip()
        if action == "get_metadata":
            if not cid:
                result["error"] = "missing conversation_id"
            else:
                proc = _run_cmd([agentapi, "get-conversation-metadata", cid], timeout=15)
                result["returncode"] = proc.returncode
                result["stdout"] = proc.stdout.strip()[:8000]
                result["stderr"] = proc.stderr.strip()[:2000]
                result["ok"] = proc.returncode == 0
                if result["ok"]:
                    try:
                        result["metadata"] = json.loads(proc.stdout.strip())
                    except ValueError:
                        result["metadata"] = {}
                else:
                    result["error"] = (proc.stdout or proc.stderr).strip()[:500]
        elif not cid or not prompt:
            result["error"] = "missing conversation_id or prompt"
        else:
            cmd = [agentapi, "send-message", "--as-user"]
            if model:
                cmd.append(f"--model={model}")
            cmd.extend([cid, prompt])
            proc = _run_cmd(cmd, timeout=SEND_TIMEOUT)
            result["returncode"] = proc.returncode
            result["stdout"] = proc.stdout.strip()[:2000]
            result["stderr"] = proc.stderr.strip()[:2000]
            result["ok"] = proc.returncode == 0 and '"error"' not in proc.stdout
            if not result["ok"]:
                result["error"] = (proc.stdout or proc.stderr).strip()[:500]
    except subprocess.TimeoutExpired:
        result["error"] = f"agentapi timed out after {SEND_TIMEOUT}s"
    except (OSError, ValueError) as exc:
        result["error"] = str(exc)[:500]

    tmp = results_dir / f"{req_id}.json.tmp"
    tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    tmp.replace(results_dir / f"{req_id}.json")
    try:
        req_file.unlink()
    except OSError:
        pass


def main() -> int:
    base = exchange_dir()
    requests_dir = base / "requests"
    results_dir = base / "results"
    requests_dir.mkdir(parents=True, exist_ok=True)
    results_dir.mkdir(parents=True, exist_ok=True)
    heartbeat = base / "heartbeat"
    agentapi = find_agentapi()
    print(f"[token-juicer-bridge] started, exchange={base}, agentapi={agentapi}", flush=True)

    while True:
        try:
            heartbeat.write_text(str(time.time()), encoding="utf-8")
            for req_file in sorted(requests_dir.glob("*.json")):
                handle_request(agentapi, req_file, results_dir)
        except Exception as exc:  # keep the sidecar alive
            print(f"[token-juicer-bridge] error: {exc}", file=sys.stderr, flush=True)
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    sys.exit(main())
