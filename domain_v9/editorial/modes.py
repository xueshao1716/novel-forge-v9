"""domain_v9/editorial/modes.py — 三维决策矩阵 + 三档预设。

维度：
    协作模式 CollaborationMode: S 简化 / B 直接 / A 中心化
    验证级别 ValidationLevel:   LITE / STANDARD / PRO
    能力增强 AbilityEnhancement: LITE / STANDARD / PRO

预设：
    fast     = (S, LITE, LITE)      —— 只跑 EXEC + HUMAN，不注入 soul
    standard = (B, STANDARD, STANDARD) —— 7 角色标准链
    deep     = (A, PRO, PRO)        —— 7 角色 + 预留 reader_panel 钩子
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class CollaborationMode(str, Enum):
    """协作模式。"""

    A = "A"  # 中心化 —— COORD 逐轮仲裁（deep）
    B = "B"  # 直接协作 —— 7 角色标准流（standard）
    S = "S"  # 简化 —— 只跑 EXEC + HUMAN（fast）


class ValidationLevel(str, Enum):
    """验证级别。"""

    LITE = "lite"          # 跳过 FACT/LOGIC
    STANDARD = "standard"  # 3 review 齐上
    PRO = "pro"            # + reader_panel + 二轮 CHALLENGE


class AbilityEnhancement(str, Enum):
    """能力增强。"""

    LITE = "lite"          # 不注入 soul
    STANDARD = "standard"  # 注入主角 soul
    PRO = "pro"            # 全角色 soul + genre 特化


@dataclass(frozen=True)
class ModeConfig:
    """三维配置，一份不可变的运行参数。"""

    collab: CollaborationMode
    validation: ValidationLevel
    ability: AbilityEnhancement

    def is_fast(self) -> bool:
        return self.collab == CollaborationMode.S

    def is_deep(self) -> bool:
        return self.collab == CollaborationMode.A


PRESETS: dict[str, ModeConfig] = {
    "fast": ModeConfig(
        collab=CollaborationMode.S,
        validation=ValidationLevel.LITE,
        ability=AbilityEnhancement.LITE,
    ),
    "standard": ModeConfig(
        collab=CollaborationMode.B,
        validation=ValidationLevel.STANDARD,
        ability=AbilityEnhancement.STANDARD,
    ),
    "deep": ModeConfig(
        collab=CollaborationMode.A,
        validation=ValidationLevel.PRO,
        ability=AbilityEnhancement.PRO,
    ),
}
