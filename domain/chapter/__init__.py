"""domain/chapter — 章节写作服务（用例层）。

写作三阶段::

    write(project, chapter_num, mode=quick|deep) → draft
    review(draft, mode=quick|deep) → review_report
    polish(draft, review_report) → final

domain 层只调 infra.llm + infra.prompt_loader，不直接碰 openai。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from infra.llm import get_client
from infra.prompt_loader import load_prompt


Mode = Literal["quick", "deep"]


@dataclass
class DraftResult:
    chapter_num: int
    title: str
    content: str
    word_count: int
    model: str
    latency_s: float


@dataclass
class ReviewResult:
    chapter_num: int
    report: str
    model: str
    latency_s: float


@dataclass
class PolishResult:
    chapter_num: int
    content: str
    word_count: int
    model: str
    latency_s: float
    based_on_review: bool


# ---------------------------------------------------------------------------
def _wc_zh(text: str) -> int:
    return sum(1 for c in text if "\u4e00" <= c <= "\u9fff")


def _read_chapter_skeleton(project: str | None, chapter_num: int) -> str:
    """从 TRUTH/plot.md 抽当章骨架段。项目不存在或无骨架时返回空字符串。"""
    if not project:
        return ""
    try:
        from infra.plot_reader import read_chapter_skeleton_from_project
        from pathlib import Path
        # project 可能是名字或路径
        p = Path(project)
        if not p.exists():
            p = Path("BOOKS") / project
        return read_chapter_skeleton_from_project(p, chapter_num) or ""
    except Exception:
        return ""


def write_draft(
    *,
    chapter_num: int,
    title: str,
    intent: str,
    context: str,
    card: str,
    mode: Mode = "deep",
    genre: str | None = None,
    project: str | None = None,
) -> DraftResult:
    """写正文。mode=quick 用 chapter/draft_quick，deep 用 chapter/draft_deep。

    - `genre`: 若传入，从 config/genres/ 加载题材规则并注入 prompt。
    - `project`: 若传入，从 TRUTH/plot.md 抽当章骨架作为**最高硬约束**注入 system prompt。
    """
    from domain.genre import load_genre_rules, render_prompt_block
    genre_block = render_prompt_block(load_genre_rules(genre or ""))

    # 抽当章骨架 —— 硬约束，注入 system prompt
    skeleton = _read_chapter_skeleton(project, chapter_num)

    tmpl_name = f"chapter/draft_{mode}"
    tmpl = load_prompt(tmpl_name)
    prompt = tmpl.render(
        chapter_num=chapter_num,
        title=title,
        intent=intent,
        context=context,
        card=card,
        genre_rules=genre_block,
    )

    system_base = "你是资深网文作者。只输出正文，不做前言或说明。"
    if skeleton.strip():
        system = (
            system_base
            + "\n\n【本章骨架 · 最高硬约束】以下是主线规划里为本章预先定好的时间锚点、核心事件、角色出场和金手指规则。\n"
            + "正文必须严格贴合骨架里的 time_anchor / place / 事件序列 / 角色 / 金手指用法，不得自行改动日期、地点、金手指机制。\n"
            + "骨架描述的细节（服装、动作、对白）可自由发挥；但**硬事实（时间、地点、人物、金手指规则）**是禁区。\n"
            + "————\n"
            + skeleton.strip()
            + "\n————\n"
            + "如果 intent/context/card 里有与骨架冲突的旧信息，一律以骨架为准。"
        )
    else:
        system = system_base

    client = get_client()
    result = client.complete_full(
        prompt=prompt,
        role=f"draft_{mode}",
        system=system,
    )
    return DraftResult(
        chapter_num=chapter_num,
        title=title,
        content=result["content"],
        word_count=_wc_zh(result["content"]),
        model=result["model"],
        latency_s=result["latency_s"],
    )


def review_draft(
    *,
    chapter_num: int,
    draft_content: str,
    mode: Mode = "deep",
) -> ReviewResult:
    """审稿：mode=quick 六维简评，deep 六维 + Top3 优先级。"""
    tmpl = load_prompt(f"chapter/review_{mode}")
    prompt = tmpl.render(draft=draft_content, chapter_num=chapter_num)
    client = get_client()
    result = client.complete_full(
        prompt=prompt,
        role=f"review_{mode}",
        system="你是资深网文编辑，严苛但公正，只提可执行的建议。",
    )
    return ReviewResult(
        chapter_num=chapter_num,
        report=result["content"],
        model=result["model"],
        latency_s=result["latency_s"],
    )


def polish_draft(
    *,
    chapter_num: int,
    draft_content: str,
    review_report: str | None = None,
    target_word_range: tuple[int, int] = (2400, 2900),
    style: str = "literary",
    anti_detect_pass: bool = True,
) -> PolishResult:
    """洗稿。style: literary（默认，文艺向）| tomato（番茄爽文口味）。

    `anti_detect_pass`（默认开）：润稿后再跑一遍三级禁词扫描，若有 L1+L2 命中则
    走 `domain.anti_detect.rewrite_hits` 做局部改写。LLM 失败降级为原文。
    """
    if style == "tomato":
        tmpl = load_prompt("chapter/polish_tomato")
        prompt = tmpl.render(
            draft=draft_content,
            review=review_report or "（无评审报告，直接按番茄口味重写）",
            wc_min=target_word_range[0],
            wc_max=target_word_range[1],
        )
    elif review_report:
        tmpl = load_prompt("chapter/polish_with_review")
        prompt = tmpl.render(
            draft=draft_content,
            review=review_report,
            wc_min=target_word_range[0],
            wc_max=target_word_range[1],
        )
    else:
        tmpl = load_prompt("chapter/polish_solo")
        prompt = tmpl.render(
            draft=draft_content,
            wc_min=target_word_range[0],
            wc_max=target_word_range[1],
        )
    client = get_client()
    system_prompt = (
        "你是番茄小说站顶级爽文作者，一次输出干净的成品，短句、多对话、每 300 字一个钩子。"
        if style == "tomato"
        else "你是顶级网文润稿师，一次输出干净的成品，不加任何前言。"
    )
    result = client.complete_full(
        prompt=prompt,
        role="polish",
        system=system_prompt,
    )
    polished = result["content"]

    if anti_detect_pass and polished.strip():
        try:
            from domain.anti_detect import rewrite_hits, scan_text
            report = scan_text(polished)
            if (report.tier1_count + report.tier2_count) > 0:
                polished = rewrite_hits(polished, report)
        except Exception as e:  # noqa: BLE001
            import logging as _logging
            _logging.getLogger(__name__).warning(
                "anti_detect 二次改写失败：%s，保留润稿原样", e
            )

    return PolishResult(
        chapter_num=chapter_num,
        content=polished,
        word_count=_wc_zh(polished),
        model=result["model"],
        latency_s=result["latency_s"],
        based_on_review=bool(review_report),
    )


__all__ = [
    "Mode",
    "DraftResult", "ReviewResult", "PolishResult",
    "write_draft", "review_draft", "polish_draft",
]
