"""domain/reader_panel — 3 视角读者面板（v8 原生化）。

与 `domain/reader_sim`（行为评分：continue/dwell/skip/drop/recommend）区分：
- reader_sim：**行为概率**，Phoenix 风格。
- reader_panel：**角色扮演点评**，编辑/毒舌/普通读者三个 persona，每个人给
  verdict + highlights + concerns + quotable_line。

主入口 `panel_review(chapter_text, personas=None) -> PanelReport`。
一次 LLM 调用拼三视角报告（省 token），走 role="reader_panel"。
结果由调用方决定是否落 `RUNTIME/panels/ch{N:03d}.json`（提供 helper）。

domain 层零 openai/httpx 直接 import。
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from infra import storage
from infra.llm import get_client
from infra.llm.client import LLMError
from infra.prompt_loader import load_prompt

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Persona 内嵌定义
# ---------------------------------------------------------------------------
DEFAULT_PERSONAS: tuple[str, ...] = ("editor", "savage", "common")

PERSONA_SPEC: dict[str, dict[str, str]] = {
    "editor": {
        "name": "专业编辑",
        "voice": "冷静、有审美但不留情面，能一眼看出结构问题、语言硬伤、节奏拖沓",
        "focus": "文字质感 / 叙述声音一致性 / 节奏控制 / 对话是否像人话",
    },
    "savage": {
        "name": "毒舌读者",
        "voice": "犀利、刻薄、拒绝夸奖，专门挑难看的地方开骂",
        "focus": "AI 味 / 套路味 / 假 / 尴尬 / 让人想划走的段落",
    },
    "common": {
        "name": "普通读者",
        "voice": "情绪化、直觉、不用专业术语，只说'我爱看'或'我想划走'",
        "focus": "追读欲望 / 情感是否被打动 / 印象最深的一句话",
    },
}


# ---------------------------------------------------------------------------
# dataclass
# ---------------------------------------------------------------------------
@dataclass
class PersonaReview:
    """单个 persona 的点评。"""

    role: str
    verdict: str  # 一句话总评
    highlights: list[str] = field(default_factory=list)
    concerns: list[str] = field(default_factory=list)
    quotable_line: str = ""


@dataclass
class PanelReport:
    """3 视角面板结果。"""

    chapter_num: int
    persona_reviews: list[PersonaReview] = field(default_factory=list)
    model: str = ""
    latency_s: float = 0.0
    raw: str = ""  # LLM 原始返回，仅内存，不落盘

    def to_dict(self) -> dict[str, Any]:
        return {
            "chapter_num": self.chapter_num,
            "persona_reviews": [asdict(r) for r in self.persona_reviews],
            "model": self.model,
            "latency_s": round(self.latency_s, 3),
        }

    def summary(self) -> str:
        lines = [f"=== 读者面板 · 第 {self.chapter_num} 章 ==="]
        for r in self.persona_reviews:
            spec = PERSONA_SPEC.get(r.role, {})
            title = spec.get("name", r.role)
            lines.append(f"\n【{title}】{r.verdict}")
            if r.highlights:
                lines.append("  + " + "；".join(r.highlights[:3]))
            if r.concerns:
                lines.append("  - " + "；".join(r.concerns[:3]))
            if r.quotable_line:
                lines.append(f"  “{r.quotable_line}”")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# JSON 抽取
# ---------------------------------------------------------------------------
def _extract_json_object(text: str) -> dict[str, Any]:
    s = text.strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    l = s.find("{")
    r = s.rfind("}")
    if l == -1 or r == -1 or r <= l:
        raise ValueError(f"未找到 JSON 对象：{text[:200]}")
    return json.loads(s[l : r + 1])


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def _persona_block(personas: list[str]) -> str:
    lines: list[str] = []
    for key in personas:
        spec = PERSONA_SPEC.get(key)
        if not spec:
            continue
        lines.append(
            f"- **{key}** —— {spec['name']}\n"
            f"  声音：{spec['voice']}\n"
            f"  关注：{spec['focus']}"
        )
    return "\n".join(lines)


def panel_review(
    chapter_text: str,
    *,
    chapter_num: int = 0,
    personas: list[str] | None = None,
) -> PanelReport:
    """跑 3 视角读者面板。

    参数
        chapter_text: 本章成稿
        chapter_num: 章节号（供报告标注）
        personas: 覆盖默认 3 视角；空/None → editor+savage+common
    """
    active = [p for p in (personas or DEFAULT_PERSONAS) if p in PERSONA_SPEC]
    if not active:
        active = list(DEFAULT_PERSONAS)

    tmpl = load_prompt("reader_panel/three_view")
    prompt = tmpl.render(
        chapter_num=chapter_num,
        chapter_text=chapter_text,
        personas_block=_persona_block(active),
        persona_keys=", ".join(active),
    )

    try:
        resp = get_client().complete_full(
            prompt=prompt,
            role="reader_panel",
            system="你是读者面板，只输出严格 JSON。不解释，不加前言。",
        )
    except LLMError as e:
        log.warning("reader_panel LLM 失败：%s", e)
        return PanelReport(chapter_num=chapter_num)

    raw = resp.get("content", "")
    try:
        data = _extract_json_object(raw)
    except (ValueError, json.JSONDecodeError) as e:
        log.warning("reader_panel JSON 解析失败：%s，raw=%s", e, raw[:200])
        return PanelReport(
            chapter_num=chapter_num,
            model=resp.get("model", ""),
            latency_s=resp.get("latency_s", 0.0),
            raw=raw,
        )

    reviews: list[PersonaReview] = []
    raw_list = data.get("panel") or data.get("persona_reviews") or []
    if isinstance(raw_list, list):
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or "").strip().lower()
            if role not in PERSONA_SPEC:
                continue
            highlights = item.get("highlights") or []
            concerns = item.get("concerns") or []
            reviews.append(
                PersonaReview(
                    role=role,
                    verdict=str(item.get("verdict") or "").strip(),
                    highlights=[str(x).strip() for x in highlights if str(x).strip()],
                    concerns=[str(x).strip() for x in concerns if str(x).strip()],
                    quotable_line=str(item.get("quotable_line") or "").strip(),
                )
            )

    return PanelReport(
        chapter_num=chapter_num,
        persona_reviews=reviews,
        model=resp.get("model", ""),
        latency_s=resp.get("latency_s", 0.0),
        raw=raw,
    )


# ---------------------------------------------------------------------------
# 落盘
# ---------------------------------------------------------------------------
def panel_path(project_root: Path, chapter_num: int) -> Path:
    return project_root / "RUNTIME" / "panels" / f"ch{chapter_num:03d}.json"


def save_panel(project_root: Path, report: PanelReport) -> Path:
    p = panel_path(project_root, report.chapter_num)
    storage.write_json(p, report.to_dict())
    return p


def load_panel(project_root: Path, chapter_num: int) -> PanelReport | None:
    p = panel_path(project_root, chapter_num)
    data = storage.read_json(p, default=None)
    if not data:
        return None
    reviews: list[PersonaReview] = []
    for item in data.get("persona_reviews") or []:
        if not isinstance(item, dict):
            continue
        reviews.append(
            PersonaReview(
                role=str(item.get("role") or ""),
                verdict=str(item.get("verdict") or ""),
                highlights=list(item.get("highlights") or []),
                concerns=list(item.get("concerns") or []),
                quotable_line=str(item.get("quotable_line") or ""),
            )
        )
    return PanelReport(
        chapter_num=int(data.get("chapter_num") or chapter_num),
        persona_reviews=reviews,
        model=str(data.get("model") or ""),
        latency_s=float(data.get("latency_s") or 0.0),
    )


__all__ = [
    "DEFAULT_PERSONAS",
    "PERSONA_SPEC",
    "PersonaReview",
    "PanelReport",
    "panel_review",
    "panel_path",
    "save_panel",
    "load_panel",
]
