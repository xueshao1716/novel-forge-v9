"""集成测试 write_with_pev_v9 —— 用 stub 替掉 write_chapter_v9 跑真流程。

不调 LLM，不调雷达，只验证 PEV 循环的逻辑：
- 第 1 次写坏 → 重写
- 第 2 次写好 → 通过
- 第 3 次写坏 → 抛 PevExhausted（如果 max_attempts=2）
"""
import sys
from pathlib import Path

sys.path.insert(0, "/mnt/d/xinyu-zool/novel-forge-v9")

import tempfile
import pytest


# 生成符合 validator 的"好章"
def _make_good_chapter() -> str:
    para = (
        "沈延盯着屏幕右下角的报错信息，手指在键盘上悬了三秒。"
        "六号机的脚本应该在他没注意的时候已经跑到了第三个循环。"
        "\u201c谁动了我的脚本？\u201d他的声音在自己耳朵里听起来比预想的更沉。"
        "他回头看了一眼。网吧角落里有三个初中生在打LOL，吧台没人动过。"
        "他在脑子里跑了一遍可能的解释，又一遍。第三遍时他放弃了。"
        "屏幕上又多了一行日志。不是六号机——是三号机。"
    )
    return "\n\n".join([para] * 20)


# 生成 validator 不通过的"坏章"
def _make_bad_chapter() -> str:
    return "短。" * 100


def _stub_score_chapter_good(*args, **kwargs):
    """构造一个雷达分高、fail_trace 空的 mock（与真实 score_chapter 同 kwargs 风格）。"""
    from domain.radar import RadarScore
    chapter_num = kwargs.get("chapter_num") or (args[0] if args else 1)
    s = RadarScore(chapter_num=chapter_num)
    s.scores = {d: 8 for d in [
        "hook", "pacing", "character", "conflict",
        "ai_taste", "skeleton_fidelity", "retention_hook",
    ]}
    s.total = 56
    s.verdict = "ok"
    s.model = "stub"
    s.latency_s = 0.0
    return s


def _stub_score_chapter_bad(*args, **kwargs):
    from domain.radar import RadarScore
    chapter_num = kwargs.get("chapter_num") or (args[0] if args else 1)
    s = RadarScore(chapter_num=chapter_num)
    s.scores = {d: 3 for d in [
        "hook", "pacing", "character", "conflict",
        "ai_taste", "skeleton_fidelity", "retention_hook",
    ]}
    s.total = 21
    s.verdict = "bad"
    s.model = "stub"
    s.latency_s = 0.0
    return s


@pytest.fixture
def project_root():
    """在 storage.project_path 默认路径下建临时项目，确保 _project_root 能找到。"""
    import shutil
    base = Path("/home/xuexiaofeng/BOOKS/_test_pev_tmp")
    if base.exists():
        shutil.rmtree(base)
    base.mkdir(parents=True)
    root = base / "test_book"
    (root / "TRUTH").mkdir(parents=True)
    (root / "CHAPTERS").mkdir(parents=True)
    (root / "RUNTIME").mkdir(parents=True)
    yield root
    shutil.rmtree(base)


def test_write_with_pev_pass_on_first_attempt(project_root, monkeypatch):
    """好章 → 第 1 次直接通过"""
    from domain_v9 import pipeline_v9
    import domain.radar

    call_count = {"n": 0}

    def stub_write(*args, **kwargs):
        call_count["n"] += 1
        draft = _make_good_chapter()
        p = project_root / "CHAPTERS" / f"ch{1:03d}_v9.md"
        p.write_text(draft, encoding="utf-8")
        return {"chapter_num": 1, "final_path": str(p), "word_count": len(draft), "mode": {}}

    monkeypatch.setattr(pipeline_v9, "write_chapter_v9", stub_write)
    monkeypatch.setattr(domain.radar, "score_chapter", _stub_score_chapter_good)

    result = pipeline_v9.write_with_pev_v9(
        project_root, chapter_num=1,
        chapter_intent="测试意图",
        max_attempts=3, pass_threshold=42,
    )
    assert result["passed"]
    assert result["attempts_used"] == 1
    assert call_count["n"] == 1


def test_write_with_pev_pass_on_second_attempt(project_root, monkeypatch):
    """第一次写坏，第二次写好 → 通过，重写 1 次"""
    from domain_v9 import pipeline_v9
    import domain.radar

    call_count = {"n": 0}

    def stub_write(*args, **kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            draft = _make_bad_chapter()
        else:
            draft = _make_good_chapter()
        p = project_root / "CHAPTERS" / f"ch{1:03d}_v9.md"
        p.write_text(draft, encoding="utf-8")
        return {"chapter_num": 1, "final_path": str(p), "word_count": len(draft), "mode": {}}

    monkeypatch.setattr(pipeline_v9, "write_chapter_v9", stub_write)
    monkeypatch.setattr(domain.radar, "score_chapter", _stub_score_chapter_good)

    result = pipeline_v9.write_with_pev_v9(
        project_root, chapter_num=1,
        chapter_intent="测试意图",
        max_attempts=3, pass_threshold=42,
    )
    assert result["passed"]
    assert result["attempts_used"] == 2
    assert call_count["n"] == 2
    # 第 1 次 attempt 落盘应该 fail_trace 提示
    assert result["write_outputs"][0]["validation_ok"] is False
    assert result["write_outputs"][1]["validation_ok"] is True


def test_write_with_pev_exhausted(project_root, monkeypatch):
    """3 次都写坏 → 抛 PevExhausted"""
    from domain_v9 import pipeline_v9
    from domain.pev_guard import PevExhausted
    import domain.radar

    def stub_write(*args, **kwargs):
        ch_num = kwargs.get("chapter_num") or (args[1] if len(args) > 1 else 1)
        p = project_root / "CHAPTERS" / f"ch{1:03d}_v9.md"
        p.write_text(_make_bad_chapter(), encoding="utf-8")
        return {"chapter_num": 1, "final_path": str(p), "word_count": 100, "mode": {}}

    monkeypatch.setattr(pipeline_v9, "write_chapter_v9", stub_write)
    monkeypatch.setattr(domain.radar, "score_chapter", _stub_score_chapter_bad)

    with pytest.raises(PevExhausted):
        pipeline_v9.write_with_pev_v9(
            project_root, chapter_num=1,
            chapter_intent="测试意图",
            max_attempts=3, pass_threshold=42,
        )


def test_write_with_pev_persists_log(project_root, monkeypatch):
    """PEV 日志要落盘"""
    from domain_v9 import pipeline_v9
    import domain.radar
    import json

    def stub_write(*args, **kwargs):
        ch_num = kwargs.get("chapter_num") or (args[1] if len(args) > 1 else 1)
        p = project_root / "CHAPTERS" / f"ch{ch_num:03d}_v9.md"
        p.write_text(_make_good_chapter(), encoding="utf-8")
        return {"chapter_num": ch_num, "final_path": str(p), "word_count": 3000, "mode": {}}

    monkeypatch.setattr(pipeline_v9, "write_chapter_v9", stub_write)
    monkeypatch.setattr(domain.radar, "score_chapter", _stub_score_chapter_good)

    pipeline_v9.write_with_pev_v9(
        project_root, chapter_num=7,
        chapter_intent="测试",
        max_attempts=3, pass_threshold=42,
    )

    log = project_root / "RUNTIME" / "pev_log.json"
    assert log.exists()
    d = json.loads(log.read_text())
    assert any(h["chapter_num"] == 7 for h in d["history"])