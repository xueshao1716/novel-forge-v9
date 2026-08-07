"""domain_v9/editorial/runner.py — 角色执行 & 编辑部主流程。

单条 role: run_role → RoleOutput
并行:      parallel_run(roles, vars_by_role) → dict[code, RoleOutput]
主流程:    run_editorial(...) → EditorialResult

不重新造 LLM 客户端，所有 LLM 通信走 infra.llm.client.get_client().complete_full()。
所有 prompt 通过 infra.prompt_loader.load_prompt() 加载。
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from infra.llm.client import get_client
from infra.prompt_loader import load_prompt

from .coord import assemble_roles, decompose_task, select_mode
from .modes import ModeConfig
from .roles import RoleDef


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------
@dataclass
class RoleOutput:
    """一个角色跑完一次 LLM 的产物。"""

    role_code: str
    content: str
    latency_s: float
    model: str
    raw: dict[str, Any] = field(default_factory=dict)  # 保留原始 dict，方便审计


@dataclass
class EditorialResult:
    """一次章节生成的完整结果。"""

    chapter_num: int
    final_content: str
    trace: dict[str, Any]
    per_role_outputs: dict[str, RoleOutput]
    mode_config: ModeConfig


# ---------------------------------------------------------------------------
# 底层：单角色 / 并行
# ---------------------------------------------------------------------------
def run_role(
    role: RoleDef,
    prompt_vars: dict[str, Any],
    system_hint: str | None = None,
) -> RoleOutput:
    """渲染 prompt → 调 LLM → 打包成 RoleOutput。"""
    tmpl = load_prompt(role.prompt_path)
    prompt_text = tmpl.render(**prompt_vars)

    client = get_client()
    t0 = time.time()
    result = client.complete_full(
        prompt_text,
        role=role.model_role,
        temperature=role.temperature,
        system=system_hint,
    )
    latency = result.get("latency_s") if isinstance(result, dict) else None
    if latency is None:
        latency = round(time.time() - t0, 3)

    content = result.get("content", "") if isinstance(result, dict) else str(result)
    model = result.get("model", role.model_role) if isinstance(result, dict) else role.model_role

    return RoleOutput(
        role_code=role.code,
        content=content,
        latency_s=float(latency),
        model=str(model),
        raw=result if isinstance(result, dict) else {"content": content},
    )


def parallel_run(
    roles: list[RoleDef],
    vars_by_role: dict[str, dict[str, Any]],
    max_workers: int = 3,
) -> dict[str, RoleOutput]:
    """把一堆 role 塞进线程池并行跑，返回 {role_code: RoleOutput}。

    vars_by_role 必须为每个 role.code 提供一份 dict。
    """
    outputs: dict[str, RoleOutput] = {}
    if not roles:
        return outputs

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {}
        for r in roles:
            vars_ = vars_by_role.get(r.code, {})
            futures[pool.submit(run_role, r, vars_)] = r.code
        for fut, code in futures.items():
            outputs[code] = fut.result()
    return outputs


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
IDEA_SEEDS = ["重情感", "重情节", "重影像"]


def _stage_stamp(stage: str, role_codes: list[str], t_start: float) -> dict:
    return {
        "stage": stage,
        "role_codes": list(role_codes),
        "started_at": t_start,
        "duration_s": round(time.time() - t_start, 3),
    }


def _run_fast(
    *,
    chapter_num: int,
    chapter_intent: str,
    target_words: int,
    context_dict: dict,
    role_set,
    trace: dict,
    per_role_outputs: dict[str, RoleOutput],
) -> str:
    """S 模式：EXEC 直接吃 chapter_intent 写稿，HUMAN 去 AI 味。"""
    from .roles import ROLES

    exec_role = ROLES["EXEC"]
    human_role = ROLES["HUMAN"]

    # S1 EXEC
    t0 = time.time()
    exec_vars = {
        "chapter_intent": chapter_intent,
        "idea_content": chapter_intent,  # fast 无 IDEA，直接把意图当结构
        "target_words": str(target_words),
        "prev_summary": context_dict.get("prev_summary", ""),
        "characters_ctx": context_dict.get("characters_ctx", ""),
        "soul_context": context_dict.get("soul_context", ""),
        "chapter_skeleton": context_dict.get("chapter_skeleton", ""),
        "world_rules": context_dict.get("world_rules", ""),
    }
    per_role_outputs["EXEC"] = run_role(exec_role, exec_vars)
    trace["exec"] = _stage_stamp("exec", ["EXEC"], t0)

    # S2 HUMAN
    t0 = time.time()
    human_vars = {
        "draft_content": per_role_outputs["EXEC"].content,
        "chapter_intent": chapter_intent,
    }
    per_role_outputs["HUMAN"] = run_role(human_role, human_vars)
    trace["human"] = _stage_stamp("human", ["HUMAN"], t0)

    return per_role_outputs["HUMAN"].content


def _run_standard(
    *,
    chapter_num: int,
    chapter_intent: str,
    target_words: int,
    context_dict: dict,
    role_set,
    trace: dict,
    per_role_outputs: dict[str, RoleOutput],
    is_deep: bool,
) -> str:
    """B/A 模式：IDEA×3 → EXEC → CHALLENGE+FACT+LOGIC(并行) → ORCHE → HUMAN。"""
    from .roles import ROLES

    # ---- S1 IDEA: 3 seed 并行 -----------------------------------------
    t0 = time.time()
    idea_role = ROLES["IDEA"]
    idea_vars_by_seed: dict[str, dict] = {}
    idea_roles: list[RoleDef] = []
    for seed in IDEA_SEEDS:
        # 每个 seed 复制一份 RoleDef，改 code 便于并行结果区分
        seed_role = RoleDef(
            code=f"IDEA::{seed}",
            name=idea_role.name,
            phase=idea_role.phase,
            prompt_path=idea_role.prompt_path,
            temperature=idea_role.temperature,
            model_role=idea_role.model_role,
            description=idea_role.description,
        )
        idea_roles.append(seed_role)
        idea_vars_by_seed[seed_role.code] = {
            "chapter_intent": chapter_intent,
            "idea_seed": seed,
            "prev_summary": context_dict.get("prev_summary", ""),
            "characters_ctx": context_dict.get("characters_ctx", ""),
            "soul_context": context_dict.get("soul_context", ""),
            "chapter_skeleton": context_dict.get("chapter_skeleton", ""),
            "world_rules": context_dict.get("world_rules", ""),
            "target_words": str(target_words),
        }
    idea_outputs = parallel_run(idea_roles, idea_vars_by_seed, max_workers=3)

    # 选中 seed=重情感（先不打分）
    chosen_seed = "重情感"
    chosen_key = f"IDEA::{chosen_seed}"
    chosen_idea = idea_outputs[chosen_key]
    # 只保留一份 IDEA 到最终输出（选中的那个）
    per_role_outputs["IDEA"] = RoleOutput(
        role_code="IDEA",
        content=chosen_idea.content,
        latency_s=chosen_idea.latency_s,
        model=chosen_idea.model,
        raw={
            "chosen_seed": chosen_seed,
            "all_seeds": {k: v.content for k, v in idea_outputs.items()},
        },
    )
    trace["idea"] = _stage_stamp("idea", [r.code for r in idea_roles], t0)
    trace["idea_selected"] = chosen_seed

    # ---- S2 EXEC ------------------------------------------------------
    t0 = time.time()
    exec_role = ROLES["EXEC"]
    exec_vars = {
        "chapter_intent": chapter_intent,
        "idea_content": chosen_idea.content,
        "target_words": str(target_words),
        "prev_summary": context_dict.get("prev_summary", ""),
        "characters_ctx": context_dict.get("characters_ctx", ""),
        "soul_context": context_dict.get("soul_context", ""),
        "chapter_skeleton": context_dict.get("chapter_skeleton", ""),
        "world_rules": context_dict.get("world_rules", ""),
    }
    per_role_outputs["EXEC"] = run_role(exec_role, exec_vars)
    trace["exec"] = _stage_stamp("exec", ["EXEC"], t0)
    draft_content = per_role_outputs["EXEC"].content

    # ---- S3 review 并行 ----------------------------------------------
    t0 = time.time()
    review_roles = [ROLES["CHALLENGE"], ROLES["FACT"], ROLES["LOGIC"]]
    review_vars = {
        r.code: {
            "draft_content": draft_content,
            "chapter_intent": chapter_intent,
            "characters_ctx": context_dict.get("characters_ctx", ""),
            "chapter_skeleton": context_dict.get("chapter_skeleton", ""),
            "world_rules": context_dict.get("world_rules", ""),
        }
        for r in review_roles
    }
    review_outputs = parallel_run(review_roles, review_vars, max_workers=3)
    for code, out in review_outputs.items():
        per_role_outputs[code] = out
    trace["review"] = _stage_stamp(
        "review", [r.code for r in review_roles], t0
    )

    # ---- S4 ORCHE -----------------------------------------------------
    t0 = time.time()
    orche_role = ROLES["ORCHE"]
    reviews_payload = {
        code: review_outputs[code].content for code in ("CHALLENGE", "FACT", "LOGIC")
    }
    orche_vars = {
        "draft_content": draft_content,
        "reviews_json": json.dumps(reviews_payload, ensure_ascii=False),
        "chapter_intent": chapter_intent,
    }
    per_role_outputs["ORCHE"] = run_role(orche_role, orche_vars)
    trace["orche"] = _stage_stamp("orche", ["ORCHE"], t0)

    # ---- S5 HUMAN -----------------------------------------------------
    t0 = time.time()
    human_role = ROLES["HUMAN"]
    human_vars = {
        "draft_content": per_role_outputs["ORCHE"].content,
        "chapter_intent": chapter_intent,
    }
    per_role_outputs["HUMAN"] = run_role(human_role, human_vars)
    trace["human"] = _stage_stamp("human", ["HUMAN"], t0)

    if is_deep:
        # deep 预留 reader_panel 钩子（当前不启用）
        trace["reader_panel_hook"] = None

    return per_role_outputs["HUMAN"].content


def run_editorial(
    chapter_num: int,
    chapter_intent: str,
    *,
    target_words: int = 3000,
    preset: str = "standard",
    context_dict: dict[str, Any] | None = None,
) -> EditorialResult:
    """v9 编辑部主流程：COORD → 装配 → 走完对应模式 → 打包 EditorialResult。"""
    context_dict = dict(context_dict or {})

    task_spec = decompose_task(chapter_intent, chapter_num, target_words)
    mode_config = select_mode(task_spec, preset)
    role_set = assemble_roles(task_spec, mode_config)

    trace: dict[str, Any] = {
        "preset": preset,
        "task_spec": {
            "task_type": task_spec.task_type,
            "complexity": task_spec.complexity,
            "target_words": task_spec.target_words,
        },
        "mode": {
            "collab": mode_config.collab.value,
            "validation": mode_config.validation.value,
            "ability": mode_config.ability.value,
        },
        "role_codes": role_set.codes(),
        "started_at": time.time(),
    }
    per_role_outputs: dict[str, RoleOutput] = {}

    if mode_config.is_fast():
        final_content = _run_fast(
            chapter_num=chapter_num,
            chapter_intent=chapter_intent,
            target_words=target_words,
            context_dict=context_dict,
            role_set=role_set,
            trace=trace,
            per_role_outputs=per_role_outputs,
        )
    else:
        final_content = _run_standard(
            chapter_num=chapter_num,
            chapter_intent=chapter_intent,
            target_words=target_words,
            context_dict=context_dict,
            role_set=role_set,
            trace=trace,
            per_role_outputs=per_role_outputs,
            is_deep=mode_config.is_deep(),
        )

    # 兜底：final 缺失时回退 ORCHE → EXEC
    if not final_content:
        if "ORCHE" in per_role_outputs and per_role_outputs["ORCHE"].content:
            final_content = per_role_outputs["ORCHE"].content
        elif "EXEC" in per_role_outputs and per_role_outputs["EXEC"].content:
            final_content = per_role_outputs["EXEC"].content

    trace["finished_at"] = time.time()
    trace["total_duration_s"] = round(trace["finished_at"] - trace["started_at"], 3)

    return EditorialResult(
        chapter_num=chapter_num,
        final_content=final_content,
        trace=trace,
        per_role_outputs=per_role_outputs,
        mode_config=mode_config,
    )