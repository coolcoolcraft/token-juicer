"""Cross-platform subprocess, SQLite URI, and JSON-RPC stdio utilities (Windows-safe)."""

from __future__ import annotations

import ctypes
import json
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote, urlparse

_WIN_DRIVE_URI_RE = re.compile(r"^/([A-Za-z]:/.*)$")
_WIN_MUTEX_HANDLE: Any = None


def subprocess_creationflags() -> int:
    """Return CREATE_NO_WINDOW on Windows to avoid console window flashes."""
    if sys.platform.startswith("win"):
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return 0


def normalize_command(cmd: Any) -> Any:
    """Wrap `.cmd`/`.bat` scripts with `cmd.exe /c` on Windows when `shell=False`."""
    if not sys.platform.startswith("win"):
        return cmd
    if isinstance(cmd, (list, tuple)) and cmd:
        head = str(cmd[0])
        if head.lower().endswith((".cmd", ".bat")):
            return ["cmd.exe", "/c", *[str(x) for x in cmd]]
    return cmd


def run_subprocess(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[Any]:
    """Windows-safe wrapper around `subprocess.run` (UTF-8, CREATE_NO_WINDOW, .cmd/.bat)."""
    if args and not kwargs.get("shell"):
        args = (normalize_command(args[0]), *args[1:])
    elif "args" in kwargs and not kwargs.get("shell"):
        kwargs["args"] = normalize_command(kwargs["args"])
    if kwargs.get("text"):
        kwargs.setdefault("encoding", "utf-8")
        kwargs.setdefault("errors", "replace")
    flags = subprocess_creationflags()
    if flags and "creationflags" not in kwargs:
        kwargs["creationflags"] = flags
    return subprocess.run(*args, **kwargs)


def sqlite_readonly_uri(path: Path) -> str:
    """Build a valid SQLite read-only file URI (handles Windows drive letters & spaces)."""
    return f"{path.resolve().as_uri()}?mode=ro"


def file_uri_to_path(uri: str) -> str:
    """Decode `file://` URI into a local path (strips leading slash before Windows drive)."""
    if not uri.startswith("file://"):
        return uri
    parsed = urlparse(uri)
    raw = unquote(parsed.path or "")
    if parsed.netloc and parsed.netloc not in ("", "localhost"):
        # UNC path: file://server/share/dir -> //server/share/dir
        return f"//{parsed.netloc}{raw}"
    m = _WIN_DRIVE_URI_RE.match(raw)
    if m:
        return m.group(1)
    return raw or uri


def acquire_windows_single_instance_mutex(
    name: str = r"Local\TokenJuicerTrayMutex",
) -> bool:
    """Acquire a named Win32 mutex; returns False if another tray instance is already running."""
    global _WIN_MUTEX_HANDLE
    if not sys.platform.startswith("win"):
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, name)
        if not handle:
            return True
        last_err = kernel32.GetLastError()
        if last_err == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        _WIN_MUTEX_HANDLE = handle
        return True
    except Exception:
        return True


class PipeLineReader:
    """Non-blocking line reader backed by a daemon thread (works on Windows & POSIX pipes)."""

    def __init__(self, stream: Any) -> None:
        self._stream = stream
        self._queue: queue.Queue[Optional[str]] = queue.Queue()
        self._thread = threading.Thread(
            target=self._pump, name="tj-rpc-reader", daemon=True
        )
        self._thread.start()

    def _pump(self) -> None:
        try:
            for line in iter(self._stream.readline, ""):
                self._queue.put(line)
        except (OSError, ValueError):
            pass
        finally:
            self._queue.put(None)

    def readline(self, timeout: float) -> Optional[str]:
        """Read next line within timeout.

        Returns:
            str: non-empty line when available.
            "": when timed out (stream still open).
            None: on EOF or stream error.
        """
        try:
            item = self._queue.get(timeout=max(0.01, timeout))
        except queue.Empty:
            return ""
        return item


def codex_app_server_rpc(
    cmd: list[str],
    method: str,
    params: Optional[dict[str, Any]] = None,
    timeout: int = 8,
    client_version: str = "0.2.10",
) -> Optional[dict[str, Any]]:
    """Run JSON-RPC initialize -> initialized -> <method> against `codex app-server`.

    Uses a thread-backed PipeLineReader instead of `select.select()` so it works
    reliably on Windows (where `select.select` only supports sockets) as well as POSIX.
    """
    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.DEVNULL,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
    }
    flags = subprocess_creationflags()
    if flags:
        popen_kwargs["creationflags"] = flags

    try:
        proc = subprocess.Popen(normalize_command(cmd), **popen_kwargs)
    except OSError:
        return None

    def _send(obj: dict[str, Any]) -> None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()

    try:
        if proc.stdout is None or proc.stdin is None:
            return None
        reader = PipeLineReader(proc.stdout)
        _send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "clientInfo": {"name": "token-juicer", "version": client_version},
                    "capabilities": {},
                },
            }
        )
        deadline = time.monotonic() + timeout
        sent_req = False
        while time.monotonic() < deadline:
            remaining = max(0.05, min(0.5, deadline - time.monotonic()))
            line = reader.readline(remaining)
            if line is None:
                break
            if line == "":
                if proc.poll() is not None:
                    break
                continue
            text = line.strip()
            if not text.startswith("{"):
                continue
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == 1 and not sent_req:
                sent_req = True
                _send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": method,
                        "params": params or {},
                    }
                )
            elif msg.get("id") == 2:
                return msg
        return None
    except (OSError, BrokenPipeError):
        return None
    finally:
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except (OSError, ValueError):
                pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except (OSError, RuntimeError, ValueError):
                pass
