"""domain_v9/metacog — 元认知层（SYMBIOSIS 3.0 移植）。

在 v8 的 26 维审计之上加一层"代谢失衡诊断"：
不只打分，还告诉调度器"该找哪个角色补哪一刀"。

四类 imbalance:
- OUTPUT_VOLUME_LOW   —— 字数远低于目标
- CHARACTER_DEPTH_SHALLOW —— 人物浅表
- INTEGRATION_LOW     —— 情节与人物脱节
- RUMINATION_STUCK    —— 反复修订无进展

用法::

    from domain_v9.metacog import detect, regulate, audit_to_metacog_report

    imbalances = detect(rule_report, llm_report_dict, target_words=3000)
    hints = regulate(imbalances)
    audit_to_metacog_report(project, chapter_num, rule_report, llm_report_dict,
                            target_words=3000)  # 同时落盘
"""
from __future__ import annotations

from .imbalance import Imbalance, ImbalanceType, detect
from .regulator import FixHint, regulate
from .bridge import audit_to_metacog_report

__all__ = [
    "Imbalance",
    "ImbalanceType",
    "FixHint",
    "detect",
    "regulate",
    "audit_to_metacog_report",
]
