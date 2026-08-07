"""tests/unit/test_audit_rules.py"""
from domain.audit import rule_audit


def test_wc_and_avg_sentence_length():
    text = "他站在门口。风吹过来。他没动。"
    r = rule_audit(text)
    assert r.word_count > 0
    assert r.avg_sentence_length > 0


def test_ai_tell_detected():
    text = "总而言之，他做出了选择。首先，他很冷静。其次，他决定行动。" * 3
    r = rule_audit(text)
    assert "总而言之" in r.ai_tell_hits
    assert "首先" in r.ai_tell_hits
    assert r.ai_tell_score > 0


def test_clean_text_low_score():
    text = "他抬手。指节发白。窗外一只鸟落下，又飞起。" * 20
    r = rule_audit(text)
    assert r.ai_tell_score == 0.0
