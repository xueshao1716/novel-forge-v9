"""domain/reflect — 章末复盘。走 v3 reflect 或简版 wrapper。"""
from __future__ import annotations

from dataclasses import dataclass

from infra.llm import get_client
from infra.prompt_loader import load_prompt


@dataclass
class ReflectResult:
    chapter_num: int
    playbook_delta: str
    model: str
    latency_s: float


def reflect_chapter(
    *,
    chapter_num: int,
    draft: str,
    final: str,
    review_report: str = "",
) -> ReflectResult:
    """基于 draft / final / review 三份材料，输出可加进 PLAYBOOK.md 的复盘 delta。"""
    tmpl = load_prompt("reflect/chapter_delta")
    prompt = tmpl.render(
        chapter_num=chapter_num,
        draft=draft,
        final=final,
        review=review_report or "（无评审）",
    )
    client = get_client()
    result = client.complete_full(
        prompt=prompt,
        role="reflect",
        system="你是写作反思官。只输出对未来章节有用的可复用规则。",
    )
    return ReflectResult(
        chapter_num=chapter_num,
        playbook_delta=result["content"],
        model=result["model"],
        latency_s=result["latency_s"],
    )


__all__ = ["ReflectResult", "reflect_chapter"]
