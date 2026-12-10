# TokenJuicer Windows Installer (zero Python/uv/Git prerequisites)
# Usage:
#   irm https://raw.githubusercontent.com/coolcoolcraft/token-juicer/main/scripts/install.ps1 | iex
# Optional env overrides:
#   $env:TOKEN_JUICER_REPO = "coolcoolcraft/token-juicer"   # for forks
#   $env:TOKEN_JUICER_VERSION = "latest"                    # or "v0.2.0"

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Repo = if ($env:TOKEN_JUICER_REPO) { $env:TOKEN_JUICER_REPO } else { "coolcoolcraft/token-juicer" }
$Version = if ($env:TOKEN_JUICER_VERSION) { $env:TOKEN_JUICER_VERSION } else { "latest" }
$InstallDir = Join-Path $env:LOCALAPPDATA "TokenJuicer"

if ($Version -eq "latest") {
    $DownloadUrl = "https://github.com/$Repo/releases/latest/download/TokenJuicer-windows.zip"
} else {
    $DownloadUrl = "https://github.com/$Repo/releases/download/$Version/TokenJuicer-windows.zip"
}

$TmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("token-juicer-" + [System.Guid]::NewGuid().ToString("N"))
$ZipPath = Join-Path $TmpDir "TokenJuicer-windows.zip"
$ExtractDir = Join-Path $TmpDir "extracted"

New-Item -ItemType Directory -Path $TmpDir -Force | Out-Null

try {
    Write-Host "Downloading TokenJuicer ($Version) for Windows..." -ForegroundColor Cyan
    # -UseBasicParsing is required on Windows PowerShell 5.1 but was removed in PowerShell 7+
    $DownloadParams = @{ Uri = $DownloadUrl; OutFile = $ZipPath }
    if ($PSVersionTable.PSVersion.Major -lt 6) { $DownloadParams["UseBasicParsing"] = $true }
    Invoke-WebRequest @DownloadParams

    Write-Host "Extracting TokenJuicer..." -ForegroundColor Cyan
    Expand-Archive -Path $ZipPath -DestinationPath $ExtractDir -Force

    # Stop any running TokenJuicer tray process before overwriting binaries
    Get-Process -Name "TokenJuicer" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 400

    $SourceDir = Join-Path $ExtractDir "TokenJuicer"
    if (-not (Test-Path $SourceDir)) {
        $SourceDir = $ExtractDir
    }

    if (Test-Path $InstallDir) {
        Remove-Item -Path $InstallDir -Recurse -Force
    }
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
    Copy-Item -Path (Join-Path $SourceDir "*") -Destination $InstallDir -Recurse -Force

    # Clear Mark-of-the-Web on extracted executables
    Get-ChildItem -Path $InstallDir -Filter "*.exe" | Unblock-File -ErrorAction SilentlyContinue

    # Add InstallDir to User PATH (idempotent)
    $UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $PathParts = if ($UserPath) { $UserPath -split ";" | Where-Object { $_ -and $_.Trim() -ne "" } } else { @() }
    if (-not ($PathParts | Where-Object { $_.TrimEnd("\") -ieq $InstallDir.TrimEnd("\") })) {
        $NewUserPath = ($PathParts + $InstallDir) -join ";"
        [Environment]::SetEnvironmentVariable("Path", $NewUserPath, "User")
        Write-Host "Added to User PATH: $InstallDir" -ForegroundColor Green
    }
    if (-not (($env:Path -split ";") | Where-Object { $_.TrimEnd("\") -ieq $InstallDir.TrimEnd("\") })) {
        $env:Path = "$InstallDir;$env:Path"
    }

    # Create Start Menu shortcut
    $StartMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
    $TrayExe = Join-Path $InstallDir "TokenJuicer.exe"
    if ((Test-Path $StartMenuDir) -and (Test-Path $TrayExe)) {
        $ShortcutPath = Join-Path $StartMenuDir "TokenJuicer.lnk"
        $WshShell = New-Object -ComObject WScript.Shell
        $Shortcut = $WshShell.CreateShortcut($ShortcutPath)
        $Shortcut.TargetPath = $TrayExe
        $Shortcut.WorkingDirectory = $InstallDir
        $Shortcut.Description = "TokenJuicer System Tray"
        $Shortcut.Save()
        Write-Host "Created Start Menu shortcut: $ShortcutPath" -ForegroundColor Green
    }

    # Pre-install Antigravity sidecar bridge if applicable
    $CliExe = Join-Path $InstallDir "juicer.exe"
    if (Test-Path $CliExe) {
        try {
            & $CliExe sidecar-install 2>$null | Out-Null
        } catch {
            # Ignore if Antigravity is not installed
        }
    }

    # Launch tray app (GUI Subsystem=2 entry point) and verify liveness
    if (Test-Path $TrayExe) {
        $proc = Start-Process -FilePath $TrayExe -WorkingDirectory $InstallDir -PassThru
        Start-Sleep -Milliseconds 1500
        $alive = Get-Process -Id $proc.Id -ErrorAction SilentlyContinue
        if ($alive) {
            Write-Host ""
            Write-Host "TokenJuicer installed and running!" -ForegroundColor Green
        } else {
            Write-Host ""
            Write-Host "WARNING: TokenJuicer.exe exited shortly after launch." -ForegroundColor Yellow
            Write-Host "  Check log: $env:USERPROFILE\.token_juicer\tray.log" -ForegroundColor Yellow
            Write-Host "  Or debug in terminal: juicer tray" -ForegroundColor Yellow
        }
    }

    Write-Host "  Desktop app : $TrayExe (Start Menu: TokenJuicer)"
    Write-Host "  CLI command : juicer (reopen terminal if not recognized immediately)"
    Write-Host "  Web console : http://127.0.0.1:8765"
    Write-Host "  Antigravity : Enable the TokenJuicer bridge once in the Automations panel if needed."
} finally {
    if (Test-Path $TmpDir) {
        Remove-Item -Path $TmpDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
