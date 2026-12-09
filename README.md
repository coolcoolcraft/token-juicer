# 🍹 TokenJuicer（Token 榨汁机）

面向 **ChatGPT Plus × Google AI Pro** 双订阅的本地算力调度器、**锁屏可用原会话自动续跑编排器（本地 + SSH）**、Git Worktree 安全沙箱与 macOS 原生菜单栏应用。

GitHub 仓库：https://github.com/coolcoolcraft/token-juicer · 项目路径：`~/project/token-juicer` · 详细交接与架构文档：[docs/HANDOFF.md](docs/HANDOFF.md)

## 一、核心能力与技术亮点

### 1. 锁屏直连原会话续跑（本地 + 远程 SSH）
专为 **MacBook 放在公司工位、夜间锁屏过夜** 场景设计：抛弃锁屏后会失效的 GUI / Accessibility 模拟点击，直接走双端官方原生协议，把续跑消息精确发回桌面端**原会话**并严格校验 `session_id`：
- **Codex 锁屏通道**：通过 `codex queue --thread <UUID> --message <prompt> --resume` 压入桌面端队列，并轮询 `~/.codex/queue_1.sqlite` 确认桌面端已消费；桌面端未运行时自动降级为 `codex exec resume`。
- **Antigravity 锁屏通道（官方 Sidecar 桥）**：内置零依赖 Sidecar（`token-juicer`），在 Antigravity 托管环境内调用官方 `agentapi send-message --as-user <cid> <prompt>` 直达原会话。
- **远程 SSH 会话统一管理**：自动从 `~/.codex/.codex-global-state.sqlite` 与 Antigravity `app_storage.json` 发现 SSH 主机，支持在统一列表中选择远端会话并跨机触发原会话续跑。

### 2. “双订三池”与两级水位探针
- **`codex_5h`（OpenAI 5h×7d 池 · ChatGPT Plus）**：优先自动探测 `ChatGPT.app` / `Codex.app` 内置 `codex` 二进制（直接复用 `~/.codex/auth.json`），兼容独立 `codex` CLI。
- **`antigravity_gemini`（Google AI Pro · Gemini Models 5h×7d 池）**：默认 `gemini-4-carbon-medium`，周消耗偏快时自动降档 `gemini-4-carbon-low`。
- **`antigravity_3p`（Google AI Pro · Claude & GPT 5h×7d 池）**：同订阅下独立计费的第三方模型组，默认 `claude-sonnet-5-5-medium`，周消耗偏快时自动降档 `claude-sonnet-5-5-low`。
- **L1/L2 水位感知 + 周耗尽钳位**：L1 直接调用 `codex app-server`（JSON-RPC `account/rateLimits/read`）与 `agy usage --json`；7 天周上限归零时强制将 5h 可用度钳位为 `0%`。三池严格隔离，绝不跨池路由。

## 二、快速安装（零 Python / uv 依赖）

推送版本 tag（如 `v0.2.0`）后，GitHub Actions 会自动构建并发布双端独立包 `TokenJuicer-macos.zip` 与 `TokenJuicer-windows.zip` 到 [GitHub Releases](https://github.com/coolcoolcraft/token-juicer/releases)：

- **macOS（一行命令安装 `/Applications/TokenJuicer.app` + 全局 `juicer` CLI，无 Gatekeeper 弹窗）**：
  ```bash
  curl -fsSL https://raw.githubusercontent.com/coolcoolcraft/token-juicer/main/scripts/install.sh | bash
  ```
- **Windows（下载 Release 预编译包 `TokenJuicer-windows.zip`，解压后直接运行 `TokenJuicer.exe`）**：
  ```powershell
  $d="$env:LOCALAPPDATA\Programs\TokenJuicer"; mkdir -Force $d | Out-Null; curl.exe -fL "https://github.com/coolcoolcraft/token-juicer/releases/latest/download/TokenJuicer-windows.zip" -o "$env:TEMP\tj.zip"; Expand-Archive -Force "$env:TEMP\tj.zip" "$env:TEMP\tj"; Move-Item -Force "$env:TEMP\tj\TokenJuicer\*" $d; Start-Process "$d\TokenJuicer.exe"
  ```

### 开发者本地源码运行

```bash
cd ~/project/token-juicer
uv sync --python 3.12

# 1. 环境、Sidecar 与通道体检
uv run juicer doctor

# 2. 安装 Antigravity 原生续跑桥 Sidecar（本地 / 远程 SSH）
uv run juicer sidecar-install
# uv run juicer sidecar-install --ssh <your-ssh-host>

# 3. 同步真实 5h/7d 水位并查看本地/SSH 会话
uv run juicer probe
uv run juicer status
uv run juicer sessions

# 4. 启动本地控制台（仅绑定 127.0.0.1:8765）
uv run juicer web
```

## 三、桌面端入口（macOS & Windows）

### macOS 原生菜单栏 App（`TokenJuicer.app`）
使用原生 Objective-C / AppKit 编译（零 Xcode 工程依赖），实时展示三池 5h/7d 剩余百分比、重置倒计时与 Watch 续跑状态，并内置 **`过夜值守（防休眠·照常锁屏）`** 开关（`caffeinate -i -s`）：

```bash
# 编译并直接启动顶部状态栏 App
./macos/build_app.sh --open

# 编译并安装到 /Applications/TokenJuicer.app 后启动
./macos/build_app.sh --install --open
```

### Windows 轻量系统托盘（`juicer tray`）
零编译工具链依赖，内置 `127.0.0.1:8765` Web 控制台、实时三池水位菜单与 **`过夜值守`**（`SetThreadExecutionState`）：

```powershell
# 一键安装依赖、注册定时任务、配置无黑框开机自启并立即启动托盘
.\windows\install.ps1 -RegisterTask -StartupTray -StartNow

# 或手动启动托盘
uv sync --python 3.12 --extra tray
uv run juicer tray
```

## 四、测试验证

```bash
uv run pytest -q
```
