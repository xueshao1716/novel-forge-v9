"""domain/chapter_card — 章节写作卡编译器（原生 v8）。

包含两个 dataclass:

- ChapterMeta: 章节元信息（三幕位置、目标字数、期望伏笔数）
- ChapterCard: 一张完整的写作卡（meta + conflict + payoff + settlement + hook）

工作流::

    intent + context
        ↓ (LLM: role=chapter_card)
    ChapterCard
        ↓
    RUNTIME/cards/ch{N:03d}.json

对外契约::

    from domain.chapter_card import generate_card, ChapterCard, ChapterMeta, save_card, load_card
    card = generate_card(project="myproj", chapter_num=3, intent=intent, context=ctx)

domain 层零 openai/httpx/requests import。
"""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from infra.llm import LLMError, get_client
from infra.prompt_loader import load_prompt

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 三幕位置
# ---------------------------------------------------------------------------
ACT_POSITIONS = ("opening", "rising", "climax", "falling", "resolution")


def _infer_act_position(chapter_num: int, total_chapters: int | None = None) -> str:
    """粗略推断三幕位置。没给总章数就按 chapter_num 阶梯划分（1-3=opening, 4-6=rising, 每 4 章一个 climax 节奏）。"""
    if total_chapters and total_chapters > 0:
        r = chapter_num / total_chapters
        if r <= 0.15:
            return "opening"
        if r <= 0.45:
            return "rising"
        if r <= 0.65:
            return "climax"
        if r <= 0.85:
            return "falling"
        return "resolution"
    # 无总章数：给一个开放式启发（1-3 opening, 4-8 rising, 9 climax, 循环）
    if chapter_num <= 3:
        return "opening"
    if chapter_num <= 8:
        return "rising"
    # 每 10 章一个 climax
    phase = (chapter_num - 1) % 10
    if phase == 8:
        return "climax"
    if phase == 9:
        return "falling"
    return "rising"


# ---------------------------------------------------------------------------
# dataclass
# ---------------------------------------------------------------------------
@dataclass
class ChapterMeta:
    chapter_num: int
    act_position: str = "rising"
    target_wc: int = 3500
    expected_hooks_count: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ChapterCard:
    meta: ChapterMeta
    conflict: str = ""
    payoff: str = ""
    settlement: str = ""
    hook: str = ""
    model: str = ""
    latency_s: float = 0.0
    raw: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "meta": self.meta.to_dict(),
            "conflict": self.conflict,
            "payoff": self.payoff,
            "settlement": self.settlement,
            "hook": self.hook,
            "model": self.model,
            "latency_s": self.latency_s,
        }

    def validate(self) -> list[str]:
        errs: list[str] = []
        if not self.conflict.strip():
            errs.append("缺 conflict")
        if not self.payoff.strip():
            errs.append("缺 payoff")
        if not self.settlement.strip():
            errs.append("缺 settlement")
        if not self.hook.strip():
            errs.append("缺 hook")
        return errs

    def summary(self) -> str:
        return (
            f"第{self.meta.chapter_num}章卡（{self.meta.act_position}, 目标 {self.meta.target_wc} 字）\n"
            f"冲突: {self.conflict}\n爽点: {self.payoff}\n结算: {self.settlement}\n钩子: {self.hook}"
        )

    def as_prompt_block(self) -> str:
        """把卡片格式化成给 write 命令 --card 参数用的字符串。"""
        return self.summary()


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
        raise ValueError(f"未在 chapter_card 输出里找到 JSON 对象：{text[:200]}")
    return json.loads(s[l : r + 1])


# ---------------------------------------------------------------------------
# Prompt 输入拼装
# ---------------------------------------------------------------------------
def _fmt_hooks_to_plant(intent) -> str:
    hooks = getattr(intent, "hooks_to_plant", None) if intent is not None else None
    if not hooks:
        return "（无）"
    lines = []
    for h in hooks:
        hid = h.get("id") if isinstance(h, dict) else ""
        desc = h.get("description") if isinstance(h, dict) else ""
        lines.append(f"- id={hid}: {desc}")
    return "\n".join(lines)


def _fmt_hooks_to_resolve(intent, active_hooks) -> str:
    ids = getattr(intent, "hooks_to_resolve", None) if intent is not None else None
    if not ids:
        return "（无）"
    active_by_id = {h["id"]: h for h in (active_hooks or []) if isinstance(h, dict) and h.get("id")}
    lines = []
    for hid in ids:
        h = active_by_id.get(hid)
        if h:
            lines.append(f"- id={hid}: {h.get('description', '')}")
        else:
            lines.append(f"- id={hid}: (描述未记录)")
    return "\n".join(lines)


def _fmt_active_hooks(active_hooks) -> str:
    if not active_hooks:
        return "（无）"
    lines = []
    for h in active_hooks[:8]:
        if not isinstance(h, dict):
            continue
        lines.append(f"- id={h.get('id', '')}: {h.get('description', '')}")
    return "\n".join(lines) if lines else "（无）"


def _fmt_character_states(character_states) -> str:
    if not character_states:
        return "（无角色档案）"
    lines = []
    for c in character_states[:6]:
        if not isinstance(c, dict):
            continue
        name = c.get("name") or "?"
        role = c.get("role") or ""
        personality = c.get("personality") or c.get("description") or ""
        lines.append(f"- {name}（{role}）：{str(personality)[:80]}")
    return "\n".join(lines) if lines else "（无角色档案）"


def _fmt_world_snippets(world_snippets) -> str:
    if not world_snippets:
        return "（无）"
    parts = []
    for s in world_snippets[:6]:
        if not isinstance(s, dict):
            continue
        src = s.get("source", "?")
        text = str(s.get("text") or "").strip()
        if text:
            parts.append(f"### {src}\n{text}")
    return "\n\n".join(parts) if parts else "（无）"


def _fmt_prev_summary(text: str) -> str:
    if not text or not text.strip():
        return "（首章，无上一章尾段）"
    if len(text) > 1200:
        text = text[-1200:]
    return text


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def generate_card(
    project: str | Path,
    chapter_num: int,
    intent: Any = None,
    context: Any = None,
    *,
    target_wc: int = 3500,
    total_chapters: int | None = None,
    act_position: str | None = None,
    expected_hooks_count: int | None = None,
) -> ChapterCard:
    """基于 intent + context 生成章节写作卡。"""
    # meta
    pos = act_position if act_position in ACT_POSITIONS else _infer_act_position(chapter_num, total_chapters)
    if expected_hooks_count is None:
        hooks_to_plant = list(getattr(intent, "hooks_to_plant", []) or []) if intent is not None else []
        expected_hooks_count = max(1, len(hooks_to_plant))
    meta = ChapterMeta(
        chapter_num=chapter_num,
        act_position=pos,
        target_wc=target_wc,
        expected_hooks_count=expected_hooks_count,
    )

    # intent 字段
    intent_focus = str(getattr(intent, "focus", "") or "") if intent is not None else ""
    intent_tone = str(getattr(intent, "tone", "") or "") if intent is not None else ""
    predator_ratio = float(getattr(intent, "predator_ratio", 0.5) or 0.5) if intent is not None else 0.5
    plant_ratio = float(getattr(intent, "plant_ratio", 0.5) or 0.5) if intent is not None else 0.5

    # context 字段
    prev_summary = str(getattr(context, "prev_summary", "") or "") if context is not None else ""
    active_hooks = list(getattr(context, "active_hooks", []) or []) if context is not None else []
    character_states = list(getattr(context, "character_states", []) or []) if context is not None else []
    world_snippets = list(getattr(context, "world_snippets", []) or []) if context is not None else []

    tmpl = load_prompt("chapter_card/generate")
    prompt = tmpl.render(
        chapter_num=chapter_num,
        act_position=pos,
        target_wc=target_wc,
        intent_focus=intent_focus or "（未指定）",
        intent_tone=intent_tone or "（未指定）",
        predator_ratio=f"{predator_ratio:.2f}",
        plant_ratio=f"{plant_ratio:.2f}",
        hooks_to_plant=_fmt_hooks_to_plant(intent),
        hooks_to_resolve=_fmt_hooks_to_resolve(intent, active_hooks),
        prev_summary=_fmt_prev_summary(prev_summary),
        active_hooks=_fmt_active_hooks(active_hooks),
        character_states=_fmt_character_states(character_states),
        world_snippets=_fmt_world_snippets(world_snippets),
    )
    client = get_client()

    try:
        resp = client.complete_full(
            prompt=prompt,
            role="chapter_card",
            system="你是章节写作卡编辑，只输出 JSON，不解释。",
        )
    except LLMError as e:
        log.warning("chapter_card LLM 失败: %s，返回空卡片", e)
        return ChapterCard(meta=meta)

    raw = resp["content"]
    try:
        data = _extract_json_object(raw)
    except (ValueError, json.JSONDecodeError) as e:
        log.warning("chapter_card JSON 解析失败: %s, raw=%s", e, raw[:200])
        return ChapterCard(
            meta=meta,
            model=resp.get("model", ""),
            latency_s=resp.get("latency_s", 0.0),
            raw=raw,
        )

    return ChapterCard(
        meta=meta,
        conflict=str(data.get("conflict") or "").strip(),
        payoff=str(data.get("payoff") or data.get("climax_point") or "").strip(),
        settlement=str(data.get("settlement") or "").strip(),
        hook=str(data.get("hook") or data.get("hook_next") or "").strip(),
        model=resp.get("model", ""),
        latency_s=resp.get("latency_s", 0.0),
        raw=raw,
    )


# ---------------------------------------------------------------------------
# 落盘 / 读回
# ---------------------------------------------------------------------------
def _resolve_project_root(project: str | Path) -> Path:
    if isinstance(project, Path):
        return project
    try:
        from infra import storage
        return storage.project_path(str(project))
    except Exception:
        return Path(project)


def card_path(project_root: Path, chapter_num: int) -> Path:
    return project_root / "RUNTIME" / "cards" / f"ch{chapter_num:03d}.json"


def save_card(project_root: Path, card: ChapterCard) -> Path:
    from infra import storage
    p = card_path(project_root, card.meta.chapter_num)
    storage.write_json(p, card.to_dict())
    return p


def load_card(project_root: Path, chapter_num: int) -> ChapterCard | None:
    from infra import storage
    data = storage.read_json(card_path(project_root, chapter_num), default=None)
    if not data:
        return None
    meta_data = data.get("meta") or {}
    meta = ChapterMeta(
        chapter_num=int(meta_data.get("chapter_num", chapter_num)),
        act_position=str(meta_data.get("act_position", "rising")),
        target_wc=int(meta_data.get("target_wc", 3500) or 3500),
        expected_hooks_count=int(meta_data.get("expected_hooks_count", 1) or 1),
    )
    return ChapterCard(
        meta=meta,
        conflict=str(data.get("conflict") or ""),
        payoff=str(data.get("payoff") or ""),
        settlement=str(data.get("settlement") or ""),
        hook=str(data.get("hook") or ""),
        model=data.get("model", ""),
        latency_s=data.get("latency_s", 0.0),
    )


__all__ = [
    "ChapterMeta",
    "ChapterCard",
    "ACT_POSITIONS",
    "generate_card",
    "save_card",
    "load_card",
    "card_path",
]
