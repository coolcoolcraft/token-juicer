"""FastAPI local backend (127.0.0.1 only) for Tank & Harvest Dashboard."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from token_juicer.config import JuicerConfig
from token_juicer.engine import JuicerEngine
from token_juicer.models import PoolId, RecipeType, TaskPriority, WatchStatus
from token_juicer.recipes import enqueue_recipe
from token_juicer.report import generate_morning_report
from token_juicer.sessions import list_external_sessions, list_product_sessions


def _resolve_static_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "token_juicer" / "web" / "static"
        if bundled.is_dir():
            return bundled
    return Path(__file__).parent / "static"


STATIC_DIR = _resolve_static_dir()


class CreateTaskRequest(BaseModel):
    recipe: RecipeType = RecipeType.KNOWLEDGE_REFINERY
    title: str
    prompt: str
    target_pool: Optional[PoolId] = None
    priority: int = TaskPriority.P2_EVERGREEN.value
    repo_path: Optional[str] = None
    test_cmd: Optional[str] = None


class CreateWatchRequest(BaseModel):
    pool_id: PoolId
    provider: str = "codex"
    session_id: str
    session_title: str
    cwd: Optional[str] = None
    model_override: Optional[str] = None
    resume_prompt: str = "额度已重置，请基于当前进度继续完成刚才未完成的任务。"
    min_remaining_pct: float = 15.0
    auto_repeat_on_limit: bool = True
    max_resumes: int = 5
    wait_for_next_reset: bool = True
    ssh_host: Optional[str] = None


def create_app(config: Optional[JuicerConfig] = None, dry_run: bool = False) -> FastAPI:
    cfg = config or JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=dry_run)

    app = FastAPI(title="TokenJuicer Local Dashboard", version="0.1.0")

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(content=html)

    @app.get("/api/status")
    def get_status() -> dict:
        now = datetime.now().astimezone()
        human_active = engine.human_monitor.is_human_active()
        evals = engine.evaluate_all_pools(now=now, human_active=human_active)
        pools_by_id = {p.pool_id: p for p in engine.db.list_pools()}

        pool_cards = []
        for ev in evals:
            p = pools_by_id[ev.pool_id]
            avail, avail_msg = engine.drivers[ev.pool_id].is_available()
            pool_cards.append(
                {
                    "pool_id": p.pool_id.value,
                    "display_name": p.display_name,
                    "window_type": p.window_type,
                    "probe_source": ev.probe_source,
                    "decision": ev.decision.value,
                    "can_execute": ev.can_execute,
                    "weekly_pace": ev.weekly_pace.value,
                    "window_remaining_pct": ev.window_remaining_pct,
                    "weekly_remaining_pct": ev.weekly_remaining_pct,
                    "seconds_to_window_reset": ev.seconds_to_window_reset,
                    "seconds_to_weekly_reset": ev.seconds_to_weekly_reset,
                    "clamped_by_weekly": ev.clamped_by_weekly,
                    "recommended_model_tier": ev.recommended_model_tier,
                    "model_groups": p.model_groups,
                    "reason": ev.reason,
                    "driver_available": avail,
                    "driver_status": avail_msg,
                }
            )
        return {
            "now": now.isoformat(),
            "dry_run": engine.dry_run,
            "human_active": human_active,
            "pools": pool_cards,
        }

    @app.post("/api/probe")
    def run_probe() -> dict:
        readings = engine.probe_chain.sync_pools(engine.db)
        return {
            "synced": len(readings),
            "readings": [r.model_dump(mode="json") for r in readings],
        }

    @app.get("/api/tasks")
    def list_tasks() -> dict:
        tasks = engine.db.list_tasks(limit=100)
        return {"tasks": [t.model_dump(mode="json") for t in tasks]}

    @app.post("/api/tasks")
    def create_task(req: CreateTaskRequest) -> dict:
        created = enqueue_recipe(
            db=engine.db,
            recipe=req.recipe,
            title=req.title,
            prompt=req.prompt,
            target_pool=req.target_pool,
            priority=req.priority,
            repo_path=req.repo_path or None,
            test_cmd=req.test_cmd or None,
        )
        return {"created": [t.model_dump(mode="json") for t in created]}

    @app.post("/api/tasks/{task_id}/harvest")
    def harvest_task(task_id: str) -> dict:
        try:
            res = engine.harvest_task(task_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "merged": res.merged,
            "message": res.message,
            "manual_command": res.manual_command,
        }

    @app.post("/api/tasks/{task_id}/discard")
    def discard_task(task_id: str) -> dict:
        try:
            engine.discard_task(task_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"ok": True}

    @app.post("/api/tick")
    def run_tick() -> dict:
        actions = engine.tick(human_active=False)
        return {"actions": actions}

    @app.post("/api/primer")
    def run_primer() -> dict:
        results = engine.fire_primer()
        return {"results": results}

    @app.get("/api/report")
    def get_report() -> dict:
        path = generate_morning_report(engine.db, cfg)
        return {"path": str(path), "markdown": path.read_text(encoding="utf-8")}

    @app.get("/api/events")
    def get_events() -> dict:
        events = engine.db.list_events(limit=30)
        return {"events": [e.model_dump(mode="json") for e in events]}

    @app.get("/api/sessions")
    def get_sessions(
        product: Optional[str] = None,
        limit: int = 10,
        cursor: Optional[str] = None,
    ) -> dict:
        if product in ("codex", "antigravity"):
            res = list_product_sessions(product, limit=limit, cursor=cursor)
            return {
                "product": product,
                "sessions": [s.model_dump(mode="json") for s in res["sessions"]],
                "next_cursor": res["next_cursor"],
                "has_more": res["has_more"],
            }
        items = list_external_sessions(limit=limit)
        return {
            "product": None,
            "sessions": [s.model_dump(mode="json") for s in items],
            "next_cursor": None,
            "has_more": False,
        }

    @app.get("/api/sidecar")
    def sidecar_state() -> dict:
        from token_juicer.agy_sidecar import sidecar_alive

        return {"alive": sidecar_alive()}

    @app.get("/api/providers")
    def list_providers() -> dict:
        from token_juicer.platform import get_platform

        items = []
        for plugin in engine.registry.list_providers():
            specs = [s.model_dump(mode="json") for s in plugin.pool_specs(cfg)]
            items.append(
                {
                    "provider_id": plugin.provider_id,
                    "display_name": plugin.display_name,
                    "capabilities": sorted(plugin.capabilities),
                    "pools": specs,
                }
            )
        return {
            "platform": get_platform().name,
            "providers": items,
        }

    @app.get("/api/watches")
    def list_watches() -> dict:
        items = engine.db.list_watches(limit=50)
        return {"watches": [w.model_dump(mode="json") for w in items]}

    @app.post("/api/watches")
    def create_watch(req: CreateWatchRequest) -> dict:
        watch = engine.create_session_watch(
            pool_id=req.pool_id,
            provider=req.provider,
            session_id=req.session_id,
            session_title=req.session_title,
            resume_prompt=req.resume_prompt,
            cwd=req.cwd or None,
            model_override=req.model_override or None,
            min_remaining_pct=req.min_remaining_pct,
            auto_repeat_on_limit=req.auto_repeat_on_limit,
            max_resumes=req.max_resumes,
            wait_for_next_reset=req.wait_for_next_reset,
            ssh_host=req.ssh_host or None,
        )
        return {"watch": watch.model_dump(mode="json")}

    @app.post("/api/watches/tick")
    def tick_watches() -> dict:
        actions = engine.check_watches()
        return {"actions": actions}

    @app.post("/api/watches/{watch_id}/pause")
    def pause_watch(watch_id: str) -> dict:
        w = engine.db.get_watch(watch_id)
        if w is None:
            raise HTTPException(status_code=404, detail=f"Watch not found: {watch_id}")
        w.status = WatchStatus.PAUSED
        w.updated_at = datetime.now().astimezone()
        engine.db.update_watch(w)
        return {"watch": w.model_dump(mode="json")}

    @app.post("/api/watches/{watch_id}/resume")
    def resume_watch(watch_id: str) -> dict:
        w = engine.db.get_watch(watch_id)
        if w is None:
            raise HTTPException(status_code=404, detail=f"Watch not found: {watch_id}")
        w.status = WatchStatus.WAITING_RESET
        w.updated_at = datetime.now().astimezone()
        engine.db.update_watch(w)
        return {"watch": w.model_dump(mode="json")}

    @app.post("/api/watches/{watch_id}/run-now")
    def run_watch_now(watch_id: str) -> dict:
        if engine.db.get_watch(watch_id) is None:
            raise HTTPException(status_code=404, detail=f"Watch not found: {watch_id}")
        actions = engine.check_watches(force_watch_id=watch_id)
        return {"actions": actions}

    @app.delete("/api/watches/{watch_id}")
    def delete_watch(watch_id: str) -> dict:
        if not engine.db.delete_watch(watch_id):
            raise HTTPException(status_code=404, detail=f"Watch not found: {watch_id}")
        return {"ok": True}

    return app
