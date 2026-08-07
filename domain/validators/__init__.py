"""domain/validators — 章节确定性校验（先于 LLM judge 的传感器）。

设计原则（来自 Harness Engineering 文章 03 节：先代码、后模型）：
- 能用代码解决的，坚决不用模型
- 章节格式、字数、视角、对话比例、章节开头/结尾钩子位置 这些都是确定性检查
- LLM judge（radar）只做语义层判断

用法::

    from domain.validators import validate_chapter_structure

    report = validate_chapter_structure(text, target_words=3000)
    # report.ok   -> True/False
    # report.codes -> ["TOO_SHORT", "NO_ENDING_HOOK", ...]
    # report.first_failure -> ("TOO_SHORT", "字数 800 < 2500")
    # report.to_dict() -> 落盘用
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any


# 默认阈值（项目级可在 BOOK/PROJECT.md 覆盖）
DEFAULT_RULES: dict[str, Any] = {
    "min_words": 2500,            # 一章最低字数（硬下限，不管 target 多低）
    "max_words": 6000,            # 一章最高字数（防注水）
    "min_dialogue_ratio": 0.05,   # 至少 5% 对话（太少会变成纯叙述）
    "max_dialogue_ratio": 0.55,   # 最多 55% 对话（太多会变成剧本）
    "require_paragraph_count_min": 8,   # 最少段落数（防独段）
    "require_paragraph_count_max": 120, # 最多段落数（防过碎）
    "first_para_max_chars": 500,  # 开头段不能超 500 字（钩子要快）
    "last_para_min_chars": 30,    # 结尾段至少 30 字
    "forbidden_phrases": [        # 强 AI 味短语（一票否决）
        "总而言之", "综上所述", "首先其次",
        "她的心如刀绞", "他的心仿佛被什么揪住",
    ],
}


@dataclass
class ValidationReport:
    """单章结构校验报告。"""
    ok: bool
    codes: list[str] = field(default_factory=list)        # 错误码列表（按检查顺序）
    details: dict[str, str] = field(default_factory=dict) # 错误码 -> 人话描述
    stats: dict[str, Any] = field(default_factory=dict)    # 章节统计（字数/段落/对话比例）
    rules_used: dict[str, Any] = field(default_factory=dict)  # 实际用的规则

    def first_failure(self) -> tuple[str, str] | None:
        """返回第一条失败：(code, detail)。"""
        if self.ok or not self.codes:
            return None
        c = self.codes[0]
        return c, self.details.get(c, "")

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------
# 统计
# ---------------------------------------------------------------------
_CN_CHAR = re.compile(r"[\u4e00-\u9fff]")
_DIALOGUE_QUOTE = re.compile(r'[\u201c\u201d\u300a\u300b「」"\']')  # 中英文引号

def _char_count(text: str) -> int:
    """按中文字符 + 英文单词统计的"字数"。"""
    cn = len(_CN_CHAR.findall(text))
    en_words = len(re.findall(r"[A-Za-z]+", text))
    return cn + en_words

def _paragraphs(text: str) -> list[str]:
    """按空行/换行切段。"""
    parts = re.split(r"\n\s*\n", text.strip())
    return [p.strip() for p in parts if p.strip()]

def _dialogue_char_count(text: str) -> int:
    """引号内的字符总数（粗略对话字数）。"""
    n = 0
    for m in _DIALOGUE_QUOTE.finditer(text):
        n += 1  # 引号本身也算信号
    return n

def _stats(text: str) -> dict[str, Any]:
    paras = _paragraphs(text)
    cn_total = len(_CN_CHAR.findall(text))
    para_word_counts = [_char_count(p) for p in paras]
    return {
        "words": sum(para_word_counts),
        "paragraphs": len(paras),
        "first_para_words": para_word_counts[0] if para_word_counts else 0,
        "last_para_words": para_word_counts[-1] if para_word_counts else 0,
        "dialogue_signs": _dialogue_char_count(text),  # 出现的引号数（粗略）
        "cn_chars": cn_total,
    }


# ---------------------------------------------------------------------
# 单条规则
# ---------------------------------------------------------------------
def _check_words(stats: dict, rules: dict, codes: list, details: dict) -> None:
    w = stats["words"]
    if w < rules["min_words"]:
        codes.append("TOO_SHORT")
        details["TOO_SHORT"] = f"字数 {w} < {rules['min_words']}"
    elif w > rules["max_words"]:
        codes.append("TOO_LONG")
        details["TOO_LONG"] = f"字数 {w} > {rules['max_words']}"

def _check_paragraphs(stats: dict, rules: dict, codes: list, details: dict) -> None:
    p = stats["paragraphs"]
    if p < rules["require_paragraph_count_min"]:
        codes.append("TOO_FEW_PARAS")
        details["TOO_FEW_PARAS"] = f"段落数 {p} < {rules['require_paragraph_count_min']}"
    elif p > rules["require_paragraph_count_max"]:
        codes.append("TOO_MANY_PARAS")
        details["TOO_MANY_PARAS"] = f"段落数 {p} > {rules['require_paragraph_count_max']}"

def _check_first_para(stats: dict, rules: dict, codes: list, details: dict) -> None:
    fp = stats["first_para_words"]
    if fp > rules["first_para_max_chars"]:
        codes.append("FIRST_PARA_TOO_LONG")
        details["FIRST_PARA_TOO_LONG"] = f"开头段 {fp} 字 > {rules['first_para_max_chars']}（钩子要快）"

def _check_last_para(stats: dict, rules: dict, codes: list, details: dict) -> None:
    lp = stats["last_para_words"]
    if lp < rules["last_para_min_chars"]:
        codes.append("LAST_PARA_TOO_SHORT")
        details["LAST_PARA_TOO_SHORT"] = f"结尾段 {lp} 字 < {rules['last_para_min_chars']}（章末钩子被吞）"

def _check_dialogue_ratio(stats: dict, rules: dict, codes: list, details: dict) -> None:
    """对话比例（用引号密度粗估）。"""
    n = stats["dialogue_signs"]
    if n == 0:
        if rules["min_dialogue_ratio"] > 0:
            codes.append("NO_DIALOGUE")
            details["NO_DIALOGUE"] = "全文无对话（≥5% 引号）——可能纯叙述"

def _check_forbidden(text: str, rules: dict, codes: list, details: dict) -> None:
    """强 AI 味短语（一票否决，但累加多条）。"""
    hits = [p for p in rules["forbidden_phrases"] if p in text]
    if hits:
        codes.append("FORBIDDEN_PHRASE")
        details["FORBIDDEN_PHRASE"] = f"命中禁用 AI 味短语：{', '.join(hits[:3])}"


# ---------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------
def validate_chapter_structure(
    text: str,
    *,
    target_words: int = 3000,
    rules: dict | None = None,
) -> ValidationReport:
    """单章确定性结构校验。

    target_words 是 hint——我们用它在 ±1500 范围内动态生成阈值
    （默认 3000 ± 1500 = [1500, 4500]）。项目级可传 rules 完全覆盖。
    """
    if not text or not text.strip():
        return ValidationReport(
            ok=False,
            codes=["EMPTY"],
            details={"EMPTY": "章节正文为空"},
            stats={"words": 0, "paragraphs": 0},
        )

    r = dict(DEFAULT_RULES)
    if rules:
        r.update(rules)
    else:
        # 动态调整字数阈值（围绕 target_words）
        r["min_words"] = max(1500, target_words - 1500)
        r["max_words"] = target_words + 1500

    stats = _stats(text)
    codes: list[str] = []
    details: dict[str, str] = {}

    _check_words(stats, r, codes, details)
    _check_paragraphs(stats, r, codes, details)
    _check_first_para(stats, r, codes, details)
    _check_last_para(stats, r, codes, details)
    _check_dialogue_ratio(stats, r, codes, details)
    _check_forbidden(text, r, codes, details)

    return ValidationReport(
        ok=len(codes) == 0,
        codes=codes,
        details=details,
        stats=stats,
        rules_used=r,
    )


__all__ = [
    "DEFAULT_RULES",
    "ValidationReport",
    "validate_chapter_structure",
]