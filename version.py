from __future__ import annotations

__version__ = "2.8.1"
import os
import re

APP_NAME = "GPT/AGY额度"
REPO_URL = "https://github.com/haruka233/gpt-quota-reminder"
RELEASES_URL = f"{REPO_URL}/releases"
VERSION_NOTES: tuple[tuple[str, str], ...] = (
    ("v2.8.1", "更新失败时同时回退配置与额度历史，合并手动和自动更新请求。"),
    ("v2.8.0", "Windows 便携版支持立即更新和可选自动安装，校验下载后替换并重启，启动失败时回退。"),
    ("v2.7.9", "短时间内重开详情复用最近同步结果，GPT 线程启动失败后自动重试。"),
    ("v2.7.8", "打开额度详情时立即发起一次 GPT 与 AGY 实时刷新。"),
    ("v2.7.7", "修复配置容错、Windows 透明效果切换及检查更新提示。"),
    ("v2.7.6", "去除液态与磨砂玻璃的矩形模糊接缝，修正 GPT 周额度耗尽预测对本轮五小时额度的估算。"),
    ("v2.7.5", "修复实时模糊越过圆角形成灰色矩形的问题，保留模型切换时的连续悬停。"),
    ("v2.7.4", "液态与磨砂玻璃实时透视，鼠标经过 Gemini / Claude 时保留双平台详情，点击图标仍可切换模型。"),
    ("v2.7.3", "全面提升液态玻璃全视图文字对比度：加深浅色绿/琥珀/橙/灰文字、提亮深色悬浮框次要与状态色、为详情页/悬浮框/任务栏全部液态玻璃文字加上微弱防眩光阴影并适度补回通透底衬。"),
    ("v2.7.2", "修复单行小提示条文字被 GPU 折射带盖住发灰的问题：限制折射带不超过内高 28%、小尺寸提示条跳过全覆盖折射层并压轻高光带，同时加足内边距与文字对比度。"),
    ("v2.7.1", "升级液态玻璃悬浮框：解除 79% 实底限制，新增与详情栏同款的双区立体玻璃小瓷片与柔和 GPU 折射。"),
    ("v2.7.0", "光学级液态玻璃重构：修复卡片瓷片 71.4% 奶白遮挡问题，改为透亮立体倒角玻璃瓷片与切换胶囊，加入全内反射（TIR）暗折射槽与曲面弯月色散透镜。"),
    ("v2.6.16", "强化液态玻璃质感：GPU 边缘折射透镜改为驻留显示并加入微弱色散与菲涅尔高光，任务栏液态模式下未悬停也显示轻透高光边。"),
    ("v2.6.15", "修复任务栏预计见底时间与重置倒计时在长时长（如 6h23m 与 ↻ 22h00m）下间距偏紧的问题，改为按实际像素宽度动态留白并自动防撞。"),
    ("v2.6.14", "任务栏与详情卡片进度条全面升级为 3 段式主题自适应平滑渐变（含柔和顶部高光），覆盖充足、预警耗尽、中等、偏低、危急与静音全部状态。"),
    ("v2.6.13", "精进周额度消耗预测算法：新增多晚作息习惯推断、强制 5h 冷却不衰减周速率保护、5h↔周额度实测比例上限、极低 5h 剩余稳定化与睡眠后滚动窗口模拟。"),
    ("v2.6.12", "新增轻量“检查更新”提示（右键手动 + 每 24 小时静默检查），并修复深色液态/磨砂玻璃在浅色背景上文字发灰看不清的问题。"),
    ("v2.6.11", "悬停详情面板支持丝滑跟随鼠标横向移动（含屏幕边界防裁切），新增淡入上浮/淡出小动画与 ~60fps 动效调度，并提升悬停玻璃卡片可读性。"),
    ("v2.6.10", "彻底修复磨砂玻璃与液态玻璃在 Windows 11 上的直角模糊方框、阴影缺失与锯齿边框 Bug，改用 4x 抗锯齿圆角蒙版模糊与平滑高光。"),
    ("v2.6.9", "右键菜单新增“关于与版本”子菜单，可查看版本号、版本说明、近期更新记录、实时自检报告与发布页。"),
    ("v2.6.8", "修正自检报告导出补丁提示：说明官方 CLI 不含套餐字段，缺失补丁会影响 Antigravity plan 徽章。"),
    ("v2.6.7", "修复空闲滚动窗口（0% 已用）导致 state.json 不断膨胀的问题，并自动清理超过 6 小时的遗留空记录。"),
    ("v2.6.6", "恢复 OpenAI、Gemini、Claude 与 Antigravity 服务图标，支持本机覆盖、离线内置与字母兜底。"),
    ("v2.6.5", "提供 Windows x64 单文件便携版 EXE，配置与数据跟随程序目录保存。"),
)
APP_USER_MODEL_ID = "QuotaReminder.Desktop"
GUI_MUTEX_NAME = "Local\\GPTQuotaReminder_SingleInstance_v1"
WATCHER_MUTEX_NAME = "Local\\GPTQuotaReminder_Watcher_v1"
SHORTCUT_NAME = "GPT-AGY额度.lnk"
WATCHER_SHORTCUT_NAME = "GPT-AGY额度（跟随GPT启动）.lnk"
CODEX_LAUNCH_URI = "codex://"
ANTIGRAVITY_LAUNCH_URI = "antigravity://"
NOTION_HANDOFF_PAGE_ID = os.getenv("NOTION_HANDOFF_PAGE_ID", "").strip().replace("-", "")
if not re.fullmatch(r"[a-fA-F0-9]{32}", NOTION_HANDOFF_PAGE_ID):
    NOTION_HANDOFF_PAGE_ID = ""
NOTION_HANDOFF_URL = "https://www.notion.so/" + NOTION_HANDOFF_PAGE_ID
