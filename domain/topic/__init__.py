"""domain/topic — 选题规划服务（标签块协议）。

从项目 brief 一步到位生成：营销定位 + 世界观骨架 + 主线大纲。
用 <positioning>/<world_skeleton>/<act*>/<key_hooks>/<chapter_hint> 标签块协议
而非 JSON——避免 LLM 在中文长文本里塞裸直引号导致 JSON 炸掉。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from infra.llm import get_client
from infra.prompt_loader import load_prompt


@dataclass
class TopicPlan:
    positioning: dict[str, Any]
    world_skeleton: str
    main_plot: dict[str, Any]
    chapter_hint: dict[str, Any]
    model: str
    latency_s: float

    def to_briefing_patch(self) -> dict[str, Any]:
        return {
            "positioning": self.positioning,
            "main_plot": self.main_plot,
            "chapter_hint": self.chapter_hint,
        }


def _extract_tag(text: str, tag: str) -> str:
    m = re.search(rf"<{tag}>\s*(.*?)\s*</{tag}>", text, flags=re.DOTALL | re.IGNORECASE)
    return m.group(1).strip() if m else ""


def _parse_positioning(block: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for line in block.splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        key, _, val = line.partition(":")
        key = key.strip().lower()
        val = val.strip()
        if key == "compare_to":
            parts = re.split(r"[｜|、,，]", val)
            result[key] = [p.strip().strip("《》\"'") for p in parts if p.strip()]
        else:
            result[key] = val
    return result


def _parse_chapter_hint(block: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for line in block.splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        key, _, val = line.partition(":")
        key = key.strip().lower()
        val = val.strip()
        if key == "target_length":
            try:
                result[key] = int(re.search(r"\d+", val).group(0))
            except (AttributeError, ValueError):
                result[key] = 100
        else:
            result[key] = val
    return result


def _parse_key_hooks(block: str) -> list[str]:
    hooks: list[str] = []
    for line in block.splitlines():
        line = line.strip()
        if not line:
            continue
        line = re.sub(r"^[-*·•]\s*", "", line).strip()
        if line:
            hooks.append(line)
    return hooks


def plan_topic(*, title: str, genre: str, brief: str) -> TopicPlan:
    tmpl = load_prompt("topic/plan")
    prompt = tmpl.render(title=title, genre=genre, brief=brief)
    client = get_client()
    result = client.complete_full(
        prompt=prompt,
        role="topic_plan",
        system="你是资深网文选题架构师。严格按标签块协议输出，不加任何前言或结语。",
    )
    raw = result["content"]

    positioning = _parse_positioning(_extract_tag(raw, "positioning"))
    world_skeleton = _extract_tag(raw, "world_skeleton")
    act1 = _extract_tag(raw, "act1_setup")
    act2 = _extract_tag(raw, "act2_confrontation")
    act3 = _extract_tag(raw, "act3_resolution")
    key_hooks = _parse_key_hooks(_extract_tag(raw, "key_hooks"))
    chapter_hint = _parse_chapter_hint(_extract_tag(raw, "chapter_hint"))

    if not positioning:
        raise ValueError(f"positioning 段为空。原文首500字：{raw[:500]}")
    if not world_skeleton.strip():
        raise ValueError(f"world_skeleton 段为空。原文首500字：{raw[:500]}")
    if not (act1 and act2 and act3):
        raise ValueError(f"act1/act2/act3 至少一段缺失。原文首500字：{raw[:500]}")

    main_plot = {
        "act1_setup": act1,
        "act2_confrontation": act2,
        "act3_resolution": act3,
        "key_hooks": key_hooks,
    }

    return TopicPlan(
        positioning=positioning,
        world_skeleton=world_skeleton,
        main_plot=main_plot,
        chapter_hint=chapter_hint,
        model=result["model"],
        latency_s=result["latency_s"],
    )


def save_topic_plan(project_root: Path, plan: TopicPlan) -> dict[str, Path]:
    truth_dir = project_root / "TRUTH"
    truth_dir.mkdir(parents=True, exist_ok=True)

    world_path = truth_dir / "world.md"
    if world_path.exists() and world_path.stat().st_size > 100:
        backup = world_path.with_suffix(".md.bak")
        backup.write_text(world_path.read_text(encoding="utf-8"), encoding="utf-8")
    header = "# 世界观（topic-plan 生成）\n\n"
    world_path.write_text(header + plan.world_skeleton.strip() + "\n", encoding="utf-8")

    briefing_path = project_root / "briefing.json"
    if briefing_path.exists():
        briefing = json.loads(briefing_path.read_text(encoding="utf-8"))
    else:
        briefing = {}
    briefing.update(plan.to_briefing_patch())
    briefing_path.write_text(
        json.dumps(briefing, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return {"world": world_path, "briefing": briefing_path}


__all__ = ["TopicPlan", "plan_topic", "save_topic_plan"]
