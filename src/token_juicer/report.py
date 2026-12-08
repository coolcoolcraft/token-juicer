"""Morning Harvest Markdown Report generator."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

from token_juicer.config import JuicerConfig
from token_juicer.db import JuicerDB
from token_juicer.models import TaskStatus
from token_juicer.scheduler import evaluate_pool


def generate_morning_report(
    db: JuicerDB, config: JuicerConfig, now: Optional[datetime] = None
) -> Path:
    ts = now or datetime.now().astimezone()
    config.ensure_dirs()
    date_str = ts.strftime("%Y-%m-%d")
    report_path = config.reports_dir / f"{date_str}.md"

    pools = db.list_pools()
    ready_tasks = db.list_tasks(status=TaskStatus.HARVEST_READY, limit=50)
    harvested_tasks = db.list_tasks(status=TaskStatus.HARVESTED, limit=20)
    failed_tasks = db.list_tasks(status=TaskStatus.FAILED, limit=20)
    events = db.list_events(limit=15)

    lines: list[str] = [
        f"# 🍹 TokenJuicer 早安收菜报（{date_str}）",
        "",
        f"> 生成时间：`{ts.strftime('%Y-%m-%d %H:%M:%S %Z')}`",
        "",
        "## 一、 三大算力池水位与周配速健康度",
        "",
        "| 算力池 | 探针来源 | 当前决策 | 窗口剩余 | 周配额剩余 | 说明 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]

    for p in pools:
        ev = evaluate_pool(p, config, ts, human_active=False)
        wk = f"{ev.weekly_remaining_pct:.0f}% ({ev.weekly_pace.value})" if ev.weekly_remaining_pct is not None else "无周上限"
        clamp_tag = " 🔒已钳位" if ev.clamped_by_weekly else ""
        lines.append(
            f"| **{p.display_name}** | `{ev.probe_source}` | `{ev.decision.value}` | "
            f"{ev.window_remaining_pct:.0f}%{clamp_tag} | {wk} | {ev.reason} |"
        )

    lines.extend(["", "## 二、 待收菜资产（Harvest Ready）", ""])
    if not ready_tasks:
        lines.append("- 暂无待收菜项目。")
    else:
        for t in ready_tasks:
            gate = (
                "✅ PASS"
                if t.test_passed is True
                else ("❌ FAIL" if t.test_passed is False else "—")
            )
            lines.append(f"### `{t.task_id}` · {t.title}")
            lines.append(
                f"- **配方**: `{t.recipe.value}` | **执行池**: `{t.target_pool.value}` | **测试门禁**: {gate}"
            )
            if t.branch_name:
                lines.append(f"- **隔离分支**: `{t.branch_name}`")
            if t.diff_summary:
                lines.append(f"- **Diff 摘要**: `{t.diff_summary.splitlines()[0]}`")
            if t.output_path:
                lines.append(f"- **产出文档**: `{t.output_path}`")
            lines.append(
                f"- **操作**: `juicer harvest {t.task_id}` 或 `juicer discard {t.task_id}`"
            )
            lines.append("")

    if harvested_tasks:
        lines.extend(["## 三、 已收菜记录", ""])
        for t in harvested_tasks[:10]:
            lines.append(f"- ✅ `{t.task_id}` {t.title} (`{t.target_pool.value}`)")
        lines.append("")

    if failed_tasks:
        lines.extend(["## 四、 失败或待排查任务", ""])
        for t in failed_tasks[:10]:
            lines.append(f"- ⚠️ `{t.task_id}` {t.title}: {t.error_message or '未知错误'}")
        lines.append("")

    lines.extend(["## 五、 最近调度与探针事件", ""])
    if not events:
        lines.append("- 暂无事件记录。")
    else:
        for e in events:
            pid = f"[{e.pool_id.value}] " if e.pool_id else ""
            lines.append(
                f"- `{e.created_at.strftime('%H:%M:%S')}` {pid}**{e.event_type}**: {e.message}"
            )

    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_path
