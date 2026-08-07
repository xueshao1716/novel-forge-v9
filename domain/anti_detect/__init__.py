"""domain/anti_detect — 三级禁词扫描 + LLM 改写闭环（v8 原生化）。

移植自 v7 `foundation/anti_detect.py`，改造成 v8 分层：
- 三层禁词表（L1 硬禁 / L2 高风险 / L3 可疑 filler）内嵌为 constant，无外部依赖。
- `scan_text(text)` 返回 dataclass AntiDetectReport（含命中位置、tier、上下文）。
- `rewrite_hits(text, report)` 走 `infra.llm.get_client().complete_full(role="anti_detect")`
  + `prompts/anti_detect/rewrite.md`，针对 L1+L2 命中做局部改写。
- domain 层不 import openai/httpx/requests。
"""
from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from infra.llm import get_client
from infra.llm.client import LLMError
from infra.prompt_loader import load_prompt

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 三级禁词表（内嵌 constant，无外部文件）
# ---------------------------------------------------------------------------
# L1：硬禁 —— 出现即警告，改写时首选替换
TIER1_BANNED: tuple[str, ...] = (
    # v7 中文硬禁
    "不禁", "不由自主", "不由得", "倘若", "纵然", "纵使",
    "弥漫着", "笼罩着", "宛如", "恰似",
    "倒吸一口凉气", "瞳孔骤缩", "瞳孔微缩", "瞳孔一缩",
    "仿佛", "犹如", "似乎",
    "不禁莞尔", "不禁哑然", "不禁失笑",
    # AI 味套话
    "综上所述", "值得注意的是", "换句话说", "总而言之",
    "首先，", "其次，", "最后，",
    "让我们",
)

# L2：高风险 —— 累积超过阈值告警
TIER2_SUSPICIOUS: tuple[str, ...] = (
    "忽然", "竟然", "突然", "瞬间", "骤然", "顿时",
    "深邃", "冰冷", "淡淡地",
    "紧接着", "接下来",
    # 2026-07-14 追加：跨章高频 AI 味动作
    "眯起眼", "眯了眯眼",
    "瞳孔骤缩", "瞳孔一缩", "瞳孔微缩",
    "深吸一口气", "长舒一口气",
    "嘴角勾起", "嘴角一挑", "嘴角翘",
    "眼中闪过", "眼底闪过",
    "不动声色", "波澜不惊",
    "痞里痞气",
)

# L3：填充模式（正则）—— 常见 AI 套话/网文烂梗
TIER3_FILLER_PATTERNS: tuple[str, ...] = (
    r"不禁长舒了一口气",
    r"倒吸了一口凉气",
    r"心跳到了嗓子眼",
    r"心脏像是要从胸口跳出来",
    r"空气像是?凝固了",
    r"死一般的沉默",
    r"深邃的目光",
    r"乌黑长发如瀑布般倾泻",
    r"长舒了一口气",
    r"不得不说",
    r"毫无疑问",
)


# ---------------------------------------------------------------------------
# dataclass
# ---------------------------------------------------------------------------
@dataclass
class AntiDetectHit:
    """一次命中。"""

    word: str
    tier: int   # 1 / 2 / 3
    position: int  # 起始字节偏移（str index）
    context: str   # 前后 10 字上下文


@dataclass
class AntiDetectReport:
    """扫描报告。"""

    tier1_count: int = 0
    tier2_count: int = 0
    tier3_count: int = 0
    total_hits: int = 0
    per_thousand: float = 0.0
    hits: list[AntiDetectHit] = field(default_factory=list)
    passed: bool = True

    def summary(self) -> str:
        return (
            f"L1={self.tier1_count} L2={self.tier2_count} L3={self.tier3_count} "
            f"total={self.total_hits} per_thousand={self.per_thousand:.2f} "
            f"passed={self.passed}"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier1_count": self.tier1_count,
            "tier2_count": self.tier2_count,
            "tier3_count": self.tier3_count,
            "total_hits": self.total_hits,
            "per_thousand": round(self.per_thousand, 3),
            "passed": self.passed,
            "hits": [asdict(h) for h in self.hits],
        }


# ---------------------------------------------------------------------------
# 扫描
# ---------------------------------------------------------------------------
def _push_hits(text: str, needle: str, tier: int, hits: list[AntiDetectHit]) -> int:
    n = 0
    for m in re.finditer(re.escape(needle), text):
        start = max(0, m.start() - 10)
        end = min(len(text), m.end() + 10)
        hits.append(
            AntiDetectHit(
                word=needle,
                tier=tier,
                position=m.start(),
                context=text[start:end].replace("\n", " "),
            )
        )
        n += 1
    return n


def scan_text(text: str, threshold_per_thousand: float = 3.0) -> AntiDetectReport:
    """扫描文本，返回三级禁词报告。

    threshold_per_thousand：每千字命中数上限；超过 → passed=False。
    """
    if not text:
        return AntiDetectReport(passed=True)

    hits: list[AntiDetectHit] = []
    t1 = sum(_push_hits(text, w, 1, hits) for w in TIER1_BANNED)
    t2 = sum(_push_hits(text, w, 2, hits) for w in TIER2_SUSPICIOUS)

    t3 = 0
    for pat in TIER3_FILLER_PATTERNS:
        for m in re.finditer(pat, text):
            start = max(0, m.start() - 10)
            end = min(len(text), m.end() + 10)
            hits.append(
                AntiDetectHit(
                    word=m.group(),
                    tier=3,
                    position=m.start(),
                    context=text[start:end].replace("\n", " "),
                )
            )
            t3 += 1

    char_count = len(re.sub(r"\s+", "", text)) or 1
    total = t1 + t2 + t3
    per_thousand = total / (char_count / 1000)
    return AntiDetectReport(
        tier1_count=t1,
        tier2_count=t2,
        tier3_count=t3,
        total_hits=total,
        per_thousand=per_thousand,
        hits=hits,
        passed=(per_thousand <= threshold_per_thousand and t1 == 0),
    )


# ---------------------------------------------------------------------------
# 改写
# ---------------------------------------------------------------------------
def _serialize_hits_for_prompt(report: AntiDetectReport, tiers: tuple[int, ...] = (1, 2)) -> str:
    lines: list[str] = []
    seen: set[tuple[str, int]] = set()
    for h in report.hits:
        if h.tier not in tiers:
            continue
        key = (h.word, h.tier)
        if key in seen:
            continue
        seen.add(key)
        lines.append(f"- [L{h.tier}] `{h.word}`  上下文：…{h.context}…")
    if not lines:
        return "（无 L1/L2 命中，无需改写）"
    return "\n".join(lines)


def rewrite_hits(
    text: str,
    report: AntiDetectReport,
    *,
    target_tiers: tuple[int, ...] = (1, 2),
) -> str:
    """针对 L1+L2 命中做局部改写。LLM 失败时原样返回。

    保留原意思，只换词/句式。返回改写后的完整正文。
    """
    if not text.strip():
        return text
    focused = [h for h in report.hits if h.tier in target_tiers]
    if not focused:
        return text  # 无需改写

    tmpl = load_prompt("anti_detect/rewrite")
    prompt = tmpl.render(
        original=text,
        hits=_serialize_hits_for_prompt(report, target_tiers),
    )
    try:
        result = get_client().complete_full(
            prompt=prompt,
            role="anti_detect",
            system="你是反 AI 味改写师。只输出改写后的正文，不加前言、不加代码块。",
        )
    except LLMError as e:
        log.warning("anti_detect LLM 改写失败：%s，返回原文", e)
        return text

    rewritten = (result.get("content") or "").strip()
    # 去掉可能的代码块围栏
    if rewritten.startswith("```"):
        parts = rewritten.split("```")
        if len(parts) >= 3:
            rewritten = parts[1]
            if rewritten.startswith(("md\n", "markdown\n", "\n")):
                rewritten = rewritten.split("\n", 1)[1] if "\n" in rewritten else rewritten
    return rewritten or text


__all__ = [
    "TIER1_BANNED",
    "TIER2_SUSPICIOUS",
    "TIER3_FILLER_PATTERNS",
    "AntiDetectHit",
    "AntiDetectReport",
    "scan_text",
    "rewrite_hits",
]
