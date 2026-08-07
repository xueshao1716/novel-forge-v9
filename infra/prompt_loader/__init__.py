"""infra/prompt_loader — prompt 模板加载器。

Prompt 存储约定：`prompts/<category>/<name>.md`，可选 YAML frontmatter。

用法::

    from infra.prompt_loader import load_prompt
    tmpl = load_prompt("fable/three_step")
    filled = tmpl.render(genre="都市末世", protagonist="陈默")
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from string import Template
from typing import Any

import yaml

FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.DOTALL)


@dataclass
class PromptTemplate:
    """一个可复用的 prompt 模板。"""

    name: str
    category: str
    version: str
    body: str
    variables: list[str] = field(default_factory=list)
    frontmatter: dict[str, Any] = field(default_factory=dict)

    def render(self, **kwargs: Any) -> str:
        """填入变量返回最终 prompt。缺变量报错。"""
        missing = [v for v in self.variables if v not in kwargs]
        if missing:
            raise ValueError(f"prompt {self.category}/{self.name} 缺变量: {missing}")
        # 用 string.Template 的 $var 语法，避开 {}/f-string 冲突
        return Template(self.body).safe_substitute(**kwargs)

    def id(self) -> str:
        return f"{self.category}/{self.name}@{self.version}"


def _prompts_root() -> Path:
    override = os.getenv("NF_PROMPTS_ROOT")
    if override:
        return Path(override)
    return Path(__file__).resolve().parent.parent.parent / "prompts"


@lru_cache(maxsize=256)
def load_prompt(path: str) -> PromptTemplate:
    """按 `<category>/<name>` 加载模板；缓存。

    支持 .md/.txt，扩展名可省略；.md 支持 YAML frontmatter。
    """
    if "/" not in path:
        raise ValueError(f"prompt path 必须是 category/name 形式，收到: {path}")
    category, name = path.split("/", 1)
    root = _prompts_root() / category
    candidates = [root / f"{name}.md", root / f"{name}.txt", root / name]
    for p in candidates:
        if p.exists():
            return _parse_prompt_file(p, category, name)
    raise FileNotFoundError(f"prompt 未找到: {path}（找过 {candidates}）")


def _parse_prompt_file(path: Path, category: str, name: str) -> PromptTemplate:
    raw = path.read_text(encoding="utf-8")
    m = FRONTMATTER_RE.match(raw)
    if m:
        fm = yaml.safe_load(m.group(1)) or {}
        body = m.group(2)
    else:
        fm = {}
        body = raw
    return PromptTemplate(
        name=name,
        category=category,
        version=str(fm.get("version", "1.0")),
        body=body.strip() + "\n",
        variables=fm.get("variables", []) or [],
        frontmatter=fm,
    )


def clear_cache() -> None:
    load_prompt.cache_clear()
