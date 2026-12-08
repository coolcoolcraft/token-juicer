param(
    [switch]$RegisterTask,
    [switch]$StartupTray,
    [switch]$StartNow
)

$ErrorActionPreference = "Stop"

$RootDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Write-Host "🍹 Installing TokenJuicer (Windows) in $RootDir ..." -ForegroundColor Cyan

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Error "未检测到 uv，请先安装：powershell -ExecutionPolicy ByPass -c `"irm https://astral.sh/uv/install.ps1 | iex`""
}

Push-Location $RootDir
try {
    uv sync --python 3.12 --extra tray
    uv run juicer doctor

    if ($RegisterTask) {
        Write-Host "⏱️ Generating Windows Task Scheduler XML..." -ForegroundColor Cyan
        uv run juicer service-config --platform win32 --write
        $xmlPath = Join-Path $env:USERPROFILE ".token_juicer\tokenjuicer-task.xml"
        schtasks /Create /TN "TokenJuicerAgent" /XML "$xmlPath" /F | Out-Null
        Write-Host "✅ Registered scheduled task: TokenJuicerAgent" -ForegroundColor Green
    }

    if ($StartupTray) {
        $startupDir = [Environment]::GetFolderPath("Startup")
        $lnkPath = Join-Path $startupDir "TokenJuicer.lnk"
        $vbsPath = Join-Path $RootDir "windows\start_tray.vbs"
        $shell = New-Object -ComObject WScript.Shell
        $shortcut = $shell.CreateShortcut($lnkPath)
        $shortcut.TargetPath = "wscript.exe"
        $shortcut.Arguments = "`"$vbsPath`""
        $shortcut.WorkingDirectory = $RootDir
        $shortcut.Description = "TokenJuicer System Tray"
        $shortcut.Save()
        Write-Host "✅ Added silent logon startup shortcut: $lnkPath" -ForegroundColor Green
    }

    if ($StartNow) {
        $vbsPath = Join-Path $RootDir "windows\start_tray.vbs"
        Start-Process wscript.exe -ArgumentList "`"$vbsPath`"" -WorkingDirectory $RootDir
        Write-Host "🚀 Launched TokenJuicer tray app in background." -ForegroundColor Green
    }
} finally {
    Pop-Location
}
