"""domain/character_drive — 每章 write 前的角色决策推演（v8 原生化）。

从 v7 的 `foundation/character_drive.py` 剥离出干净版本：
- **Perceive → Retrieve → Decide → Intent** 四步合并成一次 LLM 调用（`prompts/character_drive/prd.md`）
- **CharacterDecision** dataclass：character / perceive / retrieve / decide / intent
- **CharacterDecisions**：一整章所有活跃角色的决策集合 + LLM 元信息
- 结果落 `<project>/RUNTIME/character_drives/ch{N:03d}.json`

domain 层零 openai/httpx/requests import。LLM 走 `infra.llm.get_client()`，
prompt 走 `infra.prompt_loader.load_prompt()`。
"""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from infra import storage
from infra.llm import LLMError, get_client
from infra.prompt_loader import load_prompt

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# dataclass
# ---------------------------------------------------------------------------
@dataclass
class CharacterDecision:
    """单个角色本章的 4 步决策。"""
    character: str
    perceive: str = ""
    retrieve: str = ""
    decide: str = ""
    intent: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def as_context_bullet(self) -> str:
        """把决策拼成一小段可以塞进 write context 的 markdown。"""
        parts = [f"- **{self.character}**"]
        if self.perceive:
            parts.append(f"  · 感知：{self.perceive}")
        if self.retrieve:
            parts.append(f"  · 回忆：{self.retrieve}")
        if self.decide:
            parts.append(f"  · 决策：{self.decide}")
        if self.intent:
            parts.append(f"  · 本章意图：{self.intent}")
        return "\n".join(parts)


@dataclass
class CharacterDecisions:
    """一整章的决策集合。"""
    chapter: int
    decisions: list[CharacterDecision] = field(default_factory=list)
    model: str = ""
    latency_s: float = 0.0
    raw: str = ""

    def total(self) -> int:
        return len(self.decisions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "chapter": self.chapter,
            "decisions": [d.to_dict() for d in self.decisions],
            "model": self.model,
            "latency_s": self.latency_s,
        }

    def as_context(self) -> str:
        """把整章决策拼成可以塞进 write context 的 markdown 段落。"""
        if not self.decisions:
            return ""
        lines = ["## 角色驱动器（本章意图）"]
        for d in self.decisions:
            lines.append(d.as_context_bullet())
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# JSON 抽取
# ---------------------------------------------------------------------------
def _extract_json_object(text: str) -> dict[str, Any]:
    s = text.strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    l = s.find("{")
    r = s.rfind("}")
    if l == -1 or r == -1 or r <= l:
        raise ValueError(f"未找到 JSON 对象：{text[:200]}")
    return json.loads(s[l : r + 1])


# ---------------------------------------------------------------------------
# 上下文材料
# ---------------------------------------------------------------------------
def _load_characters_snapshot(project_root: Path, active_chars: list[str]) -> str:
    """从 TRUTH/characters.md + TRUTH/character_matrix.json 拼出档案快照。"""
    parts: list[str] = []
    matrix = project_root / "TRUTH" / "character_matrix.json"
    if matrix.exists():
        try:
            data = json.loads(matrix.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list):
            picked = []
            for item in data:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "")
                if not active_chars or name in active_chars:
                    picked.append(item)
            if picked:
                parts.append("### character_matrix.json")
                parts.append(json.dumps(picked, ensure_ascii=False, indent=2))
    ch_md = project_root / "TRUTH" / "characters.md"
    if ch_md.exists():
        text = ch_md.read_text(encoding="utf-8").strip()
        if len(text) > 2000:
            text = text[:2000] + "\n... (省略)"
        parts.append("### TRUTH/characters.md\n" + text)
    if not parts:
        return "（无角色档案，作者请补 TRUTH/characters.md 或 character_matrix.json）"
    return "\n\n".join(parts)


def _load_world_snapshot(project_root: Path) -> str:
    """从 TRUTH/world.md + LAYERS/world.md 拼出世界快照。"""
    parts: list[str] = []
    for rel in ("TRUTH/world.md", "LAYERS/world.md"):
        p = project_root / rel
        if p.exists():
            text = p.read_text(encoding="utf-8").strip()
            if not text:
                continue
            if len(text) > 1500:
                text = text[:1500] + "\n... (省略)"
            parts.append(f"### {rel}\n{text}")
    if not parts:
        return "（无世界设定，作者请补 TRUTH/world.md 或 LAYERS/world.md）"
    return "\n\n".join(parts)


def _load_recent_chapter_tail(
    project_root: Path,
    chapter_num: int,
    max_chars: int = 1500,
) -> str:
    """取上一章成稿（优先 polished）末尾若干字。"""
    prev = chapter_num - 1
    if prev < 1:
        return "（本章为开篇，没有前情）"
    for tag in (f"ch{prev:03d}_polished.md", f"ch{prev:03d}.md"):
        p = project_root / "CHAPTERS" / tag
        if p.exists():
            text = p.read_text(encoding="utf-8").strip()
            if len(text) > max_chars:
                text = "..." + text[-max_chars:]
            return f"### 上一章（ch{prev}）尾段\n{text}"
    return "（上一章文件未找到）"


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def run_character_drive(
    project: str | Path,
    chapter_num: int,
    active_chars: list[str] | None = None,
) -> CharacterDecisions:
    """跑一次角色决策推演。

    参数:
        project: 项目名或绝对路径
        chapter_num: 本章号（1-based）
        active_chars: 本章活跃角色名列表；空/None 表示"全体主要角色"

    返回:
        CharacterDecisions（写盘完毕）
    """
    project_root = _project_root(project)
    active = [s for s in (active_chars or []) if str(s).strip()]

    tmpl = load_prompt("character_drive/prd")
    prompt = tmpl.render(
        chapter_num=chapter_num,
        characters_json=_load_characters_snapshot(project_root, active),
        world_snapshot=_load_world_snapshot(project_root),
        recent_chapter_tail=_load_recent_chapter_tail(project_root, chapter_num),
        active_chars_hint=(
            "、".join(active) if active else "（未指定，请自行挑主角+关键配角）"
        ),
    )

    client = get_client()
    try:
        resp = client.complete_full(
            prompt=prompt,
            role="character_drive",
            system="你是角色驱动器，只输出 JSON，不解释。",
        )
    except LLMError as e:
        log.warning("character_drive LLM 失败: %s", e)
        result = CharacterDecisions(chapter=chapter_num)
        save_decisions(project_root, result)
        return result

    raw = resp["content"]
    try:
        data = _extract_json_object(raw)
    except (ValueError, json.JSONDecodeError) as e:
        log.warning("character_drive JSON 解析失败: %s, raw=%s", e, raw[:200])
        result = CharacterDecisions(
            chapter=chapter_num,
            model=resp.get("model", ""),
            latency_s=resp.get("latency_s", 0.0),
            raw=raw,
        )
        save_decisions(project_root, result)
        return result

    decisions: list[CharacterDecision] = []
    raw_list = data.get("decisions")
    if isinstance(raw_list, list):
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            name = str(item.get("character") or "").strip()
            if not name:
                continue
            decisions.append(
                CharacterDecision(
                    character=name,
                    perceive=str(item.get("perceive") or "").strip(),
                    retrieve=str(item.get("retrieve") or "").strip(),
                    decide=str(item.get("decide") or "").strip(),
                    intent=str(item.get("intent") or "").strip(),
                )
            )

    result = CharacterDecisions(
        chapter=chapter_num,
        decisions=decisions,
        model=resp.get("model", ""),
        latency_s=resp.get("latency_s", 0.0),
        raw=raw,
    )
    save_decisions(project_root, result)
    return result


# ---------------------------------------------------------------------------
# 持久化
# ---------------------------------------------------------------------------
def decisions_path(project_root: Path, chapter_num: int) -> Path:
    return project_root / "RUNTIME" / "character_drives" / f"ch{chapter_num:03d}.json"


def save_decisions(project_root: Path, decisions: CharacterDecisions) -> Path:
    """落盘 `RUNTIME/character_drives/ch{N:03d}.json`。raw 字段不写盘。"""
    p = decisions_path(project_root, decisions.chapter)
    payload = decisions.to_dict()
    storage.write_json(p, payload)
    return p


def load_decisions(project_root: Path, chapter_num: int) -> CharacterDecisions | None:
    p = decisions_path(project_root, chapter_num)
    data = storage.read_json(p, default=None)
    if not data:
        return None
    raw_decisions = data.get("decisions") or []
    decisions = []
    if isinstance(raw_decisions, list):
        for item in raw_decisions:
            if not isinstance(item, dict):
                continue
            decisions.append(
                CharacterDecision(
                    character=str(item.get("character") or ""),
                    perceive=str(item.get("perceive") or ""),
                    retrieve=str(item.get("retrieve") or ""),
                    decide=str(item.get("decide") or ""),
                    intent=str(item.get("intent") or ""),
                )
            )
    return CharacterDecisions(
        chapter=int(data.get("chapter") or chapter_num),
        decisions=decisions,
        model=str(data.get("model") or ""),
        latency_s=float(data.get("latency_s") or 0.0),
    )


def _project_root(project: str | Path) -> Path:
    if isinstance(project, Path):
        return project
    return storage.project_path(project)


__all__ = [
    "CharacterDecision",
    "CharacterDecisions",
    "run_character_drive",
    "save_decisions",
    "load_decisions",
    "decisions_path",
]
