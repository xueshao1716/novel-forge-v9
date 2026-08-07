"""domain/reader_sim — 读者仿真评审服务（用例层）。

从 v7 reader_sim/reader_engine.py 移植而来，按 v8 clean-architecture 重构：

- 启发式部分（EMOTION_MAP / DROP_SIGNALS / BANGER_KEYWORDS / SUSPENSE_PATTERNS /
  节奏密度 / 5-行为评分 / 爆款探测）**完整保留**，作为独立可测的纯函数。
- LLM 深度评审走 `infra.llm.get_client()` + role 路由（reader_behavior / reader_banger），
  绝不硬编码 model / api_key / prompt。
- 对外返回 dataclass，不返回 dict（参考 domain/chapter 的 ReviewResult）。

主入口::

    from domain.reader_sim import evaluate_chapter, behavior_score, detect_bangers

    report = evaluate_chapter(chapter_text, chapter_num=3, mode="quick")   # 纯启发式
    report = evaluate_chapter(chapter_text, chapter_num=3, mode="deep")    # 叠加 LLM
    scores = behavior_score(chapter_text)                                  # 只跑行为评分
    bangers = detect_bangers(chapter_text, top_k=5)                        # 只跑爆款探测
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from infra.llm import LLMError, get_client
from infra.prompt_loader import load_prompt

log = logging.getLogger(__name__)

Mode = Literal["quick", "deep"]


# ---------------------------------------------------------------------------
# 启发式常量（从 v7 完整搬过来）
# ---------------------------------------------------------------------------

# 情绪事件关键词映射（7 类）
EMOTION_MAP: dict[str, list[str]] = {
    "兴奋": ["突然", "震惊", "竟然", "意外", "爆发", "觉醒", "突破", "发现"],
    "紧张": ["危险", "追杀", "陷阱", "埋伏", "危机", "逼近", "逃", "生死"],
    "感动": ["眼泪", "拥抱", "牺牲", "守护", "承诺", "兄弟", "师父", "母亲"],
    "愤怒": ["背叛", "陷害", "欺辱", "羞辱", "打脸", "报仇", "该死"],
    "好奇": ["秘密", "真相", "谜", "背后", "阴谋", "暗流", "隐藏"],
    "放松": ["平静", "日常", "喝茶", "闲聊", "集市", "休息", "修炼"],
    "甜": ["脸红", "心跳", "牵手", "微笑", "温柔", "靠近"],
}

# 情绪→符号
EMOTION_EMOJI = {
    "兴奋": "🔥", "紧张": "⚡", "感动": "💧", "愤怒": "💢",
    "好奇": "❓", "放松": "☁", "甜": "💕",
}

# 弃书信号正则
DROP_SIGNALS: list[tuple[str, str]] = [
    (r".{200,}。", "超长段落"),
    (r"(.*?)", "过度插叙"),
    (r"只见|但见|却见", "套路叙述"),
    (r"他说道|她说道", "废话标签"),
    (r"不由得|忍不住|不禁", "冗余修饰"),
]

# 爆款关键词
BANGER_KEYWORDS: list[str] = [
    "瞳孔一缩", "脸色大变", "浑身颤抖", "冷汗直流",
    "不敢相信", "难以置信", "竟然是", "原来是你",
    "就是现在", "等的就是这一刻", "动手", "动手了",
    "杀", "死", "逃不掉", "完了",
    "惊天", "震撼", "轰动", "所有人",
    "跪下", "臣服", "碾压", "秒杀",
    "真相", "谜底", "终于揭晓",
    "我爱你", "我喜欢你", "等我回来",
]

# 悬念句式
SUSPENSE_PATTERNS: list[str] = [
    r"就在这时", r"突然", r"令.*想不到的是",
    r"谁也没想到", r"意外发生了", r"转折来得太快",
    r"接下来的一幕", r"令人震惊的",
]

# 5 种读者行为的加权系数（Phoenix 风格）
BEHAVIOR_WEIGHTS: dict[str, float] = {
    "continue": 1.0,
    "dwell": 0.5,
    "skip": -0.8,
    "drop": -2.0,
    "recommend": 1.5,
}


# ---------------------------------------------------------------------------
# 结果 dataclass
# ---------------------------------------------------------------------------

@dataclass
class BasicStats:
    total_chars: int
    paragraphs: int
    sentences: int
    avg_para_len: float
    avg_sent_len: float
    dialog_ratio: float
    exclaim_density: float


@dataclass
class EmotionPoint:
    para_idx: int
    emotion: str
    intensity: int
    all_hits: dict[str, int]


@dataclass
class DropRisk:
    type: str
    para_idx: int
    snippet: str


@dataclass
class PacingAnalysis:
    high_energy_ratio: float
    len_variation: float
    has_early_hook: bool
    assessment: str


@dataclass
class RepetitiveSpan:
    start_para: int
    end_para: int
    pattern: str
    suggestion: str


@dataclass
class Banger:
    para_idx: int
    score: float
    banger_hits: int
    emotion_hits: int
    suspense_hits: int
    unique_bangers: list[str]
    snippet: str
    reason: str = ""  # LLM 层补充


@dataclass
class BangerAnalysis:
    bangers: list[Banger]
    banger_count: int
    avg_score: float
    potential: str
    method: str
    llm_verdict: str = ""       # LLM 层结果
    llm_advice: str = ""        # LLM 层结果
    llm_model: str = ""
    llm_latency_s: float = 0.0


@dataclass
class BehaviorScores:
    behaviors: dict[str, float]        # continue/dwell/skip/drop/recommend → 概率
    final_score: float                 # 0–100
    verdict: str
    suggestions: list[str]
    features: dict[str, Any]
    method: str
    candidate_isolation: bool = True
    # LLM 补充字段（deep 模式）
    llm_behaviors: dict[str, float] = field(default_factory=dict)
    llm_verdict: str = ""
    llm_top_reasons: list[str] = field(default_factory=list)
    llm_suggestions: list[str] = field(default_factory=list)
    llm_model: str = ""
    llm_latency_s: float = 0.0


@dataclass
class ReaderReport:
    chapter_num: int
    title: str
    mode: Mode
    stats: BasicStats
    emotion_curve: list[EmotionPoint]
    emotion_ascii: str
    drop_risks: list[DropRisk]
    pacing: PacingAnalysis
    repetitive: list[RepetitiveSpan]
    verdict: str
    behavior_scores: BehaviorScores
    banger_analysis: BangerAnalysis

    def to_dict(self) -> dict[str, Any]:
        """便于 CLI/序列化使用。"""
        return asdict(self)


# ---------------------------------------------------------------------------
# 启发式函数（纯计算，可单测，不碰 IO）
# ---------------------------------------------------------------------------

def _split_paragraphs(text: str) -> list[str]:
    return [p.strip() for p in text.split("\n") if p.strip()]


def _basic_stats(text: str, paras: list[str]) -> BasicStats:
    sentences = re.split(r"[。！？\n]", text)
    sentences = [s.strip() for s in sentences if len(s.strip()) > 5]

    total_chars = len(text)
    avg_para_len = total_chars / len(paras) if paras else 0.0
    avg_sent_len = total_chars / len(sentences) if sentences else 0.0

    dialog_lines = re.findall(r"[「『\"“”].*?[」』\"“”]", text)
    dialog_ratio = len("".join(dialog_lines)) / total_chars if total_chars else 0.0

    exclaim_count = text.count("！") + text.count("？")
    exclaim_density = exclaim_count / max(1, total_chars / 100)

    return BasicStats(
        total_chars=total_chars,
        paragraphs=len(paras),
        sentences=len(sentences),
        avg_para_len=round(avg_para_len, 1),
        avg_sent_len=round(avg_sent_len, 1),
        dialog_ratio=round(dialog_ratio, 3),
        exclaim_density=round(exclaim_density, 2),
    )


def _emotion_curve(paras: list[str]) -> list[EmotionPoint]:
    curve: list[EmotionPoint] = []
    for i, para in enumerate(paras):
        if len(para) < 10:
            continue
        hits: dict[str, int] = {}
        for emotion, keywords in EMOTION_MAP.items():
            c = sum(1 for kw in keywords if kw in para)
            if c > 0:
                hits[emotion] = c
        if hits:
            dominant = max(hits, key=hits.get)
            curve.append(EmotionPoint(
                para_idx=i,
                emotion=dominant,
                intensity=hits[dominant],
                all_hits=hits,
            ))
    return curve


def _emotion_ascii(curve: list[EmotionPoint]) -> str:
    if not curve:
        return "[无情绪波动]"
    recent = curve[-30:] if len(curve) > 30 else curve
    line = "".join(EMOTION_EMOJI.get(p.emotion, "·") for p in recent)
    return (
        f"[情绪走势（最后{len(recent)}个情绪点）]\n"
        f"{line}\n"
        f"↑ 左侧 → 右侧 = 开头 → 结尾"
    )


def _drop_risk_check(text: str, paras: list[str]) -> list[DropRisk]:
    risks: list[DropRisk] = []
    for pattern, label in DROP_SIGNALS:
        for m in re.finditer(pattern, text):
            pos = m.start()
            char_count = 0
            para_idx = 0
            for pi, p in enumerate(paras):
                char_count += len(p) + 1
                if char_count > pos:
                    para_idx = pi
                    break
            risks.append(DropRisk(
                type=label,
                para_idx=para_idx,
                snippet=text[max(0, pos - 10):pos + 30],
            ))
    return risks


def _pacing_analysis(paras: list[str]) -> PacingAnalysis:
    if not paras:
        return PacingAnalysis(0.0, 0.0, False, "无内容")

    emotion_paras = _emotion_curve(paras)
    high_energy_ratio = len(emotion_paras) / len(paras)

    if len(paras) >= 3:
        para_lens = [len(p) for p in paras]
        variance = max(para_lens) - min(para_lens)
        len_variation = variance / max(1, sum(para_lens) / len(paras))
    else:
        len_variation = 0.0

    first_five = paras[:5]
    has_early_hook = any(
        any(kw in p for kws in EMOTION_MAP.values() for kw in kws)
        for p in first_five
    )

    parts: list[str] = []
    if high_energy_ratio < 0.15:
        parts.append("节奏偏平，建议每5-8段加一个情绪锚点")
    elif high_energy_ratio < 0.3:
        parts.append("节奏适中")
    elif high_energy_ratio < 0.5:
        parts.append("节奏密集，注意留白")
    else:
        parts.append("节奏过密，读者可能疲劳")

    if not has_early_hook and len(paras) >= 5:
        parts.append("⚠️ 前5段缺情绪锚点，有弃书风险（番茄法则）")
    if len_variation > 3:
        parts.append("段落长度差异大，阅读流畅度可能受影响")

    return PacingAnalysis(
        high_energy_ratio=round(high_energy_ratio, 3),
        len_variation=round(len_variation, 2),
        has_early_hook=has_early_hook,
        assessment="；".join(parts) if parts else "正常",
    )


def _detect_repetitive(paras: list[str]) -> list[RepetitiveSpan]:
    if len(paras) < 3:
        return []
    out: list[RepetitiveSpan] = []
    window = 3
    for i in range(len(paras) - window + 1):
        chunk = paras[i:i + window]
        endings = [p[-4:] if len(p) >= 4 else p for p in chunk]
        if len(set(endings)) == 1 and len(endings[0]) >= 2:
            out.append(RepetitiveSpan(
                start_para=i,
                end_para=i + window - 1,
                pattern=f"连续{window}段结尾一致：'{endings[0]}'",
                suggestion="改变句式结构，避免模板化结尾",
            ))
            continue
        le_counts = [p.count("了") for p in chunk]
        if all(c >= 3 for c in le_counts):
            out.append(RepetitiveSpan(
                start_para=i,
                end_para=i + window - 1,
                pattern=f"连续{window}段'了'字密集（{le_counts}）",
                suggestion="减少'了'字使用，改用其他时态表达",
            ))
    return out


def _one_line_verdict(
    stats: BasicStats, drop_risks: list[DropRisk],
    pacing: PacingAnalysis, repetitive: list[RepetitiveSpan],
) -> str:
    issues: list[str] = []
    if stats.avg_sent_len > 60:
        issues.append("句子偏长")
    if stats.dialog_ratio < 0.1:
        issues.append("对话偏少")
    elif stats.dialog_ratio > 0.6:
        issues.append("对话过多")
    if len(drop_risks) > 3:
        issues.append(f"存在{len(drop_risks)}个弃书风险点")
    if "偏平" in pacing.assessment:
        issues.append("节奏偏平")
    if "缺情绪锚点" in pacing.assessment:
        issues.append("前段缺钩子")
    if repetitive:
        issues.append(f"{len(repetitive)}处同质段")
    if not issues:
        return "✅ 流畅，质量良好"
    return "⚠️ " + "; ".join(issues)


# ---------------------------------------------------------------------------
# 爆款探测（启发式）
# ---------------------------------------------------------------------------

def _detect_bangers_heuristic(text: str, top_k: int = 5) -> BangerAnalysis:
    paras = _split_paragraphs(text)
    scored: list[Banger] = []
    for i, para in enumerate(paras):
        if len(para) < 15:
            continue

        emotion_hits = sum(
            1 for kws in EMOTION_MAP.values() for kw in kws if kw in para
        )
        suspense_hits = sum(1 for pat in SUSPENSE_PATTERNS if re.search(pat, para))
        banger_hits = sum(1 for kw in BANGER_KEYWORDS if kw in para)

        score = banger_hits * 5.0 + emotion_hits * 1.0 + suspense_hits * 3.0
        if len(para) < 30:
            score *= 0.5
        if len(para) > 500:
            score *= 0.7

        if score > 0:
            unique_bangers = [
                kw for kw in BANGER_KEYWORDS
                if kw in para
                and sum(1 for p in paras[:i] + paras[i + 1:] if kw in p) <= 1
            ]
            scored.append(Banger(
                para_idx=i,
                score=round(score, 1),
                banger_hits=banger_hits,
                emotion_hits=emotion_hits,
                suspense_hits=suspense_hits,
                unique_bangers=unique_bangers[:3],
                snippet=para[:80],
            ))

    scored.sort(key=lambda b: -b.score)
    top = scored[:top_k]

    if top:
        avg = sum(b.score for b in top) / len(top)
        if avg > 15:
            potential = "高爆款潜力（适合作为付费章/高潮章）"
        elif avg > 8:
            potential = "中等爆款潜力（建议加强爆点密度）"
        else:
            potential = "平稳章节（改进方向：增加冲突悬念）"
    else:
        potential = "未检测到爆款段落"

    return BangerAnalysis(
        bangers=top,
        banger_count=len(top),
        avg_score=round(sum(b.score for b in top) / max(1, len(top)), 1),
        potential=potential,
        method="banger_detection_v1 (heuristic, inspired by X/banger_initial_screen)",
    )


# ---------------------------------------------------------------------------
# 5-行为评分（启发式）
# ---------------------------------------------------------------------------

def _behavior_score_heuristic(text: str) -> BehaviorScores:
    paras = _split_paragraphs(text)
    if not paras:
        return BehaviorScores(
            behaviors={},
            final_score=0.0,
            verdict="空内容",
            suggestions=[],
            features={},
            method="behavior_score_v1 (heuristic)",
        )

    total_chars = len(text)
    sentences = re.split(r"[。！？\n]", text)
    sentences = [s.strip() for s in sentences if len(s.strip()) > 5]

    dialog_chars = 0
    for m in re.finditer(r'[“”‘’"].*?[“”‘’"]', text):
        dialog_chars += len(m.group())
    dialog_ratio = dialog_chars / max(1, total_chars)

    emotion_count = sum(
        text.count(kw) for kws in EMOTION_MAP.values() for kw in kws
    )
    emotion_density = emotion_count / max(1, len(paras))

    drop_signals = 0
    for pattern, _ in DROP_SIGNALS:
        drop_signals += len(re.findall(pattern, text))
    drop_density = drop_signals / max(1, len(sentences))

    banger_hooks = sum(1 for kw in BANGER_KEYWORDS if kw in text)
    banger_density = banger_hooks / max(1, len(paras))

    suspense_count = sum(len(re.findall(pat, text)) for pat in SUSPENSE_PATTERNS)
    suspense_density = suspense_count / max(1, len(paras))

    para_lens = [len(p) for p in paras]
    len_var = (
        (max(para_lens) - min(para_lens)) / max(1, sum(para_lens) / len(para_lens))
    ) if para_lens else 0.0

    opening_hook = any(
        any(kw in p for kws in EMOTION_MAP.values() for kw in kws)
        for p in paras[:3]
    )

    # 五个行为概率
    p_continue = min(1.0, (
        emotion_density * 0.15
        + dialog_ratio * 0.3
        + (0.2 if opening_hook else 0)
        + suspense_density * 0.25
        + 0.2
    ))
    p_dwell = min(1.0, (
        banger_density * 0.25
        + suspense_density * 0.3
        + emotion_density * 0.15
        + 0.1
    ))
    p_skip = min(1.0, (
        min(1.0, len_var / 5) * 0.2
        + max(0.0, 1.0 - emotion_density) * 0.2
        + (0.15 if dialog_ratio > 0.6 else 0)
        + max(0.0, 1.0 - banger_density) * 0.1
    ))
    p_drop = min(1.0, (
        drop_density * 0.25
        + (0.15 if not opening_hook else 0)
        + max(0.0, 0.5 - emotion_density) * 0.2
        + max(0.0, 1.0 - banger_density * 3) * 0.1
    ))
    p_recommend = min(1.0, (
        min(1.0, emotion_density / 2) * 0.2
        + min(1.0, banger_density * 2) * 0.3
        + (0.2 if 0.15 < dialog_ratio < 0.5 else 0)
        + suspense_density * 0.15
        + 0.1
    ))

    behaviors = {
        "continue": round(p_continue, 3),
        "dwell": round(p_dwell, 3),
        "skip": round(p_skip, 3),
        "drop": round(p_drop, 3),
        "recommend": round(p_recommend, 3),
    }
    final = sum(
        behaviors[b] * max(0.0, BEHAVIOR_WEIGHTS.get(b, 0.0))
        for b in behaviors
    ) + max(0.0, 1.0 - behaviors["drop"]) * 2.0
    final_score = round(min(100.0, final * 30), 1)

    if final_score >= 70:
        verdict = "强章节"
    elif final_score >= 50:
        verdict = "中等"
    elif final_score >= 30:
        verdict = "需要修改"
    else:
        verdict = "风险章节"

    suggestions: list[str] = []
    if behaviors["drop"] > 0.3:
        suggestions.append(f"弃书风险 {behaviors['drop']:.0%}，建议前3段加锚点")
    if behaviors["skip"] > 0.4:
        suggestions.append(f"跳过概率 {behaviors['skip']:.0%}，段落长度差异大，减长段")
    if behaviors["dwell"] < 0.2:
        suggestions.append("停留概率低，缺乏让读者细读的细节")
    if behaviors["recommend"] < 0.15:
        suggestions.append("推荐意愿低，缺少可传播的爆点")

    return BehaviorScores(
        behaviors=behaviors,
        final_score=final_score,
        verdict=verdict,
        suggestions=suggestions,
        features={
            "emotion_density": round(emotion_density, 3),
            "dialog_ratio": round(dialog_ratio, 3),
            "banger_density": round(banger_density, 3),
            "suspense_density": round(suspense_density, 3),
            "opening_hook": opening_hook,
            "drop_signal_density": round(drop_density, 3),
        },
        method="behavior_score_v1 (heuristic, inspired by X/Phoenix 15-action)",
    )


# ---------------------------------------------------------------------------
# LLM 层（可选，deep 模式启用）
# ---------------------------------------------------------------------------

_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)


def _safe_parse_json(text: str) -> dict[str, Any]:
    """从 LLM 输出里抽 JSON，容忍前后有杂物。失败返回 {}。"""
    if not text:
        return {}
    text = text.strip()
    # 去掉可能的 markdown 包裹
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except Exception:
        pass
    m = _JSON_BLOCK_RE.search(text)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            return {}
    return {}


def _llm_behavior_review(
    *, chapter_num: int, draft: str, features_summary: str,
) -> tuple[dict[str, Any], str, float]:
    tmpl = load_prompt("reader_sim/behavior")
    prompt = tmpl.render(
        chapter_num=chapter_num,
        draft=draft,
        features_summary=features_summary,
    )
    client = get_client()
    result = client.complete_full(
        prompt=prompt,
        role="reader_behavior",
        system=(
            "你是真人网文读者，凭直觉估计自己会怎么读这一章。"
            "只输出 JSON，不要前言、不要 markdown 包裹。"
        ),
    )
    parsed = _safe_parse_json(result["content"])
    return parsed, result["model"], result["latency_s"]


def _llm_banger_review(
    *, chapter_num: int, candidate_paragraphs: str, top_k: int,
) -> tuple[dict[str, Any], str, float]:
    tmpl = load_prompt("reader_sim/banger")
    prompt = tmpl.render(
        chapter_num=chapter_num,
        candidate_paragraphs=candidate_paragraphs,
        top_k=top_k,
    )
    client = get_client()
    result = client.complete_full(
        prompt=prompt,
        role="reader_banger",
        system=(
            "你是番茄小说付费章挑选员，只挑真正能打人的爆款段。"
            "只输出 JSON，不要前言、不要 markdown 包裹。"
        ),
    )
    parsed = _safe_parse_json(result["content"])
    return parsed, result["model"], result["latency_s"]


def _format_features(scores: BehaviorScores) -> str:
    """把启发式特征压成 LLM prompt 用的短摘要。"""
    b = scores.behaviors
    f = scores.features
    return (
        f"- 启发式行为概率：continue={b.get('continue',0):.2f} "
        f"dwell={b.get('dwell',0):.2f} skip={b.get('skip',0):.2f} "
        f"drop={b.get('drop',0):.2f} recommend={b.get('recommend',0):.2f}\n"
        f"- 情绪密度={f.get('emotion_density')}, 对话比={f.get('dialog_ratio')}, "
        f"爆款密度={f.get('banger_density')}, 悬念密度={f.get('suspense_density')}, "
        f"前段有钩子={f.get('opening_hook')}, "
        f"弃书信号密度={f.get('drop_signal_density')}\n"
        f"- 启发式结论：{scores.verdict}"
    )


def _format_banger_candidates(bangers: list[Banger]) -> str:
    """把启发式挑出的候选爆款段压成 LLM prompt 用的短列表。"""
    if not bangers:
        return "（未从启发式挑到任何候选段）"
    lines = []
    for b in bangers:
        lines.append(
            f"[段 {b.para_idx}] score={b.score} "
            f"banger={b.banger_hits} emo={b.emotion_hits} sus={b.suspense_hits}\n"
            f"  → 「{b.snippet}」"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 公开入口
# ---------------------------------------------------------------------------

def behavior_score(text: str, *, chapter_num: int = 0, mode: Mode = "quick") -> BehaviorScores:
    """5 种读者行为概率评分。

    - mode=quick: 纯启发式，不打 LLM
    - mode=deep : 启发式 + LLM 真人读者视角复核
    """
    scores = _behavior_score_heuristic(text)
    if mode == "quick" or not text.strip():
        return scores
    try:
        parsed, model, latency = _llm_behavior_review(
            chapter_num=chapter_num,
            draft=text,
            features_summary=_format_features(scores),
        )
        scores.llm_behaviors = parsed.get("behaviors", {}) or {}
        scores.llm_verdict = parsed.get("verdict", "") or ""
        scores.llm_top_reasons = parsed.get("top_reasons", []) or []
        scores.llm_suggestions = parsed.get("suggestions", []) or []
        scores.llm_model = model
        scores.llm_latency_s = latency
    except LLMError as e:
        log.warning("behavior_score LLM 层失败，降级到纯启发式：%s", e)
    return scores


def detect_bangers(
    text: str, *, top_k: int = 5, chapter_num: int = 0, mode: Mode = "quick",
) -> BangerAnalysis:
    """爆款段落探测。

    - mode=quick: 纯启发式，不打 LLM
    - mode=deep : 启发式 → LLM 层从候选里挑真正的爆款并给理由/建议
    """
    analysis = _detect_bangers_heuristic(text, top_k=top_k)
    if mode == "quick" or not text.strip():
        return analysis
    try:
        parsed, model, latency = _llm_banger_review(
            chapter_num=chapter_num,
            candidate_paragraphs=_format_banger_candidates(analysis.bangers),
            top_k=top_k,
        )
        # 把 LLM 的 reason 回填到匹配的 banger（按 para_idx）
        llm_bangers = parsed.get("bangers", []) or []
        idx_map = {b.para_idx: b for b in analysis.bangers}
        for item in llm_bangers:
            pi = item.get("para_idx")
            if pi in idx_map and item.get("reason"):
                idx_map[pi].reason = str(item["reason"])
        analysis.llm_verdict = parsed.get("verdict", "") or ""
        analysis.llm_advice = parsed.get("advice", "") or ""
        # 覆盖 potential 若 LLM 给出更明确判断
        p = parsed.get("potential")
        if p in ("high", "medium", "low"):
            analysis.potential = f"{analysis.potential}（LLM: {p}）"
        analysis.llm_model = model
        analysis.llm_latency_s = latency
    except LLMError as e:
        log.warning("detect_bangers LLM 层失败，降级到纯启发式：%s", e)
    return analysis


def evaluate_chapter(
    text: str,
    *,
    chapter_num: int = 0,
    title: str = "",
    mode: Mode = "quick",
) -> ReaderReport:
    """完整读者仿真评审。

    参数
    ----
    text        : 章节全文
    chapter_num : 第几章（写日志/prompt 用）
    title       : 章节标题（可选）
    mode        : quick=纯启发式；deep=启发式 + LLM 真人视角复核

    返回 ReaderReport dataclass。用 `.to_dict()` 可转 dict。
    """
    paras = _split_paragraphs(text)
    stats = _basic_stats(text, paras)
    curve = _emotion_curve(paras)
    ascii_line = _emotion_ascii(curve)
    drop_risks = _drop_risk_check(text, paras)
    pacing = _pacing_analysis(paras)
    repetitive = _detect_repetitive(paras)
    verdict = _one_line_verdict(stats, drop_risks, pacing, repetitive)

    behaviors = behavior_score(text, chapter_num=chapter_num, mode=mode)
    bangers = detect_bangers(text, chapter_num=chapter_num, mode=mode)

    return ReaderReport(
        chapter_num=chapter_num,
        title=title or f"第{chapter_num}章",
        mode=mode,
        stats=stats,
        emotion_curve=curve,
        emotion_ascii=ascii_line,
        drop_risks=drop_risks,
        pacing=pacing,
        repetitive=repetitive,
        verdict=verdict,
        behavior_scores=behaviors,
        banger_analysis=bangers,
    )


__all__ = [
    "Mode",
    # 常量（便于测试和外部复用）
    "EMOTION_MAP", "DROP_SIGNALS", "BANGER_KEYWORDS",
    "SUSPENSE_PATTERNS", "BEHAVIOR_WEIGHTS",
    # dataclass
    "BasicStats", "EmotionPoint", "DropRisk", "PacingAnalysis",
    "RepetitiveSpan", "Banger", "BangerAnalysis", "BehaviorScores",
    "ReaderReport",
    # 入口
    "behavior_score", "detect_bangers", "evaluate_chapter",
]
