"""High-value Juice Recipes and task enqueue helpers."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from token_juicer.db import JuicerDB
from token_juicer.models import PoolId, RecipeType, TaskPriority, TaskRecord, TaskStatus

DEFAULT_POOL_FOR_RECIPE: dict[RecipeType, PoolId] = {
    RecipeType.CROSS_REVIEW: PoolId.ANTIGRAVITY_3P,
    RecipeType.DUAL_PROTOTYPE: PoolId.CODEX_5H,
    RecipeType.UNIT_TEST_GEN: PoolId.ANTIGRAVITY_GEMINI,
    RecipeType.KNOWLEDGE_REFINERY: PoolId.ANTIGRAVITY_GEMINI,
    RecipeType.PRIMER_PING: PoolId.CODEX_5H,
    RecipeType.CUSTOM: PoolId.ANTIGRAVITY_GEMINI,
}


def build_recipe_prompt(
    recipe: RecipeType,
    raw_prompt: str,
    title: str,
    pool_id: PoolId,
    source_excerpt: Optional[str] = None,
) -> str:
    if recipe == RecipeType.PRIMER_PING:
        return "PRIMER_PING: Reply with PONG only."
    if recipe == RecipeType.CROSS_REVIEW:
        return (
            f"你是一名严格的红队代码审查专家（执行池: {pool_id.value}）。\n"
            f"任务：{title}\n"
            "请重点排查：1) 边界崩溃与空值异常 2) 并发竞态与状态不一致 3) 安全隐患与资源泄漏 4) 架构耦合问题。\n"
            "输出带文件路径与行号引用的 Markdown 审查简报，避免空泛赞美。\n\n"
            f"具体要求：\n{raw_prompt}"
        )
    if recipe == RecipeType.DUAL_PROTOTYPE:
        return (
            f"你正在参与双方案竞速原型设计（当前赛道: {pool_id.value}）。\n"
            f"需求：{title}\n"
            "请在当前隔离工作树内给出简洁、可测试、低耦合的实现方案，并补齐核心单元测试。\n\n"
            f"具体要求：\n{raw_prompt}"
        )
    if recipe == RecipeType.UNIT_TEST_GEN:
        return (
            f"请为以下目标补齐高质量单元测试与边界覆盖（执行池: {pool_id.value}）。\n"
            f"目标：{title}\n"
            "要求：优先覆盖异常路径与边界条件，不要破坏既有业务逻辑。\n\n"
            f"具体要求：\n{raw_prompt}"
        )
    if recipe == RecipeType.KNOWLEDGE_REFINERY:
        body = f"\n\n待精炼资料摘录：\n{source_excerpt[:12000]}" if source_excerpt else ""
        return (
            f"请对以下技术资料进行高信噪比结构化精炼（标题: {title}）。\n"
            "输出 Markdown，包含：核心结论（3~5条）、架构/机制拆解、可落地的行动建议与潜在坑点。\n\n"
            f"补充说明：{raw_prompt}{body}"
        )
    return raw_prompt


def _new_id(prefix: str = "t") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def enqueue_recipe(
    db: JuicerDB,
    recipe: RecipeType,
    title: str,
    prompt: str,
    target_pool: Optional[PoolId] = None,
    priority: int = TaskPriority.P2_EVERGREEN.value,
    repo_path: Optional[str] = None,
    test_cmd: Optional[str] = None,
    model_tier: Optional[str] = None,
    source_path: Optional[str] = None,
    source_excerpt: Optional[str] = None,
    now: Optional[datetime] = None,
) -> list[TaskRecord]:
    """Enqueue a recipe task. `dual_prototype` creates a paired GPT + Google A/B set."""
    ts = now or datetime.now().astimezone()

    if recipe == RecipeType.DUAL_PROTOTYPE and target_pool is None:
        group_id = _new_id("ab")
        pair_specs = [
            (PoolId.CODEX_5H, f"{title} [方案A · ChatGPT Codex]"),
            (PoolId.ANTIGRAVITY_GEMINI, f"{title} [方案B · Antigravity Gemini]"),
        ]
        created: list[TaskRecord] = []
        for pool_id, sub_title in pair_specs:
            task = TaskRecord(
                task_id=_new_id("t"),
                title=sub_title,
                recipe=recipe,
                target_pool=pool_id,
                priority=priority,
                status=TaskStatus.QUEUED,
                prompt=build_recipe_prompt(recipe, prompt, sub_title, pool_id),
                repo_path=repo_path,
                test_cmd=test_cmd,
                model_tier=model_tier,
                group_id=group_id,
                created_at=ts,
                updated_at=ts,
            )
            db.create_task(task)
            created.append(task)
        db.log_event(
            event_type="task_enqueued",
            message=f"已创建双方案竞速组 {group_id}（Codex vs Antigravity Gemini）: {title}",
            now=ts,
        )
        return created

    pool = target_pool or DEFAULT_POOL_FOR_RECIPE[recipe]
    task = TaskRecord(
        task_id=_new_id("t"),
        title=title,
        recipe=recipe,
        target_pool=pool,
        priority=priority,
        status=TaskStatus.QUEUED,
        prompt=build_recipe_prompt(recipe, prompt, title, pool, source_excerpt=source_excerpt),
        repo_path=repo_path,
        test_cmd=test_cmd,
        model_tier=model_tier,
        source_path=source_path,
        created_at=ts,
        updated_at=ts,
    )
    db.create_task(task)
    db.log_event(
        event_type="task_enqueued",
        message=f"任务入队 [{recipe.value}] -> {pool.value}: {title}",
        pool_id=pool,
        task_id=task.task_id,
        now=ts,
    )
    return [task]
