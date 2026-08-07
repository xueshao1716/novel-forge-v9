"""domain_v9/knowledge/world_rules_check.py — 骨架 vs 世界铁律校验器。

目标：在 plot-plan 写出章节骨架 (TRUTH/plot.md) 之后、write 阶段之前，
用 LLM 判断 skeleton 里的节拍是否违反 briefing.world_rules。

违反 = 骨架里描写的触发条件、机制、边界 与 world_rules 冲突。
校验器只报告 (违反位置 + 违反哪条铁律 + 建议改法)，不自动改骨架——
改骨架由 human 或 plot-plan re-run 决定。

用法：
    from domain_v9.knowledge.world_rules_check import check_skeleton_against_rules
    violations = check_skeleton_against_rules(project_root, chapter_num)
    if violations:
        for v in violations:
            print(v)

设计：
- 严格 JSON 输出，失败时降级为 []（不阻断流程，只是没检出）
- 从 briefing.json 读 world_rules，从 TRUTH/plot.md 读 chapter skeleton
- 使用 review role 的模型（成本可控）
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


CHECK_PROMPT = """你是一本网文小说的**世界观校验员**。任务：判断给定的章节骨架里，有没有节拍在**机制层面**违反世界铁律。

## 世界铁律（每条编号）
{rules_text}

## 待校验的章节骨架
{skeleton_text}

## 判断规则
1. 只看**机制层面**的违反（触发条件/主体/边界），不评价文笔或节奏
2. "副手说 X → 主角胸口痛"这种，如果铁律说"金手指只对主角自己说谎生效"，就是违反
3. 骨架里加入了铁律未定义的新机制（如"胸口疤痕"如果不在铁律里）不算违反，但要标为 warning
4. 每条违反必须能指到具体节拍原文
5. 判断存疑时（比如骨架含糊）→ 不报违反，宁少勿滥
6. 骨架完全没触发铁律相关剧情（比如全章都是无金手指的日常）→ 输出空列表

## 输出（严格 JSON，无多余文字）
```json
{{
  "violations": [
    {{
      "rule_id": <违反的铁律编号，如 1>,
      "rule_quote": "<铁律原文片段，30 字内>",
      "beat_quote": "<骨架里的违反节拍原文，40 字内>",
      "severity": "critical" | "warning",
      "fix_hint": "<建议改法，60 字内>"
    }}
  ]
}}
```

如果没违反：输出 `{{"violations": []}}`。
"""


def _load_briefing(root: Path) -> dict[str, Any]:
    for name in ("briefing.json", "TRUTH/briefing.json"):
        p = root / name
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
    return {}


def _load_chapter_skeleton(root: Path, chapter_num: int) -> str:
    """从 TRUTH/plot.md 精确抠 `### Ch{N:03d}` 段。"""
    plot = root / "TRUTH" / "plot.md"
    if not plot.exists():
        return ""
    try:
        text = plot.read_text(encoding="utf-8")
    except OSError:
        return ""

    tag = f"### Ch{chapter_num:03d}"
    idx = text.find(tag)
    if idx < 0:
        return ""
    # 下一个 `\n### Ch` 或 `\n## ` 作为终止
    next_ch = text.find("\n### Ch", idx + len(tag))
    next_top = text.find("\n## ", idx + len(tag))
    ends = [x for x in (next_ch, next_top) if x >= 0]
    end = min(ends) if ends else len(text)
    return text[idx:end].strip()


def _format_rules(rules: list[str]) -> str:
    lines = [f"{i+1}. {r}" for i, r in enumerate(rules) if isinstance(r, str) and r.strip()]
    return "\n".join(lines)


def _parse_json_lenient(raw: str) -> dict[str, Any]:
    """从 LLM 输出中挖 JSON 块，允许 ```json fenced 或裸露。"""
    if not raw or not raw.strip():
        return {}
    text = raw.strip()
    # 剥 ```json ... ```
    if "```json" in text:
        text = text.split("```json", 1)[1].split("```", 1)[0].strip()
    elif "```" in text:
        text = text.split("```", 1)[1].split("```", 1)[0].strip()
    # 找第一个 { 到最后一个 }
    lb = text.find("{")
    rb = text.rfind("}")
    if lb < 0 or rb < 0 or rb <= lb:
        return {}
    try:
        return json.loads(text[lb : rb + 1])
    except json.JSONDecodeError:
        return {}


def check_skeleton_against_rules(
    project_root: Path,
    chapter_num: int,
    *,
    llm_role: str = "review",
) -> list[dict[str, Any]]:
    """校验单章骨架是否违反世界铁律。返回违反列表（空表示无违反或未启用）。

    静默降级：任何异常（无 briefing / 无骨架 / LLM 失败 / JSON parse 失败）返回空列表。
    校验器是"锦上添花"层，不能阻断主流程。
    """
    briefing = _load_briefing(project_root)
    rules = briefing.get("world_rules") or []
    if not rules:
        logger.debug("world_rules 未定义，跳过校验")
        return []

    skeleton = _load_chapter_skeleton(project_root, chapter_num)
    if not skeleton:
        logger.debug(f"Ch{chapter_num:03d} 骨架不存在，跳过校验")
        return []

    try:
        from infra.llm import get_client
    except ImportError:
        logger.warning("infra.llm 不可用，跳过校验")
        return []

    prompt = CHECK_PROMPT.format(
        rules_text=_format_rules(rules),
        skeleton_text=skeleton,
    )
    try:
        client = get_client()
        result = client.complete_full(
            prompt=prompt,
            role=llm_role,
            temperature=0.2,
            max_tokens=2000,
        )
    except Exception as e:
        logger.warning(f"world_rules_check LLM 调用失败: {e}")
        return []

    parsed = _parse_json_lenient(result.get("content", ""))
    violations = parsed.get("violations", [])
    if not isinstance(violations, list):
        return []

    # 过滤/正规化
    cleaned: list[dict[str, Any]] = []
    for v in violations:
        if not isinstance(v, dict):
            continue
        cleaned.append(
            {
                "rule_id": v.get("rule_id"),
                "rule_quote": str(v.get("rule_quote", ""))[:100],
                "beat_quote": str(v.get("beat_quote", ""))[:150],
                "severity": v.get("severity") if v.get("severity") in ("critical", "warning") else "warning",
                "fix_hint": str(v.get("fix_hint", ""))[:200],
            }
        )
    return cleaned


def format_violations_report(violations: list[dict[str, Any]]) -> str:
    """把校验结果格式化成可读文本，用于日志/报告。"""
    if not violations:
        return "✅ 骨架与世界铁律无冲突"
    lines = [f"⚠️  发现 {len(violations)} 处骨架违反世界铁律："]
    for i, v in enumerate(violations, 1):
        lines.append(
            f"  {i}. [rule#{v['rule_id']}·{v['severity']}] "
            f"骨架：{v['beat_quote']}"
        )
        lines.append(f"      违反：{v['rule_quote']}")
        lines.append(f"      建议：{v['fix_hint']}")
    return "\n".join(lines)
