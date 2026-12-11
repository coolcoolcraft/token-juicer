[English](README.md) | **简体中文**

# TokenJuicer（Token 榨汁机）

**盯住主流 AI 订阅的剩余额度；额度用完、会话断了之后，等额度恢复自动把提示词发回原会话继续跑，锁屏过夜也不用回来点。**

现已原生支持 **Codex (OpenAI)** 与 **Antigravity (Google)**（macOS 菜单栏 & Windows 系统托盘，支持本地与 SSH 远程会话、支持按额度池自定义显示、支持中英文界面切换），并基于插件架构持续适配更多 AI 产品。

> **典型场景**：晚上让 Codex 或 Antigravity 跑一个长任务，跑到一半触发 5 小时限流停住了。在 TokenJuicer 里点一下「加入续跑托管」、顺手打开「过夜值守」就可以锁屏睡觉；几小时后额度一恢复，它会自动把续跑指令发回**原来的会话**接着干活，第二天醒来直接看结果。

## 界面预览

**macOS 菜单栏状态面板**（一眼看清 5h / 7d 剩余水位、重置倒计时与托管状态）

![macOS 菜单栏状态面板](docs/assets/menubar.png)

**Web 控制台**（核心流程：左侧选中中断的会话 → 设置单次断点续跑或持续自主托管 → 右侧实时跟踪进度）

![Web 控制台](docs/assets/dashboard.png)

## 它能做什么

### 1. 额度用完自动续跑原会话（锁屏也可靠）

选中一条因限流中断的**本地或远程 SSH 会话**，设定触发条件（如 5h 剩余 ≥ 15% 且 7d 周额度有余量）。到点恢复后，即使屏幕已锁、显示器已休眠，提示词也会精确投递回原来的会话继续执行，并校验会话身份防止发错。

全程不依赖窗口焦点、不模拟鼠标键盘——直接复用各服务官方桌面端通道，因此锁屏过夜依然稳定。

### 2. 持续自主托管，直到任务真正收尾

不想只“续一次”？切到**持续自主托管**模式，把目标交给它盯到完成：

- 选中会话后自动提炼**托管目标清单**，逐项跟踪完成进度。
- 每轮停下后自动判断是已经做完还是只做了一半；未完成则生成下一步指令继续推进。
- 支持配置客观验证命令（例如 `uv run pytest -q`），校验不通过会自动让会话排查修复。
- 遇到需要人工拍板、授权，或连续几轮无实质进展时自动暂停并通知，不会自作主张。
- 你本人回到原会话发言接手时，托管自动避让，不抢对话。
- 严格遵守单池隔离（不跨池消耗配额）与你设定的最大续跑次数。

如果只需“额度恢复发一次继续就结束”，保持默认的**单次断点续跑**即可。

### 3. 多池额度水位与 Token 消耗 / 订阅回本核算

自动通过原生本地通道同步各额度池真实水位与重置倒计时，不需要频繁切网页或手敲命令：

- **Codex (OpenAI)**：5 小时窗口 + 7 天周限
- **Antigravity · Gemini (Google)**：5 小时窗口 + 7 天周限
- **Antigravity · Claude / GPT (Google)**：5 小时窗口 + 7 天周限

可在 Web 控制台 **「⚙️ 设置」** 中按额度池自由勾选显隐（至少保留 1 个），macOS 菜单栏与 Windows 系统托盘自动同步生效；周额度耗尽或偏紧时会自动拦住无效唤醒，避免白白空转。同时提供本地 Token 消耗统计与按公开 API 费率折算的订阅回本核算。

### 4. 自动巡检、桌面通知、过夜值守与中英切换

- **后台自动巡检**：保持 macOS 菜单栏或 Windows 托盘运行即可自动轮询水位并触发续跑；完成、失败或再次限流时弹出系统通知。
- **过夜值守**：一键开启后屏幕照常锁屏熄灭，但阻止系统深度休眠，防止夜间定时巡检与 SSH 会话断线。
- **中英文界面**：支持跟随系统语言，也可在 macOS 菜单栏、Windows 托盘或 Web 控制台实时切换中文 / English。
- **内置一键更新**：菜单栏、托盘与 Web 控制台均支持检查新版本，确认后自动下载、`SHA256` 校验并重启替换。

## 快速安装

### 使用前提

- 系统要求：**macOS 13+** 或 **Windows 10 / 11**
- 本机已安装并登录至少一个受支持的客户端：**ChatGPT / Codex 桌面端**（或 `codex` CLI），或 **Antigravity**

> **关于安装包校验**：每个 [GitHub Release](https://github.com/coolcoolcraft/token-juicer/releases/latest) 均附带官方构建生成的 `SHA256SUMS.txt` 校验和文件；客户端内置的一键自更新也会在替换前自动核对 `SHA256`。如果不习惯一键安装脚本，可直接前往 Releases 页面手动下载安装包并对照 `SHA256SUMS.txt` 校验后运行。

### macOS

**推荐一行命令安装**（自动下载并核对 `SHA256`、安装到 `/Applications/TokenJuicer.app`、自动清除 macOS 隔离属性并链接 `~/.local/bin/juicer`，**不会触发“无法验证开发者”弹窗**）：

```bash
curl -fsSL https://raw.githubusercontent.com/coolcoolcraft/token-juicer/main/scripts/install.sh | bash
```

- 如果是从浏览器手动下载 `TokenJuicer-macos.zip` 解压拖入 `/Applications`，由于开源版未使用付费 Apple Developer 公证证书，首次打开前请先执行一次 `xattr -dr com.apple.quarantine /Applications/TokenJuicer.app`（否则 macOS 会拦截或将应用放进只读沙箱，影响内置 `juicer` 与自动更新）。
- 如果终端提示 `juicer: command not found`，将 `~/.local/bin` 加入系统 `PATH` 即可。
- 如果使用 **Antigravity** 续跑：安装脚本已自动部署本地桥接组件，首次使用需在 Antigravity 左侧 **Automations** 面板中手动启用一次 **「TokenJuicer 续跑桥」**。

### Windows

**推荐一行命令安装**（使用 Windows 10/11 内置 `curl`，自动下载并核对 `SHA256`，可避免 `irm | iex` 被安全策略拦截及 `.ps1` 执行策略报错；无需预装 Python、uv 或 Git）：

**CMD（命令提示符）：**

```cmd
curl -fsSL https://raw.githubusercontent.com/coolcoolcraft/token-juicer/main/scripts/install.ps1 -o "%TEMP%\tj-install.ps1" && powershell -NoProfile -ExecutionPolicy Bypass -File "%TEMP%\tj-install.ps1"
```

**PowerShell（注意使用 `curl.exe`）：**

```powershell
curl.exe -fsSL https://raw.githubusercontent.com/coolcoolcraft/token-juicer/main/scripts/install.ps1 -o "$env:TEMP\tj-install.ps1"; powershell -NoProfile -ExecutionPolicy Bypass -File "$env:TEMP\tj-install.ps1"
```

脚本会自动下载并校验 `TokenJuicer-windows.zip`、停止旧版托盘与 Web 进程、解压到 `%LOCALAPPDATA%\TokenJuicer`、把 `juicer.exe` 加入用户 PATH、创建开始菜单快捷方式、部署续跑桥并启动系统托盘。装完重开终端就能用 `juicer` 命令。

也可以手动下载 [TokenJuicer-windows.zip](https://github.com/coolcoolcraft/token-juicer/releases/latest/download/TokenJuicer-windows.zip) 解压运行 `TokenJuicer.exe`。

> 开源版本未使用付费商业签名证书，Windows 首次运行如弹出 SmartScreen 提示，点击「更多信息 → 仍要运行」即可。

## 日常使用

### 看状态

安装后有三种入口，按习惯选：

- **macOS 菜单栏 / Windows 托盘**：实时显示各池剩余百分比、重置倒计时和续跑任务状态。
- **Web 控制台**：点击菜单栏 / 托盘里的 **「会话续跑台」** 按钮即可自动打开 `http://127.0.0.1:8765`，查看额度水位、会话列表与续跑托管队列。
- **命令行**：`juicer status` 看当前水位，`juicer sessions` 列出本地与 SSH 远程会话。

### 三步开启自动续跑

1. 打开 **「会话续跑台」**，在左侧列表中选中中断的会话（支持本机与 SSH 远程会话筛选）。
2. 选择 **单次断点续跑** 或 **持续自主托管**（持续模式可编辑自动提炼的目标清单、填写验证命令，并在右上角 **「⚙️ 设置」** 中配置裁判模型）。
3. 点击 **「加入断点续跑托管」**，保持菜单栏 / 托盘运行即可（过夜时顺手打开 **「过夜值守」**）。

控制台里随时可以编辑、暂停、立即续跑、标记完成，或一键安装 / 远程部署 Antigravity 续跑桥。

### 命令行（可选）

```bash
juicer doctor                       # 检查环境、探针与执行通道是否就绪
juicer probe                        # 立即同步各池最新水位
juicer status                       # 查看当前额度与决策状态
juicer sessions                     # 列出本地与 SSH 远程会话
juicer watches                      # 查看续跑托管队列
juicer watch-add                    # 通过命令行添加续跑托管
juicer check-update                 # 检查 GitHub Releases 是否有新版本
juicer update                       # 确认后下载、SHA256 校验并自动替换更新
juicer sidecar-install              # 安装 Antigravity 续跑桥（远程主机加 --ssh <host>）
```

## 隐私与安全

- **100% 本地运行**：无云端账号、无第三方中转服务，所有数据仅保存在本机 `~/.token_juicer`。
- **仅限本机访问**：Web 控制台严格绑定 `127.0.0.1`，不对外网或局域网暴露端口。
- **零凭据入侵**：直接复用本机官方客户端通道，不读取、存储或上传账号密码与浏览器 Cookie。

## 开源协议

基于 [MIT License](LICENSE) 开源。
