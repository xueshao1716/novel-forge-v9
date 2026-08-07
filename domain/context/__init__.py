"""domain/context — 章节上下文编译器（原生 v8）。

工作流::

    intent（章节焦点）
        + TRUTH/*.md 相关片段（world/characters/plot/rules/canon）
        + RUNTIME/observations（活跃钩子）
        + RUNTIME/reflections（前 1-2 章反思）
        + RUNTIME/*_reflect.md（playbook 规则）
        + 前一章 chapter 尾部摘要
        ↓ (纯本地拼装，不调 LLM)
    ChapterContext{prev_summary, active_hooks, character_states,
                   world_snippets, playbook_rules, style_hints}
        ↓
    RUNTIME/contexts/ch{N:03d}.json

对外契约::

    from domain.context import compile_context, ChapterContext, save_context, load_context
    ctx = compile_context(project="myproj", chapter_num=3, intent=intent)

不调 LLM（v3 的 context_compiler 也是纯拼装 + playbook 选优）。
domain 层零 openai/httpx/requests import。
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# dataclass
# ---------------------------------------------------------------------------
@dataclass
class ChapterContext:
    """章节上下文。"""
    chapter: int
    prev_summary: str = ""
    active_hooks: list[dict[str, Any]] = field(default_factory=list)
    character_states: list[dict[str, Any]] = field(default_factory=list)
    world_snippets: list[dict[str, str]] = field(default_factory=list)  # [{source, text}]
    playbook_rules: str = ""
    style_hints: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def summary(self) -> str:
        return (
            f"第{self.chapter}章 · hooks={len(self.active_hooks)} "
            f"chars={len(self.character_states)} "
            f"world={len(self.world_snippets)} "
            f"prev_summary={'✓' if self.prev_summary else '✗'} "
            f"playbook={'✓' if self.playbook_rules else '✗'}"
        )


# ---------------------------------------------------------------------------
# 项目根解析
# ---------------------------------------------------------------------------
def _resolve_project_root(project: str | Path) -> Path:
    if isinstance(project, Path):
        return project
    try:
        from infra import storage
        return storage.project_path(str(project))
    except Exception:
        return Path(project)


# ---------------------------------------------------------------------------
# TRUTH 片段抽取
# ---------------------------------------------------------------------------
_MAX_SNIPPET_LINES = 8
_MAX_SNIPPETS = 6


def _read_text_safe(p: Path) -> str:
    if not p.exists():
        return ""
    try:
        return p.read_text(encoding="utf-8")
    except OSError:
        return ""


def _extract_relevant_snippets(text: str, keywords: list[str], *, max_lines: int = _MAX_SNIPPET_LINES) -> str:
    """从 TRUTH 长文里抽相关行。空关键词就取最后 max_lines 行（最新的）。"""
    if not text.strip():
        return ""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ""
    if not keywords:
        return "\n".join(lines[-max_lines:])
    hits: list[str] = []
    for ln in lines:
        for kw in keywords:
            if kw and kw in ln:
                hits.append(ln)
                break
        if len(hits) >= max_lines:
            break
    if not hits:
        # 关键词没命中，兜底取最后 max_lines 行
        return "\n".join(lines[-max_lines:])
    return "\n".join(hits)


def _focus_keywords(focus: str) -> list[str]:
    """从 intent.focus 里提中文关键词（简单 2-4 字截片）。"""
    if not focus:
        return []
    words = re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]{2,6}", focus)
    # 去掉一些无意义高频词
    stop = {"这章", "本章", "他们", "关于", "推进"}
    return [w for w in words if w not in stop][:6]


# ---------------------------------------------------------------------------
# 活跃伏笔
# ---------------------------------------------------------------------------
def _load_active_hooks(root: Path) -> list[dict[str, Any]]:
    """从 RUNTIME/observations 累积 planted - resolved。"""
    obs_dir = root / "RUNTIME" / "observations"
    if not obs_dir.exists():
        return []
    planted: dict[str, dict[str, Any]] = {}
    resolved_ids: set[str] = set()
    for p in sorted(obs_dir.glob("ch*_facts.json")):
        try:
            data = json.loads(_read_text_safe(p))
        except (json.JSONDecodeError, ValueError):
            continue
        chapter_num = data.get("chapter") if isinstance(data, dict) else None
        for h in (data.get("hooks_planted") or []) if isinstance(data, dict) else []:
            if not isinstance(h, dict):
                continue
            hid = str(h.get("id") or "").strip()
            if not hid:
                continue
            planted[hid] = {
                "id": hid,
                "description": str(h.get("description") or "").strip(),
                "planted_at": chapter_num,
            }
        for h in (data.get("hooks_resolved") or []) if isinstance(data, dict) else []:
            if isinstance(h, dict):
                hid = str(h.get("id") or "").strip()
                if hid:
                    resolved_ids.add(hid)
    return [v for k, v in planted.items() if k not in resolved_ids]


# ---------------------------------------------------------------------------
# 前一章尾段摘要
# ---------------------------------------------------------------------------
_PREV_TAIL_PARAS = 3


def _prev_chapter_summary(root: Path, chapter_num: int) -> str:
    if chapter_num <= 1:
        return ""
    prev = chapter_num - 1
    # 优先用滚动摘要（原生 v8 长文能力）：截至 prev 章的 ChapterSummary
    try:
        from domain.summary import load_summary
        sm = load_summary(root, prev)
        if sm is not None:
            block = sm.as_context_block()
            if block.strip():
                return block
    except Exception as e:  # noqa: BLE001 —— summary 是可选依赖，绝不能挂断 context 编译
        log.debug("prev_summary 拉滚动摘要失败，回退到章尾拼装: %s", e)
    # 兜底：前一章尾段（老逻辑，保底可读性）
    for suffix in ("_polished.md", ".md"):
        p = root / "CHAPTERS" / f"ch{prev:03d}{suffix}"
        text = _read_text_safe(p)
        if text.strip():
            paras = [x for x in text.split("\n\n") if x.strip() and not x.strip().startswith("#")]
            if paras:
                return "\n\n".join(paras[-_PREV_TAIL_PARAS:])
            return text[-1500:]
    return ""


# ---------------------------------------------------------------------------
# playbook 规则（累积前面章节的 reflect）
# ---------------------------------------------------------------------------
_MAX_PLAYBOOK_CHARS = 3000


def _playbook_rules(root: Path, chapter_num: int) -> str:
    parts: list[str] = []
    for i in range(1, chapter_num):
        p = root / "RUNTIME" / f"ch{i:03d}_reflect.md"
        text = _read_text_safe(p)
        if not text.strip():
            continue
        parts.append(f"### 来自 ch{i} 的规则\n{text.strip()}")
    if not parts:
        return ""
    joined = "\n\n".join(parts)
    if len(joined) > _MAX_PLAYBOOK_CHARS:
        # 保留末尾（最新章节的规则更相关）
        joined = "...(前略)\n\n" + joined[-_MAX_PLAYBOOK_CHARS:]
    return joined


# ---------------------------------------------------------------------------
# 角色状态（从 TRUTH/character_matrix.json + characters.md 拼）
# ---------------------------------------------------------------------------
def _character_states(root: Path, focus_keywords: list[str]) -> list[dict[str, Any]]:
    matrix_path = root / "TRUTH" / "character_matrix.json"
    matrix: list[dict[str, Any]] = []
    if matrix_path.exists():
        try:
            data = json.loads(_read_text_safe(matrix_path))
            if isinstance(data, list):
                matrix = [x for x in data if isinstance(x, dict)]
        except (json.JSONDecodeError, ValueError):
            matrix = []
    # 优先给出 focus 关键词命中的角色
    if focus_keywords and matrix:
        hits = []
        rest = []
        for c in matrix:
            name = str(c.get("name") or "")
            if any(kw in name for kw in focus_keywords if kw):
                hits.append(c)
            else:
                rest.append(c)
        return (hits + rest)[:6]
    return matrix[:6]


# ---------------------------------------------------------------------------
# 风格提示（从 briefing + focus 生成简单 hint）
# ---------------------------------------------------------------------------
def _style_hints(briefing: dict | None, intent_focus: str, intent_tone: str) -> list[str]:
    hints: list[str] = []
    if briefing:
        genre = str(briefing.get("genre") or "").strip()
        if genre:
            hints.append(f"题材：{genre}")
    if intent_tone:
        hints.append(f"本章语气：{intent_tone}")
    if intent_focus:
        hints.append(f"本章焦点：{intent_focus[:60]}")
    hints.append("禁止 AI 味词：综上所述 / 值得注意的是 / 让我们 / 首先其次最后")
    return hints


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def compile_context(
    project: str | Path,
    chapter_num: int,
    intent: Any = None,
) -> ChapterContext:
    """编译第 chapter_num 章的上下文。

    参数:
        project: 项目名/路径
        chapter_num: 章节号
        intent: ChapterIntent 实例或等价 dict；用来定关键词/语气/hooks
    """
    root = _resolve_project_root(project)

    intent_focus = ""
    intent_tone = ""
    hooks_to_resolve: list[str] = []
    if intent is not None:
        if hasattr(intent, "focus"):
            intent_focus = str(getattr(intent, "focus", "") or "")
            intent_tone = str(getattr(intent, "tone", "") or "")
            hooks_to_resolve = list(getattr(intent, "hooks_to_resolve", []) or [])
        elif isinstance(intent, dict):
            intent_focus = str(intent.get("focus") or "")
            intent_tone = str(intent.get("tone") or "")
            hooks_to_resolve = list(intent.get("hooks_to_resolve") or [])

    keywords = _focus_keywords(intent_focus)

    # 世界片段：world 全量注入（承载时代锚点/金手指规则等硬设定，不能被截断）
    # rules / plot / canon 按关键词抽相关片段
    _WORLD_FULL_MAX_CHARS = 6000  # world 单独放宽上限，超过才截
    world_snippets: list[dict[str, str]] = []

    # 1. world.md —— 全量注入（在设定长度上限内），避免"时代锚点"这类硬事实被截掉
    world_text = _read_text_safe(root / "TRUTH" / "world.md")
    if world_text.strip():
        if len(world_text) > _WORLD_FULL_MAX_CHARS:
            world_text = world_text[:_WORLD_FULL_MAX_CHARS] + "\n...(truncated)"
        world_snippets.append({"source": "world", "text": world_text})

    # 1b. 本章 Main Skeleton 骨架（plot-plan 生成）—— 全量注入，不走关键词过滤
    #    骨架是本章的权威锚点（time_anchor/location/goal/beat/hook_*），
    #    与关键词无关，必须每章都拿到。
    from infra.plot_reader import read_chapter_skeleton_from_project
    chapter_skeleton_text = read_chapter_skeleton_from_project(root, chapter_num)
    if chapter_skeleton_text:
        world_snippets.append({
            "source": "plot_skeleton",
            "text": "【本章主线骨架（权威锚点，与 briefing 冲突时以此为准）】\n\n" + chapter_skeleton_text,
        })

    # 2. 其他 TRUTH 文档：按 intent 关键词抽相关片段
    for name in ("rules", "plot", "canon"):
        text = _read_text_safe(root / "TRUTH" / f"{name}.md")
        snippet = _extract_relevant_snippets(text, keywords)
        if snippet:
            world_snippets.append({"source": name, "text": snippet})
        if len(world_snippets) >= _MAX_SNIPPETS:
            break

    # 活跃伏笔（把 intent 想兑现的排前面）
    all_hooks = _load_active_hooks(root)
    if hooks_to_resolve:
        priority = [h for h in all_hooks if h["id"] in hooks_to_resolve]
        rest = [h for h in all_hooks if h["id"] not in hooks_to_resolve]
        active_hooks = priority + rest
    else:
        active_hooks = all_hooks

    # 角色状态
    character_states = _character_states(root, keywords)

    # 前情摘要
    prev_summary = _prev_chapter_summary(root, chapter_num)

    # playbook
    playbook = _playbook_rules(root, chapter_num)

    # 风格提示
    briefing = _load_briefing_safe(root)
    style_hints = _style_hints(briefing, intent_focus, intent_tone)

    return ChapterContext(
        chapter=chapter_num,
        prev_summary=prev_summary,
        active_hooks=active_hooks[:12],
        character_states=character_states,
        world_snippets=world_snippets,
        playbook_rules=playbook,
        style_hints=style_hints,
    )


def _load_briefing_safe(root: Path) -> dict:
    p = root / "briefing.json"
    if not p.exists():
        return {}
    try:
        return json.loads(_read_text_safe(p))
    except (json.JSONDecodeError, ValueError):
        return {}


# ---------------------------------------------------------------------------
# 落盘 / 读回
# ---------------------------------------------------------------------------
def context_path(project_root: Path, chapter_num: int) -> Path:
    return project_root / "RUNTIME" / "contexts" / f"ch{chapter_num:03d}.json"


def save_context(project_root: Path, ctx: ChapterContext) -> Path:
    from infra import storage
    p = context_path(project_root, ctx.chapter)
    storage.write_json(p, ctx.to_dict())
    return p


def load_context(project_root: Path, chapter_num: int) -> ChapterContext | None:
    from infra import storage
    data = storage.read_json(context_path(project_root, chapter_num), default=None)
    if not data:
        return None
    return ChapterContext(
        chapter=data.get("chapter", chapter_num),
        prev_summary=str(data.get("prev_summary") or ""),
        active_hooks=list(data.get("active_hooks") or []),
        character_states=list(data.get("character_states") or []),
        world_snippets=list(data.get("world_snippets") or []),
        playbook_rules=str(data.get("playbook_rules") or ""),
        style_hints=list(data.get("style_hints") or []),
    )


__all__ = [
    "ChapterContext",
    "compile_context",
    "save_context",
    "load_context",
    "context_path",
]
