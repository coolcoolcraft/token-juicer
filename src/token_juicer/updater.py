"""Lightweight GitHub Releases version checker & confirmed self-updater (stdlib only).

Version check order (all public-repo compatible, respecting system HTTP proxies):
1. Web redirect: HEAD/GET https://github.com/<repo>/releases/latest (302 Location -> /releases/tag/<tag>)
   - Served by github.com frontend, NOT api.github.com -> never hits the 60 req/hr IP rate limit (HTTP 403).
2. Atom feed: GET https://github.com/<repo>/releases.atom
   - Also served by github.com frontend, zero REST API quota.
3. REST API fallback: GET https://api.github.com/repos/<repo>/releases/latest
   - Only used if both web endpoints fail; attaches GITHUB_TOKEN / GH_TOKEN when available.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Optional

from token_juicer import __version__

DEFAULT_REPO = "coolcoolcraft/token-juicer"
_CACHE_TTL_SECONDS = 3600.0
_cached_result: Optional[dict] = None
_cached_at: float = 0.0

_TAG_URL_RE = re.compile(r"/releases/tag/([^/?#]+)")


def _build_ssl_context() -> ssl.SSLContext:
    """Build an HTTPS SSLContext that works inside PyInstaller macOS/Windows GUI bundles.

    Standalone PyInstaller Python on macOS launched from a GUI app does not inherit
    shell SSL_CERT_FILE env vars and often fails with CERTIFICATE_VERIFY_FAILED unless
    a CA bundle (certifi or macOS /etc/ssl/cert.pem) is explicitly loaded.
    """
    try:
        import certifi  # type: ignore[import-untyped]

        cafile = certifi.where()
        if cafile and Path(cafile).is_file():
            return ssl.create_default_context(cafile=cafile)
    except Exception:
        pass

    for candidate in (
        "/etc/ssl/cert.pem",
        "/etc/ssl/certs/ca-certificates.crt",
        "/etc/pki/tls/certs/ca-bundle.crt",
    ):
        if Path(candidate).is_file():
            try:
                return ssl.create_default_context(cafile=candidate)
            except Exception:
                continue

    return ssl.create_default_context()


def parse_semver(version: str) -> tuple[int, ...]:
    cleaned = version.strip().lstrip("vV")
    nums = re.findall(r"\d+", cleaned)
    return tuple(int(n) for n in nums[:3]) if nums else (0,)


def is_newer_version(latest: str, current: str) -> bool:
    return parse_semver(latest) > parse_semver(current)


def _extract_tag_from_url(url: str) -> Optional[str]:
    m = _TAG_URL_RE.search(url or "")
    if not m:
        return None
    tag = urllib.parse.unquote(m.group(1)).strip()
    return tag or None


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _fetch_via_web_redirect(
    repo: str,
    user_agent: str,
    timeout: float,
) -> tuple[str, str]:
    """Fetch latest tag from github.com/<repo>/releases/latest 302 Location header."""
    latest_url = f"https://github.com/{repo}/releases/latest"
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=_build_ssl_context()),
        _NoRedirectHandler(),
    )
    last_exc: Optional[Exception] = None

    for method in ("HEAD", "GET"):
        req = urllib.request.Request(
            latest_url,
            headers={"User-Agent": user_agent},
            method=method,
        )
        try:
            with opener.open(req, timeout=timeout) as resp:
                final_url = resp.geturl() or ""
                tag = _extract_tag_from_url(final_url)
                if tag:
                    return tag, f"https://github.com/{repo}/releases/tag/{tag}"
                raise ValueError(f"No release tag found in final URL: {final_url}")
        except urllib.error.HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308):
                location = exc.headers.get("Location") or ""
                tag = _extract_tag_from_url(location)
                if tag:
                    return tag, f"https://github.com/{repo}/releases/tag/{tag}"
                raise ValueError(f"Redirect Location had no release tag: {location}") from exc
            last_exc = exc
            if method == "HEAD" and exc.code in (400, 403, 405, 501):
                continue
            raise
    assert last_exc is not None
    raise last_exc


def _parse_releases_atom(xml_bytes: bytes, repo: str) -> tuple[str, str]:
    """Parse the first release entry from GitHub's releases.atom XML feed."""
    root = ET.fromstring(xml_bytes)
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    entries = root.findall("atom:entry", ns) or root.findall("entry")
    for entry in entries:
        # 1. Prefer <link href=".../releases/tag/<tag>">
        links = entry.findall("atom:link", ns) or entry.findall("link")
        for link in links:
            href = (link.attrib.get("href") or "").strip()
            tag = _extract_tag_from_url(href)
            if tag:
                return tag, href
        # 2. Fallback to <id>tag:github.com,2008:Repository/.../v0.2.2</id>
        id_el = entry.find("atom:id", ns)
        if id_el is None:
            id_el = entry.find("id")
        if id_el is not None and id_el.text:
            candidate = id_el.text.strip().rsplit("/", 1)[-1].strip()
            if candidate and re.search(r"\d+", candidate):
                return candidate, f"https://github.com/{repo}/releases/tag/{candidate}"
    raise ValueError("No release entry found in releases.atom")


def _fetch_via_releases_atom(
    repo: str,
    user_agent: str,
    timeout: float,
) -> tuple[str, str]:
    atom_url = f"https://github.com/{repo}/releases.atom"
    req = urllib.request.Request(
        atom_url,
        headers={
            "Accept": "application/atom+xml, application/xml, text/xml",
            "User-Agent": user_agent,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_build_ssl_context()) as resp:
        raw = resp.read(256 * 1024)
    return _parse_releases_atom(raw, repo)


def _fetch_via_rest_api(
    repo: str,
    user_agent: str,
    timeout: float,
) -> tuple[str, str]:
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": user_agent,
    }
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(api_url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout, context=_build_ssl_context()) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        raise ValueError("Missing tag_name in GitHub API response")
    html_url = str(data.get("html_url") or f"https://github.com/{repo}/releases/tag/{tag}").strip()
    return tag, html_url


def _fetch_via_curl_redirect(
    repo: str,
    user_agent: str,
    timeout: float,
) -> tuple[str, str]:
    """Fallback using system curl (supports macOS Keychain TLS & SOCKS5/PAC proxies)."""
    curl_bin = "/usr/bin/curl" if sys.platform == "darwin" and Path("/usr/bin/curl").is_file() else shutil.which("curl")
    if not curl_bin:
        raise FileNotFoundError("curl not found")
    latest_url = f"https://github.com/{repo}/releases/latest"
    res = subprocess.run(
        [
            curl_bin,
            "-fsSLI",
            "--max-time",
            str(max(3, int(timeout))),
            "-A",
            user_agent,
            "-o",
            os.devnull,
            "-w",
            "%{url_effective}",
            latest_url,
        ],
        capture_output=True,
        text=True,
        timeout=timeout + 2.0,
        check=False,
    )
    if res.returncode != 0:
        raise OSError(f"curl exit={res.returncode}: {(res.stderr or '').strip()[:160]}")
    final_url = (res.stdout or "").strip()
    tag = _extract_tag_from_url(final_url)
    if not tag:
        raise ValueError(f"No release tag found in curl effective URL: {final_url}")
    return tag, f"https://github.com/{repo}/releases/tag/{tag}"


def check_for_updates(
    current_version: str = __version__,
    repo: str = DEFAULT_REPO,
    timeout: float = 10.0,
    force: bool = False,
) -> dict:
    """Check GitHub Releases latest tag without hitting anonymous REST API rate limits."""
    global _cached_result, _cached_at
    now = time.monotonic()
    if (
        not force
        and _cached_result is not None
        and _cached_result.get("error") is None
        and (now - _cached_at) < _CACHE_TTL_SECONDS
        and _cached_result.get("current_version") == current_version
        and _cached_result.get("repo") == repo
    ):
        return {k: v for k, v in _cached_result.items() if k != "repo"}

    fallback_url = f"https://github.com/{repo}/releases"
    user_agent = f"TokenJuicer/{current_version}"
    errors: list[str] = []

    for source_name, fetcher in (
        ("redirect", _fetch_via_web_redirect),
        ("atom", _fetch_via_releases_atom),
        ("api", _fetch_via_rest_api),
        ("curl", _fetch_via_curl_redirect),
    ):
        try:
            tag, html_url = fetcher(repo, user_agent, timeout)
            result = {
                "current_version": current_version,
                "latest_version": tag.lstrip("vV") or current_version,
                "latest_tag": tag or f"v{current_version}",
                "has_update": bool(tag) and is_newer_version(tag, current_version),
                "release_url": html_url or fallback_url,
                "source": source_name,
                "error": None,
            }
            _cached_result = {**result, "repo": repo}
            _cached_at = now
            return result
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, ET.ParseError) as exc:
            errors.append(f"{source_name}: {exc}")

    err_msg = "; ".join(errors) if errors else "unknown error"
    try:
        log_path = _juicer_home_dir() / "update.log"
        with log_path.open("a", encoding="utf-8", errors="replace") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [check-update] ERROR: {err_msg}\n")
    except OSError:
        pass
    # Do not poison the 1-hour cache with transient network errors
    return {
        "current_version": current_version,
        "latest_version": current_version,
        "latest_tag": f"v{current_version}",
        "has_update": False,
        "release_url": fallback_url,
        "source": None,
        "error": err_msg,
    }


# ---------------------------------------------------------------------------
# Confirmed Self-Update (Download -> SHA256 Verify -> Extract -> Atomic Swap)
# ---------------------------------------------------------------------------

def asset_name_for_platform(platform_name: Optional[str] = None) -> Optional[str]:
    plat = (platform_name or sys.platform).lower()
    if plat == "darwin":
        return "TokenJuicer-macos.zip"
    if plat.startswith("win"):
        return "TokenJuicer-windows.zip"
    return None


def parse_sha256sums(text: str) -> dict[str, str]:
    """Parse `sha256sum` output (`<64-hex>  <filename>`) into {filename: sha256_lower}."""
    mapping: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, fname = parts[0].strip().lower(), parts[1].strip().lstrip("*").strip()
        if re.fullmatch(r"[0-9a-f]{64}", digest) and fname:
            mapping[Path(fname).name] = digest
    return mapping


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _download_file(url: str, dest: Path, user_agent: str, timeout: float = 120.0) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": user_agent})
    with urllib.request.urlopen(req, timeout=timeout, context=_build_ssl_context()) as resp, dest.open("wb") as out:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            out.write(chunk)


def _fetch_expected_sha256(
    repo: str,
    tag: str,
    asset_name: str,
    user_agent: str,
    timeout: float = 15.0,
) -> Optional[str]:
    sums_url = f"https://github.com/{repo}/releases/download/{tag}/SHA256SUMS.txt"
    req = urllib.request.Request(sums_url, headers={"User-Agent": user_agent})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_build_ssl_context()) as resp:
            text = resp.read(64 * 1024).decode("utf-8", errors="replace")
        return parse_sha256sums(text).get(asset_name)
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def _safe_extract_zip(zip_path: Path, extract_dir: Path) -> None:
    extract_root = extract_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            target = (extract_root / member.filename).resolve()
            if not str(target).startswith(str(extract_root) + os.sep) and target != extract_root:
                raise ValueError(f"Unsafe zip entry path: {member.filename}")
        zf.extractall(extract_root)


def _is_macos_translocated(path: Path) -> bool:
    return "/AppTranslocation/" in str(path)


def _resolve_macos_app_dest() -> Path:
    env_app = (os.environ.get("TOKEN_JUICER_APP_PATH") or "").strip()
    if env_app:
        p = Path(env_app).expanduser()
        if p.name.endswith(".app") and not _is_macos_translocated(p):
            return p
    # If invoked via bundled TokenJuicer.app/Contents/Helpers/juicer
    exe = Path(sys.executable).resolve()
    for parent in exe.parents:
        if parent.name == "TokenJuicer.app" and not _is_macos_translocated(parent):
            return parent
    return Path("/Applications/TokenJuicer.app")


def _resolve_windows_install_dir() -> Path:
    env_dir = (os.environ.get("TOKEN_JUICER_INSTALL_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app) / "TokenJuicer"


def _spawn_macos_swap_helper(tmp_dir: Path, new_app: Path, app_dest: Path) -> Path:
    script_path = tmp_dir / "apply_update.sh"
    bin_link = Path.home() / ".local" / "bin" / "juicer"
    update_log = _juicer_home_dir() / "update.log"
    script = f"""#!/usr/bin/env bash
set -u
LOG_FILE={shlex.quote(str(update_log))}
log() {{ echo "$(date '+%Y-%m-%d %H:%M:%S') [updater] $*" >> "$LOG_FILE"; }}

log "Starting macOS self-update -> {app_dest}"
sleep 0.8
pkill -x TokenJuicerBar >/dev/null 2>&1 || true
pkill -f "juicer web" >/dev/null 2>&1 || true
for _ in 1 2 3 4 5 6; do
  pgrep -x TokenJuicerBar >/dev/null 2>&1 || break
  sleep 0.3
done

APP_DEST={shlex.quote(str(app_dest))}
NEW_APP={shlex.quote(str(new_app))}
TMP_DIR={shlex.quote(str(tmp_dir))}
BACKUP_APP="${{APP_DEST}}.bak"

rm -rf "$BACKUP_APP" >/dev/null 2>&1 || true
if [ -d "$APP_DEST" ]; then
  if ! mv "$APP_DEST" "$BACKUP_APP"; then
    log "ERROR: Failed to move existing $APP_DEST to backup"
    exit 1
  fi
fi
if ! mv "$NEW_APP" "$APP_DEST"; then
  log "ERROR: Failed to install new app into $APP_DEST, restoring backup"
  [ -d "$BACKUP_APP" ] && mv "$BACKUP_APP" "$APP_DEST" >/dev/null 2>&1 || true
  exit 1
fi
rm -rf "$BACKUP_APP" >/dev/null 2>&1 || true

xattr -dr com.apple.quarantine "$APP_DEST" >/dev/null 2>&1 || true
if [ -x "$APP_DEST/Contents/Helpers/juicer" ]; then
  mkdir -p {shlex.quote(str(bin_link.parent))}
  ln -sf "$APP_DEST/Contents/Helpers/juicer" {shlex.quote(str(bin_link))}
fi
# Clear PyInstaller bootloader env vars inherited from the exiting updater process
# so the restarted app's bundled `juicer` unpacks a fresh _MEI dir instead of failing.
unset _MEIPASS2 _PYI_APPLICATION_HOME_DIR _PYI_ARCHIVE_FILE _PYI_PARENT_PROCESS_LEVEL _PYI_SPLASH_IPC PYTHONHOME PYTHONPATH DYLD_LIBRARY_PATH DYLD_FALLBACK_LIBRARY_PATH
export PYINSTALLER_RESET_ENVIRONMENT=1
open "$APP_DEST" >/dev/null 2>&1 || true
log "macOS self-update completed successfully"
rm -rf "$TMP_DIR" >/dev/null 2>&1 || true
"""
    script_path.write_text(script, encoding="utf-8")
    script_path.chmod(0o700)
    clean_env = os.environ.copy()
    for pyi_var in (
        "_MEIPASS2",
        "_PYI_APPLICATION_HOME_DIR",
        "_PYI_ARCHIVE_FILE",
        "_PYI_PARENT_PROCESS_LEVEL",
        "_PYI_SPLASH_IPC",
        "PYTHONHOME",
        "PYTHONPATH",
        "DYLD_LIBRARY_PATH",
        "DYLD_FALLBACK_LIBRARY_PATH",
    ):
        clean_env.pop(pyi_var, None)
    clean_env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    with update_log.open("a", encoding="utf-8", errors="replace") as log_fh:
        log_fh.write(f"\n--- spawning {script_path} ---\n")
        log_fh.flush()
        subprocess.Popen(
            ["/bin/bash", str(script_path)],
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            env=clean_env,
            start_new_session=True,
        )
    return update_log


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _juicer_home_dir() -> Path:
    env_home = (os.environ.get("TOKEN_JUICER_HOME") or "").strip()
    base = Path(env_home).expanduser() if env_home else (Path.home() / ".token_juicer")
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return base


def _cleanup_stale_update_dirs(max_age_seconds: float = 3600.0) -> None:
    """Remove leftover `token-juicer-update-*` temp folders from prior interrupted updates."""
    tmp_root = Path(tempfile.gettempdir())
    cutoff = time.time() - max_age_seconds
    try:
        for entry in tmp_root.iterdir():
            if not entry.is_dir() or not entry.name.startswith("token-juicer-update-"):
                continue
            try:
                if entry.stat().st_mtime < cutoff:
                    shutil.rmtree(entry, ignore_errors=True)
            except OSError:
                pass
    except OSError:
        pass


def _clean_pyinstaller_env(base_env: Optional[dict[str, str]] = None) -> dict[str, str]:
    """Return an env dict that prevents a restarted PyInstaller onefile app from reusing old _MEI dirs."""
    env = dict(os.environ if base_env is None else base_env)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    for key in (
        "_MEIPASS2",
        "_PYI_APPLICATION_HOME_DIR",
        "_PYI_ARCHIVE_FILE",
        "_PYI_PARENT_PROCESS_LEVEL",
        "_PYI_SPLASH_IPC",
    ):
        env.pop(key, None)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        norm_mei = os.path.normcase(os.path.normpath(str(meipass)))
        for path_key in ("PATH", "Path"):
            raw_path = env.get(path_key)
            if not raw_path:
                continue
            kept = [
                p
                for p in raw_path.split(os.pathsep)
                if p and os.path.normcase(os.path.normpath(p)) != norm_mei
            ]
            env[path_key] = os.pathsep.join(kept)
    return env


def _spawn_windows_swap_helper(tmp_dir: Path, source_dir: Path, install_dir: Path) -> Path:
    script_path = tmp_dir / "apply_update.ps1"
    home_dir = _juicer_home_dir()
    update_log = home_dir / "update.log"
    tray_log = home_dir / "tray.log"
    script = f"""$ErrorActionPreference = 'Stop'
$SourceDir = {_ps_quote(str(source_dir))}
$InstallDir = {_ps_quote(str(install_dir))}
$TmpDir = {_ps_quote(str(tmp_dir))}
$UpdateLog = {_ps_quote(str(update_log))}
$TrayLog = {_ps_quote(str(tray_log))}

function Write-Log([string]$msg) {{
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') [updater] $msg"
    try {{ Add-Content -Path $UpdateLog -Value $line -Encoding UTF8 }} catch {{}}
    try {{ Add-Content -Path $TrayLog -Value $line -Encoding UTF8 }} catch {{}}
}}

try {{
    Write-Log "Starting Windows self-update -> $InstallDir"
    Start-Sleep -Milliseconds 1200

    foreach ($procName in @('TokenJuicer', 'juicer')) {{
        $procs = Get-Process -Name $procName -ErrorAction SilentlyContinue
        if ($procs) {{
            Write-Log "Stopping running $procName ($($procs.Count) process(es))"
            $procs | Stop-Process -Force -ErrorAction SilentlyContinue
        }}
    }}

    for ($i = 0; $i -lt 15; $i++) {{
        $alive = Get-Process -Name 'TokenJuicer' -ErrorAction SilentlyContinue
        if (-not $alive) {{ break }}
        Start-Sleep -Milliseconds 350
    }}

    if (-not (Test-Path $InstallDir)) {{
        New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
    }}

    $copied = $false
    $lastErr = ''
    for ($attempt = 1; $attempt -le 8; $attempt++) {{
        try {{
            Copy-Item -Path (Join-Path $SourceDir '*') -Destination $InstallDir -Recurse -Force
            $copied = $true
            Write-Log "Copied updated files on attempt $attempt"
            break
        }} catch {{
            $lastErr = $_.Exception.Message
            Write-Log "Copy attempt $attempt failed: $lastErr"
            Start-Sleep -Milliseconds 700
        }}
    }}

    if (-not $copied) {{
        throw "Failed to overwrite $InstallDir after retries: $lastErr"
    }}

    Get-ChildItem -Path $InstallDir -Filter '*.exe' -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue
    $TrayExe = Join-Path $InstallDir 'TokenJuicer.exe'
    $restartedOk = $false
    if (Test-Path $TrayExe) {{
        # Force PyInstaller onefile bootloader to unpack into a fresh _MEI dir
        # instead of inheriting the exiting parent's _MEIPASS2 / _PYI_* environment.
        $env:PYINSTALLER_RESET_ENVIRONMENT = '1'
        foreach ($pyiVar in @('_MEIPASS2', '_PYI_APPLICATION_HOME_DIR', '_PYI_ARCHIVE_FILE', '_PYI_PARENT_PROCESS_LEVEL', '_PYI_SPLASH_IPC')) {{
            Remove-Item -Path "Env:$pyiVar" -ErrorAction SilentlyContinue
        }}

        Write-Log "Launching updated $TrayExe (PYINSTALLER_RESET_ENVIRONMENT=1)"
        $launchedProc = Start-Process -FilePath $TrayExe -WorkingDirectory $InstallDir -PassThru

        $serviceReady = $false
        $procExited = $false
        $procExitCode = $null
        for ($w = 0; $w -lt 30; $w++) {{
            Start-Sleep -Milliseconds 500
            if ($launchedProc) {{
                try {{
                    $launchedProc.Refresh()
                    if ($launchedProc.HasExited) {{
                        $procExited = $true
                        $procExitCode = $launchedProc.ExitCode
                        break
                    }}
                }} catch {{}}
            }}
            try {{
                $req = [System.Net.HttpWebRequest]::Create('http://127.0.0.1:8765/api/watches')
                $req.Method = 'GET'
                $req.Timeout = 2000
                $req.Proxy = [System.Net.GlobalProxySelection]::GetEmptyWebProxy()
                $resp = $req.GetResponse()
                $code = [int]$resp.StatusCode
                $resp.Close()
                if ($code -eq 200) {{
                    $serviceReady = $true
                    break
                }}
            }} catch {{}}
        }}

        $runningProcs = @(Get-Process -Name 'TokenJuicer' -ErrorAction SilentlyContinue)
        if ($serviceReady -and ($runningProcs.Count -gt 0)) {{
            $restartedOk = $true
            Write-Log "Updated TokenJuicer.exe is running ($($runningProcs.Count) process(es)) and 127.0.0.1:8765 is ready"
        }} elseif ($procExited -and ($runningProcs.Count -eq 0)) {{
            Write-Log "ERROR: Update installed but auto-restart failed (TokenJuicer.exe exited early, exit=$procExitCode, port 8765 not ready). Please launch $TrayExe manually."
        }} elseif ($runningProcs.Count -eq 0) {{
            Write-Log "ERROR: Update installed but auto-restart failed (TokenJuicer process not detected and port 8765 not ready). Please launch $TrayExe manually."
        }} else {{
            Write-Log "ERROR: Update installed but auto-restart failed (127.0.0.1:8765 not ready within 15s). Please launch $TrayExe manually."
        }}

        # Pin tray icon in Windows 11 NotifyIconSettings (best-effort)
        if ($restartedOk) {{
            try {{
                $regRoot = 'HKCU:\\Control Panel\\NotifyIconSettings'
                if (Test-Path $regRoot) {{
                    Get-ChildItem -Path $regRoot -ErrorAction SilentlyContinue | ForEach-Object {{
                        $exeVal = (Get-ItemProperty -Path $_.PSPath -Name 'ExecutablePath' -ErrorAction SilentlyContinue).ExecutablePath
                        if ($exeVal -and ($exeVal -like '*TokenJuicer.exe')) {{
                            Set-ItemProperty -Path $_.PSPath -Name 'IsPromoted' -Value 1 -Type DWord -ErrorAction SilentlyContinue
                        }}
                    }}
                    Write-Log "Updated NotifyIconSettings IsPromoted=1 for TokenJuicer.exe"
                }}
            }} catch {{
                Write-Log "NotifyIconSettings promotion skipped: $($_.Exception.Message)"
            }}
        }}
    }} else {{
        Write-Log "ERROR: Update installed but auto-restart failed ($TrayExe not found after copy)."
    }}

    if ($restartedOk) {{
        Write-Log "Self-update completed successfully"
    }} else {{
        exit 1
    }}
}} catch {{
    Write-Log "ERROR: $($_.Exception.Message)"
    exit 1
}} finally {{
    Start-Sleep -Milliseconds 400
    Remove-Item -Path $TmpDir -Recurse -Force -ErrorAction SilentlyContinue
}}
"""
    # Windows PowerShell 5.1 decodes BOM-less .ps1 files using the system ANSI code page (e.g. GBK),
    # which corrupts UTF-8 characters (including non-ASCII user paths) and breaks string quotes.
    # Always write UTF-8 with BOM (utf-8-sig) AND keep script messages ASCII-only.
    script_path.write_text(script, encoding="utf-8-sig")

    # Never combine CREATE_NO_WINDOW with DETACHED_PROCESS on Windows (mutually exclusive in Win32 CreateProcess)
    creationflags = (
        getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    )
    ps_exe = shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"
    cmd = [
        ps_exe,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-WindowStyle",
        "Hidden",
        "-File",
        str(script_path),
    ]
    child_env = _clean_pyinstaller_env()
    with update_log.open("a", encoding="utf-8", errors="replace") as log_fh:
        log_fh.write(f"\n--- spawning {script_path} ---\n")
        log_fh.flush()
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
            env=child_env,
            close_fds=True,
        )

    time.sleep(0.35)
    rc = proc.poll()
    if rc is not None and rc != 0:
        tail = ""
        try:
            tail = update_log.read_text(encoding="utf-8", errors="replace").strip()[-300:]
        except OSError:
            pass
        try:
            with tray_log.open("a", encoding="utf-8", errors="replace") as tfh:
                tfh.write(f"[updater] PowerShell exited early (exit={rc}): {tail}\n")
        except OSError:
            pass
        raise RuntimeError(
            f"更新脚本启动失败 (exit={rc})，请查看日志 {update_log}" + (f"：{tail}" if tail else "")
        )
    return update_log


def apply_update(
    tag: Optional[str] = None,
    repo: str = DEFAULT_REPO,
    current_version: str = __version__,
    timeout: float = 120.0,
) -> dict:
    """Download, SHA256-verify, extract, and launch atomic replacement for the target release.

    Caller MUST obtain explicit user confirmation before invoking this function.
    """
    _cleanup_stale_update_dirs()
    asset_name = asset_name_for_platform()
    if not asset_name:
        return {
            "ok": False,
            "error": "当前平台暂无预构建安装包，请前往 GitHub Releases 页面或使用 git pull / uv 更新。",
            "release_url": f"https://github.com/{repo}/releases",
        }

    target_tag = (tag or "").strip()
    release_url = f"https://github.com/{repo}/releases"
    if not target_tag:
        info = check_for_updates(current_version=current_version, repo=repo, force=True)
        if info.get("error"):
            return {
                "ok": False,
                "error": f"检查最新版本失败：{info['error']}",
                "release_url": info.get("release_url") or release_url,
            }
        target_tag = str(info.get("latest_tag") or "").strip()
        release_url = str(info.get("release_url") or release_url)

    if not target_tag:
        return {
            "ok": False,
            "error": "未能解析目标发布版本号",
            "release_url": release_url,
        }

    download_url = f"https://github.com/{repo}/releases/download/{target_tag}/{asset_name}"
    user_agent = f"TokenJuicer/{current_version}"
    tmp_dir = Path(tempfile.mkdtemp(prefix="token-juicer-update-"))
    keep_tmp = False
    try:
        zip_path = tmp_dir / asset_name
        _download_file(download_url, zip_path, user_agent=user_agent, timeout=timeout)

        expected_sha = _fetch_expected_sha256(repo, target_tag, asset_name, user_agent=user_agent)
        if expected_sha:
            actual_sha = _sha256_file(zip_path)
            if actual_sha != expected_sha:
                raise ValueError(
                    f"安装包 SHA256 校验不匹配（期望 {expected_sha[:12]}…，实际 {actual_sha[:12]}…），已中止替换"
                )

        extract_dir = tmp_dir / "extracted"
        extract_dir.mkdir(parents=True, exist_ok=True)

        if sys.platform == "darwin":
            res = subprocess.run(
                ["/usr/bin/ditto", "-x", "-k", str(zip_path), str(extract_dir)],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if res.returncode != 0:
                raise RuntimeError(f"解压 macOS 安装包失败：{res.stderr.strip() or res.returncode}")
            new_app = extract_dir / "TokenJuicer.app"
            if not (new_app / "Contents" / "MacOS" / "TokenJuicerBar").is_file():
                raise ValueError("解压结果缺少 TokenJuicer.app 主程序，已中止替换")
            app_dest = _resolve_macos_app_dest()
            _spawn_macos_swap_helper(tmp_dir, new_app, app_dest)
            keep_tmp = True
            return {
                "ok": True,
                "target_tag": target_tag,
                "target_version": target_tag.lstrip("vV"),
                "install_path": str(app_dest),
                "verified_sha256": bool(expected_sha),
                "message": f"已完成下载与校验，正在替换 {app_dest} 并重启 TokenJuicer...",
                "error": None,
            }

        if sys.platform.startswith("win"):
            _safe_extract_zip(zip_path, extract_dir)
            source_dir = extract_dir / "TokenJuicer"
            if not source_dir.is_dir():
                source_dir = extract_dir
            if not (source_dir / "TokenJuicer.exe").is_file():
                raise ValueError("解压结果缺少 TokenJuicer.exe，已中止替换")
            install_dir = _resolve_windows_install_dir()
            log_path = _spawn_windows_swap_helper(tmp_dir, source_dir, install_dir)
            keep_tmp = True
            return {
                "ok": True,
                "target_tag": target_tag,
                "target_version": target_tag.lstrip("vV"),
                "install_path": str(install_dir),
                "log_path": str(log_path),
                "verified_sha256": bool(expected_sha),
                "message": f"已完成下载与校验，正在替换 {install_dir} 并重启 TokenJuicer（日志：{log_path}）...",
                "error": None,
            }

        return {
            "ok": False,
            "error": "当前平台不支持自动替换安装",
            "release_url": release_url,
        }
    except Exception as exc:
        return {
            "ok": False,
            "target_tag": target_tag,
            "error": str(exc),
            "release_url": release_url,
        }
    finally:
        if not keep_tmp:
            shutil.rmtree(tmp_dir, ignore_errors=True)
