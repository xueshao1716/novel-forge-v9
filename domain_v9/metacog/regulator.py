"""regulator —— imbalance → FixHint（该调哪个角色 + 用哪个变体）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .imbalance import Imbalance, ImbalanceType


@dataclass
class FixHint:
    role_to_recall: str          # v9 角色代号，如 EXEC/IDEA/ORCHE/COORD
    prompt_variant: str          # 提示词变体名，如 expand_scenes
    extra_context: dict[str, Any] = field(default_factory=dict)
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "role_to_recall": self.role_to_recall,
            "prompt_variant": self.prompt_variant,
            "extra_context": self.extra_context,
            "reason": self.reason,
        }


_MAP = {
    ImbalanceType.OUTPUT_VOLUME_LOW: {
        "role": "EXEC",
        "variant": "expand_scenes",
        "extra": {"target_boost": 1.3},
    },
    ImbalanceType.CHARACTER_DEPTH_SHALLOW: {
        "role": "IDEA",
        "variant": "deepen_character",
        "extra": {"soul_depth": "pro"},
    },
    ImbalanceType.INTEGRATION_LOW: {
        "role": "ORCHE",
        "variant": "resync_plot_character",
        "extra": {},
    },
    ImbalanceType.RUMINATION_STUCK: {
        "role": "COORD",
        "variant": "mutate_preset",
        "extra": {"suggested_preset": "deep"},
    },
}


def regulate(imbalances: list[Imbalance]) -> list[FixHint]:
    """按严重度降序输出修复建议。"""
    ordered = sorted(imbalances, key=lambda i: i.severity, reverse=True)
    out: list[FixHint] = []
    for imb in ordered:
        cfg = _MAP.get(imb.type)
        if not cfg:
            continue
        out.append(FixHint(
            role_to_recall=cfg["role"],
            prompt_variant=cfg["variant"],
            extra_context=dict(cfg["extra"]),
            reason=imb.evidence,
        ))
    return out
