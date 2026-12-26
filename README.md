# GPT / AGY 额度提醒

Windows 11 任务栏上的双平台额度工具，支持 ChatGPT / Codex 和 Google Antigravity。当前公开源码基于 v2.6.4，界面为简体中文。

## 能看到什么

- 两行分别显示 5 小时和周额度。下降箭头表示预计多久用完，回转箭头表示距离官方重置还有多久。
- 悬停查看详情，点击展开卡片，点击右侧图标切换 Gemini 和 Claude/GPT 额度池。
- 右键可以选择主副屏、悬浮窗、进度条、背景效果、静音和开机启动。
- 周预测考虑短周期等待和约 8 小时的弹性夜间休息。预测仅供参考，实际用量和重置以服务端为准。

## 安装运行

使用带 Tk 的 Windows Python 3.12。在项目目录打开 PowerShell，执行以下命令。

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py --doctor
.\.venv\Scripts\pythonw.exe main.py
~~~

首次启动使用内置默认值。之后也可以运行 start.ps1。开机启动默认不安装，需要时在右键菜单中开启。退出时选择托盘菜单中的“退出额度工具”。

## 同步前的准备

1. 在本机安装并登录所需平台的官方客户端或命令行工具。请自行获取合法的客户端，本仓库不含可执行文件、账号或登录凭据。
2. GPT 优先使用本地 Codex app-server 查询，失败时尝试读取本机 Codex 会话中的历史额度。历史数据可能有延迟。
3. AGY 使用 agy --no-server usage --json。将 agy.exe 加入 PATH，或在本地 config.json 中设置 agy.cli_path。不使用 AGY 时可以在右键菜单关闭。
4. 网络异常时自动退避。系统代理、IPv4 接口发生变化或另一端恢复后，会尝试提前刷新。不会修改系统代理。

可选的 config.json 示例（仅保存在本机）：

~~~json
{
  "agy": {"cli_path": "C:/Tools/AntigravityCLI/agy.exe"},
  "widget": {"material": "classic", "taskbar_show_bars": true}
}
~~~

## 数据和可选功能

- 默认使用经典透明和字母图标。未打包第三方品牌素材。液态玻璃为可选效果，打开卡片时可能在内存中采样局部背景并做短时 GPU 折射。
- 本机设置、日志和额度历史位于 config.json 和 data/，不要上传这些文件。分享诊断输出前请检查本机路径、使用记录等信息。
- Notion 交接可选。配置环境变量 NOTION_HANDOFF_PAGE_ID（页面 ID）和 NOTION_TOKEN 后，交接功能可以向指定页面写入记录。未配置密钥时记录保存在本地。
- 公开版默认关闭第三方插件导出补丁的自动修复。手动运行 restore_agy_export.py 可能修改已安装的插件文件，通常无需运行。
- 本项目为独立工具，与相关平台无官方隶属关系。CLI 版本、登录状态和网络可用性会影响同步。

## 测试

Windows 下运行测试。插件恢复测试需要 Node.js 提供 node --check。

~~~powershell
.\.venv\Scripts\python.exe -m unittest discover -p "test_*.py" -q
~~~
