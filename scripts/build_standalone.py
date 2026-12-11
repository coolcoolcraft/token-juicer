"""Build self-contained standalone binaries via PyInstaller for macOS and Windows."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
DIST = ROOT / "dist"
BUILD = ROOT / "build" / "pyinstaller"


def _add_data_arg(src_path: Path, dest_rel: str) -> str:
    sep = ";" if sys.platform.startswith("win") else ":"
    return f"{src_path}{sep}{dest_rel}"


def _run(cmd: list[str]) -> None:
    # Keep console output ASCII-safe: Windows runners use cp1252 by default.
    print("->", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=str(ROOT), check=True)


def _common_pyinstaller_args() -> list[str]:
    static_dir = SRC / "token_juicer" / "web" / "static"
    bridge_py = SRC / "token_juicer" / "sidecar" / "agy_bridge.py"
    return [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--paths",
        str(SRC),
        "--workpath",
        str(BUILD),
        "--specpath",
        str(BUILD),
        "--add-data",
        _add_data_arg(static_dir, os.path.join("token_juicer", "web", "static")),
        "--add-data",
        _add_data_arg(bridge_py, os.path.join("token_juicer", "sidecar")),
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.loops.auto",
        "--hidden-import",
        "uvicorn.protocols.http.auto",
        "--hidden-import",
        "uvicorn.lifespan.on",
        "--hidden-import",
        "certifi",
        "--collect-data",
        "certifi",
    ]


def build_macos() -> Path:
    DIST.mkdir(parents=True, exist_ok=True)
    cmd = _common_pyinstaller_args() + [
        "--onefile",
        "--name",
        "juicer",
        "--distpath",
        str(DIST),
        str(SRC / "token_juicer" / "cli.py"),
    ]
    _run(cmd)
    out = DIST / "juicer"
    print(f"[OK] Built standalone macOS CLI helper: {out}")
    return out


def _generate_windows_ico() -> Optional[Path]:
    """Generate a multi-size orange-yellow TokenJuicer.ico for the Windows executable."""
    try:
        sys.path.insert(0, str(SRC))
        from token_juicer.tray import _render_juice_icon

        BUILD.mkdir(parents=True, exist_ok=True)
        ico_path = BUILD / "TokenJuicer.ico"
        img = _render_juice_icon(avg_pct=85.0, size=256)
        img.save(
            ico_path,
            format="ICO",
            sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
        )
        print(f"[OK] Generated Windows app icon: {ico_path}", flush=True)
        return ico_path
    except Exception as exc:
        print(f"[WARN] Skipping Windows icon generation: {exc}", flush=True)
        return None


def build_windows() -> Path:
    bundle_dir = DIST / "TokenJuicer"
    if bundle_dir.exists():
        shutil.rmtree(bundle_dir)
    bundle_dir.mkdir(parents=True, exist_ok=True)

    ico_path = _generate_windows_ico()
    icon_args = ["--icon", str(ico_path)] if ico_path and ico_path.is_file() else []

    # 1. CLI executable: juicer.exe
    cli_cmd = _common_pyinstaller_args() + [
        "--onefile",
        "--name",
        "juicer",
        "--distpath",
        str(bundle_dir),
        *icon_args,
        str(SRC / "token_juicer" / "cli.py"),
    ]
    _run(cli_cmd)

    # 2. Windowless tray app executable: TokenJuicer.exe
    tray_cmd = _common_pyinstaller_args() + [
        "--onefile",
        "--windowed",
        "--name",
        "TokenJuicer",
        "--distpath",
        str(bundle_dir),
        *icon_args,
        "--hidden-import",
        "pystray._win32",
        "--hidden-import",
        "tkinter",
        "--hidden-import",
        "PIL.ImageTk",
        "--hidden-import",
        "token_juicer.tray_popover",
        str(SRC / "token_juicer" / "tray_entry.py"),
    ]
    _run(tray_cmd)

    zip_path = DIST / "TokenJuicer-windows.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file in sorted(bundle_dir.rglob("*")):
            if file.is_file():
                zf.write(file, arcname=str(Path("TokenJuicer") / file.relative_to(bundle_dir)))
    print(f"[OK] Packaged Windows release bundle: {zip_path}")
    return zip_path


def main() -> None:
    if sys.platform.startswith("win"):
        build_windows()
    else:
        build_macos()


if __name__ == "__main__":
    main()
