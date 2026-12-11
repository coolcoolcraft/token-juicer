**English** | [简体中文](README.zh-CN.md)

# TokenJuicer

**Track remaining quotas across your AI subscriptions — and when a session hits a rate limit, automatically resume the exact original conversation as soon as quota recovers, even overnight while your screen is locked.**

Natively supports **Codex (OpenAI)** and **Antigravity (Google)** on both **macOS (native menu bar)** and **Windows (system tray)**, including local and SSH remote sessions, customizable quota pools, token cost / subscription payback tracking, and live **English / Chinese** switching — built on an extensible plugin architecture for more AI tools.

> **Typical workflow**: You start a long coding task in Codex or Antigravity at night, and it pauses mid-way on a 5-hour rate limit. Click **Add to Auto-Resume** in TokenJuicer, toggle **Keep Awake**, and lock your screen. Hours later, the moment quota resets, TokenJuicer delivers the continuation prompt straight back into the **original session** so your work is ready by morning.

## Screenshots

**macOS Menu Bar Popover** — 5h / 7d remaining levels, reset countdowns, token payback, and active watches at a glance:

![macOS Menu Bar Popover](docs/assets/menubar.png)

**Web Dashboard** — Pick an interrupted session on the left, configure one-shot or autonomous resume, and monitor live progress on the right:

![Web Dashboard](docs/assets/dashboard.png)

## Key Features

### 1. Automatic Resume in the Original Session (Works While Screen-Locked)

Select any rate-limited **local or remote SSH session** and set your trigger thresholds (e.g., 5h remaining ≥ 15% with 7d weekly headroom). Once quota recovers, TokenJuicer sends your continuation prompt directly back into the exact original thread — with session identity verification so nothing is sent to the wrong chat.

No window focus hacks, no mouse/keyboard simulation — TokenJuicer uses the official desktop client channels directly, so it runs reliably while your display is locked or asleep.

### 2. Autonomous Multi-Round Supervision Until Done

Need more than a single "continue"? Switch to **Autonomous Supervision** mode:

- Automatically extracts a **Goal Checklist** from your conversation and tracks item-by-item progress.
- Evaluates each completed turn to decide whether the task is finished or needs another step, generating the next prompt automatically.
- Supports objective verification commands (such as `uv run pytest -q`) — if tests fail, it instructs the session to diagnose and fix the failure.
- Automatically pauses and notifies you whenever human approval is needed or consecutive rounds make no real progress.
- Yields immediately if you return and reply in the original conversation yourself.
- Strictly enforces single-pool isolation (never burns quota from another pool) and your configured max resume cap.

Prefer a simple one-shot nudge? Keep the default **One-Shot Resume** mode.

### 3. Multi-Pool Quota Levels & Token Payback Accounting

Reads live quota levels and reset countdowns directly from native local channels — no tab switching or manual commands:

- **Codex (OpenAI)**: 5-hour window + 7-day weekly limit
- **Antigravity · Gemini (Google)**: 5-hour window + 7-day weekly limit
- **Antigravity · Claude / GPT (Google)**: 5-hour window + 7-day weekly limit

Choose which pools to display in **⚙️ Settings** (at least 1 pool enabled); changes sync automatically to both the macOS menu bar and Windows system tray. When weekly quota is tight or exhausted, TokenJuicer automatically holds off background resumes to preserve headroom for interactive use. Built-in local token accounting also estimates equivalent public API value against your subscription fee.

### 4. Background Polling, Desktop Alerts, Overnight Mode & Bilingual UI

- **Background polling**: Keep the macOS menu bar or Windows tray running to automatically check quotas, trigger resumes, and send desktop notifications on completion, failure, or re-throttling.
- **Keep Awake (Overnight Mode)**: Lets your display lock and sleep normally while preventing full system sleep so scheduled checks and SSH sessions stay alive overnight.
- **English / Chinese UI**: Follows your OS language by default (`Auto`) or switches live between **English** and **中文** from the menu bar, tray popover, or Web console.
- **Built-in one-click updater**: Check for new GitHub Releases and self-update with automatic `SHA256` verification and restart.

## Quick Install

### Prerequisites

- **macOS 13+** or **Windows 10 / 11**
- At least one supported client installed and signed in locally: **ChatGPT / Codex Desktop** (or `codex` CLI), or **Antigravity**

> **Package Verification**: Every [GitHub Release](https://github.com/coolcoolcraft/token-juicer/releases/latest) includes a `SHA256SUMS.txt` checksum manifest, and the built-in updater verifies `SHA256` before replacing binaries. If you prefer manual installation, download the archive from Releases and verify against `SHA256SUMS.txt`.

### macOS

**Recommended one-line install** (downloads and verifies `SHA256`, installs to `/Applications/TokenJuicer.app`, strips macOS quarantine attributes so Gatekeeper won't block it, and links `~/.local/bin/juicer`):

```bash
curl -fsSL https://raw.githubusercontent.com/coolcoolcraft/token-juicer/main/scripts/install.sh | bash
```

- If you manually download `TokenJuicer-macos.zip` from a browser and drag it into `/Applications`, run `xattr -dr com.apple.quarantine /Applications/TokenJuicer.app` once before opening (the open-source build is not Apple-notarized).
- If `juicer: command not found` appears in your shell, add `~/.local/bin` to your `PATH`.
- For **Antigravity** auto-resume: the installer deploys the local bridge automatically; enable **TokenJuicer Resume Bridge** once in Antigravity's left **Automations** panel.

### Windows

**Recommended one-line install** (uses built-in Windows 10/11 `curl`, downloads and verifies `SHA256`, and avoids `irm | iex` security policy blocks; no Python, uv, or Git required):

**CMD (Command Prompt):**

```cmd
curl -fsSL https://raw.githubusercontent.com/coolcoolcraft/token-juicer/main/scripts/install.ps1 -o "%TEMP%\tj-install.ps1" && powershell -NoProfile -ExecutionPolicy Bypass -File "%TEMP%\tj-install.ps1"
```

**PowerShell (use `curl.exe`):**

```powershell
curl.exe -fsSL https://raw.githubusercontent.com/coolcoolcraft/token-juicer/main/scripts/install.ps1 -o "$env:TEMP\tj-install.ps1"; powershell -NoProfile -ExecutionPolicy Bypass -File "$env:TEMP\tj-install.ps1"
```

The script downloads and verifies `TokenJuicer-windows.zip`, stops any older tray/web process, extracts to `%LOCALAPPDATA%\TokenJuicer`, adds `juicer.exe` to your user `PATH`, creates a Start Menu shortcut, deploys the resume bridge, and launches the system tray. Reopen your terminal to use `juicer`.

Alternatively, download [TokenJuicer-windows.zip](https://github.com/coolcoolcraft/token-juicer/releases/latest/download/TokenJuicer-windows.zip), extract it, and run `TokenJuicer.exe`.

> Because the open-source build is unsigned, if Windows SmartScreen prompts on first launch, click **More info → Run anyway**.

## Everyday Usage

### Checking Status

Three ways to monitor your quotas:

- **macOS Menu Bar / Windows Tray**: Live remaining percentages, reset countdowns, token payback, and active watches.
- **Web Dashboard**: Click **Dashboard** in the menu bar / tray to open `http://127.0.0.1:8765` for quota cards, session lists, and the resume queue.
- **CLI**: Run `juicer status` for quota status or `juicer sessions` to list local and SSH remote sessions.

### Three Steps to Auto-Resume

1. Open the **Web Dashboard** and pick your interrupted session on the left (filterable by Local / SSH).
2. Choose **One-Shot Resume** or **Autonomous Supervision** (in Autonomous mode, edit the extracted Goal Checklist, add an optional verification command, and configure a judge model under **⚙️ Settings**).
3. Click **Add to Auto-Resume** and keep the menu bar / tray running (enable **Keep Awake** for overnight runs).

From the dashboard you can edit, pause, trigger immediately, mark done, or deploy the Antigravity bridge locally or over SSH at any time.

### CLI Reference (Optional)

```bash
juicer doctor                       # Check environment, probes, and execution channels
juicer probe                        # Sync latest quota levels across all pools
juicer status                       # Show current quota levels and decision status
juicer sessions                     # List local and SSH remote sessions
juicer watches                      # List auto-resume watches
juicer watch-add                    # Add an auto-resume watch from the terminal
juicer check-update                 # Check GitHub Releases for a newer version
juicer update                       # Download, verify SHA256, and self-update
juicer sidecar-install              # Install Antigravity bridge (add --ssh <host> for remote)
```

## Privacy & Security

- **100% Local**: No cloud accounts, no relay servers. All state stays on your machine under `~/.token_juicer`.
- **Loopback Only**: The Web dashboard binds strictly to `127.0.0.1` and never exposes ports to LAN or the internet.
- **Zero Credential Harvesting**: Reuses your local official client channels without reading, storing, or uploading passwords or browser cookies.

## License

Released under the [MIT License](LICENSE).
