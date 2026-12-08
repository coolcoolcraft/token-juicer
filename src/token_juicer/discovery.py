"""Zero-install discovery for macOS Desktop-bundled binaries and local CLIs."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Optional, Sequence

CODEX_DESKTOP_CANDIDATES: tuple[Path, ...] = (
    Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"),
    Path.home() / "Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
    Path("/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex"),
    Path("/Applications/Codex.app/Contents/Resources/codex"),
    Path.home() / "Applications/Codex.app/Contents/Resources/codex-cli/bin/codex",
    Path.home() / "Applications/Codex.app/Contents/Resources/codex",
)


def _is_executable_file(path: Path) -> bool:
    try:
        return path.is_file() and os.access(path, os.X_OK)
    except OSError:
        return False


def _from_env(*env_vars: str) -> Optional[str]:
    for var in env_vars:
        val = os.environ.get(var, "").strip()
        if not val:
            continue
        p = Path(val).expanduser()
        if _is_executable_file(p):
            return str(p)
    return None


def find_codex_binary(
    extra_candidates: Optional[Sequence[Path]] = None,
    use_path: bool = True,
) -> Optional[str]:
    """Locate `codex` binary: env override -> PATH -> ChatGPT.app / Codex.app bundle."""
    env_bin = _from_env("TOKEN_JUICER_CODEX_BIN", "CODEX_BIN")
    if env_bin:
        return env_bin

    if use_path:
        in_path = shutil.which("codex")
        if in_path:
            return in_path

    candidates: list[Path] = (
        list(extra_candidates)
        if extra_candidates is not None
        else list(CODEX_DESKTOP_CANDIDATES)
    )
    for candidate in candidates:
        if _is_executable_file(candidate):
            return str(candidate)
    return None


def describe_codex_binary(binary_path: str) -> str:
    """Return a friendly Chinese source label for the discovered codex binary."""
    if "ChatGPT.app" in binary_path:
        return f"ChatGPT 桌面端内置 ({binary_path})"
    if "Codex.app" in binary_path:
        return f"Codex 桌面端内置 ({binary_path})"
    return binary_path


def find_agy_binary() -> Optional[str]:
    """Locate `agy` CLI: env override -> PATH."""
    return _from_env("TOKEN_JUICER_AGY_BIN", "AGY_BIN") or shutil.which("agy")
