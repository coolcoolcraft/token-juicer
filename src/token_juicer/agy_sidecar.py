"""Client side of the TokenJuicer Antigravity sidecar bridge.

Delivery path (documented, sanctioned): TokenJuicer writes a request file; the sidecar
managed by Antigravity picks it up and runs `agentapi send-message --as-user`.
"""

from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from token_juicer.rpc_utils import run_subprocess
from token_juicer.ssh_remote import SSHHostConfig, build_ssh_cmd, resolve_ssh_host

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
    metadata: Optional[dict] = None


def _call_local_sidecar(
    payload: dict,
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
                return SidecarSendResult(
                    ok=True,
                    delivered=True,
                    metadata=data.get("metadata") if isinstance(data.get("metadata"), dict) else None,
                )
            return SidecarSendResult(ok=False, error=str(data.get("error") or "sidecar 请求失败"))
        time.sleep(poll_interval)

    try:
        (requests_dir / f"{req_id}.json").unlink()
    except OSError:
        pass
    return SidecarSendResult(ok=False, error=f"sidecar 在 {int(timeout)}s 内无响应")


def send_via_sidecar(
    conversation_id: str,
    prompt: str,
    model: Optional[str] = None,
    timeout: float = 90.0,
    exchange: Optional[Path] = None,
    poll_interval: float = 0.5,
) -> SidecarSendResult:
    return _call_local_sidecar(
        {
            "action": "send_message",
            "conversation_id": conversation_id,
            "prompt": prompt,
            "model": model or "",
        },
        timeout=timeout,
        exchange=exchange,
        poll_interval=poll_interval,
    )


def get_metadata_via_sidecar(
    conversation_id: str,
    timeout: float = 15.0,
    exchange: Optional[Path] = None,
    poll_interval: float = 0.25,
) -> Optional[dict]:
    res = _call_local_sidecar(
        {"action": "get_metadata", "conversation_id": conversation_id},
        timeout=timeout,
        exchange=exchange,
        poll_interval=poll_interval,
    )
    return res.metadata if res.ok else None


def _bundled_bridge_script() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "token_juicer" / "sidecar" / "agy_bridge.py"
        if bundled.is_file():
            return bundled
    return Path(__file__).resolve().parent / "sidecar" / "agy_bridge.py"


def _resolve_sidecar_python() -> str:
    """Find a real Python 3 interpreter (avoiding Windows Store 0-byte redirect stubs)."""
    if sys.platform.startswith("win"):
        for name in ("python", "python3", "py"):
            found = shutil.which(name)
            if found and "windowsapps" not in found.lower():
                return found
        if not getattr(sys, "frozen", False) and sys.executable:
            return sys.executable
        return "python"
    if Path("/usr/bin/python3").exists():
        return "/usr/bin/python3"
    return shutil.which("python3") or "python3"


def install_sidecar() -> Path:
    """Install sidecar.json + bridge script into ~/.gemini/config/sidecars/token-juicer."""
    target = sidecar_dir()
    target.mkdir(parents=True, exist_ok=True)
    src = _bundled_bridge_script()
    bridge = target / "bridge.py"
    shutil.copyfile(src, bridge)
    python_cmd = _resolve_sidecar_python()
    config = {
        "display_name": "TokenJuicer 续跑桥",
        "description": "接收 TokenJuicer 的续跑请求，通过官方 agentapi 以用户身份直接发回 Antigravity 桌面端原会话（锁屏可用）。",
        "command": python_cmd,
        "args": [str(bridge)],
        "restart_policy": "always",
    }
    (target / "sidecar.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    exchange_dir().mkdir(parents=True, exist_ok=True)
    return target


def install_remote_sidecar(ssh_host: str) -> str:
    """Copy bridge.py and sidecar.json onto a remote SSH host (never modifies config.json)."""
    src = _bundled_bridge_script()
    bridge_bytes = src.read_text(encoding="utf-8")
    host = SSHHostConfig(hostname=ssh_host, display_name=ssh_host)
    remote_setup = (
        "python3 -c 'import json, os, pathlib, shutil; "
        "d = pathlib.Path.home() / \".gemini/config/sidecars/token-juicer\"; "
        "d.mkdir(parents=True, exist_ok=True); "
        "(pathlib.Path.home() / \".gemini/antigravity/sidecar_data/token-juicer/data\").mkdir(parents=True, exist_ok=True); "
        "py = \"/usr/bin/python3\" if os.path.exists(\"/usr/bin/python3\") else (shutil.which(\"python3\") or \"python3\"); "
        "cfg = {\"display_name\": \"TokenJuicer 续跑桥\", "
        "\"description\": \"接收 TokenJuicer 续跑请求并通过 agentapi 发回 Antigravity 原会话\", "
        "\"command\": py, \"args\": [str(d / \"bridge.py\")], \"restart_policy\": \"always\"}; "
        "(d / \"sidecar.json\").write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + \"\\n\", encoding=\"utf-8\")' "
        "&& cat > ~/.gemini/config/sidecars/token-juicer/bridge.py"
    )
    proc = run_subprocess(
        build_ssh_cmd(host, remote_setup),
        input=bridge_bytes,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"SSH exited with {proc.returncode}")
    return f"{ssh_host}:~/.gemini/config/sidecars/token-juicer"


def remote_sidecar_alive(ssh_host: str, timeout: int = 6) -> bool:
    """Check if the remote SSH host's TokenJuicer sidecar heartbeat is fresh."""
    host = resolve_ssh_host(ssh_host, provider="antigravity")
    py_cmd = (
        "import os, time; "
        "p=os.path.expanduser('~/.gemini/antigravity/sidecar_data/token-juicer/data/heartbeat'); "
        "print('1' if os.path.isfile(p) and (time.time() - float(open(p).read().strip())) <= 25.0 else '0')"
    )
    try:
        proc = run_subprocess(
            build_ssh_cmd(host, f"python3 -c {shlex.quote(py_cmd)}"),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and proc.stdout.strip().endswith("1")


def _call_remote_sidecar(
    ssh_host: str,
    payload: dict,
    timeout: float = 65.0,
) -> SidecarSendResult:
    """Submit a request JSON to the remote sidecar exchange dir over SSH and poll for result."""
    host = resolve_ssh_host(ssh_host, provider="antigravity")
    req_id = f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}"
    body = json.dumps(payload, ensure_ascii=False)
    remote_py = (
        "import json, os, sys, time\n"
        "base = os.path.expanduser('~/.gemini/antigravity/sidecar_data/token-juicer/data')\n"
        "os.makedirs(os.path.join(base, 'requests'), exist_ok=True)\n"
        "os.makedirs(os.path.join(base, 'results'), exist_ok=True)\n"
        f"req_id = {json.dumps(req_id)}\n"
        "req_tmp = os.path.join(base, 'requests', req_id + '.tmp')\n"
        "req_dst = os.path.join(base, 'requests', req_id + '.json')\n"
        "res_dst = os.path.join(base, 'results', req_id + '.json')\n"
        "open(req_tmp, 'w', encoding='utf-8').write(sys.stdin.read())\n"
        "os.replace(req_tmp, req_dst)\n"
        f"dl = time.monotonic() + {float(timeout)}\n"
        "out = {'ok': False, 'error': 'remote sidecar timed out'}\n"
        "while time.monotonic() < dl:\n"
        "  if os.path.isfile(res_dst):\n"
        "    try:\n"
        "      out = json.loads(open(res_dst, encoding='utf-8').read())\n"
        "      os.unlink(res_dst)\n"
        "      break\n"
        "    except Exception:\n"
        "      pass\n"
        "  time.sleep(0.5)\n"
        "print(json.dumps(out, ensure_ascii=False))\n"
    )
    try:
        proc = run_subprocess(
            build_ssh_cmd(host, f"python3 -c {shlex.quote(remote_py)}"),
            input=body,
            capture_output=True,
            text=True,
            timeout=int(timeout) + 10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return SidecarSendResult(ok=False, error=f"SSH 投递失败: {exc}")

    if proc.returncode != 0 or not proc.stdout.strip():
        return SidecarSendResult(ok=False, error=proc.stderr.strip() or "SSH 投递失败")
    try:
        data = json.loads(proc.stdout.strip().splitlines()[-1])
    except json.JSONDecodeError:
        return SidecarSendResult(ok=False, error="远程 sidecar 返回解析失败")
    if data.get("ok"):
        return SidecarSendResult(
            ok=True,
            delivered=True,
            metadata=data.get("metadata") if isinstance(data.get("metadata"), dict) else None,
        )
    return SidecarSendResult(ok=False, error=str(data.get("error") or "远程 sidecar 投递失败"))


def send_via_remote_sidecar(
    ssh_host: str,
    conversation_id: str,
    prompt: str,
    model: Optional[str] = None,
    timeout: float = 65.0,
) -> SidecarSendResult:
    """Submit a send_message request to the remote sidecar exchange dir over SSH."""
    return _call_remote_sidecar(
        ssh_host,
        {
            "action": "send_message",
            "conversation_id": conversation_id,
            "prompt": prompt,
            "model": model or "",
        },
        timeout=timeout,
    )


def get_metadata_via_remote_sidecar(
    ssh_host: str,
    conversation_id: str,
    timeout: float = 15.0,
) -> Optional[dict]:
    """Fetch conversation metadata from the remote sidecar over SSH."""
    res = _call_remote_sidecar(
        ssh_host,
        {"action": "get_metadata", "conversation_id": conversation_id},
        timeout=timeout,
    )
    return res.metadata if res.ok else None
