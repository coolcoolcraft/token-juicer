"""Typer CLI & macOS launchd helper for TokenJuicer."""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

import typer
import uvicorn
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from token_juicer.config import JuicerConfig
from token_juicer.discovery import (
    codex_auth_status,
    describe_codex_binary,
    find_agy_binary,
    find_antigravity_ide_binary,
    find_codex_binary,
)
from token_juicer.engine import JuicerEngine
from token_juicer.models import PoolId, RecipeType, TaskPriority, WatchStatus
from token_juicer.recipes import enqueue_recipe
from token_juicer.report import generate_morning_report
from token_juicer.sessions import list_external_sessions
from token_juicer.web.server import create_app


def configure_stdio_utf8() -> None:
    """Force UTF-8 on stdout/stderr when possible (avoids GBK crashes on Chinese Windows)."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is None:
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


configure_stdio_utf8()

app = typer.Typer(help="TokenJuicer: 主流 AI 订阅本地额度监控与断点续跑调度器")
console = Console(emoji=not sys.platform.startswith("win"))


def _create_loopback_sockets(port: int) -> list[socket.socket]:
    """Bind strictly to loopback IPv4 (127.0.0.1) and IPv6 (::1) when available."""
    sockets: list[socket.socket] = []

    v4 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    v4.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        v4.bind(("127.0.0.1", port))
        v4.listen(128)
        sockets.append(v4)
    except OSError:
        v4.close()
        raise

    if getattr(socket, "has_ipv6", False):
        v6 = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        try:
            v6.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "IPV6_V6ONLY"):
                v6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            v6.bind(("::1", port))
            v6.listen(128)
            sockets.append(v6)
        except OSError:
            v6.close()

    return sockets


def serve_web_server(
    cfg: JuicerConfig,
    port: int = 8765,
    dry_run: bool = False,
    quiet: bool = False,
) -> None:
    """Run embedded FastAPI dashboard on loopback IPv4+IPv6, safe under Windows GBK / --windowed."""
    fastapi_app = create_app(cfg, dry_run=dry_run)
    sockets = _create_loopback_sockets(port)
    headless = quiet or sys.stdout is None or sys.stderr is None
    config_kwargs: dict = {
        "app": fastapi_app,
        "host": "127.0.0.1",
        "port": port,
        "access_log": not headless,
        "log_level": "warning" if headless else "info",
    }
    if headless:
        config_kwargs["log_config"] = None
    server = uvicorn.Server(uvicorn.Config(**config_kwargs))
    try:
        server.run(sockets=sockets)
    finally:
        for sock in sockets:
            try:
                sock.close()
            except OSError:
                pass


def _fmt_seconds(sec: Optional[int]) -> str:
    if sec is None:
        return "未开窗"
    h, rem = divmod(sec, 3600)
    m = rem // 60
    return f"{h}h {m:02d}m"


@app.command()
def doctor() -> None:
    """检查本地运行环境与三大官方执行通道状态。"""
    is_win = sys.platform.startswith("win")
    is_mac = sys.platform == "darwin"
    table = Table(title="TokenJuicer 环境与通道体检")
    table.add_column("组件", style="cyan")
    table.add_column("状态", style="bold")
    table.add_column("说明 / 安装指引")

    git_bin = shutil.which("git")
    table.add_row(
        "git",
        "[green]已就绪[/green]" if git_bin else "[yellow]未检测到[/yellow]",
        git_bin or "Git Worktree 隔离必需（请安装 Git 并加入 PATH）",
    )

    # Codex: distinguish not installed / installed not logged in / bundled (not in PATH) / ready
    codex_info = codex_auth_status()
    codex_bin = codex_info.get("binary")
    codex_in_path = bool(codex_info.get("in_path"))
    codex_logged_in = bool(codex_info.get("logged_in"))
    if codex_bin:
        desc = describe_codex_binary(str(codex_bin))
        if not codex_logged_in:
            table.add_row(
                "codex (OpenAI)",
                "[yellow]已安装未登录[/yellow]",
                f"{desc}；未检测到有效 ~/.codex/auth.json，请打开 Codex 桌面端登录或执行 codex login",
            )
        elif not codex_in_path:
            table.add_row(
                "codex (OpenAI)",
                "[green]已就绪（内置 CLI）[/green]",
                f"{desc}（已登录；不在系统 PATH 中，但 TokenJuicer 可直接调用）",
            )
        else:
            table.add_row("codex (OpenAI)", "[green]已就绪[/green]", desc)
    else:
        codex_hint = (
            "安装 Microsoft Store 版 Codex / ChatGPT 桌面端，或 `npm i -g @openai/codex && codex login`"
            if is_win
            else "安装 ChatGPT / Codex 桌面端，或 `npm i -g @openai/codex && codex login`"
        )
        table.add_row("codex (OpenAI)", "[yellow]未安装[/yellow]", codex_hint)

    # Antigravity local language_server (zero-CLI) & optional agy CLI
    from token_juicer.probes.antigravity_local import discover_antigravity_language_servers

    local_ls = discover_antigravity_language_servers()
    agy_bin = find_agy_binary()
    agy_ide = find_antigravity_ide_binary()

    if local_ls:
        hub_count = sum(1 for c in local_ls if c.source_kind == "hub_file")
        ls_desc = (
            f"检测到 {hub_count} 个 Antigravity Hub 发现文件（daemon/hub_*.json），可直接免 CLI 读取双池水位"
            if hub_count
            else f"检测到 {len(local_ls)} 个本地 language_server 进程，可直接读取双池水位（无需 agy CLI）"
        )
        table.add_row(
            "Antigravity 本地探针 (免 CLI)",
            "[green]已就绪（运行中）[/green]",
            ls_desc,
        )
    elif agy_ide:
        table.add_row(
            "Antigravity 本地探针 (免 CLI)",
            "[green]已检测到客户端[/green]",
            f"{agy_ide}（打开客户端即可自动读取水位；续跑请启用 Automations 续跑桥）",
        )
    else:
        table.add_row(
            "Antigravity 本地探针 (免 CLI)",
            "[yellow]未检测到运行进程[/yellow]",
            "打开 Antigravity 桌面端或 Antigravity IDE 即可自动免 CLI 读取双池水位",
        )

    if agy_bin:
        table.add_row("agy CLI (可选 · 离线探针/裁判)", "[green]已就绪[/green]", agy_bin)
    else:
        if is_win:
            agy_hint = "可选：开着 Antigravity 桌面端/IDE 即可免 CLI 读水位；安装 agy.exe 后关掉客户端也能离线探针"
        elif is_mac:
            agy_hint = "可选（客户端打开时已免 CLI 读水位）：brew install --cask antigravity-cli"
        else:
            agy_hint = "可选：开着 Antigravity 客户端即可免 CLI 读水位，或安装 agy CLI"
        table.add_row("agy CLI (可选 · 离线探针/裁判)", "[dim]未安装（可选）[/dim]", agy_hint)

    agy_ls = bool(os.environ.get("ANTIGRAVITY_LS_ADDRESS") and os.environ.get("ANTIGRAVITY_CSRF_TOKEN"))
    if agy_ls:
        table.add_row(
            "Antigravity Conversation API",
            "[green]已就绪（桌面端终端）[/green]",
            "Antigravity Local API (ConversationService) 已注入当前环境",
        )
    console.print(table)


@app.command()
def probe() -> None:
    """执行两级探针链（Native RPC/CLI -> Local），同步各池真实水位。"""
    cfg = JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=False)
    readings = engine.probe_chain.sync_pools(engine.db)
    if not readings:
        console.print("[yellow]未检测到原生探针输出（codex RPC / agy），继续沿用本地 SQLite 账本。[/yellow]")
        return
    for r in readings:
        console.print(
            f"[green]✓[/green] {r.pool_id.value} [{r.source}] "
            f"5h/day_used={r.primary_used_pct}% weekly_used={r.secondary_used_pct}% groups={r.model_groups}"
        )


@app.command()
def status(
    json_output: bool = typer.Option(
        False, "--json", help="以 JSON 格式输出当前所有算力池与活跃托管状态"
    ),
    run_probe: bool = typer.Option(
        False, "--probe", help="输出前先执行一次 L1/L2 探针同步"
    ),
) -> None:
    """查看三大算力池当前水位、周配速、钳位状态与队列统计。"""
    import json
    from datetime import datetime

    cfg = JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=False)
    now = datetime.now().astimezone()
    if run_probe:
        engine.sync_probes(now=now)
    evals = engine.evaluate_all_pools(now=now)
    pools = {p.pool_id: p for p in engine.db.list_pools()}

    if json_output:
        payload = {
            "now": now.isoformat(),
            "visible_pools": [
                p.value if hasattr(p, "value") else str(p)
                for p in cfg.effective_visible_pools()
            ],
            "pools": [
                {
                    "pool_id": ev.pool_id.value,
                    "display_name": (
                        pools[ev.pool_id].display_name
                        if ev.pool_id in pools
                        else ev.pool_id.value
                    ),
                    "probe_source": ev.probe_source,
                    "window_remaining_pct": round(float(ev.window_remaining_pct), 2),
                    "weekly_remaining_pct": (
                        round(float(ev.weekly_remaining_pct), 2)
                        if ev.weekly_remaining_pct is not None
                        else None
                    ),
                    "window_reset_at": (
                        pools[ev.pool_id].window_reset_at.isoformat()
                        if ev.pool_id in pools and pools[ev.pool_id].window_reset_at
                        else None
                    ),
                    "weekly_reset_at": (
                        pools[ev.pool_id].weekly_reset_at.isoformat()
                        if ev.pool_id in pools and pools[ev.pool_id].weekly_reset_at
                        else None
                    ),
                    "clamped_by_weekly": bool(ev.clamped_by_weekly),
                    "decision": ev.decision.value,
                    "reason": ev.reason,
                }
                for ev in evals
            ],
        }
        print(json.dumps(payload, ensure_ascii=False))
        return

    table = Table(title="🍹 TokenJuicer 三大算力池实时水位")
    table.add_column("算力池", style="cyan")
    table.add_column("探针")
    table.add_column("决策", style="bold")
    table.add_column("当前窗口剩余")
    table.add_column("重置倒计时")
    table.add_column("7d 周剩余")
    table.add_column("说明")

    for ev in evals:
        p = pools[ev.pool_id]
        wk = f"{ev.weekly_remaining_pct:.0f}% ({ev.weekly_pace.value})" if ev.weekly_remaining_pct is not None else "无周上限"
        win_str = f"{ev.window_remaining_pct:.0f}%" + (" [周钳位]" if ev.clamped_by_weekly else "")
        probe_label = "[yellow]local (本地估算)[/yellow]" if ev.probe_source == "local" else ev.probe_source
        table.add_row(
            p.display_name,
            probe_label,
            ev.decision.value,
            win_str,
            _fmt_seconds(ev.seconds_to_window_reset),
            wk,
            ev.reason,
        )
    console.print(table)
    tasks = engine.db.list_tasks(limit=200)
    queued = sum(1 for t in tasks if t.status.value in ("queued", "deferred"))
    ready = sum(1 for t in tasks if t.status.value == "harvest_ready")
    console.print(f"任务统计：排队中 [cyan]{queued}[/cyan] · 待收菜 [green]{ready}[/green] · 数据目录 `{cfg.home_dir}`")


@app.command()
def add(
    recipe: RecipeType = typer.Option(RecipeType.KNOWLEDGE_REFINERY, "--recipe", "-r"),
    title: str = typer.Option(..., "--title", "-t"),
    prompt: str = typer.Option(..., "--prompt", "-p"),
    pool: Optional[PoolId] = typer.Option(None, "--pool"),
    priority: int = typer.Option(TaskPriority.P2_EVERGREEN.value, "--priority"),
    repo: Optional[str] = typer.Option(None, "--repo"),
    test_cmd: Optional[str] = typer.Option(None, "--test-cmd"),
) -> None:
    """投喂一个新的榨汁配方任务（dual_prototype 将自动创建成对 A/B 任务）。"""
    cfg = JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=False)
    created = enqueue_recipe(
        db=engine.db,
        recipe=recipe,
        title=title,
        prompt=prompt,
        target_pool=pool,
        priority=priority,
        repo_path=repo,
        test_cmd=test_cmd,
    )
    for t in created:
        console.print(f"[green]✓ 已入队[/green] `{t.task_id}` -> `{t.target_pool.value}` | {t.title}")


@app.command("feed-inbox")
def feed_inbox() -> None:
    """扫描 `~/.token_juicer/inbox/` 中的 `.md/.txt` 资料并批量入队精炼。"""
    cfg = JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=False)
    created = engine.ingest_inbox()
    console.print(f"已从 `{cfg.inbox_dir}` 扫描入队 [green]{len(created)}[/green] 份资料。")


@app.command()
def tick(
    dry_run: bool = typer.Option(False, "--dry-run", help="使用演练驱动安全模拟完整流程"),
    ignore_human: bool = typer.Option(True, "--ignore-human/--respect-human"),
) -> None:
    """立即执行一次调度心跳。"""
    cfg = JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=dry_run)
    actions = engine.tick(human_active=False if ignore_human else None)
    for a in actions:
        console.print(a)


@app.command()
def primer(
    dry_run: bool = typer.Option(False, "--dry-run"),
    pool: Optional[PoolId] = typer.Option(None, "--pool"),
) -> None:
    """手动触发 5h 窗口相位对齐开窗点火（模拟 06:30 开窗）。"""
    cfg = JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=dry_run)
    res = engine.fire_primer(pool_id=pool)
    for item in res:
        console.print(item)


@app.command()
def daemon(
    interval: int = typer.Option(600, "--interval", help="心跳间隔秒数（默认 600s）"),
    dry_run: bool = typer.Option(False, "--dry-run"),
) -> None:
    """启动前台本地守护循环（Ctrl+C 优雅退出）。"""
    cfg = JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=dry_run)
    stop = False

    def _handle_sig(_signum, _frame) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)
    console.print(f"🍹 TokenJuicer 守护进程已启动（间隔 {interval}s，dry_run={dry_run}）。按 Ctrl+C 退出。")
    while not stop:
        actions = engine.tick()
        console.print(f"[dim]{time.strftime('%H:%M:%S')}[/dim] tick -> {actions}")
        for _ in range(interval):
            if stop:
                break
            time.sleep(1)
    console.print("守护进程已安全停止。")


@app.command()
def harvest(task_id: str) -> None:
    """安全收菜指定任务（若主工作区有未提交改动，将拒绝强合并并给出手动命令）。"""
    cfg = JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=True)
    res = engine.harvest_task(task_id)
    style = "green" if res.merged else "yellow"
    console.print(f"[{style}]{res.message}[/{style}]")
    if res.manual_command:
        console.print(f"手动执行：`{res.manual_command}`")


@app.command()
def discard(task_id: str) -> None:
    """丢弃任务并彻底清理隔离 Git Worktree 与临时分支。"""
    cfg = JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=True)
    engine.discard_task(task_id)
    console.print(f"[red]已丢弃并清理任务[/red] `{task_id}`")


@app.command()
def report() -> None:
    """生成并展示今日早安收菜 Markdown 战报。"""
    cfg = JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=True)
    path = generate_morning_report(engine.db, cfg)
    console.print(Panel(path.read_text(encoding="utf-8"), title=f"早报已写入 {path}"))


@app.command()
def tray(
    port: int = typer.Option(8765, "--port", help="本地控制台端口"),
    interval: int = typer.Option(180, "--interval", help="水位自动刷新间隔秒数"),
    keep_awake: bool = typer.Option(False, "--keep-awake", help="启动时即开启过夜防休眠"),
    dry_run: bool = typer.Option(False, "--dry-run"),
) -> None:
    """启动轻量系统托盘（控制台调试入口；Windows 桌面日常请运行无控制台的 TokenJuicer.exe）。"""
    from token_juicer.tray import run_tray

    try:
        run_tray(
            port=port,
            refresh_interval=interval,
            keep_awake=keep_awake,
            dry_run=dry_run,
            web_starter=lambda cfg, p, dr: serve_web_server(cfg, port=p, dry_run=dr, quiet=True),
        )
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc


@app.command()
def web(
    port: int = typer.Option(8765, "--port"),
    dry_run: bool = typer.Option(False, "--dry-run"),
) -> None:
    """启动本地 Web 水箱仪表盘与断点续跑台（严格仅监听本机回环 127.0.0.1 / ::1）。"""
    cfg = JuicerConfig.load()
    console.print(f"TokenJuicer 本地控制台: http://127.0.0.1:{port} (dry_run={dry_run})")
    serve_web_server(cfg, port=port, dry_run=dry_run, quiet=False)


@app.command()
def sessions(
    limit: int = typer.Option(20, "--limit", help="每个来源最多列出的会话数量"),
) -> None:
    """列出本机 Codex 桌面端、agy CLI 与 Antigravity 桌面端的最近会话（用于手动选择续跑托管）。"""
    items = list_external_sessions(limit=limit)
    if not items:
        console.print("[yellow]未检测到可用会话。[/yellow]")
        return
    table = Table(title="💬 本机最近会话列表（可手动选择托管续跑）")
    table.add_column("来源", style="cyan")
    table.add_column("建议池")
    table.add_column("标题")
    table.add_column("工作目录")
    table.add_column("Session ID", style="dim")

    for s in items:
        table.add_row(
            s.provider,
            s.pool_id.value,
            s.title[:40],
            (s.cwd or "—")[-32:],
            s.session_id,
        )
    console.print(table)


@app.command("watch-add")
def watch_add(
    session_id: str = typer.Option(..., "--session", "-s", help="目标会话 ID"),
    pool: PoolId = typer.Option(PoolId.CODEX_5H, "--pool", help="目标算力池"),
    provider: Optional[str] = typer.Option(None, "--provider", help="codex | agy_cli | antigravity_desktop"),
    title: str = typer.Option("未命名会话", "--title", "-t"),
    cwd: Optional[str] = typer.Option(None, "--cwd"),
    prompt: str = typer.Option(
        "额度已重置，请基于当前进度继续完成刚才未完成的任务。",
        "--prompt",
        "-p",
    ),
    model: Optional[str] = typer.Option(None, "--model"),
    min_pct: float = typer.Option(15.0, "--min-pct"),
    max_resumes: int = typer.Option(5, "--max-resumes"),
    wait_reset: bool = typer.Option(True, "--wait-reset/--immediate"),
) -> None:
    """将指定会话加入断点续跑托管队列。"""
    cfg = JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=False)
    prov = provider or ("codex" if pool == PoolId.CODEX_5H else "agy_cli")
    watch = engine.create_session_watch(
        pool_id=pool,
        provider=prov,
        session_id=session_id,
        session_title=title,
        resume_prompt=prompt,
        cwd=cwd,
        model_override=model,
        min_remaining_pct=min_pct,
        max_resumes=max_resumes,
        wait_for_next_reset=wait_reset,
    )
    until = watch.wait_until.strftime("%H:%M:%S") if watch.wait_until else "额度达标即触发"
    console.print(
        f"[green]✓ 已托管续跑[/green] `{watch.watch_id}` | {watch.pool_id.value} | "
        f"{watch.session_title} | 预计触发: {until}"
    )


@app.command()
def watches() -> None:
    """查看所有会话断点续跑托管队列。"""
    cfg = JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=True)
    items = engine.db.list_watches(limit=50)
    if not items:
        console.print("当前没有托管中的续跑会话。")
        return
    table = Table(title="⏳ TokenJuicer 会话断点续跑队列")
    table.add_column("Watch ID", style="cyan")
    table.add_column("算力池")
    table.add_column("会话标题")
    table.add_column("状态", style="bold")
    table.add_column("预计触发")
    table.add_column("续跑次数")
    table.add_column("备注")

    for w in items:
        until = w.wait_until.strftime("%m-%d %H:%M") if w.wait_until else "就绪即触发"
        note = w.last_error or (w.last_output[:45] + "..." if w.last_output else "—")
        table.add_row(
            w.watch_id,
            w.pool_id.value,
            w.session_title[:28],
            w.status.value,
            until,
            f"{w.resume_count}/{w.max_resumes}",
            note,
        )
    console.print(table)


@app.command("watch-tick")
def watch_tick(
    dry_run: bool = typer.Option(False, "--dry-run"),
    watch_id: Optional[str] = typer.Option(None, "--watch-id", help="强制立即执行指定 Watch"),
) -> None:
    """检查并触发已到重置时间且水位回血的托管会话。"""
    cfg = JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=dry_run)
    actions = engine.check_watches(force_watch_id=watch_id)
    if not actions:
        console.print("暂无待续跑的会话。")
        return
    for a in actions:
        console.print(a)


@app.command("watch-pause")
def watch_pause(
    watch_id: str = typer.Argument(..., help="要暂停的 Watch ID"),
) -> None:
    """暂停指定托管会话的自动续跑。"""
    from datetime import datetime

    cfg = JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=True)
    w = engine.db.get_watch(watch_id)
    if w is None:
        console.print(f"[red]未找到 Watch[/red] `{watch_id}`")
        raise typer.Exit(code=1)
    w.status = WatchStatus.PAUSED
    w.updated_at = datetime.now().astimezone()
    engine.db.update_watch(w)
    console.print(f"[yellow]已暂停续跑[/yellow] `{watch_id}` ({w.session_title})")


@app.command("watch-quick")
def watch_quick(
    product: Optional[str] = typer.Option(None, "--product", help="限定产品 (codex | antigravity)"),
    json_output: bool = typer.Option(False, "--json", help="以 JSON 格式输出结果"),
) -> None:
    """一键托管最近一条尚未在活跃队列中的活跃会话。"""
    import json

    cfg = JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=False)
    watch = engine.quick_watch_latest_session(product=product)
    if json_output:
        if watch is None:
            print(json.dumps({"ok": False, "reason": "暂无新的可托管会话"}, ensure_ascii=False))
        else:
            print(json.dumps({"ok": True, "watch": watch.model_dump(mode="json")}, ensure_ascii=False))
        return
    if watch is None:
        console.print("[yellow]暂无新的可托管会话。[/yellow]")
        return
    console.print(
        f"[green]✓ 已一键托管[/green] `{watch.watch_id}` | {watch.pool_id.value} | {watch.session_title}"
    )


@app.command("sidecar-install")
def sidecar_install(
    ssh: Optional[str] = typer.Option(
        None, "--ssh", help="部署到远程 SSH 主机（例如 my-dev-box）"
    ),
) -> None:
    """安装 Antigravity 官方 Sidecar（续跑桥），用于锁屏或远程 SSH 时直发桌面端原会话。"""
    from token_juicer.agy_sidecar import (
        install_remote_sidecar,
        install_sidecar,
        remote_sidecar_alive,
        sidecar_alive,
    )

    if ssh:
        target = install_remote_sidecar(ssh)
        console.print(f"[green]✓ 已部署远程 Sidecar: {target}[/green]")
        if remote_sidecar_alive(ssh):
            console.print(f"[green]✓ 远程主机 {ssh} Sidecar 已在运行[/green]")
        else:
            console.print(
                f"[yellow]下一步：在连接 {ssh} 的 Antigravity 窗口左侧 Automations 面板启用"
                "「TokenJuicer 续跑桥」（需你手动点一次启用）。[/yellow]"
            )
        return

    target = install_sidecar()
    console.print(f"[green]✓ 已写入 Sidecar: {target}[/green]")
    if sidecar_alive():
        console.print("[green]✓ Sidecar 已在运行[/green]")
    else:
        console.print(
            "[yellow]下一步：在 Antigravity 左侧栏 Automations 面板启用「TokenJuicer 续跑桥」"
            "（需你手动点一次启用）。[/yellow]"
        )


@app.command("sidecar-status")
def sidecar_status() -> None:
    """查看 Antigravity Sidecar 续跑桥是否在线。"""
    from token_juicer.agy_sidecar import sidecar_alive

    console.print("在线" if sidecar_alive() else "离线（未启用或未安装）")


@app.command("check-update")
def check_update(
    as_json: bool = typer.Option(False, "--json", help="以 JSON 格式输出版本检查结果"),
) -> None:
    """检查 GitHub Releases 是否有新版本。"""
    import json

    from token_juicer.updater import check_for_updates

    info = check_for_updates(force=True)
    if as_json:
        print(json.dumps(info, ensure_ascii=False))
        return
    if info.get("has_update"):
        console.print(
            f"[green]发现新版本 v{info['latest_version']}[/green]"
            f"（当前 v{info['current_version']}）：{info['release_url']}"
        )
        console.print("执行 `juicer update` 可一键下载、校验并自动替换更新。")
    elif info.get("error"):
        console.print(f"[yellow]检查更新失败：{info['error']}[/yellow]")
    else:
        console.print(f"当前已是最新版本 (v{info['current_version']})")


@app.command("update")
def update_app(
    yes: bool = typer.Option(False, "--yes", "-y", help="跳过交互确认（仅用于 GUI 已确认后的调用）"),
    tag: Optional[str] = typer.Option(None, "--tag", help="指定目标发布 tag（默认自动检查最新版本）"),
    as_json: bool = typer.Option(False, "--json", help="以 JSON 格式输出更新结果"),
) -> None:
    """下载、校验并自动替换更新到最新版本（默认先提示用户确认）。"""
    import json

    from token_juicer.updater import apply_update, check_for_updates

    target_tag = (tag or "").strip()
    if not target_tag:
        info = check_for_updates(force=True)
        if info.get("error"):
            if as_json:
                print(json.dumps({"ok": False, "error": info["error"]}, ensure_ascii=False))
            else:
                console.print(f"[yellow]检查更新失败：{info['error']}[/yellow]")
            raise typer.Exit(code=1)
        if not info.get("has_update"):
            msg = f"当前已是最新版本 (v{info['current_version']})"
            if as_json:
                print(json.dumps({"ok": True, "already_latest": True, "message": msg}, ensure_ascii=False))
            else:
                console.print(msg)
            return
        target_tag = str(info["latest_tag"])
        if not yes:
            console.print(
                f"发现新版本 [green]{target_tag}[/green]（当前 v{info['current_version']}）"
            )
            if not typer.confirm("确认下载、SHA256 校验并自动替换重启 TokenJuicer？", default=False):
                console.print("已取消更新。")
                return
    elif not yes:
        if not typer.confirm(f"确认下载 {target_tag} 并自动替换重启 TokenJuicer？", default=False):
            console.print("已取消更新。")
            return

    if not as_json:
        console.print(f"正在下载并校验 {target_tag}，请稍候...")
    res = apply_update(tag=target_tag)
    if as_json:
        print(json.dumps(res, ensure_ascii=False))
        if not res.get("ok"):
            raise typer.Exit(code=1)
        return
    if res.get("ok"):
        console.print(f"[green]✓ {res.get('message')}[/green]")
    else:
        console.print(f"[red]更新失败：{res.get('error')}[/red]")
        if res.get("release_url"):
            console.print(f"可手动前往发布页下载：{res['release_url']}")
        raise typer.Exit(code=1)


@app.command("service-config")
def service_config(
    write: bool = typer.Option(False, "--write", help="写入当前系统对应的后台定时任务配置文件"),
    platform_override: Optional[str] = typer.Option(
        None, "--platform", help="指定目标平台 (darwin | win32 | linux)，默认当前系统"
    ),
    interval: int = typer.Option(120, "--interval", help="巡检间隔秒数（默认 120s）"),
) -> None:
    """生成当前系统（macOS / Windows / Linux）对应的后台定时巡检配置。"""
    from token_juicer.platform import get_platform

    plat = get_platform(platform_override)
    uv_bin = shutil.which("uv") or ("uv.exe" if plat.name == "win32" else str(Path.home() / ".local" / "bin" / "uv"))
    project_dir = Path(__file__).resolve().parents[2]
    text, target, hint = plat.render_service_config(project_dir, uv_bin, interval_seconds=interval)

    if write:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        console.print(f"[green]已写入 ({plat.name})[/green] {target}")
        console.print(f"启用命令：`{hint}`")
    else:
        console.print(text)
        console.print(f"[dim]建议路径：{target} · 启用命令：{hint}[/dim]")


@app.command("launchd-plist")
def launchd_plist(
    write: bool = typer.Option(False, "--write", help="写入 ~/Library/LaunchAgents/com.tokenjuicer.agent.plist"),
    load: bool = typer.Option(False, "--load", help="写入后立即通过 launchctl 加载生效"),
) -> None:
    """输出（或写入并加载）macOS launchd 定时任务配置（每 2 分钟检查一次调度与续跑）。"""
    from token_juicer.platform.darwin import DarwinPlatform

    uv_bin = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv")
    project_dir = Path(__file__).resolve().parents[2]
    plist, target, hint = DarwinPlatform().render_service_config(project_dir, uv_bin, interval_seconds=120)
    if write or load:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(plist, encoding="utf-8")
        console.print(f"[green]已写入[/green] {target}")
        if load:
            subprocess.run(["launchctl", "unload", str(target)], capture_output=True, check=False)
            res = subprocess.run(["launchctl", "load", "-w", str(target)], capture_output=True, text=True, check=False)
            if res.returncode == 0:
                console.print("[green]✓ launchd 后台每 2 分钟自动巡检已启用[/green]")
            else:
                console.print(f"[yellow]launchctl load 返回 {res.returncode}[/yellow]: {res.stderr.strip()}")
        else:
            console.print(f"加载命令：`{hint}`")
    else:
        console.print(plist)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
