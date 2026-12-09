# TokenJuicer（Token 榨汁机）

面向 AI 订阅的本地算力调度与无人值守续跑工具。当前已支持 **ChatGPT** 与 **Google AI**，后续将持续适配更多产品。

它会帮你盯着各模型池的剩余额度，并在因配额耗尽而中断的会话恢复额度后，自动把提示词发回**原会话**继续跑——锁屏过夜也不用回来手动点。

## 界面预览

**macOS 菜单栏状态面板**

![macOS 菜单栏状态面板](docs/assets/menubar.png)

**Web 控制台（水位监控 & 会话断点续跑）**

![Web 控制台](docs/assets/dashboard.png)

## 它能做什么

### 额度水位，一屏看清

自动同步当前已接入的额度池，剩余多少、什么时候重置，一眼可见：

- **ChatGPT Plus** 的 5 小时 / 7 天额度
- **Google AI Pro · Gemini** 的 5 小时 / 7 天额度
- **Google AI Pro · Claude & GPT** 的 5 小时 / 7 天额度

各池严格隔离，不会跨池混用配额。周额度耗尽时也会自动拦住无效唤醒。后续会持续接入更多 AI 产品。

### 锁屏也能续跑原会话

选中一个因额度耗尽而中断的**本地或远程 SSH 会话**，设定“配额恢复即自动续跑”。到时间后，即使屏幕已锁、显示器已休眠，提示词也会精确投递回原来的会话继续执行，并严格校验会话身份，防止发错。

全程不依赖窗口焦点、不模拟鼠标键盘——它直接走各服务官方提供的桌面端通道，所以锁屏后依然可靠。

### 持续自主托管，跑到真正完成

不想只“续一次”？切到**持续自主托管**，设好目标就让它自己盯到收尾：

- 选中会话后自动提炼**托管目标清单**，逐项跟踪完成状态。
- 每次会话停下来，自动判断是全部做完还是只做了一半；没做完就生成下一步指令继续推进。
- 可以填一条客观验证命令（例如 `uv run pytest -q`），验证不通过会自动让会话去排查修复。
- 遇到需要你拍板、授权，或连续几轮没有实质进展，它会停下并通知你，不会自作主张。
- 你本人回到会话里接手时，托管自动暂停，不会抢你的对话。
- 只在目标额度池（含周额度）有余量时推进，并遵守你设定的最大续跑次数。

如果只想“额度恢复发一次就结束”，保持默认的**单次断点续跑**即可。

### 自动巡检与桌面通知

保持菜单栏 / 托盘运行，它会定时自动检查水位和托管任务，不需要手动点“检查”。续跑完成、失败或再次触发限流时会弹出系统通知，状态也会同步回菜单栏 / 托盘和 Web 界面。两端都可以一键**检查新版本**；Windows 托盘还能开关**开机自启**。

### 过夜值守

macOS 菜单栏和 Windows 托盘里都有「过夜值守」开关：屏幕照常锁屏熄灭，但阻止系统深度休眠，保证夜间的定时调度和 SSH 连接不断线。

### 多任务沙箱

批量投喂后台任务，每个任务在独立的隔离目录里执行并通过检查。第二天在 Web 控制台里一键合并成果或直接丢弃，互不干扰；也可以用内置配方一键投喂、生成早报。

## 快速安装

### 使用前提

- 系统要求：**macOS 13+** 或 **Windows 10 / 11**
- 本机需已安装并登录至少一个受支持的客户端：**ChatGPT / Codex 桌面端**（或 `codex` CLI），或 **Antigravity**（及 `agy` CLI）

### macOS

一行命令，自动安装菜单栏 App 到 `/Applications/TokenJuicer.app`，并链接全局 `juicer` 命令到 `~/.local/bin/juicer`：

```bash
curl -fsSL https://raw.githubusercontent.com/coolcoolcraft/token-juicer/main/scripts/install.sh | bash
```

- 如果终端提示 `juicer: command not found`，将 `~/.local/bin` 加入系统 `PATH` 即可。
- 如果使用 **Antigravity** 续跑：安装脚本已自动部署本地桥接组件，首次使用需在 Antigravity 左侧 **Automations** 面板中手动启用一次 **「TokenJuicer 续跑桥」**。

### Windows

在 **PowerShell** 里一行命令即可，无需预装 Python、uv 或 Git：

```powershell
irm https://raw.githubusercontent.com/coolcoolcraft/token-juicer/main/scripts/install.ps1 | iex
```

脚本会自动下载 `TokenJuicer-windows.zip`、解压到 `%LOCALAPPDATA%\TokenJuicer`、把 `juicer.exe` 加入用户 PATH、创建开始菜单快捷方式、部署续跑桥并启动系统托盘。装完重开终端就能用 `juicer` 命令。

也可以手动下载 [TokenJuicer-windows.zip](https://github.com/coolcoolcraft/token-juicer/releases/latest/download/TokenJuicer-windows.zip) 解压运行 `TokenJuicer.exe`。

> 开源版本未使用付费商业签名证书，Windows 首次运行如弹出 SmartScreen 提示，点击「更多信息 → 仍要运行」即可。

## 日常使用

### 看状态

安装后有三种入口，按习惯选：

- **macOS 菜单栏 / Windows 托盘**：实时显示各池剩余百分比、重置倒计时和续跑任务状态。
- **Web 控制台**：点击菜单栏 / 托盘里的 **「会话续跑台」** 按钮即可自动打开 `http://127.0.0.1:8765`，查看会话列表、续跑任务、后台任务和事件记录。
- **命令行**：`juicer status` 看当前水位，`juicer sessions` 看本地与远程会话。

### 设置续跑托管

1. 点击菜单栏 / 托盘里的 **「会话续跑台」** 打开 Web 界面，在会话列表里找到中断的会话（本地和 SSH 远程会话都会列出）。
2. 选中会话，选择托管方式：**单次断点续跑**（发一次继续）或 **持续自主托管**（自动推进直到目标完成）。
3. 持续自主托管可编辑自动提炼出的目标清单、填写验证命令、设置最大续跑次数与目标额度池；在 **「裁判模型」** 里可配置用于自动判断的模型与推进阈值。
4. 保持 TokenJuicer 在菜单栏 / 托盘运行即可（过夜时顺手打开 **「过夜值守」**），它会自动巡检并推送通知。
5. 控制台里还能随时编辑、暂停、立即续跑或标记完成托管任务，以及**一键安装 / 远程部署续跑桥**。

### 命令行（可选）

```bash
juicer doctor                       # 检查环境、服务与通道是否就绪
juicer probe                        # 同步各池最新水位
juicer status                       # 查看当前状态
juicer sessions                     # 列出本地与 SSH 远程会话
juicer watches                      # 查看续跑任务
juicer watch-add                    # 通过命令行添加续跑任务
juicer check-update                 # 检查 GitHub Releases 是否有新版本
juicer sidecar-install              # 安装 Antigravity 本地续跑桥（远程主机加 --ssh <host>）
```

## 隐私与安全

- **100% 本地运行**：无云端账号、无第三方中转服务，所有数据仅保存在本机 `~/.token_juicer`。
- **仅限本机访问**：Web 控制台严格绑定 `127.0.0.1`，不对外网或局域网暴露端口。
- **零凭据入侵**：直接复用本机官方客户端通道，不读取、存储或上传账号密码与浏览器 Cookie。

## 开源协议

基于 [MIT License](LICENSE) 开源。
