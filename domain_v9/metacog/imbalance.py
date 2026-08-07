"""imbalance —— 4 类代谢失衡的探测器。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ImbalanceType(str, Enum):
    OUTPUT_VOLUME_LOW = "OUTPUT_VOLUME_LOW"
    CHARACTER_DEPTH_SHALLOW = "CHARACTER_DEPTH_SHALLOW"
    INTEGRATION_LOW = "INTEGRATION_LOW"
    RUMINATION_STUCK = "RUMINATION_STUCK"


@dataclass
class Imbalance:
    type: ImbalanceType
    severity: float  # 0.0-1.0
    evidence: str
    metric_snapshot: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type.value,
            "severity": round(self.severity, 3),
            "evidence": self.evidence,
            "metric_snapshot": self.metric_snapshot,
        }


# ---------- helpers ----------

def _extract_score(llm_report: dict[str, Any] | None, key_candidates: list[str]) -> float | None:
    """从 llm_report 里按优先级找一个分数字段。

    先直接 key 命中；否则从 `dimensions` markdown 里粗糙 regex 抓（例如 `人物深度: 3.5`）。
    """
    if not llm_report:
        return None
    for k in key_candidates:
        v = llm_report.get(k)
        if isinstance(v, (int, float)):
            return float(v)

    md = llm_report.get("dimensions")
    if isinstance(md, str) and md:
        for name in key_candidates:
            # 匹配 "人物深度: 3.5" / "人物深度：3.5" / "人物深度 3.5"
            pat = rf"{re.escape(name)}\s*[:：]?\s*(\d+(?:\.\d+)?)"
            m = re.search(pat, md)
            if m:
                try:
                    return float(m.group(1))
                except ValueError:
                    continue
    return None


def detect(
    rule_report: Any,
    llm_report: dict[str, Any] | None,
    target_words: int,
    *,
    revision_count: int = 0,
) -> list[Imbalance]:
    """输出 imbalance 列表；健康则空列表。

    Args:
        rule_report: v8 domain.audit.RuleAuditReport（读 word_count 属性）
        llm_report: v8 domain.audit.LLMAuditReport.__dict__ 或任意 dict
        target_words: 目标字数
        revision_count: 该章被修订次数
    """
    out: list[Imbalance] = []

    # 1) OUTPUT_VOLUME_LOW
    wc = getattr(rule_report, "word_count", None)
    if wc is None and isinstance(rule_report, dict):
        wc = rule_report.get("word_count")
    if wc is not None and target_words > 0:
        ratio = wc / target_words
        if ratio < 0.7:
            severity = min(1.0, (0.7 - ratio) / 0.7)
            out.append(Imbalance(
                type=ImbalanceType.OUTPUT_VOLUME_LOW,
                severity=severity,
                evidence=f"字数 {wc} / 目标 {target_words}（{ratio:.0%}）",
                metric_snapshot={"word_count": wc, "target_words": target_words, "ratio": round(ratio, 3)},
            ))

    # 2) CHARACTER_DEPTH_SHALLOW
    char_score = _extract_score(
        llm_report,
        ["character_depth_score", "character_depth", "人物深度", "人物弧光", "人物"],
    )
    if char_score is not None and char_score < 3.5:
        # 0-10 或 0-5 都兜住：> 5 就当 10 分制，否则 5 分制
        max_scale = 10.0 if char_score > 5 else 5.0
        norm = char_score / max_scale
        severity = min(1.0, max(0.0, (0.7 - norm) / 0.7))
        out.append(Imbalance(
            type=ImbalanceType.CHARACTER_DEPTH_SHALLOW,
            severity=severity,
            evidence=f"人物深度评分 {char_score}（阈值 3.5）",
            metric_snapshot={"character_depth": char_score},
        ))

    # 3) INTEGRATION_LOW
    integ_score = _extract_score(
        llm_report,
        ["integration_score", "integration", "情节整合", "整合度", "整合"],
    )
    if integ_score is not None and integ_score < 4:
        max_scale = 10.0 if integ_score > 5 else 5.0
        norm = integ_score / max_scale
        severity = min(1.0, max(0.0, (0.7 - norm) / 0.7))
        out.append(Imbalance(
            type=ImbalanceType.INTEGRATION_LOW,
            severity=severity,
            evidence=f"情节-人物整合度 {integ_score}（阈值 4）",
            metric_snapshot={"integration": integ_score},
        ))

    # 4) RUMINATION_STUCK
    if revision_count >= 3:
        out.append(Imbalance(
            type=ImbalanceType.RUMINATION_STUCK,
            severity=min(1.0, revision_count / 5),
            evidence=f"章节已修订 {revision_count} 次仍未达标",
            metric_snapshot={"revision_count": revision_count},
        ))

    return out
