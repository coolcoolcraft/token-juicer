"""Cross-platform discovery for desktop-bundled binaries and local CLIs."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Optional, Sequence

from token_juicer.platform import get_platform

# Retained for backward compatibility with existing callers/tests (static only, no import-time probes).
CODEX_DESKTOP_CANDIDATES: tuple[Path, ...] = (
    Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"),
    Path.home() / "Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
    Path("/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex"),
    Path("/Applications/Codex.app/Contents/Resources/codex"),
    Path.home() / "Applications/Codex.app/Contents/Resources/codex-cli/bin/codex",
    Path.home() / "Applications/Codex.app/Contents/Resources/codex",
)

_WINDOWS_EXEC_SUFFIXES = (".exe", ".cmd", ".bat", ".com")


def _is_executable_file(path: Path) -> bool:
    try:
        if not path.is_file():
            return False
        if sys.platform.startswith("win"):
            return path.suffix.lower() in _WINDOWS_EXEC_SUFFIXES or os.access(path, os.X_OK)
        return os.access(path, os.X_OK)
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


def _from_config(key: str) -> Optional[str]:
    """Read optional user-configured binary path (`codex_bin` / `agy_bin`) from config.toml."""
    try:
        import tomllib
        from token_juicer.config import default_home_dir

        cfg_file = default_home_dir() / "config.toml"
        if not cfg_file.is_file():
            return None
        with cfg_file.open("rb") as fh:
            raw = tomllib.load(fh)
        val = str(raw.get(key) or "").strip()
        if not val:
            return None
        p = Path(val).expanduser()
        if _is_executable_file(p):
            return str(p)
    except (OSError, ValueError):
        pass
    return None


def find_codex_binary(
    extra_candidates: Optional[Sequence[Path]] = None,
    use_path: bool = True,
) -> Optional[str]:
    """Locate `codex` binary: env override -> config.toml -> PATH -> OS-specific discovery."""
    env_bin = _from_env("TOKEN_JUICER_CODEX_BIN", "CODEX_BIN")
    if env_bin:
        return env_bin

    if extra_candidates is None:
        cfg_bin = _from_config("codex_bin")
        if cfg_bin:
            return cfg_bin

    if use_path:
        in_path = shutil.which("codex")
        if in_path:
            return in_path

    candidates: list[Path] = (
        list(extra_candidates)
        if extra_candidates is not None
        else list(get_platform().codex_binary_candidates())
    )
    for candidate in candidates:
        if _is_executable_file(candidate):
            return str(candidate)
    return None


def describe_codex_binary(binary_path: str) -> str:
    """Return a friendly Chinese source label for the discovered codex binary."""
    norm = binary_path.replace("\\", "/")
    if "WindowsApps/OpenAI.Codex" in norm or "OpenAI.Codex_" in norm:
        return f"Codex 桌面端内置 (Appx) ({binary_path})"
    if "ChatGPT.app" in norm or "/ChatGPT/" in norm:
        return f"ChatGPT 桌面端内置 ({binary_path})"
    if "Codex.app" in norm or "/Codex/" in norm:
        return f"Codex 桌面端内置 ({binary_path})"
    return binary_path


def codex_auth_status(codex_home: Optional[Path] = None) -> dict[str, object]:
    """Check Codex CLI presence, PATH status, and `~/.codex/auth.json` login state."""
    root = codex_home or (Path.home() / ".codex")
    auth_file = root / "auth.json"
    logged_in = False
    if auth_file.is_file():
        try:
            import json

            data = json.loads(auth_file.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(data, dict) and any(
                data.get(k) for k in ("tokens", "OPENAI_API_KEY", "access_token", "auth_mode")
            ):
                logged_in = True
        except (OSError, ValueError):
            pass
    in_path = shutil.which("codex")
    binary = find_codex_binary()
    return {
        "binary": binary,
        "in_path": bool(in_path),
        "auth_file": str(auth_file),
        "logged_in": logged_in,
    }


def find_antigravity_ide_binary() -> Optional[str]:
    """Detect Antigravity IDE desktop launcher (distinct from `agy` CLI)."""
    if sys.platform.startswith("win"):
        home = Path.home()
        local_app = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        for cand in (
            local_app / "Programs" / "Antigravity IDE" / "bin" / "antigravity-ide.cmd",
            local_app / "Programs" / "Antigravity IDE" / "Antigravity IDE.exe",
            local_app / "Programs" / "Antigravity" / "Antigravity.exe",
        ):
            if cand.is_file():
                return str(cand)
        return None
    if sys.platform == "darwin":
        app = Path("/Applications/Antigravity.app")
        if app.exists():
            return str(app)
    return None


def find_agy_binary(
    extra_candidates: Optional[Sequence[Path]] = None,
    use_path: bool = True,
) -> Optional[str]:
    """Locate `agy` CLI: env override -> config.toml -> PATH -> OS-specific discovery."""
    env_bin = _from_env("TOKEN_JUICER_AGY_BIN", "AGY_BIN")
    if env_bin:
        return env_bin

    if extra_candidates is None:
        cfg_bin = _from_config("agy_bin")
        if cfg_bin:
            return cfg_bin

    if use_path:
        in_path = shutil.which("agy")
        if in_path:
            return in_path

    candidates: list[Path] = (
        list(extra_candidates)
        if extra_candidates is not None
        else list(get_platform().agy_binary_candidates())
    )
    for candidate in candidates:
        if _is_executable_file(candidate):
            return str(candidate)
    return None
