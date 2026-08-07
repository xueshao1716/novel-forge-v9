"""domain/character — 角色批量生成。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal

from infra.llm import get_client
from infra.prompt_loader import load_prompt


Mode = Literal["quick", "deep"]


@dataclass
class Character:
    name: str
    role: str  # protagonist/antagonist/support/foil
    personality: str = ""
    goals: str = ""
    fears: str = ""
    quirks: str = ""
    relationships: dict[str, str] = field(default_factory=dict)
    realism_imperfection: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


def generate_cast(
    *,
    genre: str,
    protagonist_brief: str,
    count: int = 8,
    mode: Mode = "deep",
) -> list[Character]:
    """一次批量生成角色矩阵，返回 Character 列表。"""
    tmpl = load_prompt(f"character/cast_{mode}")
    prompt = tmpl.render(
        genre=genre,
        protagonist_brief=protagonist_brief,
        count=count,
    )
    client = get_client()
    text = client.complete(
        prompt=prompt,
        role="character",
        system="你是网文人物设计师。严格输出 JSON 数组，不加前后文。",
        temperature=0.7,
        max_tokens=8000,
    )
    # 抠 JSON（防止模型加 ```json 包裹）
    payload = _extract_json_array(text)
    return [
        Character(
            name=item.get("name", "?"),
            role=item.get("role", "support"),
            personality=item.get("personality", ""),
            goals=item.get("goals", ""),
            fears=item.get("fears", ""),
            quirks=item.get("quirks", ""),
            relationships=item.get("relationships", {}),
            realism_imperfection=item.get("realism_imperfection", ""),
            raw=item,
        )
        for item in payload
    ]


def _extract_json_array(text: str) -> list[dict]:
    """从 LLM 输出里抠 JSON 数组，容忍 ```json 围栏 + 裸引号兜底。"""
    from infra.json_utils import extract_json_array as _impl
    try:
        return _impl(text)
    except ValueError as e:
        raise ValueError("模型未返回 JSON 数组:\n" + text[:400]) from e


__all__ = ["Character", "generate_cast", "Mode"]
