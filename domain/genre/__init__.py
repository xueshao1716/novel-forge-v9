"""domain/genre — 题材规则引擎（v8 原生化）。

从 v7 `foundation/genre_rules.py` + `genres/*.yaml` 移植而来：
- YAML 规则文件搬到 `config/genres/`（xianxia/urban/horror/scifi/tomato）
- 主入口 `load_genre_rules(genre)` 返回 dataclass GenreRules，绝不返回 raw dict
- 支持中文别名（"玄幻"→xianxia, "都市"→urban 等）
- 未知题材 → 通用兜底
- 通过 `render_prompt_block()` 生成插到 draft prompt 的题材提示段

domain 层零 openai/httpx/requests import。
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# dataclass
# ---------------------------------------------------------------------------
@dataclass
class GenreRules:
    """一份题材的规则档案。"""

    genre_id: str
    name: str
    required_elements: list[str] = field(default_factory=list)  # 必包含
    forbidden_elements: list[str] = field(default_factory=list)  # 禁区
    tone_hints: list[str] = field(default_factory=list)          # 语气提示
    pacing_hints: list[str] = field(default_factory=list)        # 节奏提示
    example_hooks: list[str] = field(default_factory=list)       # 示例钩子
    fatigue_words: list[str] = field(default_factory=list)       # 疲劳词
    satisfaction_types: list[str] = field(default_factory=list)  # 爽点类型
    narrative_guide: str = ""
    audit_dimensions: list[int] = field(default_factory=list)
    craft_rules: list[str] = field(default_factory=list)          # 通用写作技法（v10 融合 v4 技法库）
    raw: dict[str, Any] = field(default_factory=dict)             # 原始 YAML

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("raw", None)
        return d


# ---------------------------------------------------------------------------
# 中文别名 → id
# ---------------------------------------------------------------------------
_ALIAS: dict[str, str] = {
    "玄幻": "xianxia", "仙侠": "xianxia", "修真": "xianxia",
    "都市": "urban", "现代": "urban", "都市异能": "urban",
    "恐怖": "horror", "灵异": "horror", "悬疑恐怖": "horror",
    "科幻": "scifi", "赛博": "scifi",
    "番茄": "tomato", "番茄爽文": "tomato",
}


# ---------------------------------------------------------------------------
# 通用兜底
# ---------------------------------------------------------------------------
_GENERIC = GenreRules(
    genre_id="generic",
    name="通用",
    required_elements=[
        "主角有明确的目标与动机",
        "冲突推进与人物成长交替",
        "章末给出下一章的钩子",
    ],
    forbidden_elements=[
        "涉及现实政治敏感话题",
        "过度血腥暴力描写",
        "AI 味套话（综上所述 / 值得注意的是 / 换句话说）",
    ],
    tone_hints=[
        "用具象细节替代概括叙述",
        "少写\"他感到愤怒\"，多写\"他一拳砸在桌上\"",
    ],
    pacing_hints=[
        "冲突推进与角色成长交替",
    ],
    example_hooks=[
        "章末悬念 / 冷冷一句台词 / 反转",
    ],
    fatigue_words=[
        "不禁", "不由自主", "悄然", "宛如", "仿佛",
        "忽然", "竟然", "突然",
    ],
    satisfaction_types=["悬念揭晓", "冲突解决", "关系突破", "能力提升"],
    narrative_guide="用具象细节替代概括叙述。少写\"他感到愤怒\"，多写\"他一拳砸在桌上\"。",
    audit_dimensions=[1, 2, 3, 6, 7, 8, 9, 10, 15, 16, 19, 20, 21, 22, 23, 24, 25, 26],
)


# ---------------------------------------------------------------------------
# 加载
# ---------------------------------------------------------------------------
def _genres_dir() -> Path:
    import os
    override = os.getenv("NF_GENRES_DIR")
    if override:
        return Path(override)
    return Path(__file__).resolve().parent.parent.parent / "config" / "genres"


def _normalize_genre_id(genre: str) -> str:
    """把用户填的\"玄幻\" / \"xianxia\" / \"XIANXIA\" 都收敛成 id。"""
    if not genre:
        return "generic"
    g = str(genre).strip()
    if g in _ALIAS:
        return _ALIAS[g]
    lower = g.lower()
    return lower


def _from_yaml(data: dict[str, Any], genre_id: str) -> GenreRules:
    """把 v7 yaml schema 收敛到 GenreRules 字段。"""
    # 语气/节奏/钩子提示 —— v7 有的字段拼进去
    tone: list[str] = []
    ng = str(data.get("narrativeGuide", "") or "").strip()
    if ng:
        for line in ng.splitlines():
            line = line.strip()
            if line:
                tone.append(line)

    pacing: list[str] = []
    pr = data.get("pacingRule")
    if pr:
        pacing.append(str(pr))
    rhythm = data.get("rhythm") or {}
    if isinstance(rhythm, dict):
        cl = rhythm.get("chapterLength") or {}
        if isinstance(cl, dict) and cl.get("min") and cl.get("max"):
            pacing.append(f"章长 {cl['min']}–{cl['max']} 字（甜点 {cl.get('sweet_spot', '')}）")
        if rhythm.get("hookRequired"):
            pacing.append("章末必须有钩子")
        if rhythm.get("dialogueRatio", {}).get("min") is not None:
            pacing.append(f"对话占比 ≥ {rhythm['dialogueRatio']['min']}")

    # required_elements = chapterTypes + goldenFinger constraints + powerSystem rules
    required: list[str] = []
    for t in data.get("chapterTypes", []) or []:
        required.append(f"章型可选：{t}")
    gf = data.get("goldenFinger") or {}
    if isinstance(gf, dict):
        for c in gf.get("constraints", []) or []:
            if isinstance(c, dict):
                required.append(f"金手指约束：{c.get('name', '')} — {c.get('desc', '')}".strip("— "))
            elif isinstance(c, str):
                required.append(f"金手指约束：{c}")
    ps = data.get("powerSystem") or {}
    if isinstance(ps, dict):
        for r in ps.get("rules", []) or []:
            required.append(f"战力体系：{r}")

    forbidden = [str(p) for p in (data.get("bannedPatterns", []) or [])]

    # example_hooks —— 从 satisfactionTypes/shuangdianDensity 抽
    hooks: list[str] = []
    for s in data.get("satisfactionTypes", []) or []:
        hooks.append(f"钩子方向：{s}")

    # 通用写作技法（v10 融合 v4 技法库）：收集 craft* 字段
    _craft: list[str] = []
    for _k in ("craftOpeningRules", "craftHookRules", "craftDialogueRules", "craftCharacterRules"):
        _v = data.get(_k)
        if isinstance(_v, list):
            _craft.extend(str(x) for x in _v)

    return GenreRules(
        genre_id=genre_id,
        name=str(data.get("name", genre_id)),
        required_elements=required,
        forbidden_elements=forbidden,
        tone_hints=tone,
        pacing_hints=pacing,
        example_hooks=hooks,
        fatigue_words=[str(w) for w in (data.get("fatigueWords", []) or [])],
        satisfaction_types=[str(s) for s in (data.get("satisfactionTypes", []) or [])],
        narrative_guide=ng,
        audit_dimensions=[int(x) for x in (data.get("auditDimensions", []) or []) if str(x).isdigit()],
        raw=data,
        craft_rules=_craft,
    )


@lru_cache(maxsize=64)
def load_genre_rules(genre: str) -> GenreRules:
    """按 genre id / 中文别名 加载题材规则。未知题材返回通用兜底。"""
    gid = _normalize_genre_id(genre)
    if gid == "generic":
        return _GENERIC
    root = _genres_dir()
    for suf in (".yaml", ".yml", ".json"):
        p = root / f"{gid}{suf}"
        if p.exists():
            try:
                data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
                if not isinstance(data, dict):
                    log.warning("题材 %s YAML 非 dict，回退通用", gid)
                    return _GENERIC
                return _from_yaml(data, gid)
            except yaml.YAMLError as e:
                log.warning("题材 %s YAML 解析失败：%s，回退通用", gid, e)
                return _GENERIC
    log.info("题材 %s 未找到 YAML，使用通用兜底", gid)
    return _GENERIC


def list_available_genres() -> list[str]:
    """列出 config/genres/ 下所有可用题材 id。"""
    root = _genres_dir()
    if not root.exists():
        return []
    ids: list[str] = []
    for f in sorted(root.iterdir()):
        if f.suffix in (".yaml", ".yml", ".json"):
            ids.append(f.stem)
    return ids


# ---------------------------------------------------------------------------
# prompt 拼接
# ---------------------------------------------------------------------------
def render_prompt_block(rules: GenreRules, max_lines_per_section: int = 6) -> str:
    """把 GenreRules 拼成可以插到 draft prompt 里的 markdown 段。

    上限做裁剪，避免把整个 YAML 塞进 prompt。
    """
    def _bullets(items: list[str], cap: int = max_lines_per_section) -> str:
        if not items:
            return "  （无）"
        return "\n".join(f"  - {x}" for x in items[:cap])

    lines = [
        f"## 题材规则 · {rules.name}（{rules.genre_id}）",
        "",
        "### 必包含（required）",
        _bullets(rules.required_elements),
        "",
        "### 禁区（forbidden）",
        _bullets(rules.forbidden_elements),
        "",
        "### 语气提示（tone）",
        _bullets(rules.tone_hints, cap=max_lines_per_section + 2),
        "",
        "### 节奏提示（pacing）",
        _bullets(rules.pacing_hints),
        "",
        "### 钩子方向（example_hooks）",
        _bullets(rules.example_hooks),
    ]
    if rules.fatigue_words:
        lines += [
            "",
            "### 疲劳词黑名单（避免重复使用）",
            "  " + "、".join(rules.fatigue_words[:20]),
        ]
    # 通用写作技法（v10 融合 v4 技法库）
    if rules.craft_rules:
        lines += ["", "### 写作技法（通用，必须遵守）"]
        lines += [f"  - {x}" for x in rules.craft_rules]
    return "\n".join(lines)


def load_genre_rules_for_project(project_root: Path) -> GenreRules:
    """从项目根的 briefing.json 读 genre 字段并加载规则。"""
    briefing = project_root / "briefing.json"
    if not briefing.exists():
        return _GENERIC
    try:
        import json
        data = json.loads(briefing.read_text(encoding="utf-8"))
        return load_genre_rules(str(data.get("genre", "")))
    except (OSError, ValueError):
        return _GENERIC


__all__ = [
    "GenreRules",
    "load_genre_rules",
    "list_available_genres",
    "render_prompt_block",
    "load_genre_rules_for_project",
]
