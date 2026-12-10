"""Local Antigravity language_server Connect-RPC probe (zero `agy` CLI required).

Discovers a running Antigravity Desktop / Antigravity IDE `language_server` process on
macOS, Windows, or Linux, resolves its loopback listening port and `--csrf_token`, and
queries:
  1. `RetrieveUserQuotaSummary` (full 5h + 7d buckets for Gemini & Claude/GPT pools)
  2. `GetUserStatus` (per-model 5h/session quota fallback for Antigravity IDE)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
import re
import ssl
import subprocess
import sys
from typing import Any, Optional
import urllib.error
import urllib.request

from token_juicer.models import PoolId
from token_juicer.probes.base import ProbeReading, parse_reset_hint
from token_juicer.rpc_utils import run_subprocess

_CSRF_RE = re.compile(r"--csrf_token(?:=|\s+)([^\s\"']+)")
_EXT_PORT_RE = re.compile(r"--extension_server_port(?:=|\s+)(\d+)")
_LSOF_PORT_RE = re.compile(r"(?:127\.0\.0\.1|\[::1\]|localhost|\*):(\d+)\s*\(LISTEN\)")
_SS_PORT_RE = re.compile(r"(?:127\.0\.0\.1|\[::1\]|\*):(\d+)\b")
_NETSTAT_PORT_RE = re.compile(r"(?:127\.0\.0\.1|\[::1\]|0\.0\.0\.0):(\d+)$")

_SERVICE_PREFIX = "/exa.language_server_pb.LanguageServerService"


@dataclass(frozen=True)
class AntigravityServerCandidate:
    pid: int
    csrf_token: Optional[str]
    extension_port: Optional[int]
    command: str


def _parse_server_cmdline(pid: int, cmdline: str) -> Optional[AntigravityServerCandidate]:
    low = cmdline.lower()
    if "language_server" not in low:
        return None
    if "antigravity" not in low and "--csrf_token" not in low:
        return None
    # If not explicitly tagged with antigravity, avoid matching unrelated Windsurf/Codeium LS
    if "antigravity" not in low and "windsurf" in low:
        return None
    csrf_m = _CSRF_RE.search(cmdline)
    port_m = _EXT_PORT_RE.search(cmdline)
    csrf = csrf_m.group(1).strip() if csrf_m else None
    ext_port = int(port_m.group(1)) if port_m else None
    if not csrf and ext_port is None and "antigravity" not in low:
        return None
    return AntigravityServerCandidate(
        pid=pid,
        csrf_token=csrf,
        extension_port=ext_port,
        command=cmdline,
    )


def discover_antigravity_language_servers() -> list[AntigravityServerCandidate]:
    """Find running Antigravity `language_server` processes on macOS, Windows, or Linux."""
    candidates: list[AntigravityServerCandidate] = []
    seen_pids: set[int] = set()

    if sys.platform.startswith("win"):
        ps_cmd = (
            "Get-CimInstance Win32_Process "
            "| Where-Object { $_.Name -like 'language_server*' -or $_.CommandLine -like '*language_server*' } "
            "| Select-Object ProcessId, CommandLine "
            "| ConvertTo-Json -Compress"
        )
        try:
            res = run_subprocess(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            raw = (res.stdout or "").strip()
            if res.returncode == 0 and raw:
                data = json.loads(raw)
                rows = data if isinstance(data, list) else [data]
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    pid = int(row.get("ProcessId") or 0)
                    cmdline = str(row.get("CommandLine") or "")
                    if pid <= 0 or pid in seen_pids:
                        continue
                    cand = _parse_server_cmdline(pid, cmdline)
                    if cand is not None:
                        seen_pids.add(pid)
                        candidates.append(cand)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            pass
        return candidates

    # POSIX (macOS / Linux)
    try:
        res = run_subprocess(
            ["ps", "-ax", "-o", "pid=,command="],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                stripped = line.strip()
                if not stripped or "language_server" not in stripped.lower():
                    continue
                parts = stripped.split(None, 1)
                if len(parts) < 2 or not parts[0].isdigit():
                    continue
                pid = int(parts[0])
                if pid in seen_pids:
                    continue
                cand = _parse_server_cmdline(pid, parts[1])
                if cand is not None:
                    seen_pids.add(pid)
                    candidates.append(cand)
    except (OSError, subprocess.TimeoutExpired):
        pass

    return candidates


def discover_listening_ports(
    pid: int, extension_port: Optional[int] = None
) -> list[int]:
    """Return loopback TCP listening ports owned by `pid`."""
    ports: list[int] = []

    def _add(port: int) -> None:
        if 1024 <= port <= 65535 and port not in ports:
            ports.append(port)

    if sys.platform.startswith("win"):
        ps_cmd = (
            f"Get-NetTCPConnection -OwningProcess {pid} -State Listen -ErrorAction SilentlyContinue "
            "| Select-Object -ExpandProperty LocalPort"
        )
        try:
            res = run_subprocess(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    s = line.strip()
                    if s.isdigit():
                        _add(int(s))
        except (OSError, subprocess.TimeoutExpired):
            pass

        if not ports:
            try:
                res = run_subprocess(
                    ["netstat", "-ano", "-p", "TCP"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                )
                if res.returncode == 0:
                    pid_str = str(pid)
                    for line in res.stdout.splitlines():
                        cols = line.split()
                        if len(cols) >= 5 and cols[3].upper() == "LISTENING" and cols[4] == pid_str:
                            m = _NETSTAT_PORT_RE.search(cols[1])
                            if m:
                                _add(int(m.group(1)))
            except (OSError, subprocess.TimeoutExpired):
                pass
    else:
        try:
            res = run_subprocess(
                ["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if res.returncode == 0:
                for m in _LSOF_PORT_RE.finditer(res.stdout):
                    _add(int(m.group(1)))
        except (OSError, subprocess.TimeoutExpired):
            pass

        if not ports and sys.platform.startswith("linux"):
            try:
                res = run_subprocess(
                    ["ss", "-tlnp"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                )
                if res.returncode == 0:
                    marker = f"pid={pid},"
                    for line in res.stdout.splitlines():
                        if marker in line:
                            m = _SS_PORT_RE.search(line)
                            if m:
                                _add(int(m.group(1)))
            except (OSError, subprocess.TimeoutExpired):
                pass

    if extension_port is not None:
        _add(extension_port)
    return ports


def _post_connect_rpc(
    port: int,
    method: str,
    payload: dict[str, Any],
    csrf_token: Optional[str],
    timeout: float = 2.5,
) -> Optional[dict[str, Any]]:
    """POST a Connect-RPC JSON request to local language_server (HTTPS then HTTP, no proxy)."""
    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Connect-Protocol-Version": "1",
    }
    if csrf_token:
        headers["X-Codeium-Csrf-Token"] = csrf_token

    ssl_ctx = ssl._create_unverified_context()
    no_proxy_https = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ssl_ctx),
    )
    no_proxy_http = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
    )

    for scheme, opener in (("https", no_proxy_https), ("http", no_proxy_http)):
        url = f"{scheme}://127.0.0.1:{port}{_SERVICE_PREFIX}/{method}"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with opener.open(req, timeout=timeout) as resp:
                if getattr(resp, "status", 200) != 200:
                    continue
                raw = resp.read().decode("utf-8", errors="replace").strip()
                if not raw:
                    continue
                data = json.loads(raw)
                if isinstance(data, dict):
                    return data
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            continue
    return None


def _valid_reset(raw_ts: Any, now: datetime) -> Optional[datetime]:
    dt = parse_reset_hint(raw_ts, now)
    if dt is None or dt.year <= 1970:
        return None
    if now.tzinfo is not None and dt.tzinfo is not None:
        return dt.astimezone(now.tzinfo)
    return dt


def parse_retrieve_quota_summary(
    data: dict[str, Any], now: datetime
) -> list[ProbeReading]:
    """Parse `RetrieveUserQuotaSummary` response into Gemini & Claude/GPT ProbeReadings."""
    groups = (
        data.get("groups")
        or data.get("quotaGroups")
        or data.get("quota_groups")
        or (data.get("summary") or {}).get("groups")
        or []
    )
    if not isinstance(groups, list) or not groups:
        return []

    readings: list[ProbeReading] = []
    for grp in groups:
        if not isinstance(grp, dict):
            continue
        name = str(
            grp.get("displayName")
            or grp.get("display_name")
            or grp.get("name")
            or grp.get("title")
            or ""
        ).strip()
        buckets = grp.get("buckets") or grp.get("quotaBuckets") or grp.get("quota_buckets")
        if not isinstance(buckets, list) or not buckets:
            continue

        p_used: Optional[float] = None
        p_reset: Optional[datetime] = None
        s_used: Optional[float] = None
        s_reset: Optional[datetime] = None
        p_rem: Optional[float] = None
        s_rem: Optional[float] = None
        has_3p_bucket = False
        has_gemini_bucket = False

        for b in buckets:
            if not isinstance(b, dict):
                continue
            bid = str(b.get("bucketId") or b.get("bucket_id") or b.get("id") or "").lower()
            if bid.startswith("3p") or "claude" in bid or "gpt" in bid:
                has_3p_bucket = True
            if "gemini" in bid:
                has_gemini_bucket = True

            win_raw = str(
                b.get("window")
                or b.get("windowType")
                or b.get("window_type")
                or b.get("displayName")
                or bid
            ).lower()
            rem_frac = b.get("remainingFraction")
            if rem_frac is None:
                rem_frac = b.get("remaining_fraction")
            if rem_frac is None:
                continue
            rem_pct = round(max(0.0, min(100.0, float(rem_frac) * 100.0)), 2)
            used_pct = round(max(0.0, 100.0 - rem_pct), 2)
            reset_dt = _valid_reset(
                b.get("resetTime") or b.get("reset_time") or b.get("resetsAt"), now
            )

            if "5h" in win_raw or "five" in win_raw or "session" in win_raw:
                p_rem = rem_pct
                p_used = used_pct
                p_reset = reset_dt
            elif "week" in win_raw or "7d" in win_raw:
                s_rem = rem_pct
                s_used = used_pct
                s_reset = reset_dt

        lname = name.lower()
        if "gemini" in lname or (not lname and has_gemini_bucket):
            pool_id = PoolId.ANTIGRAVITY_GEMINI
            group_label = name or "Gemini Models"
        elif "claude" in lname or "gpt" in lname or has_3p_bucket:
            pool_id = PoolId.ANTIGRAVITY_3P
            group_label = name or "Claude and GPT models"
        else:
            continue

        if s_rem is not None and s_rem <= 0.0:
            effective_rem = 0.0
        elif p_rem is not None:
            effective_rem = p_rem
        elif s_rem is not None:
            effective_rem = s_rem
        else:
            continue

        readings.append(
            ProbeReading(
                pool_id=pool_id,
                source="antigravity_local",
                primary_used_pct=p_used,
                primary_reset_at=p_reset,
                secondary_used_pct=s_used,
                secondary_reset_at=s_reset,
                model_groups={group_label: effective_rem},
                raw_note=f"antigravity language_server RetrieveUserQuotaSummary ({group_label})",
            )
        )

    return readings


def parse_get_user_status(
    data: dict[str, Any], now: datetime
) -> list[ProbeReading]:
    """Parse `GetUserStatus` per-model `quotaInfo` into Gemini & Claude/GPT 5h readings."""
    user_status = data.get("userStatus") if isinstance(data.get("userStatus"), dict) else data
    if not isinstance(user_status, dict):
        return []
    cascade = (
        user_status.get("cascadeModelConfigData")
        or user_status.get("cascade_model_config_data")
        or {}
    )
    if not isinstance(cascade, dict):
        return []
    configs = (
        cascade.get("clientModelConfigs")
        or cascade.get("client_model_configs")
        or []
    )
    if not isinstance(configs, list) or not configs:
        return []

    buckets: dict[PoolId, list[tuple[str, float, Optional[datetime]]]] = {
        PoolId.ANTIGRAVITY_GEMINI: [],
        PoolId.ANTIGRAVITY_3P: [],
    }
    for cfg in configs:
        if not isinstance(cfg, dict):
            continue
        label = str(cfg.get("label") or cfg.get("displayName") or "").strip()
        model_alias = ""
        m_or_a = cfg.get("modelOrAlias") or cfg.get("model_or_alias")
        if isinstance(m_or_a, dict):
            model_alias = str(m_or_a.get("model") or m_or_a.get("alias") or "")
        hay = f"{label} {model_alias}".lower()

        quota = cfg.get("quotaInfo") or cfg.get("quota_info")
        if not isinstance(quota, dict):
            continue
        rem_frac = quota.get("remainingFraction")
        if rem_frac is None:
            rem_frac = quota.get("remaining_fraction")
        if rem_frac is None:
            continue
        rem_pct = round(max(0.0, min(100.0, float(rem_frac) * 100.0)), 2)
        reset_dt = _valid_reset(quota.get("resetTime") or quota.get("reset_time"), now)

        if "gemini" in hay:
            buckets[PoolId.ANTIGRAVITY_GEMINI].append((label or model_alias or "Gemini", rem_pct, reset_dt))
        elif "claude" in hay or "gpt" in hay:
            buckets[PoolId.ANTIGRAVITY_3P].append((label or model_alias or "Claude/GPT", rem_pct, reset_dt))

    readings: list[ProbeReading] = []
    for pool_id, items in buckets.items():
        if not items:
            continue
        min_rem = min(rem for _, rem, _ in items)
        resets = [dt for _, _, dt in items if dt is not None]
        earliest_reset = min(resets) if resets else None
        group_name = "Gemini Models" if pool_id == PoolId.ANTIGRAVITY_GEMINI else "Claude and GPT models"
        readings.append(
            ProbeReading(
                pool_id=pool_id,
                source="antigravity_local",
                primary_used_pct=round(max(0.0, 100.0 - min_rem), 2),
                primary_reset_at=earliest_reset,
                secondary_used_pct=None,
                secondary_reset_at=None,
                model_groups={group_name: min_rem},
                raw_note=f"antigravity language_server GetUserStatus ({group_name})",
            )
        )
    return readings


def probe_antigravity_local(
    now: datetime, timeout: float = 2.5
) -> list[ProbeReading]:
    """Probe running Antigravity Desktop / IDE local `language_server` without `agy` CLI."""
    candidates = discover_antigravity_language_servers()
    if not candidates:
        return []

    best_fallback: list[ProbeReading] = []
    status_payload = {
        "metadata": {
            "ideName": "antigravity",
            "extensionName": "antigravity",
            "locale": "en",
        }
    }

    for cand in candidates:
        ports = discover_listening_ports(cand.pid, extension_port=cand.extension_port)
        for port in ports:
            summary = _post_connect_rpc(
                port, "RetrieveUserQuotaSummary", {}, cand.csrf_token, timeout=timeout
            )
            if summary:
                parsed = parse_retrieve_quota_summary(summary, now)
                if parsed:
                    return parsed

            status = _post_connect_rpc(
                port, "GetUserStatus", status_payload, cand.csrf_token, timeout=timeout
            )
            if status:
                parsed = parse_get_user_status(status, now)
                if len(parsed) > len(best_fallback):
                    best_fallback = parsed

    return best_fallback
