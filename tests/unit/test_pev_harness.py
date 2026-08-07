"""Tests for Harness Engineering v1 changes (2026-07-19):

1. domain/validators — 确定性章节结构校验（先于 LLM judge 的传感器）
2. domain/radar fail_trace — 结构化失败追踪（防信号稀释）
3. domain/pev_guard — PEV 强制终止条件（防环路失控）
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest


# ---------------------------------------------------------------------
# 1) Validators
# ---------------------------------------------------------------------
class TestValidators:
    def test_empty_chapter(self):
        from domain.validators import validate_chapter_structure
        r = validate_chapter_structure("", target_words=3000)
        assert not r.ok
        assert "EMPTY" in r.codes

    def test_too_short_chapter(self):
        from domain.validators import validate_chapter_structure
        r = validate_chapter_structure("短。" * 100, target_words=3000)
        assert not r.ok
        assert "TOO_SHORT" in r.codes
        assert "TOO_FEW_PARAS" in r.codes
        assert "NO_DIALOGUE" in r.codes

    def test_good_chapter_passes(self):
        from domain.validators import validate_chapter_structure
        para = (
            "沈延盯着屏幕右下角的报错信息，手指在键盘上悬了三秒。"
            "六号机的脚本应该在他没注意的时候已经跑到了第三个循环。"
            "\u201c谁动了我的脚本？\u201d他的声音在自己耳朵里听起来比预想的更沉。"
            "他回头看了一眼。网吧角落里有三个初中生在打LOL，吧台没人动过。"
            "他在脑子里跑了一遍可能的解释，又一遍。第三遍时他放弃了。"
            "屏幕上又多了一行日志。不是六号机——是三号机。"
        )
        ch = "\n\n".join([para] * 20)
        r = validate_chapter_structure(ch, target_words=3000)
        assert r.ok, f"应通过但挂了：{r.codes} | {r.details} | stats={r.stats}"

    def test_ai_taste_phrase_blocked(self):
        from domain.validators import validate_chapter_structure
        para = "沈延坐在网吧前台，看着眼前十二岁的少年。" * 5
        ai_ch = "\n\n".join([para] * 18) + "\n\n总而言之，这事不简单。"
        r = validate_chapter_structure(ai_ch, target_words=3000)
        assert "FORBIDDEN_PHRASE" in r.codes

    def test_first_para_too_long(self):
        from domain.validators import validate_chapter_structure
        long_first = "啊" * 600 + "\n\n" + "\n\n".join(["段。" * 30] * 18)
        r = validate_chapter_structure(long_first, target_words=3000)
        assert "FIRST_PARA_TOO_LONG" in r.codes

    def test_last_para_too_short(self):
        from domain.validators import validate_chapter_structure
        para = "段。" * 30
        no_end = "\n\n".join([para] * 18) + "\n\n嗯。"
        r = validate_chapter_structure(no_end, target_words=3000)
        assert "LAST_PARA_TOO_SHORT" in r.codes

    def test_validation_report_to_dict(self):
        from domain.validators import validate_chapter_structure
        r = validate_chapter_structure("短的", target_words=3000)
        d = r.to_dict()
        assert "ok" in d and "codes" in d and "details" in d and "stats" in d
        assert isinstance(d["codes"], list)


# ---------------------------------------------------------------------
# 2) Radar fail_trace
# ---------------------------------------------------------------------
class TestRadarFailTrace:
    def test_fail_trace_classifies_by_position(self):
        from domain.radar import RadarScore, _FAIL_LOCATION_BUCKETS

        mock = RadarScore(chapter_num=1)
        mock.scores = {
            "hook": 3,        # FAIL → opening
            "pacing": 5,      # WARN → middle_warn
            "character": 7,
            "conflict": 4,    # FAIL → middle
            "ai_taste": 8,
            "skeleton_fidelity": 9,
            "retention_hook": 2,  # FAIL → ending
        }
        mock.reasons = {d: f"{d} 短评" for d in mock.scores}

        # 复刻 score_chapter 内部的 fail_trace 构造逻辑
        FAIL_T, WARN_T = 4, 6
        fail_codes, fail_trace = {}, []
        for dim, sc in mock.scores.items():
            if sc <= FAIL_T:
                b = _FAIL_LOCATION_BUCKETS.get(dim, "global")
                fail_codes.setdefault(b, []).append(dim)
                fail_trace.append({
                    "where": b, "dim": dim, "score": sc,
                    "msg": mock.reasons.get(dim, ""), "severity": "high",
                })
            elif sc <= WARN_T:
                b = _FAIL_LOCATION_BUCKETS.get(dim, "global")
                fail_codes.setdefault(b + "_warn", []).append(dim)
                fail_trace.append({
                    "where": b + "_warn", "dim": dim, "score": sc,
                    "msg": mock.reasons.get(dim, ""), "severity": "low",
                })

        assert "hook" in fail_codes["opening"]
        assert "conflict" in fail_codes["middle"]
        assert "retention_hook" in fail_codes["ending"]
        assert "pacing" in fail_codes["middle_warn"]
        # 高严重度条目数
        highs = [ft for ft in fail_trace if ft["severity"] == "high"]
        assert len(highs) == 3


# ---------------------------------------------------------------------
# 3) PevGuard
# ---------------------------------------------------------------------
class TestPevGuard:
    def test_pass_after_one_good_attempt(self):
        from domain.pev_guard import PevGuard
        from domain.validators import validate_chapter_structure
        from domain.radar import RadarScore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            guard = PevGuard(root, chapter_num=1, max_attempts=3, pass_threshold=42)

            para = (
                "沈延盯着屏幕右下角的报错信息，手指在键盘上悬了三秒。"
                "六号机的脚本应该在他没注意的时候已经跑到了第三个循环。"
                "\u201c谁动了我的脚本？\u201d他的声音在自己耳朵里听起来比预想的更沉。"
                "他回头看了一眼。网吧角落里有三个初中生在打LOL。"
            )
            good_ch = "\n\n".join([para] * 20)
            val = validate_chapter_structure(good_ch, target_words=3000)
            score = RadarScore(chapter_num=1)
            score.scores = {d: 8 for d in [
                "hook", "pacing", "character", "conflict",
                "ai_taste", "skeleton_fidelity", "retention_hook",
            ]}
            score.total = 56
            score.latency_s = 1.0

            rec = guard.record(
                draft=good_ch, validation=val, score=score,
                model="test", latency_s=1.0,
                draft_path=root / "ch001_v0.md",
            )
            assert guard.passed, "好章应该通过"
            assert rec.validation_ok
            assert rec.radar_total == 56

    def test_exhaust_after_max_attempts(self):
        from domain.pev_guard import PevGuard, PevExhausted
        from domain.validators import validate_chapter_structure
        from domain.radar import RadarScore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            guard = PevGuard(root, chapter_num=99, max_attempts=3, pass_threshold=42)

            val = validate_chapter_structure("短。" * 50, target_words=3000)
            score = RadarScore(chapter_num=99)
            score.scores = {d: 3 for d in [
                "hook", "pacing", "character", "conflict",
                "ai_taste", "skeleton_fidelity", "retention_hook",
            ]}
            score.total = 21
            score.latency_s = 1.0

            exhausted = False
            for _ in range(3):
                guard.record(
                    draft="短。" * 50, validation=val, score=score,
                    model="t", latency_s=1.0, draft_path=root / "x.md",
                )
                try:
                    guard.enforce_or_raise()
                except PevExhausted:
                    exhausted = True
                    break
            assert exhausted, "应该抛 PevExhausted"
            assert len(guard.state.attempts) == 3
            assert not guard.state.passed

    def test_persist_pev_log(self):
        from domain.pev_guard import PevGuard
        from domain.validators import validate_chapter_structure
        from domain.radar import RadarScore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            guard = PevGuard(root, chapter_num=5, max_attempts=2, pass_threshold=42)
            val = validate_chapter_structure("短的", target_words=3000)
            score = RadarScore(chapter_num=5)
            score.scores = {d: 3 for d in ["hook","pacing","character","conflict","ai_taste","skeleton_fidelity","retention_hook"]}
            score.total = 21

            guard.record(draft="短的", validation=val, score=score, model="t", latency_s=1.0)
            log = root / "RUNTIME" / "pev_log.json"
            assert log.exists()
            d = json.loads(log.read_text())
            assert any(h["chapter_num"] == 5 for h in d["history"])