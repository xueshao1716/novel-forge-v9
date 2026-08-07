"""domain/radar — 章节六维结构化打分。

用法::

    score = score_chapter(project="liar-hurt", chapter_num=1)
    # 或直接给正文
    score = score_chapter(chapter_num=1, draft_content=..., chapter_skeleton=...)

产出 RadarScore（含 6 维分数、总分、理由、verdict），可落盘到
`BOOKS/<project>/RUNTIME/radar/ch{N:03d}.json`。
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from infra.json_utils import extract_json_object
from infra.llm import get_client
from infra.plot_reader import read_chapter_skeleton_from_project
from infra.prompt_loader import load_prompt


DIMENSIONS = ["hook", "pacing", "character", "conflict", "ai_taste", "skeleton_fidelity", "retention_hook"]


@dataclass
class RadarScore:
    chapter_num: int
    scores: dict[str, int] = field(default_factory=dict)
    reasons: dict[str, str] = field(default_factory=dict)
    total: int = 0
    verdict: str = ""
    model: str = ""
    latency_s: float = 0.0
    # 结构化失败追踪（来自 Harness Engineering "信号稀释" 反模式）
    # fail_codes:  雷达返回的失败/低分维度，按"应改位置"分组
    #   {"opening": ["hook"], "middle": ["pacing", "conflict"], "ending": ["retention_hook"]}
    # fail_trace:  雷达说"哪里差 + 差什么"——给后续重写一个明确靶子
    #   [{"where": "middle", "dim": "pacing", "msg": "中段两处水词", "severity": "high"}]
    fail_codes: dict[str, list[str]] = field(default_factory=dict)
    fail_trace: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# 错误码 → 章节位置（opening / middle / ending / global）
# 这是 fail_trace 分类的硬规则，雷达只填 msg 和 severity，分类走这里
_FAIL_LOCATION_BUCKETS: dict[str, str] = {
    "hook": "opening",
    "pacing": "middle",
    "character": "global",        # 角色贯穿全章，不分位置
    "conflict": "middle",
    "ai_taste": "global",
    "skeleton_fidelity": "global",
    "retention_hook": "ending",
}


def _validate_score(data: dict) -> None:
    scores = data.get("scores") or {}
    for d in DIMENSIONS:
        if d not in scores:
            raise ValueError(f"缺少维度：{d}")
        v = scores[d]
        if not isinstance(v, int) or not (0 <= v <= 10):
            raise ValueError(f"维度 {d} 分数非法：{v!r}（应为 0-10 整数）")


def score_chapter(
    *,
    chapter_num: int,
    draft_content: str | None = None,
    chapter_skeleton: str | None = None,
    project: str | Path | None = None,
) -> RadarScore:
    """六维打分。draft/skeleton 未提供时从 project 里读。"""
    # 补 draft
    if draft_content is None:
        if not project:
            raise ValueError("draft_content 未提供时必须给 project")
        root = Path(project) if Path(project).exists() else Path("BOOKS") / str(project)
        draft_path = root / "CHAPTERS" / f"ch{chapter_num:03d}_v9.md"
        if not draft_path.exists():
            draft_path = root / "CHAPTERS" / f"ch{chapter_num:03d}.md"
        if not draft_path.exists():
            raise FileNotFoundError(f"找不到章节正文：{draft_path}")
        draft_content = draft_path.read_text(encoding="utf-8")

    # 补 skeleton
    if chapter_skeleton is None and project:
        root = Path(project) if Path(project).exists() else Path("BOOKS") / str(project)
        chapter_skeleton = read_chapter_skeleton_from_project(root, chapter_num) or ""
    chapter_skeleton = chapter_skeleton or "（未提供骨架，skeleton_fidelity 按上下文自评）"

    tmpl = load_prompt("radar/score")
    prompt = tmpl.render(
        chapter_num=chapter_num,
        draft=draft_content,
        chapter_skeleton=chapter_skeleton,
    )
    client = get_client()
    result = client.complete_full(
        prompt=prompt,
        role="radar_score",
        system="你是网文编辑，只输出 JSON，分数用整数。",
    )
    data = extract_json_object(result["content"]) or {}
    if not data:
        raise ValueError(f"LLM 未返回可解析的 JSON：{result['content'][:300]}")
    _validate_score(data)

    scores = {d: int(data["scores"][d]) for d in DIMENSIONS}
    reasons = {d: str((data.get("reasons") or {}).get(d, "")) for d in DIMENSIONS}
    total = int(data.get("total") or sum(scores.values()))

    # === 结构化失败追踪（Harness Engineering 03 节：信号稀释反模式） ===
    # 阈值：单维 ≤4 视为 fail，5-6 视为 warn
    FAIL_THRESHOLD = 4
    WARN_THRESHOLD = 6
    fail_codes: dict[str, list[str]] = {}
    fail_trace: list[dict] = []
    for dim, score in scores.items():
        if score <= FAIL_THRESHOLD:
            sev = "high"
            bucket = _FAIL_LOCATION_BUCKETS.get(dim, "global")
            fail_codes.setdefault(bucket, []).append(dim)
            fail_trace.append({
                "where": bucket,
                "dim": dim,
                "score": score,
                "msg": reasons.get(dim, ""),
                "severity": sev,
            })
        elif score <= WARN_THRESHOLD:
            bucket = _FAIL_LOCATION_BUCKETS.get(dim, "global")
            fail_codes.setdefault(bucket + "_warn", []).append(dim)
            fail_trace.append({
                "where": bucket + "_warn",
                "dim": dim,
                "score": score,
                "msg": reasons.get(dim, ""),
                "severity": "low",
            })

    return RadarScore(
        chapter_num=chapter_num,
        scores=scores,
        reasons=reasons,
        total=total,
        verdict=str(data.get("verdict", "")),
        model=result["model"],
        latency_s=result["latency_s"],
        fail_codes=fail_codes,
        fail_trace=fail_trace,
    )


def save_radar(project_root: Path, score: RadarScore) -> Path:
    """落盘：RUNTIME/radar/ch{N:03d}.json"""
    out_dir = project_root / "RUNTIME" / "radar"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"ch{score.chapter_num:03d}.json"
    out_path.write_text(
        json.dumps(score.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return out_path


def format_radar_text(score: RadarScore) -> str:
    """CLI 友好的文本雷达图（ASCII 柱状）+ 结构化失败 trace。"""
    max_total = len(DIMENSIONS) * 10
    lines = [
        f"# Ch{score.chapter_num:03d} · {len(DIMENSIONS)}维打分（total={score.total}/{max_total}）",
        f"verdict: {score.verdict}",
        "",
    ]
    for d in DIMENSIONS:
        v = score.scores[d]
        bar = "█" * v + "░" * (10 - v)
        lines.append(f"  {d:>18s} │ {bar} {v:>2d} │ {score.reasons.get(d, '')}")
    # 结构化失败追踪（Harness Engineering：信号稀释的反模式修复）
    if score.fail_trace:
        lines.append("")
        lines.append("## 失败 trace（按位置分类）")
        for ft in score.fail_trace:
            marker = "🔴" if ft["severity"] == "high" else "🟡"
            lines.append(f"  {marker} [{ft['where']:<10}] {ft['dim']:<20} ({ft['score']}/10) {ft['msg']}")
    return "\n".join(lines)


__all__ = ["RadarScore", "DIMENSIONS", "score_chapter", "save_radar", "format_radar_text"]
