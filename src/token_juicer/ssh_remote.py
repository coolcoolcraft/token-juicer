"""Discover remote SSH hosts configured in Codex Desktop and Antigravity Desktop."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from token_juicer.platform import get_platform


@dataclass
class SSHHostConfig:
    hostname: str
    display_name: str
    port: Optional[int] = None
    identity: Optional[str] = None


def discover_codex_ssh_hosts(
    global_state_db: Optional[Path] = None,
) -> list[SSHHostConfig]:
    """Read `codex-managed-remote-connections` from `~/.codex/.codex-global-state.sqlite`."""
    db_path = global_state_db or (Path.home() / ".codex" / ".codex-global-state.sqlite")
    if not db_path.is_file():
        return []
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        try:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = 'codex-managed-remote-connections' LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return []

    if not row or not row[0]:
        return []
    try:
        items = json.loads(row[0])
    except json.JSONDecodeError:
        return []
    if not isinstance(items, list):
        return []

    hosts: list[SSHHostConfig] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        hostname = str(item.get("hostname") or "").strip()
        if not hostname or hostname in seen:
            continue
        seen.add(hostname)
        display_name = str(item.get("displayName") or item.get("alias") or hostname).strip()
        port_raw = item.get("sshPort")
        port: Optional[int] = None
        if port_raw is not None:
            try:
                port = int(port_raw)
            except (TypeError, ValueError):
                port = None
        identity = str(item.get("identity") or "").strip() or None
        hosts.append(
            SSHHostConfig(
                hostname=hostname,
                display_name=display_name,
                port=port,
                identity=identity,
            )
        )
    return hosts


def discover_antigravity_ssh_hosts(
    app_storage_path: Optional[Path] = None,
) -> list[SSHHostConfig]:
    """Read `ssh.recentHosts` / `ssh.recentConnections` from Antigravity `app_storage.json`."""
    target = app_storage_path or get_platform().antigravity_app_storage_path()
    if not target.is_file():
        return []
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, dict):
        return []

    hosts: list[SSHHostConfig] = []
    seen: set[str] = set()

    raw_conns = data.get("ssh.recentConnections")
    if isinstance(raw_conns, str):
        try:
            raw_conns = json.loads(raw_conns)
        except json.JSONDecodeError:
            raw_conns = []
    if isinstance(raw_conns, list):
        for item in raw_conns:
            if not isinstance(item, dict):
                continue
            h = str(item.get("host") or "").strip()
            if h and h not in seen:
                seen.add(h)
                hosts.append(SSHHostConfig(hostname=h, display_name=h))

    raw_hosts = data.get("ssh.recentHosts")
    if isinstance(raw_hosts, str):
        try:
            raw_hosts = json.loads(raw_hosts)
        except json.JSONDecodeError:
            raw_hosts = []
    if isinstance(raw_hosts, list):
        for h in raw_hosts:
            hs = str(h or "").strip()
            if hs and hs not in seen:
                seen.add(hs)
                hosts.append(SSHHostConfig(hostname=hs, display_name=hs))

    return hosts


def build_ssh_cmd(
    host: SSHHostConfig, remote_cmd: str, connect_timeout: int = 4
) -> list[str]:
    """Build a non-interactive `ssh` command list."""
    cmd = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        f"ConnectTimeout={connect_timeout}",
    ]
    if host.port is not None:
        cmd.extend(["-p", str(host.port)])
    if host.identity:
        cmd.extend(["-i", host.identity])
    cmd.extend([host.hostname, remote_cmd])
    return cmd


def find_codex_ssh_host(
    target_hostname: str, global_state_db: Optional[Path] = None
) -> Optional[SSHHostConfig]:
    """Look up a configured Codex SSH host by hostname."""
    for h in discover_codex_ssh_hosts(global_state_db=global_state_db):
        if h.hostname == target_hostname:
            return h
    return None


def find_antigravity_ssh_host(
    target_hostname: str, app_storage_path: Optional[Path] = None
) -> Optional[SSHHostConfig]:
    """Look up a configured Antigravity SSH host by hostname."""
    for h in discover_antigravity_ssh_hosts(app_storage_path=app_storage_path):
        if h.hostname == target_hostname:
            return h
    return None


def resolve_ssh_host(
    target_hostname: str, provider: Optional[str] = None
) -> SSHHostConfig:
    """Resolve an SSHHostConfig by hostname, preferring the provider's config source."""
    prov = (provider or "").strip().lower()
    if "antigravity" in prov or "agy" in prov:
        lookups = (find_antigravity_ssh_host, find_codex_ssh_host)
    else:
        lookups = (find_codex_ssh_host, find_antigravity_ssh_host)
    for lookup in lookups:
        found = lookup(target_hostname)
        if found is not None:
            return found
    return SSHHostConfig(hostname=target_hostname, display_name=target_hostname)
