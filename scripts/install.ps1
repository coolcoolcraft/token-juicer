# TokenJuicer Windows Installer (zero Python/uv/Git prerequisites)
# Recommended (CMD):
#   curl -fsSL https://raw.githubusercontent.com/coolcoolcraft/token-juicer/main/scripts/install.ps1 -o "%TEMP%\tj-install.ps1" && powershell -NoProfile -ExecutionPolicy Bypass -File "%TEMP%\tj-install.ps1"
# Recommended (PowerShell):
#   curl.exe -fsSL https://raw.githubusercontent.com/coolcoolcraft/token-juicer/main/scripts/install.ps1 -o "$env:TEMP\tj-install.ps1"; powershell -NoProfile -ExecutionPolicy Bypass -File "$env:TEMP\tj-install.ps1"
# Optional env overrides:
#   $env:TOKEN_JUICER_REPO = "coolcoolcraft/token-juicer"   # for forks
#   $env:TOKEN_JUICER_VERSION = "latest"                    # or "v0.2.11"

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Repo = if ($env:TOKEN_JUICER_REPO) { $env:TOKEN_JUICER_REPO } else { "coolcoolcraft/token-juicer" }
$Version = if ($env:TOKEN_JUICER_VERSION) { $env:TOKEN_JUICER_VERSION } else { "latest" }
$InstallDir = Join-Path $env:LOCALAPPDATA "TokenJuicer"

if ($Version -eq "latest") {
    $DownloadUrl = "https://github.com/$Repo/releases/latest/download/TokenJuicer-windows.zip"
    $SumsUrl = "https://github.com/$Repo/releases/latest/download/SHA256SUMS.txt"
} else {
    $DownloadUrl = "https://github.com/$Repo/releases/download/$Version/TokenJuicer-windows.zip"
    $SumsUrl = "https://github.com/$Repo/releases/download/$Version/SHA256SUMS.txt"
}

$TmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("token-juicer-" + [System.Guid]::NewGuid().ToString("N"))
$ZipPath = Join-Path $TmpDir "TokenJuicer-windows.zip"
$SumsPath = Join-Path $TmpDir "SHA256SUMS.txt"
$ExtractDir = Join-Path $TmpDir "extracted"

New-Item -ItemType Directory -Path $TmpDir -Force | Out-Null

function Invoke-DownloadFile {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [Parameter(Mandatory = $true)][string]$OutFile,
        [switch]$Silent
    )
    $curlCmd = Get-Command "curl.exe" -ErrorAction SilentlyContinue
    if ($curlCmd) {
        $curlArgs = if ($Silent) { @("-fsSL", $Url, "-o", $OutFile) } else { @("-fL", "--progress-bar", $Url, "-o", $OutFile) }
        & $curlCmd.Source @curlArgs
        if ($LASTEXITCODE -ne 0) {
            throw "curl.exe failed with exit code $LASTEXITCODE while downloading $Url"
        }
        return
    }
    # Fallback to Invoke-WebRequest (-UseBasicParsing required on PS 5.1, removed in PS 7+)
    $DownloadParams = @{ Uri = $Url; OutFile = $OutFile }
    if ($PSVersionTable.PSVersion.Major -lt 6) { $DownloadParams["UseBasicParsing"] = $true }
    Invoke-WebRequest @DownloadParams
}

try {
    Write-Host "Downloading TokenJuicer ($Version) for Windows..." -ForegroundColor Cyan
    Invoke-DownloadFile -Url $DownloadUrl -OutFile $ZipPath

    # Best-effort SHA256 verification against official SHA256SUMS.txt
    try {
        Invoke-DownloadFile -Url $SumsUrl -OutFile $SumsPath -Silent
        if (Test-Path $SumsPath) {
            $ExpectedSha = $null
            foreach ($line in (Get-Content -Path $SumsPath)) {
                if ($line -match '^\s*([0-9a-fA-F]{64})\s+\*?.*TokenJuicer-windows\.zip\s*$') {
                    $ExpectedSha = $Matches[1].ToLowerInvariant()
                    break
                }
            }
            if ($ExpectedSha) {
                $ActualSha = (Get-FileHash -Path $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
                if ($ActualSha -ne $ExpectedSha) {
                    throw "SHA256 mismatch! Expected $ExpectedSha, got $ActualSha"
                }
                Write-Host "SHA256 verified." -ForegroundColor Green
            }
        }
    } catch {
        if ($_.Exception.Message -like "SHA256 mismatch*") {
            throw
        }
        Write-Host "Note: skipped SHA256 verification ($($_.Exception.Message))" -ForegroundColor Yellow
    }

    Write-Host "Extracting TokenJuicer..." -ForegroundColor Cyan
    Expand-Archive -Path $ZipPath -DestinationPath $ExtractDir -Force

    # Stop any running TokenJuicer tray or stale juicer web processes before overwriting binaries
    Get-Process -Name "TokenJuicer" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    try {
        Get-CimInstance Win32_Process -Filter "Name='juicer.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -match '\bweb\b' } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    } catch {
        # Ignore CIM query failures on restricted environments
    }
    Start-Sleep -Milliseconds 500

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
