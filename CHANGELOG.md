# 版本记录

## [v2.6.12](https://github.com/haruka233/gpt-quota-reminder/releases/tag/v2.6.12) · 检查更新提示与深色玻璃可读性修复

- 新增 `updater.py`：仅查询 GitHub `releases/latest` 的版本元数据，严格校验发布页链接，不自动下载或覆盖文件。
- 右键菜单“关于与版本”新增 **“检查更新”** 手动入口；发现新版时弹窗显示版本号、发布日期与摘要，一键直达下载页。
- 启动后延迟 20 秒并按每 24 小时周期静默检查一次（状态与已提醒标签存入 `state.json`，避免重复打扰）。
- 修复 **深色液态/磨砂玻璃** 在浅色/纯白背景上白字看不见的问题：深色任务栏底色由亮白改为烟熏黑玻璃（`18, 24, 36`），卡片启用深色高对比底色下限（`198`/`206`），降低内部亮白雾面并增强副文字对比度。

## [v2.6.11](https://github.com/haruka233/gpt-quota-reminder/releases/tag/v2.6.11) · 悬停跟随鼠标与动效

- 任务栏悬停详情面板支持随鼠标横向移动丝滑缓动跟随（纯 `SetWindowPos` 零重绘，带显示器边界防裁切）。
- 新增柔和的弹出淡入 + 轻盈上浮与移出淡出小动画；详情卡片开启动画由弹跳改为缓出上浮淡入，动效期间自动切换 ~60 FPS 调度，静止后零额外开销。
- 提升悬停面板在磨砂玻璃与液态玻璃皮肤下的底色可读性，减少底层窗口文字穿透干扰。

## [v2.6.10](https://github.com/haruka233/gpt-quota-reminder/releases/tag/v2.6.10) · 修复玻璃皮肤视觉 Bug

- 移除在 Windows 11 上无视 `SetWindowRgn` 圆角裁剪、导致 `frost`（磨砂玻璃）与 `liquid`（液态玻璃）出现直角模糊黑/灰方框的 `SetWindowCompositionAttribute` 调用。
- 改为严格按 4 倍超采样抗锯齿圆角蒙版裁切的局部背景模糊（磨砂玻璃带细腻颗粒纹理，液态玻璃带通透模糊与圆角裁切 GPU 折射）。
- 4 倍超采样重写 `liquid` 的 `bevel` 与 `gleam`，新增 `frost` 的 `frosted_rim` 细边；修复原 1 倍锯齿圆弧与内层半径错位问题。
- 恢复两种玻璃皮肤的柔和外阴影（并挖空卡片内部阴影以免发脏），且透明未悬停的任务栏条不再叠加硬边高光框。

## [v2.6.9](https://github.com/haruka233/gpt-quota-reminder/releases/tag/v2.6.9) · 右键菜单版本详情

- 右键菜单新增“关于与版本（v2.6.9）”子菜单，直接显示当前版本号。
- 支持查看版本详情与使用说明（含运行环境、双平台同步来源与套餐状态、导出补丁状态及项目地址）、近期更新记录，以及一键运行并打开自检报告和 GitHub 发布页。

## [v2.6.8](https://github.com/haruka233/gpt-quota-reminder/releases/tag/v2.6.8) · 修正自检提示

- 修正 `--doctor` 自检报告中导出补丁的提示：官方 `agy.exe` CLI 虽可正常同步额度，但不返回套餐字段；缺少导出补丁时会明确提示“如需显示 Antigravity plan 徽章需补回导出补丁”。

## [v2.6.7](https://github.com/haruka233/gpt-quota-reminder/releases/tag/v2.6.7) · 状态存储与自检优化

- 修复空闲滚动窗口（已用 `0%` 且无提醒）每次查询都会在 `state.json` 新建周期记录并反复落盘的问题，并自动清理超过 6 小时的遗留空记录。
- 优化 `--doctor` 自检报告文案：`[提醒]` 明确显示开启/静音状态，`[插件]` 在官方 CLI 同步正常时标注为“无需处理”。

## [v2.6.6](https://github.com/haruka233/gpt-quota-reminder/releases/tag/v2.6.6) · 服务图标

- 任务栏、悬停卡、详情卡和快捷按钮恢复品牌图标，更新深浅色预览。
- 支持本地图标覆盖、读取默认安装目录中的 Antigravity 图标、离线内置图标和字母兜底。

## [v2.6.5](https://github.com/haruka233/gpt-quota-reminder/releases/tag/v2.6.5) · Windows 便携版

- 提供 Windows 11 x64 单文件 EXE，内含 Python 和界面依赖。
- 配置、额度历史和运行日志跟随 EXE 所在目录，支持保留数据升级。
- 开机启动和跟随 GPT 启动适配便携路径，支持中文及含空格的目录。
- 首页新增深浅色实机界面渲染图、下载入口和校验说明。

## [v2.6.4](https://github.com/haruka233/gpt-quota-reminder/tree/5186493ce528d6c3cda6732f9b771fa5abb0a9bf) · 首个公开源码快照

- GPT 与 AGY 双平台查询、任务栏进度条、重置倒计时与用量预测。
- 加入夜间休息时段、网络恢复重试、提醒与分组菜单。
- 公开版本使用字母图标，默认关闭第三方插件补丁自动修复。
