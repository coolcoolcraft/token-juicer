"""macOS Accessibility bridge delegating desktop app sends to `/Applications/TokenJuicer.app`."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

PROVIDER_BUNDLE_MAP: dict[str, str] = {
    "codex": "com.openai.codex",
    "antigravity_desktop": "com.google.antigravity",
}


@dataclass
class AXSendResult:
    ok: bool
    not_running: bool = False
    busy: bool = False
    screen_locked: bool = False
    permission_denied: bool = False
    session_not_found: bool = False
    session_mismatch: bool = False
    switched_sidebar: bool = False
    window_title: str = ""
    verified_session_id: str = ""
    mode: str = ""
    error: str = ""


def find_tokenjuicer_app() -> Optional[Path]:
    """Locate the installed TokenJuicer.app bundle for TCC-signed Accessibility access."""
    env_override = os.environ.get("TOKENJUICER_APP_PATH", "").strip()
    candidates = [
        Path(env_override) if env_override else None,
        Path("/Applications/TokenJuicer.app"),
        Path(__file__).resolve().parents[2] / "dist" / "TokenJuicer.app",
    ]
    for p in candidates:
        if p and (p / "Contents" / "MacOS" / "TokenJuicerBar").is_file():
            return p
    return None


def send_desktop_resume(
    provider: str,
    session_title: str,
    prompt: str,
    session_id: str = "",
    dry_send: bool = False,
    timeout: int = 25,
) -> AXSendResult:
    """Send a resume prompt directly into the original Codex or Antigravity Desktop window."""
    bundle_id = PROVIDER_BUNDLE_MAP.get(provider)
    if not bundle_id:
        return AXSendResult(ok=False, error=f"不支持的桌面通道: {provider}")

    app_path = find_tokenjuicer_app()
    if app_path is None:
        return AXSendResult(
            ok=False,
            not_running=True,
            error="未安装 /Applications/TokenJuicer.app，无法使用桌面直连",
        )

    req_payload = {
        "bundle_id": bundle_id,
        "session_id": session_id,
        "session_title": session_title,
        "prompt": prompt,
        "dry_send": dry_send,
    }
    with tempfile.TemporaryDirectory(prefix="tj_ax_") as tmpdir:
        req_file = Path(tmpdir) / "req.json"
        out_file = Path(tmpdir) / "out.txt"
        err_file = Path(tmpdir) / "err.txt"
        req_file.write_text(json.dumps(req_payload, ensure_ascii=False), encoding="utf-8")

        try:
            proc = subprocess.run(
                [
                    "open",
                    "-W",
                    "-n",
                    "-g",
                    "-o",
                    str(out_file),
                    "--stderr",
                    str(err_file),
                    "-a",
                    str(app_path),
                    "--args",
                    "--ax-send-json",
                    str(req_file),
                ],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return AXSendResult(ok=False, error="桌面端 AX 桥接执行超时")
        except OSError as exc:
            return AXSendResult(ok=False, error=f"启动桌面端 AX 桥接失败: {exc}")

        raw_out = out_file.read_text(encoding="utf-8", errors="ignore").strip() if out_file.exists() else ""
        if not raw_out:
            raw_err = err_file.read_text(encoding="utf-8", errors="ignore").strip() if err_file.exists() else ""
            return AXSendResult(
                ok=False,
                error=raw_err or proc.stderr.strip() or f"桌面端 AX 桥接无返回 (code={proc.returncode})",
            )

        try:
            data = json.loads(raw_out.splitlines()[-1])
        except json.JSONDecodeError:
            return AXSendResult(ok=False, error=f"桌面端 AX 返回解析失败: {raw_out[:200]}")

        return AXSendResult(
            ok=bool(data.get("ok")),
            not_running=bool(data.get("not_running")),
            busy=bool(data.get("busy")),
            screen_locked=bool(data.get("screen_locked")),
            permission_denied=bool(data.get("permission_denied")),
            session_not_found=bool(data.get("session_not_found")),
            session_mismatch=bool(data.get("session_mismatch")),
            switched_sidebar=bool(data.get("switched_sidebar")),
            window_title=str(data.get("window_title") or ""),
            verified_session_id=str(data.get("verified_session_id") or ""),
            mode=str(data.get("mode") or ""),
            error=str(data.get("error") or ""),
        )
