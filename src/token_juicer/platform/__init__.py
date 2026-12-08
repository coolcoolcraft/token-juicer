"""Cross-platform OS adapter registry."""

from __future__ import annotations

import sys
from typing import Optional

from token_juicer.platform.base import PlatformAdapter
from token_juicer.platform.darwin import DarwinPlatform
from token_juicer.platform.linux import LinuxPlatform
from token_juicer.platform.win32 import WindowsPlatform

_CURRENT_PLATFORM: Optional[PlatformAdapter] = None


def get_platform(platform_name: Optional[str] = None) -> PlatformAdapter:
    """Return the PlatformAdapter for the given (or current) OS."""
    global _CURRENT_PLATFORM
    if platform_name is not None:
        key = platform_name.lower()
        if key.startswith("darwin"):
            return DarwinPlatform()
        if key.startswith("win"):
            return WindowsPlatform()
        return LinuxPlatform()

    if _CURRENT_PLATFORM is None:
        _CURRENT_PLATFORM = get_platform(sys.platform)
    return _CURRENT_PLATFORM


__all__ = [
    "DarwinPlatform",
    "LinuxPlatform",
    "PlatformAdapter",
    "WindowsPlatform",
    "get_platform",
]
