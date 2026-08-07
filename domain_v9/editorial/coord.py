"""domain_v9/editorial/coord.py — COORD 元认知调度层（纯 Python，不调 LLM）。

三步：
    decompose_task  —— 章节意图 + 目标字数 → TaskSpec（类型/复杂度）
    select_mode     —— TaskSpec + preset 名 → ModeConfig
    assemble_roles  —— TaskSpec + ModeConfig → RoleSet（COORD + 参与角色列表）
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .modes import CollaborationMode, ModeConfig, PRESETS
from .roles import ROLES, RoleSet


@dataclass
class TaskSpec:
    """一次章节写作任务的分解结果。"""

    task_type: str        # 目前一律 'NOVEL_CHAPTER'
    complexity: str       # SIMP / MED / COMPLEX
    target_words: int
    constraints: dict     # 预留：字数硬约束/主线卡点
    chapter_intent: str
    chapter_num: int
    metadata: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
def decompose_task(
    chapter_intent: str,
    chapter_num: int,
    target_words: int,
) -> TaskSpec:
    """从章节意图 + 字数 → TaskSpec。字数分三档复杂度。"""
    if target_words < 2000:
        complexity = "SIMP"
    elif target_words <= 4000:
        complexity = "MED"
    else:
        complexity = "COMPLEX"

    return TaskSpec(
        task_type="NOVEL_CHAPTER",
        complexity=complexity,
        target_words=target_words,
        constraints={},
        chapter_intent=chapter_intent,
        chapter_num=chapter_num,
    )


def select_mode(task_spec: TaskSpec, preset: str) -> ModeConfig:
    """仅查 PRESETS 表。未来可根据 task_spec.complexity 自动升降级。"""
    if preset not in PRESETS:
        raise ValueError(
            f"未知 preset={preset!r}，可选：{list(PRESETS.keys())}"
        )
    return PRESETS[preset]


def assemble_roles(task_spec: TaskSpec, mode_config: ModeConfig) -> RoleSet:
    """根据 mode_config.collab 决定跑哪些角色。COORD 始终存在但不进 roles 列表。"""
    coord = ROLES["COORD"]

    if mode_config.collab == CollaborationMode.S:
        # fast：极简链
        role_codes = ["EXEC", "HUMAN"]
    elif mode_config.collab == CollaborationMode.B:
        # standard：7 角色标准链
        role_codes = ["IDEA", "EXEC", "CHALLENGE", "FACT", "LOGIC", "ORCHE", "HUMAN"]
    elif mode_config.collab == CollaborationMode.A:
        # deep：目前和 standard 一样，reader_panel 通过 hook 后加
        role_codes = ["IDEA", "EXEC", "CHALLENGE", "FACT", "LOGIC", "ORCHE", "HUMAN"]
    else:
        raise ValueError(f"未知 CollaborationMode: {mode_config.collab}")

    roles = [ROLES[c] for c in role_codes]
    return RoleSet(coord=coord, roles=roles)
