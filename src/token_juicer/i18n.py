"""Lightweight zero-dependency i18n registry (zh / en) shared across CLI, Web, and Tray."""

from __future__ import annotations

import locale
import os
import sys
from typing import Any, Optional

SUPPORTED_LANGUAGE_SETTINGS: tuple[str, ...] = ("auto", "zh", "en")


def normalize_language_setting(raw: Optional[str]) -> str:
    """Normalize user language preference to 'auto', 'zh', or 'en'."""
    val = (raw or "").strip().lower().replace("_", "-")
    if val in ("zh", "zh-cn", "zh-hans", "zh-tw", "zh-hant", "zh-hk", "chinese"):
        return "zh"
    if val in ("en", "en-us", "en-gb", "english"):
        return "en"
    return "auto"


def detect_system_language() -> str:
    """Detect OS UI language ('zh' for Chinese locales, 'en' otherwise)."""
    env_override = os.environ.get("TOKEN_JUICER_LANG")
    if env_override:
        norm = normalize_language_setting(env_override)
        if norm in ("zh", "en"):
            return norm

    if sys.platform.startswith("win"):
        try:
            import ctypes

            lang_id = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
            # Primary language ID 0x04 is LANG_CHINESE
            if (lang_id & 0xFF) == 0x04:
                return "zh"
            return "en"
        except Exception:
            pass

    for env_key in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        val = (os.environ.get(env_key) or "").strip().lower()
        if val:
            if val.startswith("zh"):
                return "zh"
            if val not in ("c", "posix", "c.utf-8", "c.utf8"):
                return "en"

    try:
        loc = (locale.getlocale()[0] or "").strip().lower()
        if loc.startswith("zh"):
            return "zh"
    except Exception:
        pass

    return "en"


def resolve_language(setting: Optional[str]) -> str:
    """Resolve 'auto' | 'zh' | 'en' into an active language code ('zh' or 'en')."""
    norm = normalize_language_setting(setting)
    if norm in ("zh", "en"):
        return norm
    return detect_system_language()


TRANSLATIONS: dict[str, dict[str, str]] = {
    "zh": {
        "default.resume_prompt": "额度已重置，请基于当前进度继续完成刚才未完成的任务。",
        "usage.last_30d": "近 30 天",
        "usage.cycle_range": "本周期 {sm}/{sd}–{em}/{ed}",
        "usage.win_5h": "5h 窗口",
        "usage.win_7d": "7d 周限",
        "usage.paid_back_ratio": "已回本 {ratio:.1f}×",
        "usage.payback_pct": "回本 {pct:.0f}%",
        "tray.syncing": "正在同步水位...",
        "tray.no_pools": "暂无已配置的算力池",
        "tray.not_started": "未使用",
        "tray.resetting_soon": "即将重置",
        "tray.reset_hm": "{h}h {m:02d}m 后重置",
        "tray.reset_dh": "{d}d {h}h 后重置",
        "tray.status.clamped": "周钳位",
        "tray.status.exhausted": "已用尽",
        "tray.status.low": "偏低",
        "tray.status.ok": "充足",
        "tray.status.undetected": "未识别",
        "tray.tag.estimate": " [估算]",
        "tray.tag.clamped": " [周钳位]",
        "tray.tag.awake": " [过夜值守中]",
        "tray.watch.waiting_reset": "待触发",
        "tray.watch.observing": "托管中",
        "tray.watch.needs_attention": "待确认",
        "tray.watch.running": "执行中",
        "tray.src.codex_rpc": "RPC",
        "tray.src.codex_cli": "CLI",
        "tray.src.antigravity_local": "本地探针",
        "tray.src.antigravity_api": "本地 API",
        "tray.src.agy_cli": "agy CLI",
        "tray.src.local": "本地估算",
        "tray.menu.show_panel": "显示额度面板",
        "tray.menu.open_web": "打开会话续跑台 (Web)",
        "tray.menu.refresh": "立即刷新水位",
        "tray.menu.watch_tick": "立即检查续跑",
        "tray.menu.quick_watch": "⚡ 一键托管最近会话",
        "tray.menu.keep_awake": "过夜值守（防休眠·照常锁屏）",
        "tray.menu.auto_start": "开机自启",
        "tray.menu.check_updates": "检查更新",
        "tray.menu.quit": "退出",
        "tray.msg.refreshed": "已刷新额度",
        "tray.msg.tick_done": "检查完成（{count} 项动态）",
        "tray.msg.paused": "已暂停托管：{title}",
        "tray.msg.watch_not_found": "未找到对应托管项",
        "tray.msg.checking_updates": "正在检查 GitHub 新版本...",
        "tray.msg.downloading_update": "正在下载并校验 v{ver}，请稍候...",
        "tray.msg.replacing_update": "正在替换为 v{ver} 并重启...",
        "tray.msg.update_failed": "更新失败：{err}",
        "tray.msg.opened_release": "已打开 v{ver} 发布页",
        "tray.msg.update_cancelled": "已取消更新（最新版本 v{ver}）",
        "tray.msg.check_update_failed": "检查更新失败，请稍后重试",
        "tray.msg.up_to_date": "当前已是最新版本 (v{ver})",
        "tray.msg.interval_changed": "已将自动刷新间隔调整为 {mins} 分钟",
        "tray.msg.refreshing": "正在刷新额度...",
        "tray.msg.checking_watches": "正在检查续跑托管...",
        "tray.msg.running_watch": "正在触发立即续跑...",
        "tray.msg.pausing_watch": "正在暂停托管...",
        "tray.msg.action_failed": "操作失败: {err}",
        "tray.msg.lang_changed": "语言已切换为中文",
        "tray.msg.quick_watch_ok": "已托管：{title}",
        "tray.msg.quick_watch_empty": "暂无新的可托管会话",
        "tray.msg.quick_watching": "正在托管最近活跃会话...",
        "tray.notify.updating_title": "TokenJuicer 正在更新",
        "tray.notify.watch_completed_title": "TokenJuicer · 续跑完成",
        "tray.notify.watch_completed_body": "托管会话 {wid} 已自动续跑完成",
        "tray.notify.watch_failed_title": "TokenJuicer · 续跑失败",
        "tray.notify.watch_failed_body": "托管会话 {wid} 续跑失败，请打开控制台查看",
        "tray.notify.watch_limited_title": "TokenJuicer · 再次限流",
        "tray.notify.watch_limited_body": "托管会话 {wid} 触发限流，已等待下次重置",
        "tray.update.dialog_title": "TokenJuicer 发现新版本",
        "tray.update.dialog_body": (
            "发现新版本 v{latest}（当前 v{current}）。\n\n"
            "是否立即下载、SHA256 校验并自动替换更新？\n"
            "更新完成后将自动重启 TokenJuicer。\n\n"
            "（点「否」打开 GitHub 发布页，点「取消」暂不更新）"
        ),
        "popover.syncing": "正在同步...",
        "popover.updated_at": "更新于 {time}",
        "popover.btn.refresh": "刷新",
        "popover.btn.open_web": "会话续跑台",
        "popover.btn.check_resume": "检查续跑",
        "popover.btn.update": "更新",
        "popover.btn.quit": "退出",
        "popover.btn.pause": "暂停",
        "popover.btn.resume_now": "续跑",
        "popover.btn.quick_watch": "⚡ 一键托管最近会话",
        "popover.label.win_5h": "5h 窗口",
        "popover.label.win_7d": "7d 周限",
        "popover.undetected_hint": "未检测到客户端或实时额度，运行后自动同步",
        "popover.label.watches": "续跑托管",
        "popover.label.empty_watches": "暂无托管续跑会话（点击下方打开会话续跑台）",
        "popover.label.auto_refresh": "自动刷新",
        "popover.label.auto_start": "登录时自动启动",
        "popover.label.keep_awake": "过夜值守（防休眠·照常锁屏）",
        "popover.label.language": "界面语言",
        "popover.interval.1m": "1分",
        "popover.interval.3m": "3分",
        "popover.interval.5m": "5分",
        "popover.interval.15m": "15分",
        "popover.lang.auto": "自动",
        "popover.lang.zh": "中文",
        "popover.lang.en": "EN",
        "pool.name.codex_5h": "Codex 5h×7d 池 (OpenAI)",
        "pool.name.antigravity_gemini": "Antigravity Gemini 5h×7d 池 (Google)",
        "pool.name.antigravity_3p": "Antigravity Claude/GPT 5h×7d 池 (Google)",
        "sched.reason.weekly_clamped": "周配额已归零，已触发周耗尽钳位（5h 槽位强制钳位 0%）",
        "sched.reason.cooldown": "限流冷却中（剩余 {m}m {s}s）",
        "sched.reason.weekly_hard_stop": "已触达 7 天周配额安全保护线，暂停后台榨汁以保留真人额度",
        "sched.reason.exhausted": "当前 5h 窗口已耗尽，等待窗口重置",
        "sched.reason.primer": "命中 {time} 早高峰相位对齐窗口，执行极简开窗点火",
        "sched.reason.sprint": "临期冲刺：距 5h 重置仅剩 {mins} 分钟且剩余 {pct}%，解锁保留水位",
        "sched.reason.human_active": "检测到真人正在活跃操作，5h 池后台任务立即避让",
        "sched.reason.throttle_light": "周消耗偏快，已降档为 {tier} 轻量执行",
        "sched.reason.weekly_throttled": "周消耗高于线性配速线，暂停 Codex 非临期后台榨汁",
        "sched.reason.pour_mode": "周重置前 24h 倾泻模式（POUR_MODE）",
        "sched.reason.night_run": "非工作时段无人满窗，允许执行异步任务",
        "sched.reason.idle_fill": "工作时段空闲且水位 ({rem}%) 高于保留线 ({reserve}%)",
        "sched.reason.reserved_human": "已触及白天真人保留水位（{reserve}%），留给实时交互",
        "api.err.min_one_pool": "至少保留 1 个显示的额度池",
        "api.err.negative_fee": "月费不能为负数",
        "api.err.invalid_billing_day": "每月续费日必须在 1 到 31 之间",
        "api.err.invalid_language": "不支持的语言选项，请使用 auto、zh 或 en",
        "api.err.bin_not_found": "找不到指定的可执行文件: {path}",
        "api.err.bin_not_exec": "该文件缺少可执行权限或不是有效可执行文件: {path}",
        "api.err.update_failed": "自动更新失败",
        "api.err.no_quick_watch": "暂无新的可托管会话",
    },
    "en": {
        "default.resume_prompt": "Quota has reset. Please continue the unfinished task based on current progress.",
        "usage.last_30d": "Last 30d",
        "usage.cycle_range": "Cycle {sm}/{sd}–{em}/{ed}",
        "usage.win_5h": "5h Window",
        "usage.win_7d": "7d Weekly",
        "usage.paid_back_ratio": "Paid back {ratio:.1f}×",
        "usage.payback_pct": "Payback {pct:.0f}%",
        "tray.syncing": "Syncing quotas...",
        "tray.no_pools": "No quota pools configured",
        "tray.not_started": "Unused",
        "tray.resetting_soon": "Resetting soon",
        "tray.reset_hm": "Resets in {h}h {m:02d}m",
        "tray.reset_dh": "Resets in {d}d {h}h",
        "tray.status.clamped": "Clamped",
        "tray.status.exhausted": "Empty",
        "tray.status.low": "Low",
        "tray.status.ok": "Healthy",
        "tray.status.undetected": "Not Detected",
        "tray.tag.estimate": " [Est]",
        "tray.tag.clamped": " [Clamped]",
        "tray.tag.awake": " [Keep-Awake]",
        "tray.watch.waiting_reset": "Waiting",
        "tray.watch.observing": "Watching",
        "tray.watch.needs_attention": "Review",
        "tray.watch.running": "Running",
        "tray.src.codex_rpc": "RPC",
        "tray.src.codex_cli": "CLI",
        "tray.src.antigravity_local": "Local Probe",
        "tray.src.antigravity_api": "Local API",
        "tray.src.agy_cli": "agy CLI",
        "tray.src.local": "Estimate",
        "tray.menu.show_panel": "Show Quota Panel",
        "tray.menu.open_web": "Open Web Console",
        "tray.menu.refresh": "Refresh Quotas",
        "tray.menu.watch_tick": "Check Resumes",
        "tray.menu.quick_watch": "⚡ Watch Latest Session",
        "tray.menu.keep_awake": "Overnight Guard (Keep Awake)",
        "tray.menu.auto_start": "Launch at Login",
        "tray.menu.check_updates": "Check for Updates",
        "tray.menu.quit": "Quit",
        "tray.msg.refreshed": "Quotas refreshed",
        "tray.msg.tick_done": "Check complete ({count} updates)",
        "tray.msg.paused": "Paused watch: {title}",
        "tray.msg.watch_not_found": "Watch not found",
        "tray.msg.checking_updates": "Checking GitHub releases...",
        "tray.msg.downloading_update": "Downloading & verifying v{ver}...",
        "tray.msg.replacing_update": "Replacing with v{ver} and restarting...",
        "tray.msg.update_failed": "Update failed: {err}",
        "tray.msg.opened_release": "Opened v{ver} release page",
        "tray.msg.update_cancelled": "Update cancelled (latest v{ver})",
        "tray.msg.check_update_failed": "Update check failed, please retry",
        "tray.msg.up_to_date": "You're up to date (v{ver})",
        "tray.msg.interval_changed": "Auto-refresh set to every {mins} min",
        "tray.msg.refreshing": "Refreshing quotas...",
        "tray.msg.checking_watches": "Checking resume queue...",
        "tray.msg.running_watch": "Triggering resume now...",
        "tray.msg.pausing_watch": "Pausing watch...",
        "tray.msg.action_failed": "Action failed: {err}",
        "tray.msg.lang_changed": "Language switched to English",
        "tray.msg.quick_watch_ok": "Watching: {title}",
        "tray.msg.quick_watch_empty": "No new sessions to watch",
        "tray.msg.quick_watching": "Adding latest session to watch...",
        "tray.notify.updating_title": "TokenJuicer Updating",
        "tray.notify.watch_completed_title": "TokenJuicer · Resumed",
        "tray.notify.watch_completed_body": "Session watch {wid} resumed successfully",
        "tray.notify.watch_failed_title": "TokenJuicer · Resume Failed",
        "tray.notify.watch_failed_body": "Session watch {wid} failed; open console for details",
        "tray.notify.watch_limited_title": "TokenJuicer · Rate Limited",
        "tray.notify.watch_limited_body": "Session watch {wid} hit limit; waiting for next reset",
        "tray.update.dialog_title": "TokenJuicer Update Available",
        "tray.update.dialog_body": (
            "New version v{latest} is available (current v{current}).\n\n"
            "Download, verify SHA256, and update automatically now?\n"
            "TokenJuicer will restart automatically after updating.\n\n"
            "(Click No to open GitHub Releases, or Cancel to skip)"
        ),
        "popover.syncing": "Syncing...",
        "popover.updated_at": "Updated {time}",
        "popover.btn.refresh": "Refresh",
        "popover.btn.open_web": "Console",
        "popover.btn.check_resume": "Check",
        "popover.btn.update": "Update",
        "popover.btn.quit": "Quit",
        "popover.btn.pause": "Pause",
        "popover.btn.resume_now": "Run",
        "popover.btn.quick_watch": "⚡ Watch Latest",
        "popover.label.win_5h": "5h Window",
        "popover.label.win_7d": "7d Weekly",
        "popover.undetected_hint": "Client or live quota not detected yet",
        "popover.label.watches": "Resume Queue",
        "popover.label.empty_watches": "No active watches (open Console below to add)",
        "popover.label.auto_refresh": "Auto Refresh",
        "popover.label.auto_start": "Launch at Login",
        "popover.label.keep_awake": "Overnight Guard (Keep Awake)",
        "popover.label.language": "Language",
        "popover.interval.1m": "1m",
        "popover.interval.3m": "3m",
        "popover.interval.5m": "5m",
        "popover.interval.15m": "15m",
        "popover.lang.auto": "Auto",
        "popover.lang.zh": "中文",
        "popover.lang.en": "EN",
        "pool.name.codex_5h": "Codex 5h×7d Pool (OpenAI)",
        "pool.name.antigravity_gemini": "Antigravity Gemini 5h×7d Pool (Google)",
        "pool.name.antigravity_3p": "Antigravity Claude/GPT 5h×7d Pool (Google)",
        "sched.reason.weekly_clamped": "Weekly quota depleted; 5h window clamped to 0%",
        "sched.reason.cooldown": "Rate-limit cooldown ({m}m {s}s remaining)",
        "sched.reason.weekly_hard_stop": "Hit 7-day weekly reserve guardrail; background tasks paused to preserve quota",
        "sched.reason.exhausted": "Current 5h window exhausted; waiting for reset",
        "sched.reason.primer": "In {time} morning primer window; firing lightweight window-start probe",
        "sched.reason.sprint": "Last-minute sprint: {mins}m until 5h reset with {pct}% left; reserve unlocked",
        "sched.reason.human_active": "Active keyboard/mouse detected; background tasks yielding",
        "sched.reason.throttle_light": "Weekly pace ahead of schedule; throttled to {tier}",
        "sched.reason.weekly_throttled": "Weekly usage above linear pace; non-sprint Codex background tasks paused",
        "sched.reason.pour_mode": "Final 24h before weekly reset (pour mode)",
        "sched.reason.night_run": "Off-hours idle window; background tasks enabled",
        "sched.reason.idle_fill": "Idle during work hours with quota ({rem}%) above reserve ({reserve}%)",
        "sched.reason.reserved_human": "Reached daytime interactive reserve ({reserve}%); holding for live use",
        "api.err.min_one_pool": "Keep at least 1 visible quota pool",
        "api.err.negative_fee": "Monthly fee cannot be negative",
        "api.err.invalid_billing_day": "Billing renewal day must be between 1 and 31",
        "api.err.invalid_language": "Unsupported language; use auto, zh, or en",
        "api.err.bin_not_found": "Executable not found: {path}",
        "api.err.bin_not_exec": "File is not executable: {path}",
        "api.err.update_failed": "Auto-update failed",
        "api.err.no_quick_watch": "No new sessions available to watch",
    },
}


def t(key: str, lang: str = "zh", **kwargs: Any) -> str:
    """Lookup localized string for key with optional format placeholders."""
    active = "en" if lang == "en" else "zh"
    template = TRANSLATIONS[active].get(key)
    if template is None:
        template = TRANSLATIONS["en"].get(key) or TRANSLATIONS["zh"].get(key) or key
    if kwargs:
        try:
            return template.format(**kwargs)
        except Exception:
            return template
    return template
