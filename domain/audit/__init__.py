"""domain/audit — 26 维审计（规则 + LLM 混合）。

拆分::

    rule_audit()  — 纯规则（词频/句长/AI 味词表），零 LLM
    llm_audit()   — LLM 26 维，Fable+LongCrafter 合并 prompt
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from infra.llm import LLMError, get_client
from infra.prompt_loader import load_prompt

log = logging.getLogger(__name__)


# --- AI 味词表（从 v7 foundation/ai_tells.py 提炼精华）---
# 硬命中：无论出现在哪都是 AI 签名
AI_TELLS_HARD = [
    "总而言之", "综上所述", "值得注意的是",
    "在这个过程中", "换句话说", "这不仅", "让我们",
    "总的来说", "简而言之", "毫无疑问",
]
# 软命中：仅当出现在句首/段首作为连接词时才算 AI 味
AI_TELLS_SOFT = ["首先", "其次", "最后", "而是"]
AI_TELLS = AI_TELLS_HARD + AI_TELLS_SOFT


@dataclass
class RuleAuditReport:
    word_count: int
    avg_sentence_length: float
    long_sentence_ratio: float  # >60 汉字句占比
    ai_tell_hits: dict[str, int] = field(default_factory=dict)
    ai_tell_score: float = 0.0  # 0=干净, 1=严重

    def summary(self) -> str:
        hits = sum(self.ai_tell_hits.values())
        return (
            f"字数={self.word_count}, 平均句长={self.avg_sentence_length:.1f}, "
            f"长句占比={self.long_sentence_ratio:.1%}, AI 味命中={hits}"
        )


def rule_audit(text: str) -> RuleAuditReport:
    zh = [c for c in text if "\u4e00" <= c <= "\u9fff"]
    wc = len(zh)
    sentences = [s for s in re.split(r"[。！？；]", text) if s.strip()]
    lengths = [sum(1 for c in s if "\u4e00" <= c <= "\u9fff") for s in sentences]
    avg = sum(lengths) / len(lengths) if lengths else 0.0
    long_ratio = (sum(1 for L in lengths if L > 60) / len(lengths)) if lengths else 0.0

    hits: dict[str, int] = {}
    for w in AI_TELLS_HARD:
        n = text.count(w)
        if n:
            hits[w] = n
    # 软命中：必须在段首或句首（前面是换行、句号、问号、感叹号）
    for w in AI_TELLS_SOFT:
        pattern = r"(^|[\n。？！\.\?\!]\s*)" + re.escape(w)
        n = len(re.findall(pattern, text))
        if n:
            hits[w] = n
    ai_score = min(1.0, sum(hits.values()) / max(wc / 500, 1))

    return RuleAuditReport(
        word_count=wc,
        avg_sentence_length=avg,
        long_sentence_ratio=long_ratio,
        ai_tell_hits=hits,
        ai_tell_score=ai_score,
    )


@dataclass
class LLMAuditReport:
    chapter_num: int
    dimensions: str  # 完整 markdown
    overall_score: float | None = None
    model: str = ""
    latency_s: float = 0.0


def llm_audit(*, chapter_num: int, draft: str) -> LLMAuditReport:
    tmpl = load_prompt("audit/dim26")
    prompt = tmpl.render(chapter_num=chapter_num, draft=draft)
    client = get_client()
    result = client.complete_full(
        prompt=prompt,
        role="audit",
        system="你是资深网文审读，按 26 维给出可执行意见。",
        temperature=0.3,
        max_tokens=10000,
    )
    return LLMAuditReport(
        chapter_num=chapter_num,
        dimensions=result["content"],
        model=result["model"],
        latency_s=result["latency_s"],
    )


# ---------------------------------------------------------------------------
# 复审（reaudit）—— 修订后回来重跑 26 维 + 判定 issues 是否已修复
# ---------------------------------------------------------------------------
@dataclass
class AuditReport:
    """复审报告。字段命名与 LLMAuditReport 保持兼容，另加 resolved / unresolved。"""
    chapter_num: int
    dimensions: str = ""           # 完整 markdown 输出
    overall_score: float | None = None
    resolved_issues: list[str] = field(default_factory=list)
    partially_resolved_issues: list[str] = field(default_factory=list)
    unresolved_issues: list[str] = field(default_factory=list)
    model: str = ""
    latency_s: float = 0.0
    tokens: dict = field(default_factory=dict)


def _extract_overall_score(md: str) -> float | None:
    """从 markdown 输出里抠总分（例：'总分：148 / 260'）。"""
    if not md:
        return None
    m = re.search(r"总分[^\d]*(\d+(?:\.\d+)?)\s*/\s*\d+", md)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            return None
    return None


# "| issue | 已解决 | 证据 |" 一行
_ISSUE_ROW_RE = re.compile(
    r"^\|\s*([^\|]+?)\s*\|\s*(已解决|部分解决|未解决)\s*\|\s*([^\|]*?)\s*\|\s*$",
    re.MULTILINE,
)


def _extract_issue_verdicts(
    md: str,
) -> tuple[list[str], list[str], list[str]]:
    """从 markdown 里抽三类 issue 名称：已解决 / 部分解决 / 未解决。"""
    resolved: list[str] = []
    partial: list[str] = []
    unresolved: list[str] = []
    for m in _ISSUE_ROW_RE.finditer(md):
        issue = m.group(1).strip()
        verdict = m.group(2).strip()
        if issue in ("issue", "Issue", "---"):
            continue
        if verdict == "已解决":
            resolved.append(issue)
        elif verdict == "部分解决":
            partial.append(issue)
        elif verdict == "未解决":
            unresolved.append(issue)
    return resolved, partial, unresolved


def _fmt_original_issues(issues: list[str]) -> str:
    if not issues:
        return "（原始审计未记录具体 issue，只做 26 维复评。）"
    return "\n".join(f"- {i}" for i in issues[:40])


def _summarize_original(original_audit) -> str:
    """把原始 audit（LLMAuditReport / dict / str）压成一段简短摘要。"""
    if original_audit is None:
        return "（无原始审计）"
    if isinstance(original_audit, str):
        return (original_audit[:600] + "…") if len(original_audit) > 600 else original_audit
    if isinstance(original_audit, dict):
        parts = []
        if original_audit.get("overall_score") is not None:
            parts.append(f"原总分={original_audit['overall_score']}")
        if original_audit.get("weak_dimensions"):
            parts.append(f"低分维度={original_audit['weak_dimensions']}")
        md = str(original_audit.get("dimensions") or original_audit.get("report") or "")
        if md:
            parts.append(md[:400])
        return "\n".join(parts) or "（原始审计为空）"
    # LLMAuditReport
    md = getattr(original_audit, "dimensions", "") or ""
    parts = []
    score = getattr(original_audit, "overall_score", None)
    if score is None:
        score = _extract_overall_score(md)
    if score is not None:
        parts.append(f"原总分={score:.0f}")
    if md:
        parts.append(md[:400])
    return "\n".join(parts) or "（原始审计为空）"


def reaudit_chapter(
    chapter_num: int,
    revised_text: str,
    original_audit: object = None,
    *,
    original_issues: list[str] | None = None,
) -> AuditReport:
    """修订后复审。

    参数:
        chapter_num: 章节号
        revised_text: 修订后的正文
        original_audit: 原始 audit 报告（LLMAuditReport / dict / markdown str），
            用于给模型对比参考
        original_issues: 需要逐条判定的 issues 列表；不传则尝试从 original_audit
            里用 domain.revise.extract_issues_from_audit 抽

    返回:
        AuditReport
    """
    if not revised_text or not revised_text.strip():
        return AuditReport(chapter_num=chapter_num)

    # 抽 issues：优先用显式传入
    if original_issues is None:
        try:
            from domain.revise import extract_issues_from_audit
            issues, _ = extract_issues_from_audit(original_audit)
        except Exception:  # pragma: no cover
            issues = []
    else:
        issues = [str(i).strip() for i in original_issues if str(i).strip()]

    tmpl = load_prompt("audit/reaudit")
    prompt = tmpl.render(
        chapter_num=chapter_num,
        revised_draft=revised_text,
        original_issues_block=_fmt_original_issues(issues),
        original_summary=_summarize_original(original_audit),
    )

    client = get_client()
    try:
        result = client.complete_full(
            prompt=prompt,
            role="reaudit",
            system="你是资深网文审读，对比修订前后，给出复审报告。",
        )
    except LLMError as e:
        log.warning("reaudit LLM 失败: %s", e)
        return AuditReport(chapter_num=chapter_num, unresolved_issues=issues)

    md = result["content"]
    resolved, partial, unresolved = _extract_issue_verdicts(md)

    # 若模型没输出 issue 判定表，把原始 issues 全部当未解决兜底
    if not resolved and not partial and not unresolved and issues:
        unresolved = list(issues)

    usage = result.get("usage") or {}
    tokens = {
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
        "total_tokens": int(usage.get("total_tokens") or 0),
    }

    return AuditReport(
        chapter_num=chapter_num,
        dimensions=md,
        overall_score=_extract_overall_score(md),
        resolved_issues=resolved,
        partially_resolved_issues=partial,
        unresolved_issues=unresolved,
        model=str(result.get("model") or ""),
        latency_s=float(result.get("latency_s") or 0.0),
        tokens=tokens,
    )


__all__ = [
    "RuleAuditReport",
    "LLMAuditReport",
    "AuditReport",
    "rule_audit",
    "llm_audit",
    "reaudit_chapter",
]
