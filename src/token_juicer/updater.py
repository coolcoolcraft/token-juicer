"""Lightweight GitHub Releases version checker (stdlib only)."""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Optional

from token_juicer import __version__

DEFAULT_REPO = "coolcoolcraft/token-juicer"
_CACHE_TTL_SECONDS = 3600.0
_cached_result: Optional[dict] = None
_cached_at: float = 0.0


def parse_semver(version: str) -> tuple[int, ...]:
    cleaned = version.strip().lstrip("vV")
    nums = re.findall(r"\d+", cleaned)
    return tuple(int(n) for n in nums[:3]) if nums else (0,)


def is_newer_version(latest: str, current: str) -> bool:
    return parse_semver(latest) > parse_semver(current)


def check_for_updates(
    current_version: str = __version__,
    repo: str = DEFAULT_REPO,
    timeout: float = 3.0,
    force: bool = False,
) -> dict:
    """Check GitHub Releases latest tag without raising on network errors."""
    global _cached_result, _cached_at
    now = time.monotonic()
    if (
        not force
        and _cached_result is not None
        and (now - _cached_at) < _CACHE_TTL_SECONDS
        and _cached_result.get("current_version") == current_version
    ):
        return dict(_cached_result)

    fallback_url = f"https://github.com/{repo}/releases"
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"TokenJuicer/{current_version}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        tag = str(data.get("tag_name") or "").strip()
        html_url = str(data.get("html_url") or fallback_url).strip()
        result = {
            "current_version": current_version,
            "latest_version": tag.lstrip("vV") or current_version,
            "latest_tag": tag or f"v{current_version}",
            "has_update": bool(tag) and is_newer_version(tag, current_version),
            "release_url": html_url,
            "error": None,
        }
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        result = {
            "current_version": current_version,
            "latest_version": current_version,
            "latest_tag": f"v{current_version}",
            "has_update": False,
            "release_url": fallback_url,
            "error": str(exc),
        }

    _cached_result = dict(result)
    _cached_at = now
    return result
