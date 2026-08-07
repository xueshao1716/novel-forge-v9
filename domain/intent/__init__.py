"""domain/intent — 章节意图编译器（原生 v8）。

工作流::

    briefing + layer_state + prev_reflection + open_hooks
        ↓ (LLM: role=intent)
    ChapterIntent{focus, predator_ratio, plant_ratio, hooks_to_plant, hooks_to_resolve, tone}
        ↓
    RUNTIME/intents/ch{N:03d}.json

对外契约::

    from domain.intent import compile_intent, ChapterIntent, save_intent, load_intent
    intent = compile_intent(project="myproj", chapter_num=3)
    save_intent(project_root, intent)

domain 层零 openai/httpx/requests import；LLM 走 infra.llm，prompt 走 infra.prompt_loader。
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
# dataclass
# ---------------------------------------------------------------------------
@dataclass
class ChapterIntent:
    """章节意图。"""
    chapter: int
    focus: str = ""
    predator_ratio: float = 0.5
    plant_ratio: float = 0.5
    hooks_to_plant: list[dict[str, Any]] = field(default_factory=list)
    hooks_to_resolve: list[str] = field(default_factory=list)
    tone: str = ""
    model: str = ""
    latency_s: float = 0.0
    raw: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def summary(self) -> str:
        return (
            f"第{self.chapter}章 · focus={self.focus} · "
            f"predator={self.predator_ratio:.2f} plant={self.plant_ratio:.2f} · "
            f"tone={self.tone}"
        )


# ---------------------------------------------------------------------------
# JSON 抽取（复用 observer/reflector 的策略）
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
        raise ValueError(f"未在意图编译器输出里找到 JSON 对象：{text[:200]}")
    return json.loads(s[l : r + 1])


def _clamp_ratio(v: Any, default: float = 0.5) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if f < 0.0:
        return 0.0
    if f > 1.0:
        return 1.0
    return f


def _coerce_hooks_to_plant(v: Any) -> list[dict[str, Any]]:
    if not isinstance(v, list):
        return []
    out: list[dict[str, Any]] = []
    for item in v:
        if isinstance(item, dict):
            out.append({
                "id": str(item.get("id") or item.get("description") or "").strip(),
                "description": str(item.get("description") or item.get("desc") or "").strip(),
            })
        elif isinstance(item, str):
            s = item.strip()
            if s:
                out.append({"id": s, "description": s})
    return [h for h in out if h["id"] or h["description"]]


def _coerce_hooks_to_resolve(v: Any) -> list[str]:
    if not isinstance(v, list):
        return []
    out: list[str] = []
    for item in v:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        elif isinstance(item, dict):
            hid = str(item.get("id") or item.get("hook_id") or "").strip()
            if hid:
                out.append(hid)
    return out


# ---------------------------------------------------------------------------
# 输入构造
# ---------------------------------------------------------------------------
_MAX_BRIEFING = 800
_MAX_LAYER = 1500
_MAX_REFLECTION = 1500
_MAX_HOOKS = 20


def _briefing_summary(briefing: dict | None) -> str:
    if not briefing:
        return "（无 briefing）"
    parts: list[str] = []
    for key in ("title", "genre", "brief"):
        v = str(briefing.get(key, "") or "").strip()
        if v:
            parts.append(f"{key}: {v}")
    text = "\n".join(parts) if parts else "（briefing 为空）"
    return text[:_MAX_BRIEFING]


def _fmt_open_hooks(hooks: list[dict[str, Any]] | None) -> str:
    if not hooks:
        return "（无活跃伏笔）"
    lines: list[str] = []
    for h in hooks[:_MAX_HOOKS]:
        hid = str(h.get("id") or h.get("hook_id") or "").strip()
        desc = str(h.get("description") or h.get("desc") or "").strip()
        if not hid and not desc:
            continue
        lines.append(f"- id={hid or '(无id)'}: {desc}")
    return "\n".join(lines) if lines else "（无活跃伏笔）"


def _fmt_layer_state(layer_state: Any) -> str:
    if not layer_state:
        return "（无层级状态快照）"
    if isinstance(layer_state, str):
        return layer_state[:_MAX_LAYER]
    try:
        s = json.dumps(layer_state, ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        s = str(layer_state)
    if len(s) > _MAX_LAYER:
        s = s[:_MAX_LAYER] + "\n... (省略)"
    return s


def _fmt_reflection(prev: Any) -> str:
    if not prev:
        return "（无上一章复盘）"
    if isinstance(prev, dict):
        text = str(prev.get("playbook_delta") or prev.get("text") or "")
    else:
        text = str(prev)
    text = text.strip()
    if not text:
        return "（无上一章复盘）"
    if len(text) > _MAX_REFLECTION:
        text = text[:_MAX_REFLECTION] + "\n... (省略)"
    return text


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def compile_intent(
    project: str | Path,
    chapter_num: int,
    *,
    layer_state: Any = None,
    prev_reflection: Any = None,
    briefing: dict | None = None,
    open_hooks: list[dict[str, Any]] | None = None,
) -> ChapterIntent:
    """编译第 chapter_num 章的意图。

    参数:
        project: 项目名/路径。用于自动从 briefing.json / TRUTH/plot.md 拉兜底。
        chapter_num: 章节号
        layer_state: 五层状态快照（dict / str），可空
        prev_reflection: 上一章 reflect 产物（str 或 dict），可空
        briefing: 项目简介 dict；不传则尝试从项目根 load
        open_hooks: 当前活跃伏笔列表；不传则尝试从项目自动扫

    返回:
        ChapterIntent
    """
    # 自动填充 briefing / open_hooks（如果没显式传）
    root = _resolve_project_root(project)
    if briefing is None:
        briefing = _load_briefing_safe(root)
    if open_hooks is None:
        open_hooks = _auto_open_hooks(root)

    # 拉当章 Main Skeleton 骨架（plot-plan 生成，是本章主线的权威锚点）
    from infra.plot_reader import read_chapter_skeleton_from_project
    chapter_skeleton = read_chapter_skeleton_from_project(root, chapter_num)

    tmpl = load_prompt("intent/compile")
    prompt = tmpl.render(
        chapter_num=chapter_num,
        chapter_skeleton=chapter_skeleton or "（无 Main Skeleton，先跑 plot-plan）",
        briefing_summary=_briefing_summary(briefing),
        layer_state=_fmt_layer_state(layer_state),
        prev_reflection=_fmt_reflection(prev_reflection),
        open_hooks=_fmt_open_hooks(open_hooks),
    )
    client = get_client()

    try:
        resp = client.complete_full(
            prompt=prompt,
            role="intent",
            system="你是章节意图编译器，只输出 JSON，不解释。",
        )
    except LLMError as e:
        log.warning("intent LLM 失败: %s，返回默认意图", e)
        return ChapterIntent(chapter=chapter_num)

    raw = resp["content"]
    try:
        data = _extract_json_object(raw)
    except (ValueError, json.JSONDecodeError) as e:
        log.warning("intent JSON 解析失败: %s, raw=%s", e, raw[:200])
        return ChapterIntent(
            chapter=chapter_num,
            model=resp.get("model", ""),
            latency_s=resp.get("latency_s", 0.0),
            raw=raw,
        )

    return ChapterIntent(
        chapter=chapter_num,
        focus=str(data.get("focus") or "").strip(),
        predator_ratio=_clamp_ratio(data.get("predator_ratio"), 0.5),
        plant_ratio=_clamp_ratio(data.get("plant_ratio"), 0.5),
        hooks_to_plant=_coerce_hooks_to_plant(data.get("hooks_to_plant")),
        hooks_to_resolve=_coerce_hooks_to_resolve(data.get("hooks_to_resolve")),
        tone=str(data.get("tone") or "").strip(),
        model=resp.get("model", ""),
        latency_s=resp.get("latency_s", 0.0),
        raw=raw,
    )


# ---------------------------------------------------------------------------
# 项目辅助
# ---------------------------------------------------------------------------
def _resolve_project_root(project: str | Path) -> Path:
    if isinstance(project, Path):
        return project
    try:
        from infra import storage
        return storage.project_path(str(project))
    except Exception:
        return Path(project)


def _load_briefing_safe(root: Path) -> dict:
    p = root / "briefing.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _auto_open_hooks(root: Path) -> list[dict[str, Any]]:
    """从 RUNTIME/observations/ch*_facts.json 里累积 planted - resolved 得到活跃伏笔。"""
    obs_dir = root / "RUNTIME" / "observations"
    if not obs_dir.exists():
        return []
    planted: dict[str, dict[str, Any]] = {}
    resolved_ids: set[str] = set()
    for p in sorted(obs_dir.glob("ch*_facts.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        for h in data.get("hooks_planted", []) or []:
            if not isinstance(h, dict):
                continue
            hid = str(h.get("id") or "").strip()
            if not hid:
                continue
            planted[hid] = {
                "id": hid,
                "description": str(h.get("description") or "").strip(),
            }
        for h in data.get("hooks_resolved", []) or []:
            if not isinstance(h, dict):
                continue
            hid = str(h.get("id") or "").strip()
            if hid:
                resolved_ids.add(hid)
    return [v for k, v in planted.items() if k not in resolved_ids]


# ---------------------------------------------------------------------------
# 落盘 / 读回
# ---------------------------------------------------------------------------
def intent_path(project_root: Path, chapter_num: int) -> Path:
    return project_root / "RUNTIME" / "intents" / f"ch{chapter_num:03d}.json"


def save_intent(project_root: Path, intent: ChapterIntent) -> Path:
    from infra import storage
    p = intent_path(project_root, intent.chapter)
    payload = intent.to_dict()
    payload.pop("raw", None)
    storage.write_json(p, payload)
    return p


def load_intent(project_root: Path, chapter_num: int) -> ChapterIntent | None:
    from infra import storage
    data = storage.read_json(intent_path(project_root, chapter_num), default=None)
    if not data:
        return None
    return ChapterIntent(
        chapter=data.get("chapter", chapter_num),
        focus=str(data.get("focus") or ""),
        predator_ratio=float(data.get("predator_ratio", 0.5) or 0.5),
        plant_ratio=float(data.get("plant_ratio", 0.5) or 0.5),
        hooks_to_plant=_coerce_hooks_to_plant(data.get("hooks_to_plant")),
        hooks_to_resolve=_coerce_hooks_to_resolve(data.get("hooks_to_resolve")),
        tone=str(data.get("tone") or ""),
        model=data.get("model", ""),
        latency_s=data.get("latency_s", 0.0),
    )


__all__ = [
    "ChapterIntent",
    "compile_intent",
    "save_intent",
    "load_intent",
    "intent_path",
]
