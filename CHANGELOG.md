# Changelog

所有正式版本的更新说明均维护在此文件中。GitHub Actions 在发布新 tag 时会自动提取对应版本内容写入 GitHub Release。

## v0.4.2

### Fixes / 热修
- **macOS Self-Update PyInstaller `_MEI` Environment Cleanup (修复 macOS 自动更新重启后内置 `juicer` 加载 Python 动态库失败)**：
  - Cleared inherited PyInstaller bootloader variables (`_MEIPASS2`, `_PYI_*`, `PYTHONHOME`, `PYTHONPATH`, `DYLD_*`) and set `PYINSTALLER_RESET_ENVIRONMENT=1` in macOS `apply_update.sh` and `subprocess.Popen` before relaunching `TokenJuicer.app`.
  - Added defensive stripping of stale `_PYI_*` / `_MEIPASS*` / `DYLD_*` variables inside `TJEnrichedEnvironment()` (`TJProbes.m`) so upgrading from older versions (`<= v0.4.1`) works immediately on first relaunch without breaking Check Updates or opening the Web Console.

## v0.4.1

### Fixes & Polish / 修复与体验打磨
- **L2 Autonomous Judge Reliability & Isolation (自主托管 L2 裁判隔离与稳定性加固)**：
  - Isolated both Codex and Antigravity `run_judge_prompt` executions into a clean empty temporary directory (`tempfile.TemporaryDirectory`) and explicitly constrained the judge prompt to evaluate only provided context, preventing judges from inspecting unrelated local repositories.
  - Wired `codex exec --output-schema` + `-o` structured JSON output (with strict JSON Schema and legacy fallback), increased default judge timeout from 30s to 60s, added 1 automatic retry on transient failure, and stopped poisoning `last_judged_turn_hash` when a judge call fails so clicking Resume immediately re-evaluates.
- **macOS Dashboard Launch, Single-Tab Focus & WAL Read Fix (macOS 菜单栏打开控制台与数据库读取修复)**：
  - Replaced the fixed 1.2s wait with an up-to-12s HTTP readiness poll before opening `http://127.0.0.1:8765`, eliminating `ERR_CONNECTION_REFUSED` on cold start after upgrades.
  - Added click debounce (`isOpeningWeb`), existing browser tab reuse & window unminimize/raise (Chrome / Safari / Arc / Edge / Brave / Vivaldi), and `NSAppleEventsUsageDescription` in `macos/Info.plist`.
  - Fixed `TJLoadActiveWatches` opening WAL-mode `juicer.db` with `SQLITE_OPEN_READONLY` failing when `juicer web` is not running.
- **Cleaner Quota Card Copy Across All Surfaces (三端额度卡片文案精简)**：
  - Hid internal probe source pills (`RPC` / `Local` / `本地探针`) from macOS Menu Bar, Windows Tray, and Web Console cards.
  - Replaced `未开窗` / `Idle` with clearer `满额` / `未使用` (`Full` / `Unused`) labels.

## v0.4.0

### Highlights / 新增与优化
- **Complete SSH Autonomous Supervision Loop (补齐 SSH 远程会话持续自主托管闭环)**：
  - Added remote transcript inspection (`fetch_remote_antigravity_transcript_details`) and remote Sidecar metadata queries (`get_metadata_via_remote_sidecar`) for Antigravity SSH sessions, resolving the `OBSERVING` stall in autonomous mode.
  - Enabled remote `verify_cmd` execution (with SSH exit-255 transport-error protection) and remote `git diff --stat` in `supervisor.py` for both Codex and Antigravity SSH watches.
  - Added `last_user_at` extraction for local and SSH Antigravity sessions so human takeover (`human_takeover`) auto-pauses autonomous supervision reliably.
- **Zero-Friction Overnight UX (零踩坑过夜体验升级)**：
  - **Auto Keep-Awake While Watching**：Added `auto_keep_awake_while_watching` (default `true`) synced across Web Console, macOS Menu Bar, and Windows Tray—automatically inhibits system sleep while watches are active and releases once finished.
  - **Inline Lightweight Judge Setup**：Switching to Autonomous mode now surfaces an inline recommended lightweight judge model picker right inside the form (auto-saving on submit if unconfigured).
  - **Plain-Language Pool Status Badges**：Replaced internal scheduler enums on Web quota cards with intuitive bilingual resume-readiness badges and friendly probe source labels.
- **1-Click Quick Watch, Overnight Summary & Sidecar Step Guide (1 击托管 + 早安战报 + 续跑桥步进引导)**：
  - Added **1-Click Quick Watch** (`POST /api/watches/quick-add`, `juicer watch-quick --json`) directly in macOS Menu Bar and Windows Tray to watch the latest active session in one click.
  - Added **Overnight Summary Card** (`GET /api/overnight-summary`) on the Web Console summarizing recent automated rounds, completed sessions, token consumption, and equivalent API value.
  - Added inline **Antigravity Sidecar Step Guide** when selecting a local or SSH Antigravity session whose bridge is not yet running.

### Engineering & Architecture / 架构与稳定性加固
- **SQLite Concurrency Safety**：Added `threading.RLock` and `PRAGMA busy_timeout=5000` across `JuicerDB` operations to eliminate concurrent write races between FastAPI request threads and background watcher loops.
- **Dynamic Multi-Provider Foundation & macOS Probe Convergence**：Derived visible pools, tray metadata, and provider billing dynamically from `ProviderRegistry`; added `juicer status --probe --json` consumed by macOS `TokenJuicerBar` (and fixed `observing` / `needs_attention` watch queries).
- **Modular Static Web & Tray UI**：Split `index.html` into zero-build `index.html` + `styles.css` + `i18n.js` + `app.js` served via `/static`, and extracted `tray_theme.py` from `tray_popover.py`.

## v0.3.1

### Fixes / 修复与优化
- **Complete English Localization (补齐英文界面残留中文)**：
  - Localized all 13 scheduler pool evaluation reason strings (`scheduler.py`) and pool display titles (`Codex 5h×7d Pool (OpenAI)` / `Antigravity ... Pool (Google)`) across backend API and Web Console.
  - Localized remaining Web API validation error messages (`web/server.py`).
- **macOS & Cross-Platform Update Check Hardening (检查更新可靠性加固)**：
  - Increased `check_for_updates` per-attempt timeout from 5s to 10s and added system `curl` as a 4th fallback (native macOS Keychain TLS & SOCKS5/PAC proxy support).
  - Logged check-update failures (including `stderr` and error details from `TokenJuicerBar`) to `~/.token_juicer/update.log` for diagnostics.

## v0.3.0

### Highlights / 新增与优化
- **Full English & Chinese Bilingual UI (中英文双语界面与实时切换)**:
  - Unified language preference (`language = "auto" | "zh" | "en"`) in `~/.token_juicer/config.toml` (defaults to `auto`, following OS locale).
  - **Web Console**: Added `🌐 EN / 中文` quick toggle in the header, `Auto / 简体中文 / English` selector in Settings, and `GET/PATCH /api/settings/language` API.
  - **macOS Native Menu Bar**: Added live language switcher in the popover synced with `config.toml`; localized all cards, banners, notifications, and update dialogs.
  - **Windows System Tray & Fluent Dark Popover**: Added `Auto / 中文 / EN` segmented switcher; localized tray menu, tooltips, cards, and countdowns.
- **English Root Documentation**: Rewrote root `README.md` in English with a top language switcher (`English | 简体中文`) and moved the Chinese documentation to `README.zh-CN.md`.

## v0.2.12

### 新增与优化
- **Token 统计与价格折算对齐主流开源项目（`ccusage` / `tokscale` / `tokenmeter`）**：
  - 优先拉取 LiteLLM 官方 `model_prices_and_context_window.json` 价格库并在 `~/.token_juicer/litellm_pricing_cache.json` 缓存 24 小时，离线或超时时静默回退到本地缓存与内置价目表；模型匹配顺序与 `ccusage` 一致（支持厂商前缀、`-low/-medium/-high/-thinking` 后缀归一化及最长边界前缀匹配）。
  - 新增单轮 `>200K` 上下文分段阶梯计价，逐轮独立结算，避免多轮短对话累计误判为高阶梯价。
  - 加固 Codex 与 Antigravity 边界统计：Codex 分叉/子会话首条事件优先使用 `last_token_usage` 防止父会话历史重复计费，缺失模型回退 `gpt-5`；防御性截断越界的 `cached_input_tokens` 与 `cache_write_tokens`；`reasoning_output_tokens` 单独展示不重复计费。
  - Web 控制台回本卡片底部新增参考定价来源提示（LiteLLM 价格库 / 离线内置价目表）。
- **Windows 一键安装升级为 `curl` 落地执行 + `SHA256` 校验**：
  - `scripts/install.ps1` 优先使用 Windows 10/11 内置 `curl.exe` 下载安装包，新增 `SHA256SUMS.txt` 校验，并在覆盖安装前同时停止旧版托盘与 `juicer.exe web` 进程。
  - `README.md` 更新 Windows 推荐安装命令为 `curl`（CMD）与 `curl.exe`（PowerShell）落地后 `-ExecutionPolicy Bypass` 执行，避免 `irm | iex` 触发安全策略拦截或 `.ps1` 执行策略报错。

## v0.2.11

### 修复与优化
- **macOS 菜单栏面板防重影**：将 macOS 菜单栏卡片中的探针来源标签统一映射为简短中文（如 `本地探针`、`RPC`、`本地估算`），并补齐副标题到探针标签的 Auto Layout 边界约束与抗压缩优先级，彻底解决 `Antigravity Claude/GPT` 卡片文字与标签重叠的问题。
- **升级/重装自动清理旧版 Web 进程**：`scripts/install.sh` 与 macOS 自更新脚本统一清理所有旧版 `juicer web` 进程，避免升级后 8765 端口仍被旧版本占用导致打开 Web 控制台看到旧页面。

## v0.2.10

### 修复与优化
- **macOS GUI 环境下检查更新 SSL 证书修复**：PyInstaller 打包内置 `certifi` 根证书数据，自更新模块所有 HTTPS 请求统一加载 `certifi` / macOS 系统 `/etc/ssl/cert.pem` 证书链，彻底解决菜单栏点击「更新」时偶发报 `CERTIFICATE_VERIFY_FAILED` 导致检查更新失败的问题。
- **macOS App Translocation 沙箱与更新日志加固**：自动识别并绕过只读 `/AppTranslocation/` 沙箱路径，确保自更新始终精确替换 `/Applications/TokenJuicer.app`，同时将 macOS 自更新过程完整写入 `~/.token_juicer/update.log`。
- **macOS 打包版本号与一键安装优化**：构建 `.app` 时自动将真实版本号写入 `Info.plist` 并规范签发内置 `juicer`；`scripts/install.sh` 新增 `SHA256SUMS.txt` 自动校验与旧版 Web 进程清理，配合一行命令安装实现零隔离弹窗开箱即用。

## v0.2.9

### 新增与优化
- **窗口联动 Token 消耗统计**：基于本地 Codex 与 Antigravity 会话日志按字节偏移量增量解析并缓存入库，自动对齐每个额度池的 **5h 窗口** 与 **7d 周限**，在 Web 控制台额度卡片内直接查看总 Token、缓存命中率、Top 模型消耗分布及离线 API 参考估值。
- **自定义订阅周期与回本进度**：在 Web 控制台「⚙️ 设置」中新增按厂商选填的 **月费 (USD)** 与 **每月续费日 (1–31)**（短月与闰年 2 月自动对齐月末，未填时默认按近 30 天滚动），按厂商汇总回本倍数与进度（Antigravity 双池自动合并计算 Google 订阅回本），不写死任何套餐名或价格。
- **Windows 托盘浮窗消耗摘要**：在 Windows 托盘浮窗的额度池卡片底部新增一行紧凑消耗与回本摘要（无数据时自动隐藏）。

### 修复
- **Windows 自动更新脚本编码根因修复**：将自更新生成的 `apply_update.ps1` 改为 **UTF-8 with BOM (`utf-8-sig`)** 写出，并将脚本内日志文案改为纯 ASCII，彻底解决 Windows PowerShell 5.1 按 GBK 解码无 BOM 脚本导致的中文引号语法错误；同时在脚本早期异常退出时将报错尾部同步镜像至 `tray.log`，便于排查。

## v0.2.8

### 新增与优化
- **按额度池自定义显示**：可在 Web 控制台「⚙️ 设置」中自由勾选要展示的额度池（Codex / Antigravity Gemini / Antigravity Claude/GPT），保存后自动同步到 macOS 菜单栏与 Windows 系统托盘，只看你真正用到的服务。
- **Windows 全新橘黄色图标与 Fluent Dark 面板**：重绘了高分辨率橘黄色托盘与应用图标，全面升级 Windows 悬浮面板视觉为圆角卡片、暖橘高亮与清晰的中文状态标签。
- **去除套餐名称写死**：全端界面统一使用厂商标识（OpenAI / Google），不再绑定具体订阅档位名称，已有本地数据库启动时自动平滑更新。
- **界面与文档精简**：移除 Web 控制台冗余的扩展沙箱区块，更新 README 使用场景说明与 `SHA256SUMS.txt` 校验指引。

## v0.2.7

### 修复
- **Windows 自更新重启稳定性**：在替换安装包并重启新版 `TokenJuicer.exe` 前重置 `PYINSTALLER_RESET_ENVIRONMENT=1`，避免新进程继承旧 `_MEI` 临时目录导致加载 DLL 报错退出，并增加重启后进程存活与本地服务就绪校验。
