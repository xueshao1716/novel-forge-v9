"""v9 soul 单元测试 —— mock LLM，不真调用。"""
from __future__ import annotations

import json

import pytest

from domain_v9.soul import (
    SoulSymbiont,
    WoundCore,
    YearningEngine,
    MaskConstruction,
    EvolutionDrive,
    infer_soul_from_briefing,
    load_soul,
    render_soul_context,
    save_soul,
)


# ---------------------------------------------------------------------------
# helper：构造一个完整的 symbiont
# ---------------------------------------------------------------------------
def _make_symbiont(name="陈默") -> SoulSymbiont:
    return SoulSymbiont(
        name=name,
        wound_core=WoundCore(
            event="父亲车祸时他在游戏厅",
            age=12,
            body_memory="游戏机声引发心悸",
            repeat_pattern="回避冲突",
        ),
        yearning_engine=YearningEngine(
            surface="变强",
            deep="被承认存在",
            fear_admit="自己脆弱",
        ),
        mask_construction=MaskConstruction(
            outer="冷酷学霸",
            behavior="少说话多观察",
            language_fingerprint="用问句反弹",
        ),
        evolution_drive=EvolutionDrive(
            stage="试探",
            next_stage="连接",
            trigger_needed="遇到能看穿面具的人",
        ),
        status="alive",
    )


# ---------------------------------------------------------------------------
# 序列化
# ---------------------------------------------------------------------------
def test_symbiont_roundtrip():
    s = _make_symbiont()
    d = s.to_dict()
    s2 = SoulSymbiont.from_dict(d)
    assert s2.name == s.name
    assert s2.wound_core == s.wound_core
    assert s2.yearning_engine == s.yearning_engine
    assert s2.mask_construction == s.mask_construction
    assert s2.evolution_drive == s.evolution_drive
    assert s2.status == s.status


def test_from_dict_tolerates_missing_fields():
    minimal = {"name": "路人甲"}
    s = SoulSymbiont.from_dict(minimal)
    assert s.name == "路人甲"
    assert s.wound_core.event == ""  # 默认值


def test_from_dict_missing_name_raises():
    with pytest.raises(ValueError):
        SoulSymbiont.from_dict({"wound_core": {"event": "x"}})


# ---------------------------------------------------------------------------
# to_prompt_snippet
# ---------------------------------------------------------------------------
def test_snippet_lite_short():
    s = _make_symbiont()
    lite = s.to_prompt_snippet(depth="lite")
    assert "陈默" in lite
    assert lite.count("\n") <= 2  # 2 行左右


def test_snippet_standard_has_four_layers():
    s = _make_symbiont()
    std = s.to_prompt_snippet(depth="standard")
    for keyword in ("创伤内核", "渴望驱动", "面具", "演化"):
        assert keyword in std, f"standard 缺关键字: {keyword}"


def test_snippet_pro_longer_than_standard():
    s = _make_symbiont()
    pro = s.to_prompt_snippet(depth="pro")
    std = s.to_prompt_snippet(depth="standard")
    assert len(pro) > len(std)
    assert "可能触发" in pro


# ---------------------------------------------------------------------------
# load / save
# ---------------------------------------------------------------------------
def test_save_and_load_soul_roundtrip(tmp_path):
    s = _make_symbiont()
    fp = save_soul(tmp_path, s)
    assert fp.exists()
    assert fp.name == "陈默.json"

    s2 = load_soul(tmp_path, "陈默")
    assert s2 is not None
    assert s2.wound_core.event == "父亲车祸时他在游戏厅"


def test_load_soul_missing_returns_none(tmp_path):
    assert load_soul(tmp_path, "不存在") is None


def test_render_soul_context_skips_missing(tmp_path):
    save_soul(tmp_path, _make_symbiont("陈默"))
    save_soul(tmp_path, _make_symbiont("苏晚"))

    out = render_soul_context(tmp_path, ["陈默", "苏晚", "路人甲"], depth="lite")
    assert "陈默" in out
    assert "苏晚" in out
    assert "路人甲" not in out  # 缺失静默跳过


def test_render_soul_context_empty_names(tmp_path):
    assert render_soul_context(tmp_path, [], depth="standard") == ""


# ---------------------------------------------------------------------------
# infer_soul_from_briefing —— mock LLM
# ---------------------------------------------------------------------------
_VALID_LLM_JSON = json.dumps({
    "wound_core": {
        "event": "小学被同学孤立",
        "age": 8,
        "body_memory": "耳鸣",
        "repeat_pattern": "先冷脸再求和",
    },
    "yearning_engine": {
        "surface": "混得比谁都好",
        "deep": "被无条件接住",
        "fear_admit": "怕再被抛下",
    },
    "mask_construction": {
        "outer": "毒舌乐子人",
        "behavior": "用玩笑挡真情",
        "language_fingerprint": "'不然咋的'开头",
    },
    "evolution_drive": {
        "stage": "封闭",
        "next_stage": "试探",
        "trigger_needed": "有人接住她的毒舌",
    },
}, ensure_ascii=False)


@pytest.fixture
def _mock_llm(monkeypatch):
    from infra.llm import client as client_mod
    import domain_v9.soul.injection as inj_mod

    log = []

    class _FakeClient:
        def complete_full(self, prompt, **kw):
            log.append({"prompt_len": len(prompt), "kwargs": kw})
            return {"content": _VALID_LLM_JSON, "model": "test", "latency_s": 0.01}

    fc = _FakeClient()
    monkeypatch.setattr(inj_mod, "get_client", lambda: fc)
    monkeypatch.setattr(client_mod, "get_client", lambda: fc, raising=False)
    return log


def test_infer_soul_parses_json_and_writes_file(tmp_path, _mock_llm):
    s = infer_soul_from_briefing(tmp_path, "苏晚", "苏晚，25 岁，程序员，毒舌但心软")
    assert s.name == "苏晚"
    assert s.wound_core.age == 8
    assert s.mask_construction.outer == "毒舌乐子人"
    # 落盘
    assert (tmp_path / "state" / "souls" / "苏晚.json").exists()
    # LLM 被调 1 次
    assert len(_mock_llm) == 1


def test_infer_soul_strips_json_fences(tmp_path, monkeypatch):
    import domain_v9.soul.injection as inj_mod

    fenced = f"```json\n{_VALID_LLM_JSON}\n```"

    class _FC:
        def complete_full(self, prompt, **kw):
            return {"content": fenced, "model": "test", "latency_s": 0.01}

    monkeypatch.setattr(inj_mod, "get_client", lambda: _FC())

    s = infer_soul_from_briefing(tmp_path, "苏晚", "brief")
    assert s.wound_core.event == "小学被同学孤立"


def test_infer_soul_bad_json_raises(tmp_path, monkeypatch):
    import domain_v9.soul.injection as inj_mod

    class _FC:
        def complete_full(self, prompt, **kw):
            return {"content": "这不是 JSON，只是随口聊两句", "model": "t", "latency_s": 0}

    monkeypatch.setattr(inj_mod, "get_client", lambda: _FC())

    with pytest.raises(ValueError):
        infer_soul_from_briefing(tmp_path, "x", "brief")
