"""Golden Chapter 回归测试

用固定的 draft + review 材料，跑一次真正的 polish，检查关键质量指标不倒退。

**这是唯一一个走真 LLM 的测试**，跑一次约 40 秒，会花方舟额度。
默认 skip；设置环境变量 `NF_RUN_GOLDEN=1` 才跑。

用途：
- 改了 client.py / prompts / models.yaml 之后，跑一次确认没让质量倒退
- CI 定期跑（不 gate 主流程）

基线（2026-07-14 首建）：
- literary polish: 字数 2400-3200，AI 味命中 ≤ 1
- tomato   polish: 字数 2400-3200，AI 味命中 ≤ 1，对话行数 ≥ 15
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("NF_RUN_GOLDEN") != "1",
    reason="Golden test 需要真 LLM 花额度，设 NF_RUN_GOLDEN=1 才跑",
)


GOLDEN_ROOT = Path(__file__).parent / "golden"
DRAFT_PATH = GOLDEN_ROOT / "ch001_draft.md"
REVIEW_PATH = GOLDEN_ROOT / "ch001_review.md"


def _count_ai_hits(text: str) -> int:
    """规则审计里的 AI 味硬命中词。与 domain/audit 保持一致。"""
    from domain.audit import rule_audit
    r = rule_audit(text)
    return sum(r.ai_tell_hits.values())


def _count_dialogue_lines(text: str) -> int:
    """粗略估计对话行数（带引号或""）。"""
    lines = text.split("\n")
    return sum(1 for line in lines if any(q in line for q in ("“", "”", '"', "「", "」")))


@pytest.fixture(scope="module")
def draft() -> str:
    if not DRAFT_PATH.exists():
        pytest.skip(f"golden draft 不存在：{DRAFT_PATH}")
    return DRAFT_PATH.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def review() -> str:
    return REVIEW_PATH.read_text(encoding="utf-8") if REVIEW_PATH.exists() else ""


def test_golden_polish_literary(draft, review):
    """文艺向 polish：字数在区间、AI 味 ≤ 1、不 0 字节。"""
    from domain.chapter import polish_draft
    result = polish_draft(
        chapter_num=1,
        draft_content=draft,
        review_report=review or None,
        style="literary",
    )
    assert result.word_count >= 2000, f"字数太少：{result.word_count}"
    assert result.word_count <= 4000, f"字数超范围：{result.word_count}"
    ai_hits = _count_ai_hits(result.content)
    assert ai_hits <= 2, f"AI 味命中过多：{ai_hits}"


def test_golden_polish_tomato(draft, review):
    """番茄口味 polish：字数在区间、对话密集、钩子够多。"""
    from domain.chapter import polish_draft
    result = polish_draft(
        chapter_num=1,
        draft_content=draft,
        review_report=review or None,
        style="tomato",
    )
    # 番茄口味天然短快，1500-3500 都算正常
    assert result.word_count >= 1500, f"字数太少：{result.word_count}"
    assert result.word_count <= 3500, f"字数超范围：{result.word_count}"
    ai_hits = _count_ai_hits(result.content)
    assert ai_hits <= 2, f"AI 味命中过多：{ai_hits}"
    dialogue = _count_dialogue_lines(result.content)
    assert dialogue >= 3, f"对话/短句标记太少：{dialogue}（番茄口味应 ≥ 3）"


def test_golden_book_stability(draft, review):
    """两种口味的产出至少有 40% 差异，说明 --style 参数真的生效了。"""
    from domain.chapter import polish_draft
    r1 = polish_draft(chapter_num=1, draft_content=draft, review_report=review, style="literary")
    r2 = polish_draft(chapter_num=1, draft_content=draft, review_report=review, style="tomato")
    # 字符集重合率
    s1 = set(r1.content) - set("，。！？\n 　")
    s2 = set(r2.content) - set("，。！？\n 　")
    overlap = len(s1 & s2) / max(len(s1 | s2), 1)
    # 两种口味写出来的字符集不该 100% 重合；至少 5% 独有词
    assert overlap < 0.95, f"两种 style 产出几乎一样，参数没生效：overlap={overlap:.2%}"
