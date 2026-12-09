# TokenJuicer（Token 榨汁机）

面向 **ChatGPT Plus × Google AI Pro** 双订阅的本地算力调度与无人值守续跑工具。

它会帮你盯着三个模型池的剩余额度，并在因配额耗尽而中断的会话恢复额度后，自动把提示词发回**原会话**继续跑——锁屏过夜也不用回来手动点。

## 它能做什么

### 三池水位，一屏看清

自动同步三个互相独立的额度池，剩余多少、什么时候重置，一眼可见：

- **ChatGPT Plus** 的 5 小时 / 7 天额度
- **Google AI Pro · Gemini** 的 5 小时 / 7 天额度
- **Google AI Pro · Claude & GPT** 的 5 小时 / 7 天额度

三个池严格隔离，不会跨池混用配额。

### 锁屏也能续跑原会话

选中一个因额度耗尽而中断的**本地或远程 SSH 会话**，设定"配额恢复即自动续跑"。到时间后，即使屏幕已锁、显示器已休眠，提示词也会精确投递回原来的会话继续执行，并严格校验会话身份，防止发错。

全程不依赖窗口焦点、不模拟鼠标键盘——它直接走两个服务官方提供的桌面端通道，所以锁屏后依然可靠。

### 过夜值守

macOS 菜单栏和 Windows 托盘里都有「过夜值守」开关：屏幕照常锁屏熄灭，但阻止系统深度休眠，保证夜间的定时调度和 SSH 连接不断线。

### 多任务沙箱

批量投喂后台任务，每个任务在独立的隔离目录里执行并通过检查。第二天在 Web 控制台里一键合并成果或直接丢弃，互不干扰。

## 快速安装

### macOS

一行命令，自动安装菜单栏 App 到 `/Applications/TokenJuicer.app`，并注册全局 `juicer` 命令：

```bash
curl -fsSL https://raw.githubusercontent.com/coolcoolcraft/token-juicer/main/scripts/install.sh | bash
```

### Windows

下载 [TokenJuicer-windows.zip](https://github.com/coolcoolcraft/token-juicer/releases/latest/download/TokenJuicer-windows.zip)，解压后运行 `TokenJuicer.exe` 即可。系统托盘里能看到水位和值守开关。

## 日常使用

### 看状态

安装后有三种入口，按习惯选：

- **macOS 菜单栏** / **Windows 托盘**：实时显示三池剩余百分比、重置倒计时和续跑任务状态。
- **Web 控制台**：浏览器打开 `http://127.0.0.1:8765`，能看到会话列表、续跑任务、后台任务和事件记录。
- **命令行**：`juicer status` 看当前水位，`juicer sessions` 看本地与远程会话。

### 设置自动续跑

1. 在 Web 控制台的会话列表里找到中断的会话（本地或 SSH 远程都列出）。
2. 选择它，填入配额恢复后要发送的提示词，添加为续跑任务。
3. 到点后任务自动执行，状态在菜单栏 / 托盘和 Web 控制台里都能看到。

也可以直接在命令行用 `juicer watch-add` 添加、`juicer watches` 查看、`juicer watch-pause` 暂停。

### 常用命令

```bash
juicer doctor            # 检查环境、服务与通道是否就绪
juicer probe             # 同步三池最新水位
juicer status            # 查看当前状态
juicer sessions          # 列出本地与 SSH 远程会话
juicer web               # 启动 Web 控制台（127.0.0.1:8765）
juicer watches           # 查看续跑任务
juicer sidecar-install   # 安装远程会话所需的本地桥接组件
```

## 从源码运行（可选）

需要 Python 3.12 和 [uv](https://docs.astral.sh/uv/)：

```bash
git clone https://github.com/coolcoolcraft/token-juicer.git
cd token-juicer
uv sync --python 3.12
uv run juicer doctor
uv run juicer web
```

GitHub 仓库：https://github.com/coolcoolcraft/token-juicer
