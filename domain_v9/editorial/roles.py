"""domain_v9/editorial/roles.py — 8 个角色的静态定义。

COORD 不进 LLM，其余 7 角色对应 IDEA/EXEC/CHALLENGE/FACT/LOGIC/ORCHE/HUMAN。
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class RoleDef:
    """一个角色的静态元数据：prompt 路径 + LLM 参数。"""

    code: str              # 内部代号 IDEA/EXEC/...
    name: str              # 中文全称
    phase: str             # coord/draft/review/polish/finalize
    prompt_path: str       # load_prompt(path) 的入参，例 'editorial/idea'
    temperature: float     # 该角色的默认温度
    model_role: str        # 传给 complete_full(role=...)，用于选模型
    description: str = ""  # 角色一句话描述


@dataclass
class RoleSet:
    """COORD 装配好的角色集合。"""

    coord: RoleDef
    roles: list[RoleDef] = field(default_factory=list)

    def codes(self) -> list[str]:
        return [r.code for r in self.roles]


# ---------------------------------------------------------------------------
# 8 个角色的静态定义
# ---------------------------------------------------------------------------
ROLES: dict[str, RoleDef] = {
    "COORD": RoleDef(
        code="COORD",
        name="Coordinator",
        phase="coord",
        prompt_path="editorial/coord",
        temperature=0.3,
        model_role="reasoning",
        description="任务分解 + 模式选择 + 角色装配（当前不调 LLM，纯 Python 逻辑）",
    ),
    "IDEA": RoleDef(
        code="IDEA",
        name="创意架构师",
        phase="draft",
        prompt_path="editorial/idea",
        temperature=0.85,
        model_role="draft",
        description="给出 3 个不同 seed 的章节结构提案（情感/情节/影像）",
    ),
    "EXEC": RoleDef(
        code="EXEC",
        name="执行工程师",
        phase="draft",
        prompt_path="editorial/exec",
        temperature=0.7,
        model_role="draft",
        description="拿 IDEA 选中版 + 上下文写完整章节初稿",
    ),
    "CHALLENGE": RoleDef(
        code="CHALLENGE",
        name="挑刺质疑者",
        phase="review",
        prompt_path="editorial/challenge",
        temperature=0.6,
        model_role="review",
        description="≥5 条攻击性质疑（人物动机 / 情感悬浮 / 场景硬伤）",
    ),
    "FACT": RoleDef(
        code="FACT",
        name="事实核查员",
        phase="review",
        prompt_path="editorial/fact",
        temperature=0.3,
        model_role="review",
        description="对照知识库找世界观 / 人物设定 / 伏笔矛盾",
    ),
    "LOGIC": RoleDef(
        code="LOGIC",
        name="逻辑验证员",
        phase="review",
        prompt_path="editorial/logic",
        temperature=0.3,
        model_role="review",
        description="时间线 / 因果链 / 场景切换的连贯性",
    ),
    "ORCHE": RoleDef(
        code="ORCHE",
        name="全局统筹师",
        phase="polish",
        prompt_path="editorial/orche",
        temperature=0.5,
        model_role="polish",
        description="消化 3 份 review，输出修订版",
    ),
    "HUMAN": RoleDef(
        code="HUMAN",
        name="人性化设计师",
        phase="finalize",
        prompt_path="editorial/human",
        temperature=0.8,
        model_role="anti_detect",
        description="去 AI 味 + 风格锁定的终版",
    ),
}
