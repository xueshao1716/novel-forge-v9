"""domain/observer — 章末事实抽取。

观察者只做一件事：读完正文，用 LLM 抽出 6 类事实 → JSON。
它**不改动** TRUTH，只把事实落到 `RUNTIME/observations/ch{N:03d}_facts.json`
供 reflector 决定要不要写回 TRUTH。

对外契约::

    from domain.observer import observe_chapter, FactsExtracted
    result = observe_chapter(chapter_num=3, chapter_text=text)
    # result.new_characters / new_locations / new_props / time_markers /
    # hooks_planted / hooks_resolved

domain 层零 openai/httpx/requests import。LLM 走 infra.llm，prompt 走 infra.prompt_loader。
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from infra.llm import LLMError, get_client
from infra.prompt_loader import load_prompt

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# dataclass —— 结构化事实
# ---------------------------------------------------------------------------
@dataclass
class FactsExtracted:
    chapter: int
    new_characters: list[dict[str, Any]] = field(default_factory=list)
    new_locations: list[dict[str, Any]] = field(default_factory=list)
    new_props: list[dict[str, Any]] = field(default_factory=list)
    time_markers: list[dict[str, Any]] = field(default_factory=list)
    hooks_planted: list[dict[str, Any]] = field(default_factory=list)
    hooks_resolved: list[dict[str, Any]] = field(default_factory=list)
    model: str = ""
    latency_s: float = 0.0
    raw: str = ""

    def total(self) -> int:
        """所有事实的总条数。"""
        return (
            len(self.new_characters)
            + len(self.new_locations)
            + len(self.new_props)
            + len(self.time_markers)
            + len(self.hooks_planted)
            + len(self.hooks_resolved)
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# JSON 抽取（模型爱加 ```json 围栏、加尾注，都得容忍）
# ---------------------------------------------------------------------------
def _extract_json_object(text: str) -> dict[str, Any]:
    """从 LLM 输出里抠第一个 JSON 对象；抠不到抛 ValueError。"""
    s = text.strip()
    if s.startswith("```"):
        # 去掉围栏
        lines = s.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    l = s.find("{")
    r = s.rfind("}")
    if l == -1 or r == -1 or r <= l:
        raise ValueError(f"未在观察者输出里找到 JSON 对象：{text[:200]}")
    return json.loads(s[l : r + 1])


def _coerce_list(v: Any) -> list[dict[str, Any]]:
    if not v:
        return []
    if not isinstance(v, list):
        return []
    return [x for x in v if isinstance(x, dict)]


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def observe_chapter(
    chapter_num: int,
    chapter_text: str,
    *,
    project_root: Path | None = None,
) -> FactsExtracted:
    """从章节正文抽 6 类事实。

    参数:
        chapter_num: 章节号
        chapter_text: 正文
        project_root: 若给，事实会落到 `<project_root>/RUNTIME/observations/`
                       否则只返回结果，不落盘
    """
    if not chapter_text or not chapter_text.strip():
        # 空正文直接返回空结果
        return FactsExtracted(chapter=chapter_num)

    tmpl = load_prompt("observer/extract_facts")
    prompt = tmpl.render(chapter_num=chapter_num, chapter_text=chapter_text)
    client = get_client()

    try:
        resp = client.complete_full(
            prompt=prompt,
            role="observer",
            system="你是观察者，只输出 JSON，不解释。",
        )
    except LLMError as e:
        log.warning("observer LLM 失败: %s，返回空事实", e)
        return FactsExtracted(chapter=chapter_num)

    raw = resp["content"]
    try:
        data = _extract_json_object(raw)
    except (ValueError, json.JSONDecodeError) as e:
        log.warning("observer JSON 解析失败: %s，raw=%s", e, raw[:200])
        return FactsExtracted(
            chapter=chapter_num,
            model=resp.get("model", ""),
            latency_s=resp.get("latency_s", 0.0),
            raw=raw,
        )

    result = FactsExtracted(
        chapter=chapter_num,
        new_characters=_coerce_list(data.get("new_characters")),
        new_locations=_coerce_list(data.get("new_locations")),
        new_props=_coerce_list(data.get("new_props")),
        time_markers=_coerce_list(data.get("time_markers")),
        hooks_planted=_coerce_list(data.get("hooks_planted")),
        hooks_resolved=_coerce_list(data.get("hooks_resolved")),
        model=resp.get("model", ""),
        latency_s=resp.get("latency_s", 0.0),
        raw=raw,
    )

    if project_root is not None:
        save_facts(project_root, result)

    return result


def facts_path(project_root: Path, chapter_num: int) -> Path:
    return project_root / "RUNTIME" / "observations" / f"ch{chapter_num:03d}_facts.json"


def save_facts(project_root: Path, facts: FactsExtracted) -> Path:
    """把事实 JSON 落到 RUNTIME/observations/ch{N:03d}_facts.json。"""
    from infra import storage

    p = facts_path(project_root, facts.chapter)
    # raw 字段太长，落盘时省掉
    payload = facts.to_dict()
    payload.pop("raw", None)
    storage.write_json(p, payload)
    return p


def load_facts(project_root: Path, chapter_num: int) -> FactsExtracted | None:
    """从磁盘读回事实。找不到返回 None。"""
    from infra import storage

    p = facts_path(project_root, chapter_num)
    data = storage.read_json(p, default=None)
    if not data:
        return None
    return FactsExtracted(
        chapter=data.get("chapter", chapter_num),
        new_characters=_coerce_list(data.get("new_characters")),
        new_locations=_coerce_list(data.get("new_locations")),
        new_props=_coerce_list(data.get("new_props")),
        time_markers=_coerce_list(data.get("time_markers")),
        hooks_planted=_coerce_list(data.get("hooks_planted")),
        hooks_resolved=_coerce_list(data.get("hooks_resolved")),
        model=data.get("model", ""),
        latency_s=data.get("latency_s", 0.0),
    )


__all__ = [
    "FactsExtracted",
    "observe_chapter",
    "save_facts",
    "load_facts",
    "facts_path",
]
