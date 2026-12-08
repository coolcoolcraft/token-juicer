# 🍹 TokenJuicer（Token 榨汁机）

面向 **ChatGPT Plus × Google AI Pro** 双订阅的本地算力调度器、原生水位探针、Git Worktree 安全沙箱与早安收菜台。

项目路径：`~/project/token-juicer`

## 一、“双订三池”与两级水位探针

- **`codex_5h`（OpenAI 5h×7d 池 · ChatGPT Plus）**：优先自动探测 `ChatGPT.app` / `Codex.app` 桌面端内置的 `codex` 二进制（零额外安装，直接复用 `~/.codex/auth.json`），也兼容独立 `codex` CLI。
- **`antigravity_gemini`（Google AI Pro · Gemini Models 5h×7d 池）**：通过 `agy` CLI（或本机 Antigravity `ConversationService`）独立执行，默认 `gemini-4-carbon-medium`，周消耗偏快时自动降档 `gemini-4-carbon-low`。
- **`antigravity_3p`（Google AI Pro · Claude & GPT 5h×7d 池）**：同一 Google AI Pro 订阅下独立计费的第三方模型组，默认 `claude-sonnet-5-5-medium`，周消耗偏快时自动降档 `claude-sonnet-5-5-low`。

**水位感知两级降级链（零第三方包装、零浏览器 Cookie 入侵）**：
1. **L1（原生本地 RPC/CLI）**：直接调用桌面端/CLI `codex app-server`（JSON-RPC `initialize` + `account/rateLimits/read`）与 `agy usage --json`，一次同步全部三池精准 5h/7d 水位。
2. **L2（本地兜底）**：SQLite 本地账本估算 + 被动限流重置时间戳自校准。
3. **周耗尽钳位（Exhaustion Clamping）**：当 7 天周上限归零时，强制将 5h 槽位有效可用度钳位为 `0%`，防止误判空转。

## 二、快速开始

只要本机已登录 **ChatGPT 桌面端** 与 **Antigravity CLI (`agy`)**，运行：

```bash
cd ~/project/token-juicer
uv sync --python 3.12

# 1. 环境与通道体检
uv run juicer doctor

# 2. 同步真实 5h/7d 水位并查看状态
uv run juicer probe
uv run juicer status

# 3. 投喂演练任务并运行一次调度
uv run juicer add --recipe knowledge_refinery --title "架构总结" --prompt "提炼核心调度策略"
uv run juicer tick --dry-run
uv run juicer report

# 4. 启动本地水箱仪表盘与早安收菜台（仅绑定 127.0.0.1）
uv run juicer web --dry-run
```

安装 Antigravity CLI（如需通过 `agy` 同步双池水位与执行）：
```bash
brew install --cask antigravity-cli
```

## 三、macOS 顶部状态栏 App（CodexBar 风格）

内置原生 SwiftUI 顶部状态栏应用（`TokenJuicer.app`），实时展示 `codex_5h`、`antigravity_gemini`、`antigravity_3p` 三池的 5h/7d 剩余百分比与重置倒计时，支持状态栏样式切换、定时刷新、登录自启以及一键打开 Web 仪表盘 / 触发 Tick：

```bash
# 编译并直接启动顶部状态栏 App
./macos/build_app.sh --open

# 编译并安装到 /Applications/TokenJuicer.app 后启动
./macos/build_app.sh --install --open
```
