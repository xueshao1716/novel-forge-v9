"""bridge —— audit → metacog 报告，落到 RUNTIME/metacog/ch{N:03d}.json。"""
from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .imbalance import Imbalance, detect
from .regulator import regulate


def _asdict_safe(obj: Any) -> Any:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    if hasattr(obj, "to_dict"):
        return obj.to_dict()
    return obj


def audit_to_metacog_report(
    project_path: str | Path,
    chapter_num: int,
    rule_report: Any,
    llm_report: dict[str, Any] | Any,
    target_words: int,
    *,
    revision_count: int = 0,
) -> dict[str, Any]:
    """跑一次 detect+regulate，写到 RUNTIME/metacog/ch{N:03d}.json，同时返回该 dict。"""
    # 允许传 dataclass 实例（LLMAuditReport）：转 dict
    if not isinstance(llm_report, dict) and llm_report is not None:
        if dataclasses.is_dataclass(llm_report) and not isinstance(llm_report, type):
            llm_report = dataclasses.asdict(llm_report)
        elif hasattr(llm_report, "__dict__"):
            llm_report = dict(llm_report.__dict__)
        else:
            llm_report = None

    imbalances = detect(
        rule_report=rule_report,
        llm_report=llm_report,
        target_words=target_words,
        revision_count=revision_count,
    )
    hints = regulate(imbalances)

    report = {
        "chapter": chapter_num,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "target_words": target_words,
        "revision_count": revision_count,
        "imbalances": [i.to_dict() for i in imbalances],
        "fix_hints": [h.to_dict() for h in hints],
        "healthy": len(imbalances) == 0,
    }

    root = Path(project_path) / "RUNTIME" / "metacog"
    root.mkdir(parents=True, exist_ok=True)
    out_path = root / f"ch{chapter_num:03d}.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
