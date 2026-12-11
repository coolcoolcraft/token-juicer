# Changelog

所有正式版本的更新说明均维护在此文件中。GitHub Actions 在发布新 tag 时会自动提取对应版本内容写入 GitHub Release。

## v0.2.8

### 新增与优化
- **按额度池自定义显示**：可在 Web 控制台「⚙️ 设置」中自由勾选要展示的额度池（Codex / Antigravity Gemini / Antigravity Claude/GPT），保存后自动同步到 macOS 菜单栏与 Windows 系统托盘，只看你真正用到的服务。
- **Windows 全新橘黄色图标与 Fluent Dark 面板**：重绘了高分辨率橘黄色托盘与应用图标，全面升级 Windows 悬浮面板视觉为圆角卡片、暖橘高亮与清晰的中文状态标签。
- **去除套餐名称写死**：全端界面统一使用厂商标识（OpenAI / Google），不再绑定具体订阅档位名称，已有本地数据库启动时自动平滑更新。
- **界面与文档精简**：移除 Web 控制台冗余的扩展沙箱区块，更新 README 使用场景说明与 `SHA256SUMS.txt` 校验指引。

## v0.2.7

### 修复
- **Windows 自更新重启稳定性**：在替换安装包并重启新版 `TokenJuicer.exe` 前重置 `PYINSTALLER_RESET_ENVIRONMENT=1`，避免新进程继承旧 `_MEI` 临时目录导致加载 DLL 报错退出，并增加重启后进程存活与本地服务就绪校验。
