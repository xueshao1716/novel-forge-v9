"""tests/unit/test_genre.py — domain/genre 单元测试。"""
from __future__ import annotations

import pytest

from domain.genre import (
    GenreRules,
    list_available_genres,
    load_genre_rules,
    render_prompt_block,
)


def test_list_available_genres_covers_v7_five():
    ids = list_available_genres()
    for g in ("xianxia", "urban", "horror", "scifi", "tomato"):
        assert g in ids, f"{g}.yaml 未搬进 config/genres/"


def test_load_xianxia_returns_dataclass():
    r = load_genre_rules("xianxia")
    assert isinstance(r, GenreRules)
    assert r.genre_id == "xianxia"
    assert r.name  # 有名字
    # 至少有一条 required / tone / pacing
    assert r.required_elements or r.tone_hints or r.pacing_hints
    assert r.raw, "raw dict 应保留原始 yaml"


def test_alias_maps_chinese_to_id():
    r = load_genre_rules("玄幻")
    assert r.genre_id == "xianxia"

    r2 = load_genre_rules("都市")
    assert r2.genre_id == "urban"


def test_unknown_genre_falls_back_to_generic():
    r = load_genre_rules("赛博朋克无限流")
    assert r.genre_id == "generic"
    assert r.forbidden_elements, "通用兜底必须至少禁 AI 味套话"


def test_empty_genre_returns_generic():
    r = load_genre_rules("")
    assert r.genre_id == "generic"


def test_render_prompt_block_contains_all_sections():
    r = load_genre_rules("horror")
    block = render_prompt_block(r)
    assert "题材规则" in block
    assert "必包含" in block
    assert "禁区" in block
    assert "语气提示" in block
    assert "节奏提示" in block
    assert "钩子方向" in block


def test_render_prompt_block_generic():
    """通用兜底也能出 block（用于用户没填 genre 的场景）。"""
    r = load_genre_rules("")
    block = render_prompt_block(r)
    assert "通用" in block or "generic" in block
    assert "AI 味" in block  # 通用禁区里有 AI 味套话


def test_domain_genre_no_llm_import():
    """铁律：domain/genre 不能 import openai/httpx/requests。用 AST 检查。"""
    import ast
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2]
           / "domain" / "genre" / "__init__.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    banned = {"openai", "httpx", "requests"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in banned, f"违规: import {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                assert node.module.split(".")[0] not in banned, f"违规: from {node.module}"
