# 版本记录

## v2.7.8 · 打开详情刷新额度

- 手动打开详情时异步刷新 GPT 和 AGY 额度，关闭时不发起查询。正在运行的同步可复用。

## v2.7.7 · 配置、透明效果与更新提示

- 配置分组类型不正确时保留默认值，继续读取其他有效设置。
- Windows 透明效果切换后，任务栏和详情卡会按系统设置重绘。
- 检查更新时区分本地版本领先与本地版本等于已发布版本。

## v2.7.6 · 玻璃边缘与周额度预测

- 移除液态和磨砂玻璃的矩形模糊层。打开卡片时使用短暂的圆角蒙版模糊，随后恢复实时透背景。
- 修正五小时额度缺少直接预测时周耗尽时间偏早的问题。

## v2.7.5 · 圆角修复

- 修复实时模糊越过圆角形成灰色矩形的问题，保留模型切换时的连续悬停。

## v2.7.4 · 实时透视与连续悬停

- 液态与磨砂玻璃实时透视，鼠标经过 Gemini / Claude 时保留双平台详情，点击图标仍可切换模型。
- 由 Windows 合成实时背景。系统不支持模糊时保留透明效果，液态折射只在打开动画期间采样。

## [v2.7.3](https://github.com/haruka233/gpt-quota-reminder/releases/tag/v2.7.3) · 全视图液态玻璃文字对比度校准

- `widget.py` / `taskbar_widget.py`：基于 WCAG 对比度审计升级浅色高对比色板（`#047857` 祖母绿、`#92400e` 深琥珀、`#c2410c` 深橙、`#b91c1c` 深红、`#1e293b` 次要、`#334155` 弱化、`#1e40af` 徽章蓝）及深色提亮色板（`#e2e8f0` / `#bae6fd` / `#fde047`）。
- `widget.py` / `glass_ui.py`：液态模式下详情页与单/多区悬浮框全部文字接入微弱防眩光阴影（`draw_text_shadowed`），浅色卡片/瓷片适度回调至通透晶莹（`116` / `108`），深色悬浮框提至 `188`。
- `taskbar_widget.py`：增强任务栏防眩光阴影（浅色 `235` / 深色 `220`）与轻透胶囊底衬（浅色 `52` / 深色 `122`）。

## [v2.7.2](https://github.com/haruka233/gpt-quota-reminder/releases/tag/v2.7.2) · 修复单行小提示条清晰度

- `lens_gpu.py`：折射弯月带宽度增加高度自适应上限 `min(max(14.0, radius * 1.12), innerMin * 0.28)`，避免小尺寸提示条上下折射带重叠覆盖正文。
- `glass_ui.py`：内高 `< 72px` 的单行提示条跳过全覆盖 GPU 折射层（保留背景模糊采样、`liquid_sheen` 与双唇 `bevel`）；加足 `GlassTooltip.show()` 内边距与透亮对比底衬（浅色 `138` / 深色 `182`），叠加轻柔防眩光文字阴影。
- `material.py`：`liquid_sheen()` 在紧凑尺寸（`min(inner_w, inner_h) < 110`）自动减薄高光带并降低顶雾。

## [v2.7.1](https://github.com/haruka233/gpt-quota-reminder/releases/tag/v2.7.1) · 液态玻璃悬浮框升级

- `glass_ui.py`：解除 `show_card`、`show_multi_card`、`show` 中写死的 `min_glass_alpha=202`（79.2% 实底），液态模式下改为轻透并允许显式 `min_glass_alpha` 覆盖深色默认下限（不影响 `min_glass_alpha=None` 的高对比度保护）。
- `show_multi_card` 在液态模式下将 `ChatGPT/Codex` 与 `Antigravity` 分区升级为独立的立体玻璃小瓷片（复用 `material.glass_tile_bevel()`），优化浅色次要文字对比度并将背景模糊调为 `4.0` 以兼顾鼠标跟随顺滑度。

## [v2.7.0](https://github.com/haruka233/gpt-quota-reminder/releases/tag/v2.7.0) · 光学级液态玻璃重构

- `widget.py`：修复 4 个额度瓷片与 Antigravity 卡片底色写死 `alpha=182`（71.4% 奶白）覆盖 `_palette` 的问题，液态模式下改为透亮玻璃叠玻璃（浅色 `68` / 深色 `22`），并为瓷片、模型切换激活胶囊及底栏按钮接入 `material.glass_tile_bevel()`。
- `lens_gpu.py`：增强平凸弯月折射曲线与 RGB 色散，加入全内反射（TIR）微暗折射槽与锐利外唇高光，并平滑内边界羽化。
- `material.py`：`liquid_lens` 背景模糊降至 `2.8` 并轻提饱和度/对比度；`bevel()` 加入外发丝暗边 + TIR 暗折射槽 + 双唇高光；`liquid_sheen()` 压低顶雾并锐化顶部湿润高光带；新增 `glass_tile_bevel()`。
- `glass_ui.py` / `taskbar_widget.py`：浅色液态卡片进一步压透，悬停卡同步开启并驻留 GPU 边缘折射透镜；任务栏胶囊液态模式下大幅压低内雾，未悬停也显示高光边，并将 `material.mode` 加入渲染签名。

## [v2.6.16](https://github.com/haruka233/gpt-quota-reminder/releases/tag/v2.6.16) · 强化液态玻璃光学效果

- GPU 边缘折射透镜改为打开后驻留显示（零额外派发），加入色散与菲涅尔对角高光；新增 `liquid_sheen()` 与悬停卡背景模糊采样。

## [v2.6.15](https://github.com/haruka233/gpt-quota-reminder/releases/tag/v2.6.15) · 任务栏倒计时动态间距

- 修复 `taskbar_widget.py` 中预计见底时间（`eta`）右边界写死为 `x_right - 49 * unit` 导致长时长（如 `6h23m` 与 `↻ 22h00m`）贴字的问题。
- 改为按 `reset` 文案与刷新图标的真实渲染宽度动态定位 `eta`（默认留白 `8px`，极宽文本如 `99.9% / 12h34m / ↻ 23h59m` 自动收紧并省略冗余下降图标，杜绝重叠）。

## [v2.6.14](https://github.com/haruka233/gpt-quota-reminder/releases/tag/v2.6.14) · 渐变进度条升级

- 新增统一 3 段式主题自适应配色 `quota_bar_gradient`：覆盖充足（青→翠绿→薄荷）、预警见底（翠绿→金→亮橙）、中等（琥珀→金黄）、偏低（深橙→亮橙→杏色）、危急（深红→亮红→橙红）与静音（柔和灰阶）全部状态，告别原本部分区间的纯色条。
- 升级 `composite_gradient_pill`：支持 2/3 色平滑渐变插值与圆角蒙版内柔和顶部高光，同步应用于任务栏双行进度条、主卡片 Codex 进度条、Antigravity 详情及双列分组进度条。
- 任务栏进度条适度增厚至 `2.8px`（配合 `ss=3` 超采样）并优化未悬停透明底透明度，使渐变层次在任务栏上一眼清晰。

## [v2.6.13](https://github.com/haruka233/gpt-quota-reminder/releases/tag/v2.6.13) · 精进周额度消耗预测算法

- **强制 5h 冷却不衰减周速率**：当 5 小时额度耗尽等待重置时，不再将这段被动等待误算作“主动空闲”来压低周额度消耗速率。
- **5h ↔ 周额度实测比例上限**：根据重叠采样自动估算 `1%` 的 5h 额度约对应多少周额度（如实测 Gemini 约 `26.7%/周期`、Codex 约 `16.7%/周期`），约束每个 5h 周期的周额度可消耗上限与当前剩余可用上限。
- **低剩余 5h 预算稳定化**：当 5h 剩余 `< 5%`（如 `2.0%`）或已耗尽时，不再用极小剩余量线性外推放大噪声，改用当前周期实测已用耗时估算单周期可用预算；5h 刚过重置时间等待校准时保留周预测避免闪断。
- **睡眠后滚动 5h 窗口与作息习惯推断**：后续滚动 5h 周期仅在恢复活跃时开始计时（避免睡梦中白白过期）；累计至少 2 晚静默记录后自动推断习惯作息偏移（限制在 `-2h ~ +4h`），并加入温和的 3 小时半衰期近期加权。
- **抗抖动与一致性保护**：周额度允许 `1.0%` 以内的源端取整/滚动轻微回弹而不丢失预测（真实重置仍立即清除）；非耗尽边界下预计剩余不再矛盾地显示 `0.0%`。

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
