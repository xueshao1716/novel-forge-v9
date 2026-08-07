"""domain/reflector — 事实 → TRUTH 增量。

工作流::

    observer 出 FactsExtracted
        ↓
    reflector 读 TRUTH 快照，请 LLM 判断每条事实归属哪个 TRUTH 文件、写成什么样一句话
        ↓
    reflector 应用 delta：**追加**到 TRUTH/*.md（永不覆盖），并留痕到
    RUNTIME/reflections/ch{N:03d}_delta.json

对外契约::

    from domain.reflector import reflect_facts, apply_delta, TruthDelta
    delta = reflect_facts(chapter_num, facts, current_truth)
    apply_delta(project_root, delta)

domain 层零 openai/httpx/requests。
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
# TRUTH 文件清单（6 + 1）
# ---------------------------------------------------------------------------
TRUTH_FILES: tuple[str, ...] = (
    "world",
    "characters",
    "plot",
    "props",
    "rules",
    "timeline",
    "canon",
)


# ---------------------------------------------------------------------------
# dataclass —— TruthDelta 结构
# ---------------------------------------------------------------------------
@dataclass
class TruthDelta:
    """一次反射产出的增量。

    updates: {truth_key: [{"op": "append", "line": "- ..."}]}
    """
    chapter: int
    updates: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    notes: str = ""
    model: str = ""
    latency_s: float = 0.0
    raw: str = ""

    def total_ops(self) -> int:
        return sum(len(v) for v in self.updates.values())

    def files_touched(self) -> list[str]:
        """本次 delta 涉及的 TRUTH 文件名（有 op 才算）。"""
        return sorted(k for k, ops in self.updates.items() if ops)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# JSON 抽取
# ---------------------------------------------------------------------------
def _extract_json_object(text: str) -> dict[str, Any]:
    """从 LLM 输出里抠 JSON 对象，容忍 ```json 围栏 + 裸引号兜底。"""
    from infra.json_utils import extract_json_object as _impl
    try:
        return _impl(text)
    except ValueError as e:
        raise ValueError(f"未在反射器输出里找到 JSON 对象：{text[:200]}") from e


def _normalize_updates(raw: Any) -> dict[str, list[dict[str, str]]]:
    """把 LLM 出的 updates dict 归一化：只保留 TRUTH_FILES 里的 key，只保留 append op。"""
    out: dict[str, list[dict[str, str]]] = {k: [] for k in TRUTH_FILES}
    if not isinstance(raw, dict):
        return out
    for key in TRUTH_FILES:
        ops = raw.get(key)
        if not isinstance(ops, list):
            continue
        clean: list[dict[str, str]] = []
        for item in ops:
            if not isinstance(item, dict):
                continue
            op = str(item.get("op", "append")).strip().lower()
            line = str(item.get("line", "")).strip()
            if not line:
                continue
            if op != "append":
                # 目前只支持 append
                continue
            # 若 line 没以 "- " 开头，帮它加一下（保持 markdown 列表统一）
            if not line.startswith(("-", "*", "#")):
                line = f"- {line}"
            clean.append({"op": "append", "line": line})
        out[key] = clean
    return out


# ---------------------------------------------------------------------------
# TRUTH 快照读取（用于让 LLM 判重）
# ---------------------------------------------------------------------------
def read_truth_snapshot(project_root: Path) -> dict[str, str]:
    """读取 6+1 个 TRUTH 文件内容，返回 {key: text}。文件不存在则空串。"""
    truth_dir = project_root / "TRUTH"
    snap: dict[str, str] = {}
    for key in TRUTH_FILES:
        p = truth_dir / f"{key}.md"
        snap[key] = p.read_text(encoding="utf-8") if p.exists() else ""
    return snap


def _snapshot_for_prompt(snap: dict[str, str], per_file_cap: int = 1500) -> str:
    """把快照拼成 prompt 用的字符串，每个文件截断到 per_file_cap 字符防止爆 context。"""
    parts: list[str] = []
    for key in TRUTH_FILES:
        text = (snap.get(key) or "").strip()
        if len(text) > per_file_cap:
            text = text[:per_file_cap] + "\n... (省略)"
        parts.append(f"### {key}.md\n{text or '（空）'}")
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def reflect_facts(
    chapter_num: int,
    facts,  # FactsExtracted (从 domain.observer)
    current_truth: dict[str, str] | None = None,
) -> TruthDelta:
    """把观察者事实 → TruthDelta。

    参数:
        chapter_num: 章节号
        facts: FactsExtracted 实例（domain.observer 出的结果）
        current_truth: {key: text} 的 TRUTH 快照，用于 LLM 判重；不给就当空
    """
    facts_dict = facts.to_dict() if hasattr(facts, "to_dict") else dict(facts)
    # raw 字段太长，砍掉不发给 LLM
    facts_dict.pop("raw", None)

    if facts.total() == 0 if hasattr(facts, "total") else False:
        # 没事实就直接空 delta，省调用
        return TruthDelta(chapter=chapter_num, updates={k: [] for k in TRUTH_FILES})

    snap = current_truth or {}
    tmpl = load_prompt("reflector/deep_reflect")
    prompt = tmpl.render(
        chapter_num=chapter_num,
        facts_json=json.dumps(facts_dict, ensure_ascii=False, indent=2),
        truth_snapshot=_snapshot_for_prompt(snap),
    )
    client = get_client()
    try:
        resp = client.complete_full(
            prompt=prompt,
            role="reflector",
            system="你是反射器，只输出 JSON，不解释。",
        )
    except LLMError as e:
        log.warning("reflector LLM 失败: %s，返回空 delta", e)
        return TruthDelta(chapter=chapter_num, updates={k: [] for k in TRUTH_FILES})

    raw = resp["content"]
    try:
        data = _extract_json_object(raw)
    except (ValueError, json.JSONDecodeError) as e:
        log.warning("reflector JSON 解析失败: %s, raw=%s", e, raw[:200])
        return TruthDelta(
            chapter=chapter_num,
            updates={k: [] for k in TRUTH_FILES},
            model=resp.get("model", ""),
            latency_s=resp.get("latency_s", 0.0),
            raw=raw,
        )

    return TruthDelta(
        chapter=chapter_num,
        updates=_normalize_updates(data.get("updates")),
        notes=str(data.get("notes") or ""),
        model=resp.get("model", ""),
        latency_s=resp.get("latency_s", 0.0),
        raw=raw,
    )


# ---------------------------------------------------------------------------
# 应用 delta —— 追加到 TRUTH/*.md（永不覆盖）
# ---------------------------------------------------------------------------
def apply_delta(project_root: Path, delta: TruthDelta) -> dict[str, int]:
    """把 delta 追加到 TRUTH/*.md，返回 {file: added_line_count}。

    - 目标文件不存在会自动创建（带 h1 标题）。
    - 每章的 append 段前会插一个小节标题 `## Chapter {N}`（若同章已存在则不重复）。
    """
    truth_dir = project_root / "TRUTH"
    truth_dir.mkdir(parents=True, exist_ok=True)
    stats: dict[str, int] = {}
    section_header = f"## Chapter {delta.chapter}"

    for key in TRUTH_FILES:
        ops = delta.updates.get(key, [])
        if not ops:
            continue
        p = truth_dir / f"{key}.md"
        existing = p.read_text(encoding="utf-8") if p.exists() else ""
        if not existing:
            existing = f"# {key.title()}\n\n"
        # 如果同章 section header 已存在就直接追加，否则先加 section header
        chunk_parts: list[str] = []
        if section_header not in existing:
            chunk_parts.append(f"\n{section_header}\n")
        chunk_parts.extend(op["line"] for op in ops)
        chunk = "\n".join(chunk_parts) + "\n"
        # 保证 existing 末尾有换行
        if existing and not existing.endswith("\n"):
            existing += "\n"
        new_text = existing + chunk
        p.write_text(new_text, encoding="utf-8")
        stats[key] = len(ops)
    return stats


def delta_path(project_root: Path, chapter_num: int) -> Path:
    return project_root / "RUNTIME" / "reflections" / f"ch{chapter_num:03d}_delta.json"


def save_delta(project_root: Path, delta: TruthDelta) -> Path:
    """把 delta JSON 留痕到 RUNTIME/reflections/ch{N:03d}_delta.json。"""
    from infra import storage

    p = delta_path(project_root, delta.chapter)
    payload = delta.to_dict()
    payload.pop("raw", None)
    storage.write_json(p, payload)
    return p


__all__ = [
    "TruthDelta",
    "TRUTH_FILES",
    "reflect_facts",
    "apply_delta",
    "save_delta",
    "delta_path",
    "read_truth_snapshot",
]
