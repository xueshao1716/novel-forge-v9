"""domain_v9.soul.symbiont — SoulSymbiont 四件套 dataclass。

SoulSymbiont 是 v9 的角色灵魂档案，包含四件套：
- WoundCore：创伤内核
- YearningEngine：渴望驱动
- MaskConstruction：面具构建
- EvolutionDrive：演化驱动

序列化：`to_dict()` / `from_dict()` 双向对齐；文件落到 `state/souls/<name>.json`。
Prompt 注入：`to_prompt_snippet(depth)` 输出 lite/standard/pro 三档自然语言片段。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, is_dataclass
from typing import Any

from .genes import EMOTION_GENES

# 演化阶段合法值（超集用于校验/展示，不做强枚举）
_EVOLUTION_STAGES = {"封闭", "试探", "连接", "依赖", "共生", "撕裂"}


@dataclass
class WoundCore:
    event: str = ""
    age: int | None = None
    body_memory: str = ""
    repeat_pattern: str = ""


@dataclass
class YearningEngine:
    surface: str = ""
    deep: str = ""
    fear_admit: str = ""


@dataclass
class MaskConstruction:
    outer: str = ""
    behavior: str = ""
    language_fingerprint: str = ""


@dataclass
class EvolutionDrive:
    stage: str = "封闭"
    next_stage: str = "试探"
    trigger_needed: str = ""


@dataclass
class SoulSymbiont:
    name: str
    wound_core: WoundCore = field(default_factory=WoundCore)
    yearning_engine: YearningEngine = field(default_factory=YearningEngine)
    mask_construction: MaskConstruction = field(default_factory=MaskConstruction)
    evolution_drive: EvolutionDrive = field(default_factory=EvolutionDrive)
    status: str = "alive"  # alive / dead / off_screen

    # ---- 序列化 --------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        """展平成纯 dict（含嵌套 dataclass）。"""
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "SoulSymbiont":
        """从 dict 反向构造；缺字段用默认值兜底。"""
        d = dict(d or {})
        nested_map = {
            "wound_core": WoundCore,
            "yearning_engine": YearningEngine,
            "mask_construction": MaskConstruction,
            "evolution_drive": EvolutionDrive,
        }
        kwargs: dict[str, Any] = {}
        for f in fields(cls):
            key = f.name
            if key in nested_map and isinstance(d.get(key), dict):
                nested_cls = nested_map[key]
                allowed = {ff.name for ff in fields(nested_cls)}
                sub = {k: v for k, v in d[key].items() if k in allowed}
                kwargs[key] = nested_cls(**sub)
            elif key in d:
                kwargs[key] = d[key]
        if "name" not in kwargs:
            raise ValueError("SoulSymbiont.from_dict 缺 name 字段")
        return cls(**kwargs)

    # ---- Prompt 片段 ---------------------------------------------------
    def to_prompt_snippet(self, depth: str = "standard") -> str:
        """输出 lite / standard / pro 三档自然语言片段，供 prompt 注入。

        - lite：2 行，只带名字和外在面具
        - standard：6-8 行，四件套各 1 行
        - pro：standard + 一行"可能触发"，从 EMOTION_GENES.trauma_echo.triggers 抽 2 个
        """
        depth = (depth or "standard").lower()
        name = self.name
        mask_outer = self.mask_construction.outer or "（外壳未定义）"

        if depth == "lite":
            return (
                f"【{name}】\n"
                f"面具：{mask_outer}"
            )

        wc, ye, mc, ed = (
            self.wound_core,
            self.yearning_engine,
            self.mask_construction,
            self.evolution_drive,
        )

        lines = [
            f"【{name}】状态：{self.status}",
            f"创伤内核：{wc.event or '（未定义）'}"
            + (f"（{wc.age}岁）" if wc.age else ""),
            f"身体记忆／回避模式：{wc.body_memory or '—'} / {wc.repeat_pattern or '—'}",
            f"渴望驱动：表层「{ye.surface or '—'}」→ 深层「{ye.deep or '—'}」，"
            f"最不敢承认「{ye.fear_admit or '—'}」",
            f"面具：外壳「{mc.outer or '—'}」；行为「{mc.behavior or '—'}」；"
            f"语言指纹「{mc.language_fingerprint or '—'}」",
            f"演化：{ed.stage} → {ed.next_stage}"
            + (f"（触发条件：{ed.trigger_needed}）" if ed.trigger_needed else ""),
        ]

        if depth == "pro":
            trauma_triggers = EMOTION_GENES["trauma_echo"]["triggers"]
            picked = trauma_triggers[:2]
            lines.append("可能触发：" + " / ".join(picked))

        return "\n".join(lines)


# 便于外部检查合法性
def is_valid_stage(stage: str) -> bool:
    return stage in _EVOLUTION_STAGES


# 让静态类型检查器识别 is_dataclass 用途，避免 unused import 报错
assert is_dataclass(SoulSymbiont)
