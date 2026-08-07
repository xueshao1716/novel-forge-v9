"""domain_v9.soul.injection — 灵魂档案的落盘、加载、拼接、LLM 推断。

四个 API：
- load_soul(project, name) → SoulSymbiont | None
- save_soul(project, symbiont) → Path
- render_soul_context(project, names, depth) → str
- infer_soul_from_briefing(project, name, briefing) → SoulSymbiont
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from infra.llm.client import get_client
from infra.prompt_loader import load_prompt

from .symbiont import SoulSymbiont

# 匹配 ```json ... ``` / ``` ... ``` 之类的 fence，宽松兼容
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def _souls_dir(project_path: str | Path) -> Path:
    """返回 <project>/state/souls/，不存在则创建。"""
    root = Path(project_path)
    souls = root / "state" / "souls"
    souls.mkdir(parents=True, exist_ok=True)
    return souls


def _soul_file(project_path: str | Path, char_name: str) -> Path:
    return _souls_dir(project_path) / f"{char_name}.json"


def load_soul(project_path: str | Path, char_name: str) -> SoulSymbiont | None:
    """读 state/souls/<name>.json；文件不存在返回 None（不抛）。"""
    fp = _soul_file(project_path, char_name)
    if not fp.exists():
        return None
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    return SoulSymbiont.from_dict(data)


def save_soul(project_path: str | Path, symbiont: SoulSymbiont) -> Path:
    """写入并返回文件路径。目录不存在自动创建。"""
    fp = _soul_file(project_path, symbiont.name)
    fp.write_text(
        json.dumps(symbiont.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return fp


def render_soul_context(
    project_path: str | Path,
    char_names: list[str],
    depth: str = "standard",
) -> str:
    """把多个角色 soul 拼成一段 prompt-ready 上下文。缺失的角色静默跳过。"""
    parts: list[str] = []
    for name in char_names or []:
        s = load_soul(project_path, name)
        if s is None:
            continue
        parts.append(s.to_prompt_snippet(depth=depth))
    return "\n\n".join(parts)


def _extract_json_block(text: str) -> str:
    """从 LLM content 里剥出 JSON 主体：优先剥 fence，其次找第一个 {...}。"""
    if not text:
        return "{}"
    text = text.strip()
    m = _FENCE_RE.search(text)
    if m:
        return m.group(1).strip()
    # 找第一个 { 到最后一个 } 的片段（容错 LLM 前后带解释）
    lo, hi = text.find("{"), text.rfind("}")
    if lo != -1 and hi != -1 and hi > lo:
        return text[lo : hi + 1]
    return text


def infer_soul_from_briefing(
    project_path: str | Path,
    char_name: str,
    briefing_text: str,
) -> SoulSymbiont:
    """从人物简报 LLM 推断出完整 SoulSymbiont，并落盘。

    LLM 返回严格 JSON（我们剥 fence + 抽 {…}），构造 SoulSymbiont 后 save_soul。
    """
    tmpl = load_prompt("soul/infer")
    prompt = tmpl.render(char_name=char_name, briefing=briefing_text)

    client = get_client()
    result = client.complete_full(prompt, role="draft", temperature=0.4)
    content = (result or {}).get("content", "") if isinstance(result, dict) else str(result)

    payload_str = _extract_json_block(content)
    try:
        payload: dict[str, Any] = json.loads(payload_str)
    except json.JSONDecodeError as e:
        raise ValueError(
            f"LLM 输出无法解析为 JSON（char={char_name}）：{e}；原文前 200 字：{content[:200]}"
        ) from e

    # 允许 LLM 忘了带 name，我们兜底
    payload.setdefault("name", char_name)
    symbiont = SoulSymbiont.from_dict(payload)
    save_soul(project_path, symbiont)
    return symbiont
