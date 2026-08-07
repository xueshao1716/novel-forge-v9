"""tests/unit/test_prompt_loader.py"""
from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from infra.prompt_loader import clear_cache, load_prompt


@pytest.fixture(autouse=True)
def _reset_cache():
    clear_cache()
    yield
    clear_cache()


def test_load_existing_chapter_draft_deep():
    t = load_prompt("chapter/draft_deep")
    assert t.category == "chapter"
    assert t.name == "draft_deep"
    assert "chapter_num" in t.variables
    # 版本随 genre_rules/anti_detect 等注入迭代，只校验大版本号 >= 1
    assert t.version.startswith("1.")


def test_render_fills_variables():
    t = load_prompt("chapter/draft_quick")
    # v1.1 起 draft_quick 加了 genre_rules 变量（可空字符串）
    out = t.render(
        chapter_num=1, title="开场", intent="i", context="c", card="k",
        genre_rules="",
    )
    assert "第 1 章" in out or "$chapter_num" not in out
    assert "开场" in out


def test_missing_variable_raises():
    t = load_prompt("chapter/draft_deep")
    with pytest.raises(ValueError):
        t.render(chapter_num=1)  # 缺一堆


def test_unknown_prompt_raises():
    with pytest.raises(FileNotFoundError):
        load_prompt("chapter/does_not_exist")


def test_bad_path_raises():
    with pytest.raises(ValueError):
        load_prompt("no_slash")


def test_custom_root(tmp_path: Path, monkeypatch):
    (tmp_path / "custom").mkdir()
    p = tmp_path / "custom" / "hello.md"
    p.write_text(textwrap.dedent("""\
        ---
        version: 2.5
        variables: [name]
        ---
        hello $name
    """), encoding="utf-8")
    monkeypatch.setenv("NF_PROMPTS_ROOT", str(tmp_path))
    clear_cache()
    t = load_prompt("custom/hello")
    assert t.version == "2.5"
    assert t.render(name="世界").strip() == "hello 世界"
