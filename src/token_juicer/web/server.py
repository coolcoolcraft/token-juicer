"""FastAPI local backend (127.0.0.1 only) for Tank & Harvest Dashboard."""

from __future__ import annotations

from contextlib import asynccontextmanager
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from token_juicer import __version__
from token_juicer.config import JuicerConfig
from token_juicer.engine import JuicerEngine
from token_juicer.i18n import SUPPORTED_LANGUAGE_SETTINGS, t
from token_juicer.models import GoalItem, PoolId, RecipeType, TaskPriority, WatchMode, WatchStatus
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
    min_weekly_remaining_pct: float = 1.0
    auto_repeat_on_limit: bool = True
    max_resumes: int = 5
    wait_for_next_reset: bool = False
    ssh_host: Optional[str] = None
    mode: WatchMode = WatchMode.SINGLE
    goal_text: Optional[str] = None
    goal_items: list[GoalItem] = []
    verify_cmd: Optional[str] = None
    initial_status: Optional[WatchStatus] = None


class UpdateWatchRequest(BaseModel):
    pool_id: Optional[PoolId] = None
    session_title: Optional[str] = None
    resume_prompt: Optional[str] = None
    min_remaining_pct: Optional[float] = None
    min_weekly_remaining_pct: Optional[float] = None
    max_resumes: Optional[int] = None
    wait_for_next_reset: Optional[bool] = None
    mode: Optional[WatchMode] = None
    goal_text: Optional[str] = None
    goal_items: Optional[list[GoalItem]] = None
    verify_cmd: Optional[str] = None
    restart: Optional[bool] = None


class SyncWatchGoalsRequest(BaseModel):
    apply: bool = False
    restart: bool = False


class AckActivityRequest(BaseModel):
    resume: bool = False


class SuggestedGoalsActionRequest(BaseModel):
    action: str = "adopt"  # "adopt" | "dismiss"
    goals: Optional[list[str]] = None


class ExtractGoalRequest(BaseModel):
    pool_id: PoolId
    session_id: str
    session_title: str = ""
    ssh_host: Optional[str] = None


class UpdateJudgeSettingsRequest(BaseModel):
    codex_judge_model: Optional[str] = None
    antigravity_judge_model: Optional[str] = None
    judge_confidence_threshold: Optional[float] = None


class UpdateBinarySettingsRequest(BaseModel):
    codex_bin: Optional[str] = None
    agy_bin: Optional[str] = None


class UpdateDisplaySettingsRequest(BaseModel):
    visible_pools: list[str]


class UpdateBillingSettingsRequest(BaseModel):
    codex_monthly_fee_usd: Optional[float] = None
    codex_billing_day: Optional[int] = None
    antigravity_monthly_fee_usd: Optional[float] = None
    antigravity_billing_day: Optional[int] = None


class UpdateLanguageSettingsRequest(BaseModel):
    language: str


class UpdateKeepAwakeSettingsRequest(BaseModel):
    auto_keep_awake_while_watching: bool


class InstallSidecarRequest(BaseModel):
    ssh_host: Optional[str] = None


class QuickWatchRequest(BaseModel):
    product: Optional[str] = None


def create_app(
    config: Optional[JuicerConfig] = None,
    dry_run: bool = False,
    watch_interval_seconds: int = 60,
    enable_background_watcher: Optional[bool] = None,
) -> FastAPI:
    cfg = config or JuicerConfig.load()
    engine = JuicerEngine(cfg, dry_run=dry_run)
    bg_watcher_enabled = (not dry_run) if enable_background_watcher is None else enable_background_watcher
    watch_lock = threading.Lock()
    keep_awake_lock = threading.Lock()
    stop_event = threading.Event()
    auto_keep_awake_active = False

    def _has_active_watches() -> bool:
        return bool(
            engine.db.list_watches(status=WatchStatus.WAITING_RESET, limit=1)
            or engine.db.list_watches(status=WatchStatus.OBSERVING, limit=1)
            or engine.db.list_watches(status=WatchStatus.RUNNING, limit=1)
        )

    def _sync_keep_awake() -> bool:
        nonlocal auto_keep_awake_active
        want = bool(engine.config.auto_keep_awake_while_watching) and _has_active_watches()
        with keep_awake_lock:
            if dry_run:
                auto_keep_awake_active = False
                return False
            from token_juicer.platform import get_platform

            plat = get_platform()
            if want and not auto_keep_awake_active:
                try:
                    auto_keep_awake_active = bool(plat.start_keep_awake())
                except Exception:
                    auto_keep_awake_active = False
            elif not want and auto_keep_awake_active:
                try:
                    plat.stop_keep_awake()
                except Exception:
                    pass
                auto_keep_awake_active = False
            return auto_keep_awake_active

    def _run_watch_check_bg(run_probes: bool = False) -> None:
        if not watch_lock.acquire(blocking=False):
            return
        try:
            if _has_active_watches():
                engine.check_watches(run_probes=run_probes)
        except Exception:
            pass
        finally:
            watch_lock.release()
            _sync_keep_awake()

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        nonlocal auto_keep_awake_active
        worker: Optional[threading.Thread] = None
        _sync_keep_awake()
        if bg_watcher_enabled and watch_interval_seconds > 0:
            def _loop() -> None:
                while not stop_event.wait(float(watch_interval_seconds)):
                    _run_watch_check_bg(run_probes=True)

            worker = threading.Thread(target=_loop, name="juicer-watch-loop", daemon=True)
            worker.start()
        try:
            yield
        finally:
            stop_event.set()
            if worker is not None:
                worker.join(timeout=2.0)
            with keep_awake_lock:
                if auto_keep_awake_active and not dry_run:
                    try:
                        from token_juicer.platform import get_platform

                        get_platform().stop_keep_awake()
                    except Exception:
                        pass
                    auto_keep_awake_active = False

    app = FastAPI(title="TokenJuicer Local Dashboard", version=__version__, lifespan=_lifespan)
    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(content=html)

    @app.get("/api/status")
    def get_status() -> dict:
        now = datetime.now().astimezone()
        lang = engine.config.effective_language()
        human_active = engine.human_monitor.is_human_active()
        evals = engine.evaluate_all_pools(now=now, human_active=human_active)
        pools_by_id = {p.pool_id: p for p in engine.db.list_pools()}

        pool_cards = []
        for ev in evals:
            p = pools_by_id[ev.pool_id]
            avail, avail_msg = engine.drivers[ev.pool_id].is_available()
            pool_name_key = f"pool.name.{p.pool_id.value}"
            localized_name = t(pool_name_key, lang)
            if localized_name == pool_name_key:
                localized_name = p.display_name
            pool_cards.append(
                {
                    "pool_id": p.pool_id.value,
                    "display_name": localized_name,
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
            "visible_pools": [p.value for p in engine.config.effective_visible_pools()],
            "language": engine.config.language,
            "effective_language": engine.config.effective_language(),
            "auto_keep_awake_while_watching": bool(engine.config.auto_keep_awake_while_watching),
            "keep_awake_active": bool(auto_keep_awake_active),
            "pools": pool_cards,
        }

    @app.post("/api/probe")
    def run_probe() -> dict:
        readings = engine.probe_chain.sync_pools(engine.db)
        watch_actions = []
        if _has_active_watches():
            with watch_lock:
                watch_actions = engine.check_watches(run_probes=False)
        return {
            "synced": len(readings),
            "readings": [r.model_dump(mode="json") for r in readings],
            "watch_actions": watch_actions,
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
    def sidecar_state(ssh_host: Optional[str] = None) -> dict:
        from token_juicer.agy_sidecar import remote_sidecar_alive, sidecar_alive, sidecar_dir

        norm_ssh = (ssh_host or "").strip()
        if norm_ssh:
            return {
                "alive": remote_sidecar_alive(norm_ssh),
                "ssh_host": norm_ssh,
            }
        return {
            "alive": sidecar_alive(),
            "installed": (sidecar_dir() / "sidecar.json").is_file(),
        }

    @app.post("/api/sidecar/install")
    def sidecar_install(req: Optional[InstallSidecarRequest] = None) -> dict:
        from token_juicer.agy_sidecar import (
            install_remote_sidecar,
            install_sidecar,
            remote_sidecar_alive,
            sidecar_alive,
        )

        ssh_host = (req.ssh_host or "").strip() if req else ""
        try:
            if ssh_host:
                target = install_remote_sidecar(ssh_host)
                alive = remote_sidecar_alive(ssh_host)
                return {"ok": True, "ssh_host": ssh_host, "path": target, "alive": alive}
            target_path = install_sidecar()
            return {"ok": True, "ssh_host": None, "path": str(target_path), "alive": sidecar_alive()}
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/api/version")
    def get_version(force: bool = False) -> dict:
        from token_juicer.updater import check_for_updates

        return check_for_updates(force=force)

    @app.post("/api/update/apply")
    def apply_self_update(req: Optional[dict] = None) -> dict:
        from token_juicer.updater import apply_update

        tag = None
        if isinstance(req, dict):
            raw_tag = req.get("tag")
            if isinstance(raw_tag, str) and raw_tag.strip():
                tag = raw_tag.strip()
        res = apply_update(tag=tag)
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error") or t("api.err.update_failed", engine.config.effective_language()))
        return res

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

    @app.post("/api/sessions/extract-goal")
    def extract_session_goal(req: ExtractGoalRequest) -> dict:
        goal_text, items = engine.extract_session_goal(
            pool_id=req.pool_id,
            session_id=req.session_id,
            session_title=req.session_title,
            ssh_host=(req.ssh_host or "").strip() or None,
        )
        return {
            "goal_text": goal_text,
            "items": [i.model_dump(mode="json") for i in items],
        }

    @app.get("/api/settings/judge")
    def get_judge_settings() -> dict:
        models: dict[str, list[dict[str, str]]] = {}
        for plugin in engine.registry.list_providers():
            models[plugin.provider_id] = plugin.list_available_models()
        return {
            "codex_judge_model": engine.config.codex_judge_model,
            "antigravity_judge_model": engine.config.antigravity_judge_model,
            "judge_confidence_threshold": engine.config.judge_confidence_threshold,
            "models": models,
        }

    @app.patch("/api/settings/judge")
    def update_judge_settings(req: UpdateJudgeSettingsRequest) -> dict:
        if req.codex_judge_model is not None:
            engine.config.codex_judge_model = req.codex_judge_model.strip() or None
        if req.antigravity_judge_model is not None:
            engine.config.antigravity_judge_model = req.antigravity_judge_model.strip() or None
        if req.judge_confidence_threshold is not None:
            engine.config.judge_confidence_threshold = max(
                0.5, min(1.0, float(req.judge_confidence_threshold))
            )
        engine.config.save_judge_settings()
        return {
            "codex_judge_model": engine.config.codex_judge_model,
            "antigravity_judge_model": engine.config.antigravity_judge_model,
            "judge_confidence_threshold": engine.config.judge_confidence_threshold,
        }

    def _binary_settings_payload() -> dict:
        from token_juicer.discovery import find_agy_binary, find_codex_binary

        def _resolve(override: Optional[str], fallback_fn) -> Optional[str]:
            if override:
                p = Path(override).expanduser()
                if p.is_file():
                    return str(p)
            return fallback_fn()

        return {
            "codex_bin": engine.config.codex_bin,
            "agy_bin": engine.config.agy_bin,
            "detected_codex": _resolve(engine.config.codex_bin, find_codex_binary),
            "detected_agy": _resolve(engine.config.agy_bin, find_agy_binary),
            "config_path": str(engine.config.home_dir / "config.toml"),
        }

    @app.get("/api/settings/binaries")
    def get_binary_settings() -> dict:
        return _binary_settings_payload()

    @app.patch("/api/settings/binaries")
    def update_binary_settings(req: UpdateBinarySettingsRequest) -> dict:
        from token_juicer.discovery import _is_executable_file

        for attr, raw in (("codex_bin", req.codex_bin), ("agy_bin", req.agy_bin)):
            if raw is None:
                continue
            cleaned = raw.strip().strip('"').strip("'").strip()
            if not cleaned:
                setattr(engine.config, attr, None)
                continue
            candidate = Path(cleaned).expanduser()
            # Convenience: allow macOS users to paste /path/to/Codex.app or ChatGPT.app
            if attr == "codex_bin" and candidate.is_dir() and candidate.name.endswith(".app"):
                for rel in ("Contents/Resources/codex-cli/bin/codex", "Contents/Resources/codex"):
                    inner = candidate / rel
                    if _is_executable_file(inner):
                        candidate = inner
                        break
            lang = engine.config.effective_language()
            if not candidate.is_file():
                raise HTTPException(status_code=400, detail=t("api.err.bin_not_found", lang, path=cleaned))
            if not _is_executable_file(candidate):
                raise HTTPException(status_code=400, detail=t("api.err.bin_not_exec", lang, path=cleaned))
            setattr(engine.config, attr, str(candidate))
        engine.config.save_binary_paths()
        return _binary_settings_payload()

    def _display_settings_payload() -> dict:
        return {
            "visible_pools": [p.value for p in engine.config.effective_visible_pools()],
            "all_pools": [
                {"pool_id": PoolId.CODEX_5H.value, "label": "Codex (OpenAI)"},
                {"pool_id": PoolId.ANTIGRAVITY_GEMINI.value, "label": "Antigravity Gemini (Google)"},
                {"pool_id": PoolId.ANTIGRAVITY_3P.value, "label": "Antigravity Claude/GPT (Google)"},
            ],
        }

    @app.get("/api/settings/display")
    def get_display_settings() -> dict:
        return _display_settings_payload()

    @app.patch("/api/settings/display")
    def update_display_settings(req: UpdateDisplaySettingsRequest) -> dict:
        valid_ids = {p.value for p in PoolId}
        cleaned = [str(x).strip() for x in req.visible_pools if str(x).strip() in valid_ids]
        if not cleaned:
            raise HTTPException(status_code=400, detail=t("api.err.min_one_pool", engine.config.effective_language()))
        engine.config.visible_pools = cleaned
        engine.config.save_display_settings()
        return _display_settings_payload()

    def _billing_settings_payload() -> dict:
        return {
            "codex_monthly_fee_usd": engine.config.codex_monthly_fee_usd,
            "codex_billing_day": engine.config.codex_billing_day,
            "antigravity_monthly_fee_usd": engine.config.antigravity_monthly_fee_usd,
            "antigravity_billing_day": engine.config.antigravity_billing_day,
        }

    @app.get("/api/settings/billing")
    def get_billing_settings() -> dict:
        return _billing_settings_payload()

    @app.patch("/api/settings/billing")
    def update_billing_settings(req: UpdateBillingSettingsRequest) -> dict:
        for attr, val in (
            ("codex_monthly_fee_usd", req.codex_monthly_fee_usd),
            ("antigravity_monthly_fee_usd", req.antigravity_monthly_fee_usd),
        ):
            if val is None or val == 0:
                setattr(engine.config, attr, None)
            elif val < 0:
                raise HTTPException(status_code=400, detail=t("api.err.negative_fee", engine.config.effective_language()))
            else:
                setattr(engine.config, attr, round(float(val), 2))
        for attr, val in (
            ("codex_billing_day", req.codex_billing_day),
            ("antigravity_billing_day", req.antigravity_billing_day),
        ):
            if val is None or val == 0:
                setattr(engine.config, attr, None)
            else:
                day = int(val)
                if not (1 <= day <= 31):
                    raise HTTPException(status_code=400, detail=t("api.err.invalid_billing_day", engine.config.effective_language()))
                setattr(engine.config, attr, day)
        engine.config.save_billing_settings()
        return _billing_settings_payload()

    @app.get("/api/settings/language")
    def get_language_settings() -> dict:
        return {
            "language": engine.config.language,
            "effective_language": engine.config.effective_language(),
        }

    @app.patch("/api/settings/language")
    def update_language_settings(req: UpdateLanguageSettingsRequest) -> dict:
        raw = (req.language or "").strip().lower()
        if raw not in SUPPORTED_LANGUAGE_SETTINGS:
            raise HTTPException(
                status_code=400,
                detail=t("api.err.invalid_language", engine.config.effective_language()),
            )
        engine.config.language = raw
        engine.config.save_language()
        return {
            "language": engine.config.language,
            "effective_language": engine.config.effective_language(),
        }

    @app.patch("/api/settings/keep-awake")
    def update_keep_awake_settings(req: UpdateKeepAwakeSettingsRequest) -> dict:
        engine.config.auto_keep_awake_while_watching = bool(req.auto_keep_awake_while_watching)
        engine.config.save_keep_awake_settings()
        active = _sync_keep_awake()
        return {
            "auto_keep_awake_while_watching": bool(engine.config.auto_keep_awake_while_watching),
            "keep_awake_active": bool(active),
        }

    @app.get("/api/usage")
    def get_usage(sync: bool = True) -> dict:
        from token_juicer.usage import build_usage_report

        return build_usage_report(engine.db, engine.config, sync_logs=sync)

    @app.get("/api/watches")
    def list_watches() -> dict:
        items = engine.db.list_watches(limit=50)
        return {"watches": [w.model_dump(mode="json") for w in items]}

    @app.get("/api/overnight-summary")
    def get_overnight_summary(hours: int = 12) -> dict:
        from token_juicer.usage import _dt_to_utc_key

        clamped_hours = max(1, min(48, int(hours)))
        now = datetime.now().astimezone()
        window_start = now - timedelta(hours=clamped_hours)

        def _to_aware(dt: Optional[datetime]) -> Optional[datetime]:
            if dt is None:
                return None
            if dt.tzinfo is None:
                return dt.replace(tzinfo=now.tzinfo)
            return dt.astimezone(now.tzinfo)

        watches = engine.db.list_watches(limit=100)
        active_watches = [
            w
            for w in watches
            if w.last_resumed_at is not None and _to_aware(w.last_resumed_at) >= window_start
        ]
        active_watches.sort(
            key=lambda w: _to_aware(w.last_resumed_at) or window_start,
            reverse=True,
        )
        resumed_sessions = len(active_watches)
        completed_sessions = sum(1 for w in active_watches if w.status == WatchStatus.COMPLETED)
        attention_sessions = sum(1 for w in active_watches if w.status == WatchStatus.NEEDS_ATTENTION)
        items = [
            {
                "watch_id": w.watch_id,
                "session_title": w.session_title,
                "pool_id": w.pool_id.value,
                "status": w.status.value,
                "resume_count": w.resume_count,
                "last_resumed_at": w.last_resumed_at.isoformat() if w.last_resumed_at else None,
            }
            for w in active_watches[:5]
        ]

        events = engine.db.list_events(limit=500)
        event_rounds = sum(
            1
            for ev in events
            if ev.event_type in ("watch_completed", "watch_resumed_observing")
            and _to_aware(ev.created_at) >= window_start
        )
        total_rounds = max(resumed_sessions, event_rounds) if (resumed_sessions > 0 or event_rounds > 0) else 0

        usage_rows = engine.db.aggregate_usage_by_model(
            start_utc=_dt_to_utc_key(window_start),
            end_utc=_dt_to_utc_key(now),
        )
        total_tokens = sum(
            r["fresh_input_tokens"] + r["cached_input_tokens"] + r["cache_write_tokens"] + r["output_tokens"]
            for r in usage_rows
        )
        estimated_usd = round(sum(r["estimated_usd"] for r in usage_rows), 4)
        has_activity = resumed_sessions > 0 or total_rounds > 0

        return {
            "has_activity": has_activity,
            "hours": clamped_hours,
            "resumed_sessions": resumed_sessions,
            "completed_sessions": completed_sessions,
            "attention_sessions": attention_sessions,
            "total_rounds": total_rounds,
            "total_tokens": total_tokens,
            "estimated_usd": estimated_usd,
            "items": items,
        }

    @app.post("/api/watches/quick-add")
    def quick_add_watch(
        background_tasks: BackgroundTasks,
        req: Optional[QuickWatchRequest] = None,
    ) -> dict:
        product = (req.product or "").strip() or None if req else None
        watch = engine.quick_watch_latest_session(product=product)
        if watch is None:
            return {
                "ok": False,
                "reason": t("api.err.no_quick_watch", engine.config.effective_language()),
            }
        _sync_keep_awake()
        if bg_watcher_enabled:
            background_tasks.add_task(_run_watch_check_bg, False)
        return {"ok": True, "watch": watch.model_dump(mode="json")}

    @app.post("/api/watches")
    def create_watch(req: CreateWatchRequest, background_tasks: BackgroundTasks) -> dict:
        norm_ssh = (req.ssh_host or "").strip() or None
        norm_verify = (req.verify_cmd or "").strip() or None
        norm_goal_text = (req.goal_text or "").strip() or None
        target_status = req.initial_status or WatchStatus.WAITING_RESET
        should_check_now = (
            bg_watcher_enabled
            and not req.wait_for_next_reset
            and target_status in (WatchStatus.OBSERVING, WatchStatus.WAITING_RESET)
        )
        existing = next(
            (
                w
                for w in engine.db.list_watches(limit=200)
                if w.session_id == req.session_id
                and (w.ssh_host or None) == norm_ssh
                and w.status in (WatchStatus.WAITING_RESET, WatchStatus.OBSERVING, WatchStatus.PAUSED, WatchStatus.NEEDS_ATTENTION)
            ),
            None,
        )
        def _mark_goal_synced(watch_obj, now_ts: datetime) -> None:
            anchor = now_ts
            act = watch_obj.user_activity_detected_at
            if act is not None:
                try:
                    if (act.tzinfo is None) == (now_ts.tzinfo is None) and act > now_ts:
                        anchor = act
                    elif (act.tzinfo is None) != (now_ts.tzinfo is None) and act.replace(tzinfo=None) > now_ts.replace(tzinfo=None):
                        anchor = act
                except Exception:
                    pass
            watch_obj.goal_synced_at = anchor
            watch_obj.user_activity_detected_at = None

        if existing is not None:
            now = datetime.now().astimezone()
            existing.pool_id = req.pool_id
            existing.session_title = req.session_title
            existing.resume_prompt = req.resume_prompt
            existing.min_remaining_pct = req.min_remaining_pct
            existing.min_weekly_remaining_pct = req.min_weekly_remaining_pct
            existing.max_resumes = req.max_resumes
            existing.mode = req.mode
            existing.goal_text = norm_goal_text
            existing.goal_items = req.goal_items
            existing.verify_cmd = norm_verify
            existing.consecutive_no_progress = 0
            existing.last_judged_turn_hash = None
            existing.suggested_new_goals = []
            _mark_goal_synced(existing, now)
            if not req.wait_for_next_reset:
                existing.wait_until = None
            existing.status = target_status
            existing.updated_at = now
            engine.db.update_watch(existing)
            _sync_keep_awake()
            if should_check_now:
                background_tasks.add_task(_run_watch_check_bg, False)
            return {"watch": existing.model_dump(mode="json"), "deduplicated": True}

        watch = engine.create_session_watch(
            pool_id=req.pool_id,
            provider=req.provider,
            session_id=req.session_id,
            session_title=req.session_title,
            resume_prompt=req.resume_prompt,
            cwd=req.cwd or None,
            model_override=req.model_override or None,
            min_remaining_pct=req.min_remaining_pct,
            min_weekly_remaining_pct=req.min_weekly_remaining_pct,
            auto_repeat_on_limit=req.auto_repeat_on_limit,
            max_resumes=req.max_resumes,
            wait_for_next_reset=req.wait_for_next_reset,
            ssh_host=norm_ssh,
            mode=req.mode,
            goal_text=norm_goal_text,
            goal_items=req.goal_items,
            verify_cmd=norm_verify,
            initial_status=target_status,
        )
        _sync_keep_awake()
        if should_check_now:
            background_tasks.add_task(_run_watch_check_bg, False)
        return {"watch": watch.model_dump(mode="json"), "deduplicated": False}

    def _sync_anchor_now(watch_obj, now_ts: datetime) -> None:
        anchor = now_ts
        act = watch_obj.user_activity_detected_at
        if act is not None:
            try:
                if (act.tzinfo is None) == (now_ts.tzinfo is None) and act > now_ts:
                    anchor = act
                elif (act.tzinfo is None) != (now_ts.tzinfo is None) and act.replace(tzinfo=None) > now_ts.replace(tzinfo=None):
                    anchor = act
            except Exception:
                pass
        watch_obj.goal_synced_at = anchor
        watch_obj.user_activity_detected_at = None

    @app.patch("/api/watches/{watch_id}")
    def update_watch(watch_id: str, req: UpdateWatchRequest, background_tasks: BackgroundTasks) -> dict:
        w = engine.db.get_watch(watch_id)
        if w is None:
            raise HTTPException(status_code=404, detail=f"Watch not found: {watch_id}")
        now = datetime.now().astimezone()
        if req.pool_id is not None:
            w.pool_id = req.pool_id
        if req.session_title is not None and req.session_title.strip():
            w.session_title = req.session_title.strip()
        if req.resume_prompt is not None and req.resume_prompt.strip():
            w.resume_prompt = req.resume_prompt.strip()
        if req.min_remaining_pct is not None:
            w.min_remaining_pct = req.min_remaining_pct
        if req.min_weekly_remaining_pct is not None:
            w.min_weekly_remaining_pct = req.min_weekly_remaining_pct
        if req.max_resumes is not None:
            w.max_resumes = req.max_resumes
        if req.mode is not None:
            w.mode = req.mode
        goals_changed = False
        if req.goal_text is not None:
            w.goal_text = req.goal_text.strip() or None
            goals_changed = True
        if req.goal_items is not None:
            w.goal_items = req.goal_items
            goals_changed = True
        if goals_changed:
            _sync_anchor_now(w, now)
            w.suggested_new_goals = []
            w.last_judged_turn_hash = None
        if req.verify_cmd is not None:
            w.verify_cmd = req.verify_cmd.strip() or None
        if req.wait_for_next_reset is not None:
            if not req.wait_for_next_reset:
                w.wait_until = None
            elif w.wait_until is None:
                pool = engine.db.get_pool(w.pool_id)
                if pool and pool.window_reset_at:
                    w.wait_until = pool.window_reset_at
        elif req.min_remaining_pct is not None or req.min_weekly_remaining_pct is not None:
            w.wait_until = None
        if req.restart:
            _sync_anchor_now(w, now)
            w.suggested_new_goals = []
            w.resume_count = 0
            w.consecutive_no_progress = 0
            w.last_judged_turn_hash = None
            w.pending_next_prompt = None
            w.last_error = None
            w.wait_until = None
            w.status = WatchStatus.OBSERVING if w.mode == WatchMode.AUTONOMOUS else WatchStatus.WAITING_RESET
        w.updated_at = now
        engine.db.update_watch(w)
        if req.restart and bg_watcher_enabled:
            background_tasks.add_task(_run_watch_check_bg, False)
        return {"watch": w.model_dump(mode="json")}

    @app.post("/api/watches/{watch_id}/sync-goals")
    def sync_watch_goals(
        watch_id: str,
        background_tasks: BackgroundTasks,
        req: Optional[SyncWatchGoalsRequest] = None,
    ) -> dict:
        w = engine.db.get_watch(watch_id)
        if w is None:
            raise HTTPException(status_code=404, detail=f"Watch not found: {watch_id}")
        goal_text, items = engine.extract_session_goal(
            pool_id=w.pool_id,
            session_id=w.session_id,
            session_title=w.session_title,
            ssh_host=w.ssh_host,
        )
        apply_now = bool(req and req.apply)
        restart_now = bool(req and req.restart)
        if apply_now:
            now = datetime.now().astimezone()
            w.goal_text = goal_text
            w.goal_items = items
            _sync_anchor_now(w, now)
            w.suggested_new_goals = []
            w.last_judged_turn_hash = None
            if restart_now:
                w.resume_count = 0
                w.consecutive_no_progress = 0
                w.pending_next_prompt = None
                w.last_error = None
                w.wait_until = None
                w.status = WatchStatus.OBSERVING if w.mode == WatchMode.AUTONOMOUS else WatchStatus.WAITING_RESET
            w.updated_at = now
            engine.db.update_watch(w)
            if restart_now and bg_watcher_enabled:
                background_tasks.add_task(_run_watch_check_bg, False)
        return {
            "goal_text": goal_text,
            "items": [i.model_dump(mode="json") for i in items],
            "watch": w.model_dump(mode="json"),
        }

    @app.post("/api/watches/{watch_id}/ack-activity")
    def ack_watch_activity(
        watch_id: str,
        background_tasks: BackgroundTasks,
        req: Optional[AckActivityRequest] = None,
    ) -> dict:
        w = engine.db.get_watch(watch_id)
        if w is None:
            raise HTTPException(status_code=404, detail=f"Watch not found: {watch_id}")
        now = datetime.now().astimezone()
        _sync_anchor_now(w, now)
        w.last_error = None
        should_resume = bool(req and req.resume)
        if should_resume:
            w.status = WatchStatus.OBSERVING if w.mode == WatchMode.AUTONOMOUS else WatchStatus.WAITING_RESET
            w.consecutive_no_progress = 0
            w.last_judged_turn_hash = None
        w.updated_at = now
        engine.db.update_watch(w)
        if should_resume and bg_watcher_enabled:
            background_tasks.add_task(_run_watch_check_bg, False)
        return {"watch": w.model_dump(mode="json")}

    @app.post("/api/watches/{watch_id}/suggested-goals")
    def handle_suggested_goals(
        watch_id: str,
        req: SuggestedGoalsActionRequest,
        background_tasks: BackgroundTasks,
    ) -> dict:
        w = engine.db.get_watch(watch_id)
        if w is None:
            raise HTTPException(status_code=404, detail=f"Watch not found: {watch_id}")
        now = datetime.now().astimezone()
        action = (req.action or "adopt").strip().lower()
        if action == "adopt":
            incoming = req.goals if req.goals is not None else w.suggested_new_goals
            existing_lower = {g.text.strip().lower() for g in w.goal_items if g.text.strip()}
            added: list[str] = []
            for raw in incoming:
                txt = str(raw).strip()
                if txt and txt.lower() not in existing_lower:
                    w.goal_items.append(GoalItem(text=txt, done=False))
                    existing_lower.add(txt.lower())
                    added.append(txt)
            w.goal_text = "；".join(g.text for g in w.goal_items) or w.goal_text
            w.suggested_new_goals = []
            _sync_anchor_now(w, now)
            w.consecutive_no_progress = 0
            w.last_judged_turn_hash = None
            w.last_error = None
            w.status = WatchStatus.OBSERVING if w.mode == WatchMode.AUTONOMOUS else WatchStatus.WAITING_RESET
            w.updated_at = now
            engine.db.update_watch(w)
            engine.db.log_event(
                event_type="watch_goals_adopted",
                message=f"已采纳 {len(added)} 项新目标并继续托管: {w.session_title} ({w.watch_id})",
                pool_id=w.pool_id,
                now=now,
            )
            if bg_watcher_enabled:
                background_tasks.add_task(_run_watch_check_bg, False)
            return {"watch": w.model_dump(mode="json"), "added": added}

        w.suggested_new_goals = []
        _sync_anchor_now(w, now)
        all_done = bool(w.goal_items) and all(g.done for g in w.goal_items)
        if all_done and w.status == WatchStatus.NEEDS_ATTENTION:
            w.status = WatchStatus.COMPLETED
            w.last_error = None
            w.pending_next_prompt = None
            w.wait_until = None
            engine.db.log_event(
                event_type="watch_completed",
                message=f"用户忽略新增目标建议并完成托管: {w.session_title} ({w.watch_id})",
                pool_id=w.pool_id,
                now=now,
            )
        w.updated_at = now
        engine.db.update_watch(w)
        return {"watch": w.model_dump(mode="json"), "added": []}

    @app.post("/api/watches/tick")
    def tick_watches() -> dict:
        with watch_lock:
            actions = engine.check_watches()
        _sync_keep_awake()
        return {"actions": actions}

    @app.post("/api/watches/{watch_id}/pause")
    def pause_watch(watch_id: str) -> dict:
        w = engine.db.get_watch(watch_id)
        if w is None:
            raise HTTPException(status_code=404, detail=f"Watch not found: {watch_id}")
        w.status = WatchStatus.PAUSED
        w.updated_at = datetime.now().astimezone()
        engine.db.update_watch(w)
        _sync_keep_awake()
        return {"watch": w.model_dump(mode="json")}

    @app.post("/api/watches/{watch_id}/resume")
    def resume_watch(watch_id: str, background_tasks: BackgroundTasks) -> dict:
        w = engine.db.get_watch(watch_id)
        if w is None:
            raise HTTPException(status_code=404, detail=f"Watch not found: {watch_id}")
        now = datetime.now().astimezone()
        _sync_anchor_now(w, now)
        w.status = WatchStatus.OBSERVING if w.mode == WatchMode.AUTONOMOUS else WatchStatus.WAITING_RESET
        w.consecutive_no_progress = 0
        w.last_judged_turn_hash = None
        w.last_error = None
        w.updated_at = now
        engine.db.update_watch(w)
        _sync_keep_awake()
        if bg_watcher_enabled:
            background_tasks.add_task(_run_watch_check_bg, False)
        return {"watch": w.model_dump(mode="json")}

    @app.post("/api/watches/{watch_id}/complete")
    def complete_watch(watch_id: str) -> dict:
        w = engine.db.get_watch(watch_id)
        if w is None:
            raise HTTPException(status_code=404, detail=f"Watch not found: {watch_id}")
        now = datetime.now().astimezone()
        w.status = WatchStatus.COMPLETED
        w.wait_until = None
        w.pending_next_prompt = None
        w.last_error = None
        w.suggested_new_goals = []
        w.user_activity_detected_at = None
        w.updated_at = now
        engine.db.update_watch(w)
        _sync_keep_awake()
        engine.db.log_event(
            event_type="watch_completed",
            message=f"用户手动标记托管完成: {w.session_title} ({w.watch_id})",
            pool_id=w.pool_id,
            now=now,
        )
        return {"watch": w.model_dump(mode="json")}

    @app.post("/api/watches/{watch_id}/run-now")
    def run_watch_now(watch_id: str) -> dict:
        if engine.db.get_watch(watch_id) is None:
            raise HTTPException(status_code=404, detail=f"Watch not found: {watch_id}")
        with watch_lock:
            actions = engine.check_watches(force_watch_id=watch_id)
        _sync_keep_awake()
        return {"actions": actions}

    @app.delete("/api/watches/{watch_id}")
    def delete_watch(watch_id: str) -> dict:
        if not engine.db.delete_watch(watch_id):
            raise HTTPException(status_code=404, detail=f"Watch not found: {watch_id}")
        _sync_keep_awake()
        return {"ok": True}

    return app
