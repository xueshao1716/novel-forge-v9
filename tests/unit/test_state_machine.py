"""tests/unit/test_state_machine.py — 章节状态机 property test."""
from __future__ import annotations

import pytest

from domain.state import (
    LEGAL_TRANSITIONS,
    ChapterState,
    ChapterStatus,
    IllegalTransition,
)


def test_default_state_is_planned():
    s = ChapterState(chapter_id="ch001")
    assert s.status == ChapterStatus.PLANNED


def test_legal_transition_planned_to_drafting():
    s = ChapterState(chapter_id="ch001")
    s2 = s.transition_to(ChapterStatus.DRAFTING)
    assert s2.status == ChapterStatus.DRAFTING
    assert s2.metadata["prev_status"] == "PLANNED"


def test_illegal_transition_planned_to_published():
    s = ChapterState(chapter_id="ch001")
    with pytest.raises(IllegalTransition):
        s.transition_to(ChapterStatus.PUBLISHED)


def test_archived_is_terminal():
    s = ChapterState(chapter_id="ch001", status=ChapterStatus.ARCHIVED)
    assert s.is_terminal()
    with pytest.raises(IllegalTransition):
        s.transition_to(ChapterStatus.DRAFTING)


@pytest.mark.parametrize("src", list(ChapterStatus))
@pytest.mark.parametrize("dst", list(ChapterStatus))
def test_transition_matrix_matches_declaration(src, dst):
    s = ChapterState(chapter_id="x", status=src)
    allowed = dst in LEGAL_TRANSITIONS[src]
    if allowed:
        assert s.transition_to(dst).status == dst
    else:
        with pytest.raises(IllegalTransition):
            s.transition_to(dst)


def test_state_is_immutable_original_unchanged():
    s = ChapterState(chapter_id="ch001")
    s.transition_to(ChapterStatus.DRAFTING)
    assert s.status == ChapterStatus.PLANNED  # 原对象不变


def test_full_happy_path():
    """PLANNED → DRAFTING → WRITTEN → REVIEWED → POLISHED → PUBLISHED → ARCHIVED"""
    s = ChapterState(chapter_id="ch001")
    for status in [
        ChapterStatus.DRAFTING, ChapterStatus.WRITTEN, ChapterStatus.REVIEWED,
        ChapterStatus.POLISHED, ChapterStatus.PUBLISHED, ChapterStatus.ARCHIVED,
    ]:
        s = s.transition_to(status)
        assert s.status == status
    assert s.is_terminal()
