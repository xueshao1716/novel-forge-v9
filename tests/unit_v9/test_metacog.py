"""v9 metacog 单元测试。"""
from __future__ import annotations

import json
from dataclasses import dataclass

import pytest

from domain_v9.metacog import (
    ImbalanceType,
    audit_to_metacog_report,
    detect,
    regulate,
)


# --- 用简化桩子模拟 v8 RuleAuditReport ---
@dataclass
class FakeRule:
    word_count: int


def test_detect_low_volume():
    rule = FakeRule(word_count=1500)
    imbs = detect(rule, llm_report=None, target_words=3000)
    types = [i.type for i in imbs]
    assert ImbalanceType.OUTPUT_VOLUME_LOW in types
    # 字数 1500/3000=0.5 属于严重
    vol = next(i for i in imbs if i.type == ImbalanceType.OUTPUT_VOLUME_LOW)
    assert vol.severity > 0.2


def test_detect_no_imbalance_when_healthy():
    rule = FakeRule(word_count=3200)
    imbs = detect(rule, llm_report={"character_depth_score": 4.5, "integration_score": 4.8},
                  target_words=3000)
    assert imbs == []


def test_detect_shallow_character():
    rule = FakeRule(word_count=3000)
    imbs = detect(rule, llm_report={"character_depth_score": 2.5}, target_words=3000)
    assert any(i.type == ImbalanceType.CHARACTER_DEPTH_SHALLOW for i in imbs)


def test_detect_from_markdown_dimensions():
    """若无结构化 score，从 dimensions markdown 里抓。"""
    rule = FakeRule(word_count=3000)
    md = "## 26 维评分\n- 人物深度: 2.8\n- 情节整合: 3.2\n- 语感: 4.5"
    imbs = detect(rule, llm_report={"dimensions": md}, target_words=3000)
    types = [i.type for i in imbs]
    assert ImbalanceType.CHARACTER_DEPTH_SHALLOW in types
    assert ImbalanceType.INTEGRATION_LOW in types


def test_detect_rumination_after_3_revisions():
    rule = FakeRule(word_count=3000)
    imbs = detect(rule, llm_report=None, target_words=3000, revision_count=3)
    assert any(i.type == ImbalanceType.RUMINATION_STUCK for i in imbs)


def test_regulate_maps_types_to_roles():
    rule = FakeRule(word_count=1000)
    imbs = detect(rule, llm_report={"character_depth_score": 2.0}, target_words=3000, revision_count=3)
    hints = regulate(imbs)
    role_set = {h.role_to_recall for h in hints}
    # 三种失衡对应 EXEC/IDEA/COORD
    assert "EXEC" in role_set
    assert "IDEA" in role_set
    assert "COORD" in role_set


def test_regulate_sorts_by_severity():
    rule = FakeRule(word_count=100)  # 极低 → severity 高
    imbs = detect(rule, llm_report={"character_depth_score": 3.4}, target_words=3000)
    hints = regulate(imbs)
    # 音量失衡应排在字符深度前面（严重度更高）
    assert hints[0].role_to_recall == "EXEC"


def test_bridge_writes_json_file(tmp_path):
    rule = FakeRule(word_count=1500)
    report = audit_to_metacog_report(
        project_path=tmp_path,
        chapter_num=6,
        rule_report=rule,
        llm_report={"character_depth_score": 2.5},
        target_words=3000,
    )
    out = tmp_path / "RUNTIME" / "metacog" / "ch006.json"
    assert out.exists()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["chapter"] == 6
    assert data["healthy"] is False
    assert len(data["imbalances"]) >= 2
    assert len(data["fix_hints"]) >= 2


def test_bridge_healthy_case(tmp_path):
    rule = FakeRule(word_count=3200)
    report = audit_to_metacog_report(
        project_path=tmp_path,
        chapter_num=7,
        rule_report=rule,
        llm_report={"character_depth_score": 4.5, "integration_score": 4.8},
        target_words=3000,
    )
    assert report["healthy"] is True
    assert report["imbalances"] == []
