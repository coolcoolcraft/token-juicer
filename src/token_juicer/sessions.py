"""Discovery of existing Codex Desktop, agy CLI, and Antigravity Desktop sessions."""

from __future__ import annotations

import json
import os
import re
import shlex
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import httpx

from token_juicer.discovery import find_agy_binary, find_codex_binary
from token_juicer.models import ExternalSession, PoolId
from token_juicer.probes.base import parse_reset_hint
from token_juicer.rpc_utils import (
    codex_app_server_rpc,
    file_uri_to_path,
    run_subprocess,
    sqlite_readonly_uri,
)
from token_juicer.ssh_remote import (
    build_ssh_cmd,
    discover_antigravity_ssh_hosts,
    discover_codex_ssh_hosts,
    resolve_ssh_host,
)

_UUID_RE = re.compile(
    r"\b([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b",
    re.IGNORECASE,
)


def parse_codex_thread_list_page(
    payload: dict[str, Any], now: datetime
) -> tuple[list[ExternalSession], Optional[str]]:
    """Parse JSON-RPC result from `codex app-server` `thread/list`, returning (sessions, nextCursor)."""
    result = payload.get("result", payload)
    if not isinstance(result, dict):
        return [], None
    items = result.get("data") or result.get("threads") or []
    if not isinstance(items, list):
        return [], None

    sessions: list[ExternalSession] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        sid = str(item.get("id") or item.get("sessionId") or "").strip()
        if not sid:
            continue
        title = str(item.get("name") or item.get("preview") or sid).strip()
        if len(title) > 80:
            title = title[:77] + "..."
        updated = parse_reset_hint(
            item.get("updatedAt") or item.get("recencyAt") or item.get("createdAt"), now
        )
        sessions.append(
            ExternalSession(
                provider="codex",
                pool_id=PoolId.CODEX_5H,
                session_id=sid,
                title=title,
                cwd=item.get("cwd"),
                model=item.get("model"),
                updated_at=updated,
                originator=item.get("originator"),
            )
        )
    sessions = _dedupe_sessions(sessions)
    next_cursor = result.get("nextCursor")
    return sessions, (str(next_cursor) if next_cursor else None)


def _dedupe_sessions(items: list[ExternalSession]) -> list[ExternalSession]:
    """Deduplicate sessions by (session_id, ssh_host), keeping the latest updated_at."""
    by_key: dict[tuple[str, str], ExternalSession] = {}
    for s in items:
        key = (s.session_id, s.ssh_host or "")
        prev = by_key.get(key)
        if prev is None:
            by_key[key] = s
            continue
        prev_ts = prev.updated_at.timestamp() if prev.updated_at else 0.0
        curr_ts = s.updated_at.timestamp() if s.updated_at else 0.0
        if curr_ts >= prev_ts:
            if not s.cwd and prev.cwd:
                s.cwd = prev.cwd
            if not s.model and prev.model:
                s.model = prev.model
            by_key[key] = s
    return list(by_key.values())


def parse_codex_thread_list(
    payload: dict[str, Any], now: datetime
) -> list[ExternalSession]:
    """Parse JSON-RPC result from `codex app-server` `thread/list`."""
    sessions, _ = parse_codex_thread_list_page(payload, now)
    return sessions


def _query_codex_app_server(
    cmd: list[str],
    limit: int = 10,
    cursor: Optional[str] = None,
    timeout: int = 8,
) -> tuple[list[ExternalSession], Optional[str]]:
    """Run JSON-RPC initialize -> thread/list against a local or SSH `codex app-server`."""
    params: dict[str, Any] = {"limit": limit, "sortKey": "updated_at"}
    if cursor:
        params["cursor"] = cursor
    msg = codex_app_server_rpc(cmd, method="thread/list", params=params, timeout=timeout)
    if not msg:
        return [], None
    now = datetime.now().astimezone()
    items, next_cur = parse_codex_thread_list_page(msg, now)
    items.sort(
        key=lambda s: s.updated_at.timestamp() if s.updated_at else 0.0,
        reverse=True,
    )
    return items, next_cur


def list_codex_ssh_sessions(limit: int = 20, timeout: int = 6) -> list[ExternalSession]:
    """List remote Codex sessions from SSH hosts configured in Codex Desktop."""
    results: list[ExternalSession] = []
    remote_cmd = 'PATH="$HOME/.local/bin:/usr/local/bin:$PATH" codex app-server'
    for host in discover_codex_ssh_hosts():
        items, _ = _query_codex_app_server(
            build_ssh_cmd(host, remote_cmd),
            limit=limit,
            cursor=None,
            timeout=timeout,
        )
        for s in items:
            s.ssh_host = host.hostname
            s.ssh_label = host.display_name
            s.originator = f"SSH: {host.display_name}"
        results.extend(items)
    return results


def list_codex_sessions_page(
    limit: int = 10, cursor: Optional[str] = None, timeout: int = 8
) -> tuple[list[ExternalSession], Optional[str]]:
    """List recent Codex Desktop / CLI sessions (local + SSH) sorted by `updated_at`."""
    binary = find_codex_binary()
    local_items: list[ExternalSession] = []
    next_cur: Optional[str] = None
    if binary:
        local_items, next_cur = _query_codex_app_server(
            [binary, "app-server"], limit=limit, cursor=cursor, timeout=timeout
        )

    if cursor is None:
        ssh_items = list_codex_ssh_sessions(limit=limit)
        seen = {s.session_id for s in local_items}
        merged = list(local_items)
        for item in ssh_items:
            if item.session_id not in seen:
                seen.add(item.session_id)
                merged.append(item)
        merged.sort(
            key=lambda s: s.updated_at.timestamp() if s.updated_at else 0.0,
            reverse=True,
        )
        return merged[:limit], next_cur

    return local_items, next_cur


def list_codex_sessions(limit: int = 20, timeout: int = 8) -> list[ExternalSession]:
    """List recent Codex Desktop / CLI sessions via `codex app-server` `thread/list`."""
    items, _ = list_codex_sessions_page(limit=limit, timeout=timeout)
    return items


def parse_agy_conversations_output(text: str) -> list[ExternalSession]:
    """Parse lines from `agy conversations list --sort age --limit N`."""
    sessions: list[ExternalSession] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or "no saved conversations" in line.lower():
            continue
        match = _UUID_RE.search(line)
        if not match:
            continue
        sid = match.group(1)
        cleaned = _UUID_RE.sub("", line).strip(" -|\t")
        title = cleaned[:80] if cleaned else sid
        sessions.append(
            ExternalSession(
                provider="agy_cli",
                pool_id=PoolId.ANTIGRAVITY_GEMINI,
                session_id=sid,
                title=title,
                originator="agy CLI",
            )
        )
    return sessions


def list_agy_cli_sessions(limit: int = 20, timeout: int = 8) -> list[ExternalSession]:
    """List saved `agy` CLI conversations."""
    binary = find_agy_binary()
    if not binary:
        return []
    try:
        proc = run_subprocess(
            [binary, "conversations", "list", "--sort", "age", "--limit", str(limit)],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            return []
        return parse_agy_conversations_output(proc.stdout)
    except (subprocess.TimeoutExpired, OSError):
        return []


def parse_antigravity_conversations_json(
    payload: dict[str, Any], now: Optional[datetime] = None
) -> list[ExternalSession]:
    """Parse JSON from `ConversationService/ListConversations`."""
    convs = payload.get("conversations") or []
    if not isinstance(convs, list):
        return []
    ts_now = now or datetime.now().astimezone()
    sessions: list[ExternalSession] = []
    for c in convs:
        if not isinstance(c, dict):
            continue
        cid = str(c.get("id") or "").strip()
        if not cid:
            continue
        ann = c.get("annotations") or {}
        state = c.get("state") or {}
        title = str(ann.get("title") or state.get("summary") or cid).strip()
        if len(title) > 80:
            title = title[:77] + "..."
        updated = parse_reset_hint(state.get("updateTime"), ts_now)
        sessions.append(
            ExternalSession(
                provider="antigravity_desktop",
                pool_id=PoolId.ANTIGRAVITY_GEMINI,
                session_id=cid,
                title=title,
                updated_at=updated,
                originator="Antigravity Desktop",
            )
        )
    return sessions


def list_antigravity_brain_sessions(
    brain_dir: Optional[Path] = None, limit: int = 20
) -> list[ExternalSession]:
    """Fallback: scan `~/.gemini/antigravity/brain/<uuid>/` when Local API env is absent."""
    root = brain_dir or (Path.home() / ".gemini" / "antigravity" / "brain")
    if not root.is_dir():
        return []

    tz = datetime.now().astimezone().tzinfo
    entries: list[tuple[float, ExternalSession]] = []
    req_re = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)

    for sub in root.iterdir():
        if not sub.is_dir() or not _UUID_RE.fullmatch(sub.name):
            continue
        transcript = sub / ".system_generated" / "logs" / "transcript.jsonl"
        mtime = sub.stat().st_mtime
        title = sub.name
        if transcript.is_file():
            mtime = transcript.stat().st_mtime
            try:
                head = transcript.open("r", encoding="utf-8", errors="ignore").read(16384)
                for line in head.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    content = str(obj.get("content") or "")
                    m = req_re.search(content)
                    if m:
                        candidate = " ".join(m.group(1).split())
                        if candidate:
                            title = candidate[:77] + "..." if len(candidate) > 80 else candidate
                            break
            except OSError:
                pass

        entries.append(
            (
                mtime,
                ExternalSession(
                    provider="antigravity_desktop",
                    pool_id=PoolId.ANTIGRAVITY_GEMINI,
                    session_id=sub.name,
                    title=title,
                    updated_at=datetime.fromtimestamp(mtime, tz=tz),
                    originator="Antigravity Desktop (brain)",
                ),
            )
        )

    entries.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in entries[:limit]]


def parse_antigravity_transcript_details(
    tail_text: str,
    max_turns: int = 6,
    max_chars: int = 4000,
    now: Optional[datetime] = None,
) -> tuple[str, Optional[datetime]]:
    """Parse raw tail text from an Antigravity Desktop transcript.jsonl into (recent_turns, last_user_at)."""
    if not tail_text:
        return "", None
    ts_now = now or datetime.now().astimezone()
    req_re = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
    turns: list[str] = []
    last_user_at: Optional[datetime] = None

    for raw_line in tail_text.splitlines():
        line = raw_line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        role = str(obj.get("role") or obj.get("author") or "").lower()
        obj_type = str(obj.get("type") or "").upper()
        raw_content = obj.get("content")
        if raw_content is None:
            raw_content = obj.get("text")
        content = str(raw_content or "").strip()
        if not content:
            continue

        is_user_msg = False
        m = req_re.search(content)
        if m:
            req = " ".join(m.group(1).split())
            if req:
                turns.append(f"用户: {req[:600]}")
            is_user_msg = True
        elif obj_type == "USER_INPUT":
            cleaned = " ".join(content.split())
            if cleaned and "<CONTEXT_SUMMARY>" not in cleaned:
                turns.append(f"用户: {cleaned[:600]}")
                is_user_msg = True
        elif obj_type == "PLANNER_RESPONSE" or role in ("assistant", "model"):
            cleaned = " ".join(content.split())
            if cleaned and not cleaned.startswith("{"):
                turns.append(f"助手: {cleaned[:800]}")
        elif role == "user":
            cleaned = " ".join(content.split())
            if cleaned and "<CONTEXT_SUMMARY>" not in cleaned:
                turns.append(f"用户: {cleaned[:600]}")
                is_user_msg = True

        if is_user_msg:
            raw_ts = (
                obj.get("created_at")
                or obj.get("createdAt")
                or obj.get("timestamp")
                or obj.get("updated_at")
                or obj.get("updatedAt")
                or obj.get("ts")
            )
            if raw_ts is not None:
                parsed_ts = parse_reset_hint(raw_ts, ts_now)
                if parsed_ts is not None:
                    last_user_at = parsed_ts

    if not turns:
        return "", last_user_at
    snippet = "\n".join(turns[-max_turns:])
    return snippet[-max_chars:], last_user_at


def parse_antigravity_transcript_tail(
    tail_text: str,
    max_turns: int = 6,
    max_chars: int = 4000,
) -> str:
    """Parse raw tail text from an Antigravity Desktop transcript.jsonl into recent turns."""
    snippet, _ = parse_antigravity_transcript_details(
        tail_text, max_turns=max_turns, max_chars=max_chars
    )
    return snippet


def extract_antigravity_transcript_details(
    session_id: str,
    brain_dir: Optional[Path] = None,
    max_turns: int = 6,
    max_chars: int = 4000,
) -> tuple[str, Optional[datetime]]:
    """Extract (recent_turns, last_user_at) from a local Antigravity Desktop transcript."""
    if not session_id or not _UUID_RE.fullmatch(session_id.strip()):
        return "", None
    root = brain_dir or (Path.home() / ".gemini" / "antigravity" / "brain")
    transcript = root / session_id.strip() / ".system_generated" / "logs" / "transcript.jsonl"
    if not transcript.is_file():
        return "", None

    try:
        size = transcript.stat().st_size
        with transcript.open("rb") as fh:
            if size > 131072:
                fh.seek(size - 131072)
                fh.readline()
            tail_text = fh.read().decode("utf-8", errors="ignore")
    except OSError:
        return "", None

    return parse_antigravity_transcript_details(
        tail_text, max_turns=max_turns, max_chars=max_chars
    )


def extract_antigravity_transcript_context(
    session_id: str,
    brain_dir: Optional[Path] = None,
    max_turns: int = 6,
    max_chars: int = 4000,
) -> str:
    """Extract the most recent user/assistant turns from a local Antigravity Desktop transcript."""
    recent_turns, _ = extract_antigravity_transcript_details(
        session_id, brain_dir=brain_dir, max_turns=max_turns, max_chars=max_chars
    )
    return recent_turns


def fetch_remote_antigravity_transcript_details(
    ssh_host: str,
    session_id: str,
    max_bytes: int = 131072,
    max_turns: int = 6,
    max_chars: int = 4000,
    timeout: int = 8,
) -> tuple[str, Optional[float], Optional[datetime]]:
    """Fetch and parse the tail of a remote Antigravity transcript.jsonl over SSH."""
    sid = (session_id or "").strip()
    if not sid or not _UUID_RE.fullmatch(sid):
        return "", None, None
    host = resolve_ssh_host(ssh_host, provider="antigravity")
    py_script = (
        "import json, os, time; "
        f"p = os.path.expanduser('~/.gemini/antigravity/brain/{sid}/.system_generated/logs/transcript.jsonl'); "
        "out = {'tail': '', 'age_seconds': None}; "
        "\nif os.path.isfile(p):\n"
        "  st = os.stat(p)\n"
        "  out['age_seconds'] = max(0.0, time.time() - st.st_mtime)\n"
        "  with open(p, 'rb') as fh:\n"
        f"    if st.st_size > {int(max_bytes)}:\n"
        f"      fh.seek(st.st_size - {int(max_bytes)})\n"
        "      fh.readline()\n"
        "    out['tail'] = fh.read().decode('utf-8', errors='ignore')\n"
        "print(json.dumps(out, ensure_ascii=False))"
    )
    remote_cmd = f"python3 -c {shlex.quote(py_script)}"
    try:
        proc = run_subprocess(
            build_ssh_cmd(host, remote_cmd),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "", None, None
    if proc.returncode != 0 or not proc.stdout.strip():
        return "", None, None
    try:
        data = json.loads(proc.stdout.strip().splitlines()[-1])
    except json.JSONDecodeError:
        return "", None, None
    if not isinstance(data, dict):
        return "", None, None
    tail = str(data.get("tail") or "")
    age_raw = data.get("age_seconds")
    age_seconds: Optional[float] = None
    if isinstance(age_raw, (int, float)):
        age_seconds = max(0.0, float(age_raw))
    recent_turns, last_user_at = parse_antigravity_transcript_details(
        tail, max_turns=max_turns, max_chars=max_chars
    )
    return recent_turns, age_seconds, last_user_at


def fetch_remote_antigravity_transcript_tail(
    ssh_host: str,
    session_id: str,
    max_bytes: int = 131072,
    max_turns: int = 6,
    max_chars: int = 4000,
    timeout: int = 8,
) -> tuple[str, Optional[float]]:
    """Fetch and parse the tail of a remote Antigravity transcript.jsonl over SSH."""
    recent_turns, age_seconds, _ = fetch_remote_antigravity_transcript_details(
        ssh_host,
        session_id,
        max_bytes=max_bytes,
        max_turns=max_turns,
        max_chars=max_chars,
        timeout=timeout,
    )
    return recent_turns, age_seconds


def list_antigravity_summaries_sessions(
    db_path: Optional[Path] = None, limit: int = 500
) -> list[ExternalSession]:
    """Read exact top-level Antigravity Desktop conversations from conversation_summaries.db."""
    target = db_path or (Path.home() / ".gemini" / "antigravity" / "conversation_summaries.db")
    if not target.is_file():
        return []
    tz = datetime.now().astimezone().tzinfo
    sessions: list[ExternalSession] = []
    try:
        conn = sqlite3.connect(sqlite_readonly_uri(target), uri=True, timeout=2.0)
        try:
            rows = conn.execute(
                """
                SELECT conversation_id, title, workspace_uris, last_modified_time
                FROM conversation_summaries
                WHERE COALESCE(parent_conversation_id, '') = ''
                  AND TRIM(COALESCE(title, '')) != ''
                ORDER BY last_modified_time DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []

    for cid, raw_title, raw_uris, raw_mtime in rows:
        title = str(raw_title or cid).strip()
        if len(title) > 80:
            title = title[:77] + "..."
        cwd: Optional[str] = None
        if raw_uris:
            try:
                uris = json.loads(raw_uris)
                if isinstance(uris, list) and uris:
                    cwd = file_uri_to_path(str(uris[0]))
            except json.JSONDecodeError:
                pass
        updated = parse_reset_hint(str(raw_mtime or ""), datetime.now().astimezone())
        if updated is not None and tz is not None:
            updated = updated.astimezone(tz)
        sessions.append(
            ExternalSession(
                provider="antigravity_desktop",
                pool_id=PoolId.ANTIGRAVITY_GEMINI,
                session_id=str(cid),
                title=title,
                cwd=cwd,
                updated_at=updated,
                originator="Antigravity Desktop",
            )
        )
    return sessions


def _parse_summary_rows(
    rows: list[Any],
    ssh_host: Optional[str] = None,
    ssh_label: Optional[str] = None,
) -> list[ExternalSession]:
    tz = datetime.now().astimezone().tzinfo
    sessions: list[ExternalSession] = []
    for cid, raw_title, raw_uris, raw_mtime in rows:
        title = str(raw_title or cid).strip()
        if len(title) > 80:
            title = title[:77] + "..."
        cwd: Optional[str] = None
        if raw_uris:
            try:
                uris = json.loads(raw_uris) if isinstance(raw_uris, str) else raw_uris
                if isinstance(uris, list) and uris:
                    cwd = file_uri_to_path(str(uris[0]))
            except json.JSONDecodeError:
                pass
        updated = parse_reset_hint(str(raw_mtime or ""), datetime.now().astimezone())
        if updated is not None and tz is not None:
            updated = updated.astimezone(tz)
        sessions.append(
            ExternalSession(
                provider="antigravity_desktop",
                pool_id=PoolId.ANTIGRAVITY_GEMINI,
                session_id=str(cid),
                title=title,
                cwd=cwd,
                updated_at=updated,
                originator=f"SSH: {ssh_label}" if ssh_label else "Antigravity Desktop",
                ssh_host=ssh_host,
                ssh_label=ssh_label,
            )
        )
    return sessions


def list_antigravity_ssh_sessions(limit: int = 20, timeout: int = 6) -> list[ExternalSession]:
    """Query remote Antigravity conversation_summaries.db over SSH (read-only)."""
    results: list[ExternalSession] = []
    py_script = (
        "import json, os, sqlite3; "
        "p=os.path.expanduser('~/.gemini/antigravity/conversation_summaries.db'); "
        "con=sqlite3.connect(f'file:{p}?mode=ro', uri=True, timeout=2.0) if os.path.isfile(p) else None; "
        "rows=con.execute(\"SELECT conversation_id, title, workspace_uris, last_modified_time "
        "FROM conversation_summaries WHERE COALESCE(parent_conversation_id,'')='' "
        "AND TRIM(COALESCE(title,''))!='' ORDER BY last_modified_time DESC LIMIT ?\", "
        f"({int(limit)},)).fetchall() if con else []; "
        "print(json.dumps(rows, ensure_ascii=False))"
    )
    remote_cmd = f"python3 -c {json.dumps(py_script)}"
    for host in discover_antigravity_ssh_hosts():
        try:
            proc = run_subprocess(
                build_ssh_cmd(host, remote_cmd),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if proc.returncode != 0 or not proc.stdout.strip():
            continue
        try:
            rows = json.loads(proc.stdout.strip().splitlines()[-1])
        except json.JSONDecodeError:
            continue
        if isinstance(rows, list):
            results.extend(
                _parse_summary_rows(rows, ssh_host=host.hostname, ssh_label=host.display_name)
            )
    return results


def list_antigravity_desktop_sessions(
    limit: int = 20, timeout: int = 5
) -> list[ExternalSession]:
    """List recent Antigravity Desktop conversations via local ConversationService, summaries DB, or brain."""
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if addr and csrf:
        url = f"http://{addr}/product.v1.ConversationService/ListConversations"
        headers = {
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        }
        try:
            with httpx.Client(timeout=float(timeout)) as client:
                resp = client.post(
                    url,
                    headers=headers,
                    json={"pageSize": min(100, limit), "includeArchived": False},
                )
                resp.raise_for_status()
                items = parse_antigravity_conversations_json(resp.json())
                if items:
                    return items
        except (httpx.HTTPError, ValueError):
            pass
    summaries = list_antigravity_summaries_sessions(limit=limit)
    if summaries:
        return summaries
    return list_antigravity_brain_sessions(limit=limit)


def list_antigravity_sessions_page(
    limit: int = 10, cursor: Optional[str] = None, timeout: int = 5
) -> tuple[list[ExternalSession], Optional[str]]:
    """List Antigravity sessions (Desktop ConversationService or brain fallback + agy CLI) with pagination."""
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if addr and csrf and not (cursor and cursor.isdigit()):
        url = f"http://{addr}/product.v1.ConversationService/ListConversations"
        headers = {
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        }
        body: dict[str, Any] = {"pageSize": min(100, limit), "includeArchived": False}
        if cursor:
            body["pageToken"] = cursor
        try:
            with httpx.Client(timeout=float(timeout)) as client:
                resp = client.post(url, headers=headers, json=body)
                resp.raise_for_status()
                data = resp.json()
                items = parse_antigravity_conversations_json(data)
                if cursor is None:
                    cli_items = list_agy_cli_sessions(limit=limit)
                    seen = {s.session_id for s in items}
                    for c in cli_items:
                        if c.session_id not in seen:
                            seen.add(c.session_id)
                            items.append(c)
                    for s_ssh in list_antigravity_ssh_sessions(limit=limit):
                        if s_ssh.session_id not in seen:
                            seen.add(s_ssh.session_id)
                            items.append(s_ssh)
                if items:
                    items.sort(
                        key=lambda s: s.updated_at.timestamp() if s.updated_at else 0.0,
                        reverse=True,
                    )
                    nxt = data.get("nextPageToken") or None
                    return items[:limit], (str(nxt) if nxt else None)
        except (httpx.HTTPError, ValueError):
            pass

    all_desktop = list_antigravity_summaries_sessions(limit=500)
    if not all_desktop:
        all_desktop = list_antigravity_brain_sessions(limit=500)
    else:
        seen_ids = {s.session_id for s in all_desktop}
        for b in list_antigravity_brain_sessions(limit=500):
            if b.session_id not in seen_ids:
                all_desktop.append(b)
    seen_all = {s.session_id for s in all_desktop}
    for s in list_antigravity_ssh_sessions(limit=50):
        if s.session_id not in seen_all:
            seen_all.add(s.session_id)
            all_desktop.append(s)
    if cursor is None:
        cli_items = list_agy_cli_sessions(limit=limit)
        for c in cli_items:
            if c.session_id not in seen_all:
                seen_all.add(c.session_id)
                all_desktop.append(c)
    all_desktop.sort(
        key=lambda s: s.updated_at.timestamp() if s.updated_at else 0.0,
        reverse=True,
    )
    offset = int(cursor) if (cursor and cursor.isdigit()) else 0
    page = all_desktop[offset : offset + limit]
    next_cur = str(offset + limit) if (offset + limit) < len(all_desktop) else None
    return page, next_cur


def list_product_sessions(
    product: str, limit: int = 10, cursor: Optional[str] = None
) -> dict[str, Any]:
    """List paginated sessions for a single product (`codex` or `antigravity`)."""
    prod = product.strip().lower()
    if prod == "codex":
        items, next_cur = list_codex_sessions_page(limit=limit, cursor=cursor)
    elif prod == "antigravity":
        items, next_cur = list_antigravity_sessions_page(limit=limit, cursor=cursor)
    else:
        items, next_cur = [], None
    return {
        "sessions": items,
        "next_cursor": next_cur,
        "has_more": bool(next_cur),
    }


def list_external_sessions(limit: int = 20) -> list[ExternalSession]:
    """Aggregate recent sessions from Codex Desktop, agy CLI, and Antigravity Desktop."""
    items: list[ExternalSession] = []
    items.extend(list_codex_sessions(limit=limit))
    items.extend(list_agy_cli_sessions(limit=limit))
    items.extend(list_antigravity_desktop_sessions(limit=limit))

    def _sort_key(s: ExternalSession) -> float:
        return s.updated_at.timestamp() if s.updated_at else 0.0

    items.sort(key=_sort_key, reverse=True)
    return items[: limit * 2]
