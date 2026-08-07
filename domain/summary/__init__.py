"""domain/summary — 滚动前文摘要（长文能力核心）。

工作流::

    最近 N 章正文 + 各章 facts + TRUTH 快照
        ↓ (LLM: role=summarizer)
    ChapterSummary{overall_arc, active_conflicts, character_states_delta,
                   recent_hooks, suggested_focus}
        ↓
    RUNTIME/summaries/upto_ch{N:03d}.json  ← 可复用，避免重算

对外契约::

    from domain.summary import summarize_chapters, key_facts, ChapterSummary
    summary = summarize_chapters(project, up_to_chapter=5, mode="rolling")
    facts = key_facts(project, up_to_chapter=5)

domain 层零 openai/httpx/requests import；LLM 走 infra.llm，prompt 走 infra.prompt_loader。
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from infra.llm import LLMError, get_client
from infra.prompt_loader import load_prompt

log = logging.getLogger(__name__)


DEFAULT_WINDOW = 5
_MAX_CHAPTER_CHARS = 4000  # 单章截断，防 context 爆
_MAX_TRUTH_CHARS = 1200    # 单个 TRUTH 文件截断
_MAX_FACTS_ITEMS = 30      # facts_bundle 里最多摊多少条


# ---------------------------------------------------------------------------
# dataclass —— 结构化摘要
# ---------------------------------------------------------------------------
@dataclass
class ChapterSummary:
    """一份滚动摘要。up_to_chapter 表示"截止到第 N 章为止（含）"。"""
    up_to_chapter: int
    overall_arc: str = ""
    active_conflicts: list[str] = field(default_factory=list)
    character_states_delta: list[dict[str, Any]] = field(default_factory=list)
    recent_hooks: list[dict[str, Any]] = field(default_factory=list)
    suggested_focus: str = ""
    window_size: int = DEFAULT_WINDOW
    mode: str = "rolling"
    model: str = ""
    latency_s: float = 0.0
    raw: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def summary(self) -> str:
        return (
            f"[upto ch{self.up_to_chapter} · window={self.window_size} · "
            f"conflicts={len(self.active_conflicts)} · hooks={len(self.recent_hooks)}] "
            f"{self.overall_arc}"
        )

    def as_context_block(self) -> str:
        """压成一段可直接嵌入 chapter context 的 markdown。"""
        if not (self.overall_arc or self.active_conflicts or self.recent_hooks):
            return ""
        lines: list[str] = [
            f"## 前情摘要（截至第 {self.up_to_chapter} 章 · rolling window={self.window_size}）",
        ]
        if self.overall_arc:
            lines.append(f"**主线**：{self.overall_arc}")
        if self.active_conflicts:
            lines.append("**活跃冲突**：")
            for c in self.active_conflicts:
                lines.append(f"- {c}")
        if self.character_states_delta:
            lines.append("**角色近况**：")
            for cs in self.character_states_delta:
                name = cs.get("name", "?")
                state = cs.get("state", "")
                lines.append(f"- {name}：{state}")
        if self.recent_hooks:
            lines.append("**近期未兑现钩子**：")
            for h in self.recent_hooks:
                lines.append(
                    f"- [{h.get('urgency', 'mid')}] "
                    f"{h.get('id', '')}: {h.get('description', '')}"
                )
        if self.suggested_focus:
            lines.append(f"**下一章建议聚焦**：{self.suggested_focus}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# JSON 抽取 & 归一化
# ---------------------------------------------------------------------------
def _sanitize_inner_quotes(payload: str) -> str:
    """把字符串值内部的裸双引号转义。

    LLM 有时会在 value 里用英文双引号强调（例：`"arc":"AI叫"零"…"`），
    结构上撑爆 JSON。这里逐字符扫描：栈式判断是否处于 string 值里，
    遇到裸 `"` 时看下一个非空白字符——若不是 JSON 结构符（`,` `}` `]` `:`），
    就当作 value 内部的引号，转义成 `\\"`。
    """
    out: list[str] = []
    in_string = False
    escaped = False
    i = 0
    n = len(payload)
    while i < n:
        c = payload[i]
        if escaped:
            out.append(c)
            escaped = False
            i += 1
            continue
        if c == "\\":
            out.append(c)
            escaped = True
            i += 1
            continue
        if c == '"':
            if not in_string:
                in_string = True
                out.append(c)
                i += 1
                continue
            # 已在字符串里，看下一个非空白字符
            j = i + 1
            while j < n and payload[j] in " \t\r\n":
                j += 1
            nxt = payload[j] if j < n else ""
            if nxt in (",", "}", "]", ":"):
                # 真正的字符串结束
                in_string = False
                out.append(c)
            else:
                # value 内部的裸引号，转义
                out.append('\\"')
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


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
        raise ValueError(f"未在摘要器输出里找到 JSON 对象：{text[:200]}")
    payload = s[l : r + 1]
    try:
        return json.loads(payload)
    except json.JSONDecodeError as e:
        # 兜底：修 value 内部的裸双引号后重试
        try:
            fixed = _sanitize_inner_quotes(payload)
            data = json.loads(fixed)
            log.warning("summarizer JSON 首次解析失败（%s），已通过裸引号修复兜底", e)
            return data
        except json.JSONDecodeError:
            raise


def _coerce_str_list(v: Any, cap: int = 5) -> list[str]:
    if not isinstance(v, list):
        return []
    out: list[str] = []
    for item in v:
        s = str(item).strip() if not isinstance(item, dict) else ""
        if isinstance(item, dict):
            s = str(item.get("text") or item.get("description") or "").strip()
        if s:
            out.append(s)
        if len(out) >= cap:
            break
    return out


def _coerce_dict_list(v: Any, cap: int = 5) -> list[dict[str, Any]]:
    if not isinstance(v, list):
        return []
    out: list[dict[str, Any]] = []
    for item in v:
        if isinstance(item, dict):
            out.append(item)
        if len(out) >= cap:
            break
    return out


# ---------------------------------------------------------------------------
# 输入材料收集
# ---------------------------------------------------------------------------
def _resolve_project_root(project: str | Path) -> Path:
    if isinstance(project, Path):
        return project
    try:
        from infra import storage
        return storage.project_path(str(project))
    except Exception:
        return Path(project)


def _load_chapter_text(project_root: Path, ch: int) -> str:
    """优先 polished，其次 draft；不存在返回空串。"""
    chapters_dir = project_root / "CHAPTERS"
    polished = chapters_dir / f"ch{ch:03d}_polished.md"
    draft = chapters_dir / f"ch{ch:03d}.md"
    if polished.exists():
        return polished.read_text(encoding="utf-8")
    if draft.exists():
        return draft.read_text(encoding="utf-8")
    return ""


def _clip(text: str, cap: int) -> str:
    if len(text) <= cap:
        return text
    return text[:cap] + "\n...(省略)"


def _build_chapter_bundle(project_root: Path, window_chs: list[int]) -> str:
    parts: list[str] = []
    for n in window_chs:
        text = _load_chapter_text(project_root, n)
        if not text.strip():
            parts.append(f"### 第 {n} 章\n（无正文，跳过）")
            continue
        parts.append(f"### 第 {n} 章\n{_clip(text, _MAX_CHAPTER_CHARS)}")
    return "\n\n".join(parts) if parts else "（无章节正文）"


def _build_facts_bundle(project_root: Path, up_to: int) -> str:
    """把 observations/*_facts.json 中前 up_to 章的事实摊成一段。"""
    obs_dir = project_root / "RUNTIME" / "observations"
    if not obs_dir.exists():
        return "（无 observer 事实积累）"
    items: list[str] = []
    for n in range(1, up_to + 1):
        p = obs_dir / f"ch{n:03d}_facts.json"
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        for cat in (
            "new_characters", "new_locations", "new_props",
            "time_markers", "hooks_planted", "hooks_resolved",
        ):
            for it in data.get(cat, []) or []:
                if not isinstance(it, dict):
                    continue
                # 抽最有用的字段
                key = (
                    it.get("id") or it.get("name") or it.get("label") or ""
                )
                desc = (
                    it.get("description") or it.get("hint")
                    or it.get("note") or it.get("context") or ""
                )
                items.append(f"- ch{n} · {cat} · {key}: {desc}".strip())
                if len(items) >= _MAX_FACTS_ITEMS * 4:  # 后面统一裁
                    break
    if not items:
        return "（无 observer 事实积累）"
    # 保留最后 _MAX_FACTS_ITEMS 条（最新）
    return "\n".join(items[-_MAX_FACTS_ITEMS:])


def _build_truth_snapshot(project_root: Path) -> str:
    truth_dir = project_root / "TRUTH"
    if not truth_dir.exists():
        return "（无 TRUTH 快照）"
    keys = ("world", "characters", "plot", "props", "rules", "timeline")
    parts: list[str] = []
    for key in keys:
        p = truth_dir / f"{key}.md"
        if not p.exists():
            continue
        text = p.read_text(encoding="utf-8").strip()
        if not text:
            continue
        parts.append(f"#### {key}.md\n{_clip(text, _MAX_TRUTH_CHARS)}")
    return "\n\n".join(parts) if parts else "（TRUTH 文件均为空）"


def _window_chapters(up_to: int, window_size: int) -> list[int]:
    """滚动窗口：取 [max(1, up_to-window+1) .. up_to]。"""
    if up_to < 1:
        return []
    start = max(1, up_to - window_size + 1)
    return list(range(start, up_to + 1))


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def summarize_chapters(
    project: str | Path,
    up_to_chapter: int,
    *,
    mode: str = "rolling",
    window_size: int = DEFAULT_WINDOW,
    force: bool = False,
) -> ChapterSummary:
    """滚动摘要前 up_to_chapter 章。

    参数:
        project: 项目名/路径
        up_to_chapter: 截止章节号（含）
        mode: 目前只支持 'rolling'（未来可扩展 'full'）
        window_size: 参与摘要的最近 N 章，默认 5
        force: 若为 True 强制重算；否则复用磁盘上的缓存
    """
    if up_to_chapter < 1:
        return ChapterSummary(
            up_to_chapter=max(up_to_chapter, 0),
            window_size=window_size,
            mode=mode,
        )

    root = _resolve_project_root(project)

    # 缓存复用（同 up_to + 同 window + 同 mode）
    if not force:
        cached = load_summary(root, up_to_chapter)
        if cached and cached.window_size == window_size and cached.mode == mode:
            return cached

    window_chs = _window_chapters(up_to_chapter, window_size)
    chapter_bundle = _build_chapter_bundle(root, window_chs)
    facts_bundle = _build_facts_bundle(root, up_to_chapter)
    truth_snapshot = _build_truth_snapshot(root)

    tmpl = load_prompt("summary/rolling")
    prompt = tmpl.render(
        up_to_chapter=up_to_chapter,
        window_size=window_size,
        chapter_bundle=chapter_bundle,
        facts_bundle=facts_bundle,
        truth_snapshot=truth_snapshot,
    )

    client = get_client()
    try:
        resp = client.complete_full(
            prompt=prompt,
            role="summarizer",
            system="你是滚动摘要器，只输出 JSON，不解释。",
        )
    except LLMError as e:
        log.warning("summarizer LLM 失败: %s，返回空摘要", e)
        return ChapterSummary(
            up_to_chapter=up_to_chapter,
            window_size=window_size,
            mode=mode,
        )

    raw = resp["content"]
    try:
        data = _extract_json_object(raw)
    except (ValueError, json.JSONDecodeError) as e:
        log.warning("summarizer JSON 解析失败: %s, raw=%s", e, raw[:200])
        return ChapterSummary(
            up_to_chapter=up_to_chapter,
            window_size=window_size,
            mode=mode,
            model=resp.get("model", ""),
            latency_s=resp.get("latency_s", 0.0),
            raw=raw,
        )

    result = ChapterSummary(
        up_to_chapter=up_to_chapter,
        overall_arc=str(data.get("overall_arc") or "").strip(),
        active_conflicts=_coerce_str_list(data.get("active_conflicts"), cap=5),
        character_states_delta=_coerce_dict_list(
            data.get("character_states_delta"), cap=5
        ),
        recent_hooks=_coerce_dict_list(data.get("recent_hooks"), cap=5),
        suggested_focus=str(data.get("suggested_focus") or "").strip(),
        window_size=window_size,
        mode=mode,
        model=resp.get("model", ""),
        latency_s=resp.get("latency_s", 0.0),
        raw=raw,
    )
    save_summary(root, result)
    return result


# ---------------------------------------------------------------------------
# key_facts —— 从 observer facts 抽 "人 / 地 / 物 / 时间 / 钱"
# ---------------------------------------------------------------------------
_MONEY_RE = re.compile(
    r"(?:\d[\d,]*\.?\d*\s*(?:元|块|万|亿|千|美元|美金|刀|欧|镑|USD|CNY|RMB|¥|\$))",
)


def key_facts(project: str | Path, up_to_chapter: int) -> list[str]:
    """无 LLM 版关键事实抽取，直接从 observer facts 摊出：

    - 人：new_characters.name（+ hint）
    - 地：new_locations.name（+ hint）
    - 物：new_props.name（+ owner）
    - 时间：time_markers.label
    - 钱：从 hint/description/context 里正则抓货币金额

    返回格式化的一条条字符串（去重 + 保序）。
    """
    if up_to_chapter < 1:
        return []
    root = _resolve_project_root(project)
    obs_dir = root / "RUNTIME" / "observations"
    if not obs_dir.exists():
        return []
    seen: set[str] = set()
    out: list[str] = []

    def _add(item: str) -> None:
        s = item.strip()
        if not s or s in seen:
            return
        seen.add(s)
        out.append(s)

    for n in range(1, up_to_chapter + 1):
        p = obs_dir / f"ch{n:03d}_facts.json"
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue

        for c in data.get("new_characters", []) or []:
            if not isinstance(c, dict):
                continue
            name = str(c.get("name") or "").strip()
            hint = str(c.get("hint") or "").strip()
            if name:
                _add(f"人 · ch{n} · {name}" + (f"（{hint}）" if hint else ""))

        for loc in data.get("new_locations", []) or []:
            if not isinstance(loc, dict):
                continue
            name = str(loc.get("name") or "").strip()
            hint = str(loc.get("hint") or "").strip()
            if name:
                _add(f"地 · ch{n} · {name}" + (f"（{hint}）" if hint else ""))

        for pr in data.get("new_props", []) or []:
            if not isinstance(pr, dict):
                continue
            name = str(pr.get("name") or "").strip()
            owner = str(pr.get("owner") or "").strip()
            if name:
                _add(f"物 · ch{n} · {name}" + (f"（持有：{owner}）" if owner else ""))

        for t in data.get("time_markers", []) or []:
            if not isinstance(t, dict):
                continue
            label = str(t.get("label") or "").strip()
            ctx = str(t.get("context") or "").strip()
            if label:
                _add(f"时 · ch{n} · {label}" + (f"（{ctx}）" if ctx else ""))

        # 钱：扫 6 类里所有的文本字段
        blob_parts: list[str] = []
        for cat in (
            "new_characters", "new_locations", "new_props",
            "time_markers", "hooks_planted", "hooks_resolved",
        ):
            for it in data.get(cat, []) or []:
                if not isinstance(it, dict):
                    continue
                for k in ("hint", "note", "description", "context"):
                    v = str(it.get(k) or "")
                    if v:
                        blob_parts.append(v)
        blob = " ".join(blob_parts)
        for m in _MONEY_RE.findall(blob):
            _add(f"钱 · ch{n} · {m}")

    return out


# ---------------------------------------------------------------------------
# 落盘 / 读回
# ---------------------------------------------------------------------------
def summary_path(project_root: Path, up_to_chapter: int) -> Path:
    return project_root / "RUNTIME" / "summaries" / f"upto_ch{up_to_chapter:03d}.json"


def save_summary(project_root: Path, summary: ChapterSummary) -> Path:
    from infra import storage
    p = summary_path(project_root, summary.up_to_chapter)
    payload = summary.to_dict()
    payload.pop("raw", None)
    storage.write_json(p, payload)
    return p


def load_summary(project_root: Path, up_to_chapter: int) -> ChapterSummary | None:
    from infra import storage
    data = storage.read_json(summary_path(project_root, up_to_chapter), default=None)
    if not data:
        return None
    return ChapterSummary(
        up_to_chapter=data.get("up_to_chapter", up_to_chapter),
        overall_arc=str(data.get("overall_arc") or ""),
        active_conflicts=_coerce_str_list(data.get("active_conflicts"), cap=5),
        character_states_delta=_coerce_dict_list(
            data.get("character_states_delta"), cap=5
        ),
        recent_hooks=_coerce_dict_list(data.get("recent_hooks"), cap=5),
        suggested_focus=str(data.get("suggested_focus") or ""),
        window_size=int(data.get("window_size", DEFAULT_WINDOW) or DEFAULT_WINDOW),
        mode=str(data.get("mode") or "rolling"),
        model=str(data.get("model") or ""),
        latency_s=float(data.get("latency_s", 0.0) or 0.0),
    )


__all__ = [
    "ChapterSummary",
    "DEFAULT_WINDOW",
    "summarize_chapters",
    "key_facts",
    "save_summary",
    "load_summary",
    "summary_path",
]
