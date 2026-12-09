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

各池严格隔离，不会跨池混用配额。后续会持续接入更多 AI 产品。

### 锁屏也能续跑原会话

选中一个因额度耗尽而中断的**本地或远程 SSH 会话**，设定“配额恢复即自动续跑”。到时间后，即使屏幕已锁、显示器已休眠，提示词也会精确投递回原来的会话继续执行，并严格校验会话身份，防止发错。

全程不依赖窗口焦点、不模拟鼠标键盘——它直接走各服务官方提供的桌面端通道，所以锁屏后依然可靠。

### 过夜值守

macOS 菜单栏和 Windows 托盘里都有「过夜值守」开关：屏幕照常锁屏熄灭，但阻止系统深度休眠，保证夜间的定时调度和 SSH 连接不断线。

### 多任务沙箱

批量投喂后台任务，每个任务在独立的隔离目录里执行并通过检查。第二天在 Web 控制台里一键合并成果或直接丢弃，互不干扰。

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

下载 [TokenJuicer-windows.zip](https://github.com/coolcoolcraft/token-juicer/releases/latest/download/TokenJuicer-windows.zip)，解压后运行 `TokenJuicer.exe` 即可。系统托盘里能看到水位和值守开关。

> 开源版本未使用付费商业签名证书，Windows 首次运行如弹出 SmartScreen 提示，点击「更多信息 → 仍要运行」即可。

## 日常使用

### 看状态

安装后有三种入口，按习惯选：

- **macOS 菜单栏 / Windows 托盘**：实时显示各池剩余百分比、重置倒计时和续跑任务状态。
- **Web 控制台**：点击菜单栏 / 托盘里的 **「会话续跑台」** 按钮即可自动打开 `http://127.0.0.1:8765`，查看会话列表、续跑任务、后台任务和事件记录。
- **命令行**：`juicer status` 看当前水位，`juicer sessions` 看本地与远程会话。

### 设置自动续跑

1. 点击菜单栏 / 托盘里的 **「会话续跑台」** 打开 Web 界面，在会话列表里找到中断的会话（本地和 SSH 远程会话都会列出）。
2. 选中它，填入配额恢复后要发送的提示词，点击加入断点续跑托管。
3. 保持 TokenJuicer 在菜单栏 / 托盘运行即可（过夜时顺手打开 **「过夜值守」**）。它会自动定时检测水位，额度一恢复就会自动续跑原会话，状态实时同步显示在菜单栏 / 托盘和 Web 界面里。

### 命令行（可选）

```bash
juicer doctor                       # 检查环境、服务与通道是否就绪
juicer probe                        # 同步各池最新水位
juicer status                       # 查看当前状态
juicer sessions                     # 列出本地与 SSH 远程会话
juicer watches                      # 查看续跑任务
juicer watch-add                    # 通过命令行添加续跑任务
juicer sidecar-install              # 安装 Antigravity 本地续跑桥（远程主机加 --ssh <host>）
```

## 隐私与安全

- **100% 本地运行**：无云端账号、无第三方中转服务，所有数据仅保存在本机 `~/.token_juicer`。
- **仅限本机访问**：Web 控制台严格绑定 `127.0.0.1`，不对外网或局域网暴露端口。
- **零凭据入侵**：直接复用本机官方客户端通道，不读取、存储或上传账号密码与浏览器 Cookie。

## 开源协议

基于 [MIT License](LICENSE) 开源。
