# GPT / AGY 额度提醒

在 Windows 11 任务栏同时查看 **Codex 和 Antigravity** 的 5 小时与周额度。点击额度条展开详情，查看预计耗尽时间和下一次重置。

**[下载 Windows x64 便携版 EXE](https://github.com/haruka233/gpt-quota-reminder/releases/latest/download/GPT-AGY-Quota.exe)**　·　[所有发布版本](https://github.com/haruka233/gpt-quota-reminder/releases)　·　[更新记录](CHANGELOG.md)

| 浅色模式 | 深色模式 |
| :---: | :---: |
| [![浅色任务栏与双平台详情卡](docs/light.png)](docs/light.png) | [![深色任务栏与双平台详情卡](docs/dark.png)](docs/dark.png) |

v2.7.5 使用模拟额度与示例背景展示浅色液态玻璃和深色磨砂玻璃。点击图片可放大。

**v2.6.6 图标**　内置 [Lobe Icons 2.13.0](https://www.npmjs.com/package/@lobehub/icons-static-png/v/2.13.0) 的 OpenAI、Gemini、Claude 和 Antigravity 图标（[MIT 许可](brand_assets/LICENSE.txt)）。仅用于识别对应服务，商标归各自权利人所有。本工具为独立项目，未经上述厂商背书。

程序优先读取 EXE 旁的 `assets/icons/` 同名 PNG。Antigravity 还会尝试读取默认安装位置的客户端图标，再使用内置彩虹 A。图标无需联网，所有来源均不可用时显示字母。

## 第一次使用

1. 下载上方的 `GPT-AGY-Quota.exe`，放入可写的独立文件夹。无需安装 Python，也无需管理员权限。
2. 双击启动。任务栏会显示额度条，多屏时优先使用副屏。右键选择 **显示方式与位置** 可以移到主屏。
3. 额度来自本机已登录的官方工具。只用 Codex 时可以在 **右键 → AGY 模型** 关闭 AGY。没有数据时请先看下方的同步说明。

**升级**　从托盘退出后，用新 EXE 替换旧文件即可。保留同目录的 `config.json`、`data/` 和 `assets/`。如移动文件夹，需重新设置开机启动。

**便携版内置更新**　托盘「关于与版本」可立即更新，也可开启自动安装。安装前校验发布附件的 SHA-256，新版启动失败时恢复上一版 EXE、配置和额度历史。自动安装默认关闭。

**下载校验**　便携版未做商业代码签名。打开下载文件夹的 PowerShell，运行 `Get-FileHash .\GPT-AGY-Quota.exe -Algorithm SHA256`，与对应发布页的 SHA-256 值比对。若校验不一致，请勿运行。

## 能看到什么

- 两行分别显示 5 小时和周额度。下降箭头表示预计多久用完，回转箭头表示距离官方重置还有多久。
- 悬停查看详情，点击展开卡片，点击右侧图标切换 Gemini 和 Claude/GPT 额度池。
- 右键可以选择主副屏、悬浮窗、进度条、背景效果、静音和开机启动。
- 周预测考虑短周期等待和约 8 小时的弹性夜间休息。预测仅供参考，实际用量和重置以服务端为准。

## 从源码运行（便携版用户可跳过）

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

- 默认使用经典透明。液态玻璃为可选效果，液态和磨砂玻璃在打开卡片时可暂时使用圆角模糊过渡，液态玻璃也可使用短时 GPU 折射。动画结束后实时透出背后变化。经过 Gemini / Claude 图标时，悬停详情保持展开，点击可切换模型。
- 本机设置、日志和额度历史位于 config.json 和 data/，不要上传这些文件。分享诊断输出前请检查本机路径、使用记录等信息。
- Notion 交接可选。配置环境变量 NOTION_HANDOFF_PAGE_ID（页面 ID）和 NOTION_TOKEN 后，交接功能可以向指定页面写入记录。未配置密钥时记录保存在本地。
- 公开版默认关闭第三方插件导出补丁的自动修复。手动运行 restore_agy_export.py 可能修改已安装的插件文件，通常无需运行。
- 本项目为独立工具，与相关平台无官方隶属关系。CLI 版本、登录状态和网络可用性会影响同步。

## 测试

Windows 下运行测试。插件恢复测试需要 Node.js 提供 node --check。

~~~powershell
.\.venv\Scripts\python.exe -m unittest discover -p "test_*.py" -q
~~~


## 构建便携版

使用 Windows x64 和 Python 3.12，在已安装运行依赖的虚拟环境里执行下列命令。构建输出位于 `dist/GPT-AGY-Quota.exe`。使用 `python render_preview.py` 可重新生成示例图。

~~~powershell
python -m pip install pyinstaller==6.22.3
.\build.ps1
~~~
