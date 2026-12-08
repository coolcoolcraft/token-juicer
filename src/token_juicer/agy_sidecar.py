"""Client side of the TokenJuicer Antigravity sidecar bridge.

Delivery path (documented, sanctioned): TokenJuicer writes a request file; the sidecar
managed by Antigravity picks it up and runs `agentapi send-message --as-user`.
"""

from __future__ import annotations

import json
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

SIDECAR_ID = "token-juicer"
HEARTBEAT_MAX_AGE = 20.0


def sidecar_dir() -> Path:
    return Path.home() / ".gemini" / "config" / "sidecars" / SIDECAR_ID


def exchange_dir() -> Path:
    return Path.home() / ".gemini" / "antigravity" / "sidecar_data" / SIDECAR_ID / "data"


def sidecar_alive(now: Optional[float] = None, exchange: Optional[Path] = None) -> bool:
    """True when the sidecar bridge is running (fresh heartbeat file)."""
    hb = (exchange or exchange_dir()) / "heartbeat"
    try:
        ts = float(hb.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    return ((now if now is not None else time.time()) - ts) <= HEARTBEAT_MAX_AGE


@dataclass
class SidecarSendResult:
    ok: bool
    delivered: bool = False
    error: str = ""


def send_via_sidecar(
    conversation_id: str,
    prompt: str,
    model: Optional[str] = None,
    timeout: float = 90.0,
    exchange: Optional[Path] = None,
    poll_interval: float = 0.5,
) -> SidecarSendResult:
    base = exchange or exchange_dir()
    requests_dir = base / "requests"
    results_dir = base / "results"
    try:
        requests_dir.mkdir(parents=True, exist_ok=True)
        results_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return SidecarSendResult(ok=False, error=f"无法创建 sidecar 交换目录: {exc}")

    req_id = f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}"
    payload = {"conversation_id": conversation_id, "prompt": prompt, "model": model or ""}
    tmp = requests_dir / f"{req_id}.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(requests_dir / f"{req_id}.json")

    result_file = results_dir / f"{req_id}.json"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result_file.is_file():
            try:
                data = json.loads(result_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                time.sleep(poll_interval)
                continue
            try:
                result_file.unlink()
            except OSError:
                pass
            if data.get("ok"):
                return SidecarSendResult(ok=True, delivered=True)
            return SidecarSendResult(ok=False, error=str(data.get("error") or "sidecar 投递失败"))
        time.sleep(poll_interval)

    try:
        (requests_dir / f"{req_id}.json").unlink()
    except OSError:
        pass
    return SidecarSendResult(ok=False, error=f"sidecar 在 {int(timeout)}s 内无响应")


def install_sidecar() -> Path:
    """Install sidecar.json + bridge script into ~/.gemini/config/sidecars/token-juicer."""
    target = sidecar_dir()
    target.mkdir(parents=True, exist_ok=True)
    src = Path(__file__).resolve().parent / "sidecar" / "agy_bridge.py"
    bridge = target / "bridge.py"
    shutil.copyfile(src, bridge)
    python3 = "/usr/bin/python3" if Path("/usr/bin/python3").exists() else (shutil.which("python3") or "python3")
    config = {
        "display_name": "TokenJuicer 续跑桥",
        "description": "接收 TokenJuicer 的续跑请求，通过官方 agentapi 以用户身份直接发回 Antigravity 桌面端原会话（锁屏可用）。",
        "command": python3,
        "args": [str(bridge)],
        "restart_policy": "always",
    }
    (target / "sidecar.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    exchange_dir().mkdir(parents=True, exist_ok=True)
    return target
