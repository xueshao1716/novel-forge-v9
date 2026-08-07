"""domain/revise — audit → revise 自动修订器。

工作流::

    audit_report (LLMAuditReport / markdown / dict)
        ↓ 抽 issues + 低分维度
    LLM (role=reviser) 定向修订
        ↓
    RevisionResult{revised_text, issues_addressed, ...}

对外契约::

    from domain.revise import revise_chapter, RevisionResult
    result = revise_chapter(chapter_num=3, draft_text=text, audit_report=report)

domain 层零 openai/httpx/requests import；LLM 只走 infra.llm，prompt 只走
infra.prompt_loader。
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


# ---------------------------------------------------------------------------
# dataclass
# ---------------------------------------------------------------------------
@dataclass
class RevisionResult:
    """一次修订的产物。"""
    chapter_num: int
    revised_text: str = ""
    issues_addressed: list[str] = field(default_factory=list)
    weak_dimensions: list[str] = field(default_factory=list)
    revision_notes: str = ""
    latency_s: float = 0.0
    model: str = ""
    tokens: dict[str, int] = field(default_factory=dict)
    raw: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def summary(self) -> str:
        return (
            f"第{self.chapter_num}章 · 修订 {len(self.issues_addressed)} 条 issue · "
            f"补强 {len(self.weak_dimensions)} 维 · "
            f"字数={_char_count(self.revised_text)} · 模型={self.model}"
        )


# ---------------------------------------------------------------------------
# audit_report → issues / weak_dimensions 抽取
# ---------------------------------------------------------------------------
# 匹配 "维度名 | 分 | 证据" 一行；分数 ≤ 阈值视为低分
_DIM_ROW_RE = re.compile(
    r"^\|\s*([^\|]+?)\s*\|\s*(\d+(?:\.\d+)?)\s*\|\s*([^\|]*?)\s*\|\s*$",
    re.MULTILINE,
)

# "- **Top 3 最短板**" 之后的列表项
_TOP_BLOCK_RE = re.compile(
    r"Top\s*3[^\n]*\n((?:\s*[-\*].*\n?)+)",
    re.IGNORECASE,
)

# 修订说明块 "## 修订说明\n- ..."
_REVISION_NOTES_RE = re.compile(
    r"##\s*修订说明\s*\n(.*?)(?=\n{2,}|\Z)",
    re.DOTALL,
)


def extract_issues_from_audit(audit_report: Any) -> tuple[list[str], list[str]]:
    """从多种 audit 形态里抽 (issues, weak_dimensions)。

    支持：
    - dict：``{"issues": [...], "weak_dimensions": [...]}`` 直读；或 v7 风格
      ``{"issues": [...]}``
    - LLMAuditReport / 有 ``.dimensions`` 属性：读 dimensions markdown
    - str（markdown）：正则扫 26 维表 + Top 3 短板

    返回:
        (issues, weak_dimensions)
        - issues: 需要在正文里被落实的具体问题句
        - weak_dimensions: 低于 6 分的维度名列表
    """
    if audit_report is None:
        return [], []

    # 1. dict 直读
    if isinstance(audit_report, dict):
        issues = _coerce_str_list(audit_report.get("issues"))
        weak = _coerce_str_list(audit_report.get("weak_dimensions"))
        # 若也带 dimensions markdown，再从里面补
        md = audit_report.get("dimensions") or audit_report.get("report") or ""
        if isinstance(md, str) and md.strip():
            more_issues, more_weak = _parse_markdown(md)
            issues = _dedup(issues + more_issues)
            weak = _dedup(weak + more_weak)
        return issues, weak

    # 2. 带 .dimensions 属性（LLMAuditReport）
    md_candidate = getattr(audit_report, "dimensions", None)
    if isinstance(md_candidate, str):
        return _parse_markdown(md_candidate)

    # 3. 纯 str
    if isinstance(audit_report, str):
        return _parse_markdown(audit_report)

    return [], []


def _parse_markdown(md: str) -> tuple[list[str], list[str]]:
    weak: list[str] = []
    issues: list[str] = []

    for m in _DIM_ROW_RE.finditer(md):
        dim = m.group(1).strip()
        # 跳过表头（"| 维度 | 分 | 证据 |"）
        if dim in ("维度", "dim", "Dimension") or "---" in dim:
            continue
        try:
            score = float(m.group(2))
        except ValueError:
            continue
        # 只关心数字合理的分（0-10）
        if not 0 <= score <= 10:
            continue
        if score < 6:
            weak.append(dim)
            evidence = m.group(3).strip()
            if evidence:
                issues.append(f"[{dim} · {score:.0f}分] {evidence}")

    # Top 3 短板块
    top_match = _TOP_BLOCK_RE.search(md)
    if top_match:
        for line in top_match.group(1).splitlines():
            line = line.strip().lstrip("-*").strip()
            if line:
                issues.append(line)

    return _dedup(issues), _dedup(weak)


def _coerce_str_list(v: Any) -> list[str]:
    if not v:
        return []
    if isinstance(v, str):
        return [v] if v.strip() else []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    return []


def _dedup(seq: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for s in seq:
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _char_count(text: str) -> int:
    return sum(1 for c in text if "\u4e00" <= c <= "\u9fff")


# ---------------------------------------------------------------------------
# LLM 输出解析
# ---------------------------------------------------------------------------
def _parse_llm_output(raw: str) -> tuple[str, str]:
    """把 LLM 输出拆成 (revision_notes, revised_text)。

    约定：先输出 `## 修订说明\n- ...`，空一行，再输出正文。
    若模型不遵守约定，退化为整段当正文，notes 为空。
    """
    if not raw or not raw.strip():
        return "", ""

    # 去 markdown 围栏
    s = raw.strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        s = "\n".join(lines).strip()

    m = _REVISION_NOTES_RE.search(s)
    if not m:
        return "", s

    notes_raw = m.group(1).strip()
    # 正文 = 说明块之后
    body_start = m.end()
    body = s[body_start:].lstrip("\n").strip()
    if not body:
        # 说明块之前如果有内容，把它也当正文
        pre = s[: m.start()].strip()
        body = pre
    return notes_raw, body


def _notes_to_addressed(notes: str) -> list[str]:
    """把「## 修订说明」的 list 项抽成 issues_addressed 列表。"""
    if not notes:
        return []
    out: list[str] = []
    for line in notes.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith(("-", "*", "•")):
            line = line.lstrip("-*• ").strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


# ---------------------------------------------------------------------------
# 输入拼装
# ---------------------------------------------------------------------------
_MAX_ISSUE_BLOCK_LINES = 40


def _fmt_issues_block(issues: list[str]) -> str:
    if not issues:
        return "（audit 未报出具体 issues，请按低分维度做整体补强。）"
    lines = [f"- {i}" for i in issues[:_MAX_ISSUE_BLOCK_LINES]]
    return "\n".join(lines)


def _fmt_weak_dimensions(dims: list[str]) -> str:
    if not dims:
        return "（无低分维度）"
    return "、".join(dims)


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def revise_chapter(
    chapter_num: int,
    draft_text: str,
    audit_report: Any,
    *,
    extra_hints: str = "",
) -> RevisionResult:
    """按 audit_report 修订 draft_text。

    参数:
        chapter_num: 章节号
        draft_text: 原稿正文
        audit_report: audit 结果，支持 LLMAuditReport / dict / markdown str
        extra_hints: 额外提示（可空）

    返回:
        RevisionResult（LLM 失败时 revised_text=""，issues_addressed 为空，
        model 字段仍会记录尝试的模型；调用方需检查 revised_text 是否非空）
    """
    if not draft_text or not draft_text.strip():
        return RevisionResult(chapter_num=chapter_num)

    issues, weak_dims = extract_issues_from_audit(audit_report)

    tmpl = load_prompt("revise/rewrite")
    prompt = tmpl.render(
        chapter_num=chapter_num,
        draft=draft_text,
        issues_block=_fmt_issues_block(issues),
        weak_dimensions=_fmt_weak_dimensions(weak_dims),
        extra_hints=extra_hints.strip() or "（无）",
    )

    client = get_client()
    try:
        resp = client.complete_full(
            prompt=prompt,
            role="reviser",
            system="你是资深网文修订编辑，只改必须改的地方，输出定向修订后的正文。",
        )
    except LLMError as e:
        log.warning("reviser LLM 失败: %s", e)
        return RevisionResult(
            chapter_num=chapter_num,
            weak_dimensions=weak_dims,
        )

    raw = resp["content"]
    notes, body = _parse_llm_output(raw)
    addressed = _notes_to_addressed(notes)

    usage = resp.get("usage") or {}
    tokens = {
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
        "total_tokens": int(usage.get("total_tokens") or 0),
    }

    return RevisionResult(
        chapter_num=chapter_num,
        revised_text=body,
        issues_addressed=addressed or issues[:5],  # 兜底：模型没写就用 audit 的
        weak_dimensions=weak_dims,
        revision_notes=notes,
        latency_s=float(resp.get("latency_s") or 0.0),
        model=str(resp.get("model") or ""),
        tokens=tokens,
        raw=raw,
    )


# ---------------------------------------------------------------------------
# 落盘 / 读回
# ---------------------------------------------------------------------------
def revision_path(project_root: Path, chapter_num: int) -> Path:
    return project_root / "RUNTIME" / "revisions" / f"ch{chapter_num:03d}_revision.json"


def revised_chapter_path(project_root: Path, chapter_num: int) -> Path:
    return project_root / "CHAPTERS" / f"ch{chapter_num:03d}_revised.md"


def save_revision(project_root: Path, result: RevisionResult) -> Path:
    """把 RevisionResult 落到 RUNTIME/revisions/ + CHAPTERS/ch*_revised.md。

    正文写 CHAPTERS/ch{N:03d}_revised.md；metadata（issues_addressed 等）写
    RUNTIME/revisions/ch{N:03d}_revision.json。raw 字段过大不写盘。
    """
    from infra import storage

    # 正文
    if result.revised_text:
        storage.atomic_write_text(
            revised_chapter_path(project_root, result.chapter_num),
            result.revised_text,
        )

    # metadata
    meta = result.to_dict()
    meta.pop("raw", None)
    meta.pop("revised_text", None)  # 正文单独写 md
    p = revision_path(project_root, result.chapter_num)
    storage.write_json(p, meta)
    return p


def load_revision(project_root: Path, chapter_num: int) -> RevisionResult | None:
    from infra import storage

    p = revision_path(project_root, chapter_num)
    data = storage.read_json(p, default=None)
    if not data:
        return None
    # 正文回读
    ch_p = revised_chapter_path(project_root, chapter_num)
    body = ch_p.read_text(encoding="utf-8") if ch_p.exists() else ""
    return RevisionResult(
        chapter_num=data.get("chapter_num", chapter_num),
        revised_text=body,
        issues_addressed=_coerce_str_list(data.get("issues_addressed")),
        weak_dimensions=_coerce_str_list(data.get("weak_dimensions")),
        revision_notes=str(data.get("revision_notes") or ""),
        latency_s=float(data.get("latency_s") or 0.0),
        model=str(data.get("model") or ""),
        tokens=data.get("tokens") or {},
    )


__all__ = [
    "RevisionResult",
    "revise_chapter",
    "extract_issues_from_audit",
    "revision_path",
    "revised_chapter_path",
    "save_revision",
    "load_revision",
]
