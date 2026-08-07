"""domain_v9.soul — SYMBIOSIS 3.0 SoulSymbiont 灵魂档案系统。

暴露：
- SoulSymbiont 及其四件套 dataclass
- 基因库常量 EMOTION_GENES / SOUL_GENES / WORLD_GENES
- 存取与注入 API：load_soul / save_soul / render_soul_context / infer_soul_from_briefing
"""
from __future__ import annotations

from .genes import EMOTION_GENES, SOUL_GENES, WORLD_GENES
from .injection import (
    infer_soul_from_briefing,
    load_soul,
    render_soul_context,
    save_soul,
)
from .symbiont import (
    EvolutionDrive,
    MaskConstruction,
    SoulSymbiont,
    WoundCore,
    YearningEngine,
)

__all__ = [
    "EMOTION_GENES",
    "SOUL_GENES",
    "WORLD_GENES",
    "WoundCore",
    "YearningEngine",
    "MaskConstruction",
    "EvolutionDrive",
    "SoulSymbiont",
    "load_soul",
    "save_soul",
    "render_soul_context",
    "infer_soul_from_briefing",
]
