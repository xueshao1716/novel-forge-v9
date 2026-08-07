"""domain/timeline — 时间线一致性检验（纯规则 + LLM 兜底）。

工作流::

    TRUTH/timeline.md + RUNTIME/observations/ch*_facts.json (time_markers)
        ↓ (纯规则解析: 时间字串 → ordinal, 事件链)
    events + inconsistencies + time_span
        ↓ (可选) 规则拿不准时回调 LLM (role=timeline)
        ↓
    TimelineReport
        ↓
    RUNTIME/timeline/upto_ch{N:03d}.json

对外契约::

    from domain.timeline import check_timeline, TimelineReport
    report = check_timeline(project, up_to_chapter=5)

domain 层零 openai/httpx/requests import；LLM 只在明确的兜底路径上走 infra.llm。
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
class TimelineEvent:
    """时间线上的一个事件。ordinal 越大表示越晚。"""
    chapter: int
    label: str
    ordinal: float | None  # None 表示无法解析
    description: str = ""
    source: str = ""  # "facts.time_markers" / "truth.timeline"


@dataclass
class Inconsistency:
    chapter: int
    description: str
    severity: str  # "low" | "mid" | "high"
    evidence: list[str] = field(default_factory=list)


@dataclass
class TimelineReport:
    up_to_chapter: int
    events: list[TimelineEvent] = field(default_factory=list)
    inconsistencies: list[Inconsistency] = field(default_factory=list)
    time_span: str = ""  # 人读友好的时间跨度描述
    model: str = ""  # 若走了 LLM 兜底，记模型名，否则空
    latency_s: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d

    def summary(self) -> str:
        by_sev: dict[str, int] = {"low": 0, "mid": 0, "high": 0}
        for i in self.inconsistencies:
            by_sev[i.severity] = by_sev.get(i.severity, 0) + 1
        return (
            f"[upto ch{self.up_to_chapter}] 事件 {len(self.events)} · "
            f"矛盾 {len(self.inconsistencies)}"
            f"（high={by_sev.get('high', 0)}/mid={by_sev.get('mid', 0)}/low={by_sev.get('low', 0)}）"
            f" · 时间跨度: {self.time_span or '未知'}"
        )

    def high_severity(self) -> list[Inconsistency]:
        return [i for i in self.inconsistencies if i.severity == "high"]


# ---------------------------------------------------------------------------
# 时间字串解析 —— 把中文时间 label 转成一个可比较的 ordinal
# ---------------------------------------------------------------------------
_CN_NUM: dict[str, int] = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}


def _cn_num(s: str) -> int | None:
    """把简单中文数字（≤ 99）转 int。拿不准返回 None。"""
    s = s.strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if "十" in s:
        # "十" -> 10, "二十" -> 20, "二十三" -> 23, "十三" -> 13
        if s == "十":
            return 10
        parts = s.split("十", 1)
        tens_str, ones_str = parts[0], parts[1]
        tens = _CN_NUM.get(tens_str, 1) if tens_str else 1
        ones = _CN_NUM.get(ones_str, 0) if ones_str else 0
        return tens * 10 + ones
    if len(s) == 1 and s in _CN_NUM:
        return _CN_NUM[s]
    # 多位纯中文数字：逐字累加（简化）
    total = 0
    for ch in s:
        if ch not in _CN_NUM:
            return None
        total = total * 10 + _CN_NUM[ch]
    return total


# 关键正则
_RE_ABS_DATE = re.compile(r"(\d{4})[年\-/](\d{1,2})[月\-/](\d{1,2})")
_RE_MD = re.compile(r"(\d{1,2})月(\d{1,2})日?")
_RE_HM_DIGIT = re.compile(r"(\d{1,2})[:：点时](\d{1,2})?")
_RE_HM_CN = re.compile(
    r"(凌晨|清晨|早上|上午|中午|下午|傍晚|晚上|深夜|午夜)?"
    r"([零一二两三四五六七八九十百]{1,4}|\d{1,2})[点时]"
    r"([零一二两三四五六七八九十百]{1,4}|\d{1,2})?[分]?"
)
_RE_DAY_OFFSET = re.compile(
    r"(前天|昨天|今天|今日|今晨|明天|明日|明晨|后天|大后天)"
)
_RE_N_DAYS = re.compile(
    r"([零一二两三四五六七八九十百]{1,4}|\d{1,4})\s*(?:天|日)"
    r"(?:\s*[后之])?"
)
_RE_N_DAYS_AGO = re.compile(
    r"([零一二两三四五六七八九十百]{1,4}|\d{1,4})\s*(?:天|日)前"
)


_DAY_OFFSET_MAP = {
    "前天": -2, "昨天": -1, "今天": 0, "今日": 0, "今晨": 0,
    "明天": 1, "明日": 1, "明晨": 1, "后天": 2, "大后天": 3,
}

# 时段大致对应的小时（无小时具体数字时）
_PERIOD_HOUR = {
    "凌晨": 3, "清晨": 6, "早上": 8, "上午": 10, "中午": 12,
    "下午": 15, "傍晚": 18, "晚上": 20, "深夜": 23, "午夜": 0,
}


def parse_time_label(label: str, chapter_ordinal: float = 0.0) -> float | None:
    """把一个 label 解析成 ordinal（单位：小时，浮点）。

    - 能解析到绝对日期：ordinal = 年月日 * 24 + 小时（远大于章节相对偏移）
    - 只解析到时段/相对日：ordinal = chapter_ordinal + 相对偏移（小时）
    - 完全解析不出：返回 None

    这个 ordinal **不追求绝对准确**，只保证同一次 check 内可比较大小 → 检测出"回退/穿越"。
    """
    if not label:
        return None
    text = label.strip()

    # 1) 绝对日期 YYYY-MM-DD
    m = _RE_ABS_DATE.search(text)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        # 简化：把日期近似成"距 2000-1-1 多少小时"
        base = ((y - 2000) * 365 + mo * 31 + d) * 24
        # 附带小时
        hh, mm = _extract_hour_min(text)
        return float(base + hh + mm / 60.0)

    # 2) 只有月日
    m = _RE_MD.search(text)
    if m:
        mo, d = int(m.group(1)), int(m.group(2))
        base = (mo * 31 + d) * 24
        hh, mm = _extract_hour_min(text)
        return float(base + hh + mm / 60.0)

    # 3) 相对日 + 小时（"昨天凌晨两点"）
    off_days: float | None = None
    m = _RE_DAY_OFFSET.search(text)
    if m:
        off_days = float(_DAY_OFFSET_MAP.get(m.group(1), 0))
    else:
        m = _RE_N_DAYS_AGO.search(text)
        if m:
            n = _cn_num(m.group(1))
            if n is not None:
                off_days = -float(n)
        else:
            m = _RE_N_DAYS.search(text)
            if m:
                # "三天后" / "三天"（无"前"）
                n = _cn_num(m.group(1))
                if n is not None:
                    # 后缀有"后"就正，无就当"n 天后"
                    off_days = float(n) if ("后" in text or "之后" in text) else float(n)

    hh, mm = _extract_hour_min(text)
    if off_days is not None:
        return chapter_ordinal + off_days * 24 + hh + mm / 60.0

    # 4) 只有小时（"凌晨两点四十七分"）
    if _RE_HM_DIGIT.search(text) or _RE_HM_CN.search(text) or any(
        p in text for p in _PERIOD_HOUR
    ):
        return chapter_ordinal + hh + mm / 60.0

    return None


def _extract_hour_min(text: str) -> tuple[float, float]:
    """从 label 里抠出 (hour, minute)。找不到就 (0, 0)。"""
    # 时段先垫底
    period_h: float = 0.0
    for k, v in _PERIOD_HOUR.items():
        if k in text:
            period_h = float(v)
            break

    # 阿拉伯数字时钟 "02:47" / "2点47"
    m = _RE_HM_DIGIT.search(text)
    if m:
        hh = int(m.group(1))
        mm = int(m.group(2)) if m.group(2) else 0
        return float(hh), float(mm)

    # 中文数字 "两点四十七分"
    m = _RE_HM_CN.search(text)
    if m:
        _period, hh_s, mm_s = m.group(1), m.group(2), m.group(3)
        hh = _cn_num(hh_s)
        mm = _cn_num(mm_s) if mm_s else 0
        if hh is None:
            hh = 0
        if mm is None:
            mm = 0
        # 下午/晚上/深夜等：hh<12 时 + 12
        if _period and _period in ("下午", "傍晚", "晚上", "深夜") and hh < 12:
            hh += 12
        elif _period and _period == "午夜":
            hh = 0
        return float(hh), float(mm)

    return period_h, 0.0


# ---------------------------------------------------------------------------
# 从 facts 和 TRUTH/timeline.md 收集事件
# ---------------------------------------------------------------------------
_TRUTH_TIMELINE_LINE_RE = re.compile(r"^\s*[-*]\s*(.+)$")
_TRUTH_CHAPTER_HEADER_RE = re.compile(r"^\s*##\s*Chapter\s+(\d+)", re.IGNORECASE)


def _collect_from_truth(project_root: Path, up_to: int) -> list[TimelineEvent]:
    p = project_root / "TRUTH" / "timeline.md"
    if not p.exists():
        return []
    events: list[TimelineEvent] = []
    current_chapter = 0
    for line in p.read_text(encoding="utf-8").splitlines():
        m = _TRUTH_CHAPTER_HEADER_RE.match(line)
        if m:
            current_chapter = int(m.group(1))
            continue
        m = _TRUTH_TIMELINE_LINE_RE.match(line)
        if not m or current_chapter == 0 or current_chapter > up_to:
            continue
        text = m.group(1).strip()
        if not text:
            continue
        events.append(TimelineEvent(
            chapter=current_chapter,
            label=text,
            ordinal=parse_time_label(text, chapter_ordinal=current_chapter * 24.0),
            description=text,
            source="truth.timeline",
        ))
    return events


def _collect_from_facts(project_root: Path, up_to: int) -> list[TimelineEvent]:
    obs_dir = project_root / "RUNTIME" / "observations"
    if not obs_dir.exists():
        return []
    events: list[TimelineEvent] = []
    for n in range(1, up_to + 1):
        p = obs_dir / f"ch{n:03d}_facts.json"
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        for tm in data.get("time_markers", []) or []:
            if not isinstance(tm, dict):
                continue
            label = str(tm.get("label") or "").strip()
            ctx = str(tm.get("context") or "").strip()
            if not label:
                continue
            events.append(TimelineEvent(
                chapter=n,
                label=label,
                ordinal=parse_time_label(label, chapter_ordinal=n * 24.0),
                description=ctx or label,
                source="facts.time_markers",
            ))
    return events


# ---------------------------------------------------------------------------
# 规则检测
# ---------------------------------------------------------------------------
_DEATH_WORDS = ("死了", "死亡", "身亡", "被杀", "遇害", "毙命", "咽气", "殒命")
_RESURRECT_WORDS = ("出现", "现身", "登场", "露面", "走进", "走来", "站在", "笑了", "说道")


def _detect_backwards_time(events: list[TimelineEvent]) -> list[Inconsistency]:
    """检测同一章内 label 顺序回退（前一条 ordinal > 后一条 ordinal）。"""
    out: list[Inconsistency] = []
    by_ch: dict[int, list[TimelineEvent]] = {}
    for e in events:
        if e.ordinal is not None:
            by_ch.setdefault(e.chapter, []).append(e)
    for ch, evs in by_ch.items():
        # 保留 facts 抽出的原始顺序（源文档顺序），检测是否单调
        prev: TimelineEvent | None = None
        for e in evs:
            if prev is not None and e.ordinal is not None and prev.ordinal is not None:
                # 只当回退幅度 > 15 分钟才报，避免噪声
                if e.ordinal + 0.25 < prev.ordinal:
                    out.append(Inconsistency(
                        chapter=ch,
                        description=(
                            f"第 {ch} 章时间回退：先出现 '{prev.label}'，"
                            f"随后又出现更早的 '{e.label}'"
                        ),
                        severity="mid",
                        evidence=[prev.label, e.label],
                    ))
            prev = e
    return out


# 回忆/闪回锚点关键字——命中这些的 label 不参与跨章回退检测
_FLASHBACK_HINTS = ("回忆", "往事", "以前", "之前", "昔日", "曾经", "闪回", "多年前", "那一年", "小时候", "童年", "旧照", "旧信", "旧日记")


def _is_flashback_label(label: str) -> bool:
    return any(hint in label for hint in _FLASHBACK_HINTS)


def _detect_cross_chapter_backwards(events: list[TimelineEvent]) -> list[Inconsistency]:
    """章号递增但时间显著回退（例如第 4 章比第 2 章还早，且差 > 12h）。

    只报绝对日期锚点的回退（避免相对时段的噪声）。
    **回忆/闪回锚点**（label 含"回忆/往事/以前/闪回"等关键字）跳过检测——
    这些是叙事插入的时间穿透，不是章节主时间线回退。
    """
    out: list[Inconsistency] = []
    # 只取绝对日期锚点，且排除回忆锚点
    absolute = [
        e for e in events
        if e.ordinal is not None and e.ordinal > 8760 and not _is_flashback_label(e.label)
    ]
    absolute.sort(key=lambda e: e.chapter)
    prev: TimelineEvent | None = None
    for e in absolute:
        if prev is not None and prev.chapter < e.chapter:
            if e.ordinal + 12.0 < prev.ordinal:
                out.append(Inconsistency(
                    chapter=e.chapter,
                    description=(
                        f"跨章时间回退：第 {prev.chapter} 章 '{prev.label}' 之后，"
                        f"第 {e.chapter} 章却回到了 '{e.label}'"
                    ),
                    severity="high",
                    evidence=[f"ch{prev.chapter}:{prev.label}", f"ch{e.chapter}:{e.label}"],
                ))
        prev = e
    return out


def _detect_resurrection(project_root: Path, up_to: int) -> list[Inconsistency]:
    """"昨天死的人今天又出现" 类冲突。

    从 observer facts 里扫：一个 character.name 曾在某章 hint/description 里被标记为死亡，
    却在后续章出现在 new_characters/hooks/... 里。
    """
    obs_dir = project_root / "RUNTIME" / "observations"
    if not obs_dir.exists():
        return []
    dead_at: dict[str, int] = {}  # name -> chapter of death
    per_ch_names: dict[int, set[str]] = {}
    for n in range(1, up_to + 1):
        p = obs_dir / f"ch{n:03d}_facts.json"
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        names_this_ch: set[str] = set()
        # 标死
        for c in data.get("new_characters", []) or []:
            if not isinstance(c, dict):
                continue
            name = str(c.get("name") or "").strip()
            hint = str(c.get("hint") or "")
            if name:
                names_this_ch.add(name)
                if any(w in hint for w in _DEATH_WORDS):
                    dead_at.setdefault(name, n)
        # hooks 里也扫死亡描述
        for h in data.get("hooks_planted", []) or []:
            if not isinstance(h, dict):
                continue
            desc = str(h.get("description") or "")
            for name in list(dead_at.keys()) + [
                str(c.get("name") or "").strip()
                for c in (data.get("new_characters") or [])
                if isinstance(c, dict)
            ]:
                if name and name in desc and any(w in desc for w in _DEATH_WORDS):
                    dead_at.setdefault(name, n)
        per_ch_names[n] = names_this_ch

    out: list[Inconsistency] = []
    for name, dead_ch in dead_at.items():
        for later_ch in range(dead_ch + 1, up_to + 1):
            if name in per_ch_names.get(later_ch, set()):
                out.append(Inconsistency(
                    chapter=later_ch,
                    description=(
                        f"角色 '{name}' 在第 {dead_ch} 章已被标记死亡，"
                        f"却在第 {later_ch} 章再次登场"
                    ),
                    severity="high",
                    evidence=[f"ch{dead_ch}:dead", f"ch{later_ch}:appears"],
                ))
                break  # 一个角色报一次就够
    return out


def _compute_time_span(events: list[TimelineEvent]) -> str:
    resolved = [e for e in events if e.ordinal is not None]
    if not resolved:
        return "未知（无可解析时间锚点）"
    lo = min(resolved, key=lambda e: e.ordinal)
    hi = max(resolved, key=lambda e: e.ordinal)
    if lo.label == hi.label:
        return f"仅一处时间锚点：{lo.label}（ch{lo.chapter}）"
    diff_h = (hi.ordinal or 0) - (lo.ordinal or 0)
    days = diff_h / 24.0
    if days >= 30:
        span = f"约 {days / 30:.1f} 个月"
    elif days >= 1:
        span = f"约 {days:.1f} 天"
    else:
        span = f"约 {diff_h:.1f} 小时"
    return (
        f"从 '{lo.label}' (ch{lo.chapter}) 到 '{hi.label}' (ch{hi.chapter})，跨度 {span}"
    )


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def check_timeline(
    project: str | Path,
    up_to_chapter: int,
    *,
    llm_fallback: bool = False,
    force: bool = False,
) -> TimelineReport:
    """校验前 up_to_chapter 章的时间线。

    参数:
        project: 项目名/路径
        up_to_chapter: 截止章节号（含）
        llm_fallback: 规则拿不准时是否请 LLM 补一刀（role=timeline）
        force: True → 忽略磁盘缓存
    """
    root = _resolve_project_root(project)

    if not force:
        cached = load_timeline(root, up_to_chapter)
        if cached is not None:
            return cached

    truth_events = _collect_from_truth(root, up_to_chapter)
    facts_events = _collect_from_facts(root, up_to_chapter)
    events = truth_events + facts_events

    incs: list[Inconsistency] = []
    incs.extend(_detect_backwards_time(events))
    incs.extend(_detect_cross_chapter_backwards(events))
    incs.extend(_detect_resurrection(root, up_to_chapter))

    unresolved_ratio = _unresolved_ratio(events)
    time_span = _compute_time_span(events)

    report = TimelineReport(
        up_to_chapter=up_to_chapter,
        events=events,
        inconsistencies=incs,
        time_span=time_span,
    )

    # 规则拿不准 → LLM 兜底
    if llm_fallback and unresolved_ratio > 0.5 and events:
        _llm_augment(report, events)

    save_timeline(root, report)
    return report


def _unresolved_ratio(events: list[TimelineEvent]) -> float:
    if not events:
        return 1.0
    unresolved = sum(1 for e in events if e.ordinal is None)
    return unresolved / len(events)


def _llm_augment(report: TimelineReport, events: list[TimelineEvent]) -> None:
    """规则解析率太低时，请 LLM 从"这几条 label + 章号"里判定时间跨度和明显矛盾。"""
    try:
        tmpl = load_prompt("timeline/adjudicate")
    except FileNotFoundError:
        log.info("timeline 兜底 prompt 未提供，跳过 LLM 增强")
        return
    ev_lines = "\n".join(
        f"- ch{e.chapter} · {e.label}"
        + (f"（{e.description}）" if e.description and e.description != e.label else "")
        for e in events[:60]
    )
    prompt = tmpl.render(up_to_chapter=report.up_to_chapter, events=ev_lines)
    try:
        client = get_client()
        resp = client.complete_full(
            prompt=prompt, role="timeline",
            system="你是时间线校验员，只输出 JSON，不解释。",
        )
    except LLMError as e:
        log.warning("timeline LLM 兜底失败: %s", e)
        return
    raw = resp.get("content", "")
    try:
        s = raw.strip()
        if s.startswith("```"):
            lines = s.splitlines()[1:]
            if lines and lines[-1].startswith("```"):
                lines = lines[:-1]
            s = "\n".join(lines)
        l, r = s.find("{"), s.rfind("}")
        if l < 0 or r < l:
            return
        data = json.loads(s[l : r + 1])
    except (ValueError, json.JSONDecodeError):
        return
    # 只补充：time_span（如果规则没算出来）+ 额外 inconsistencies（severity=mid）
    if not report.time_span or report.time_span.startswith("未知"):
        span = str(data.get("time_span") or "").strip()
        if span:
            report.time_span = span
    for it in data.get("inconsistencies", []) or []:
        if not isinstance(it, dict):
            continue
        desc = str(it.get("description") or "").strip()
        if not desc:
            continue
        report.inconsistencies.append(Inconsistency(
            chapter=int(it.get("chapter") or 0),
            description=desc,
            severity=str(it.get("severity") or "mid").lower(),
            evidence=[str(x) for x in (it.get("evidence") or []) if x],
        ))
    report.model = resp.get("model", "")
    report.latency_s = resp.get("latency_s", 0.0)


# ---------------------------------------------------------------------------
# 项目/落盘
# ---------------------------------------------------------------------------
def _resolve_project_root(project: str | Path) -> Path:
    if isinstance(project, Path):
        return project
    try:
        from infra import storage
        return storage.project_path(str(project))
    except Exception:
        return Path(project)


def timeline_path(project_root: Path, up_to_chapter: int) -> Path:
    return project_root / "RUNTIME" / "timeline" / f"upto_ch{up_to_chapter:03d}.json"


def save_timeline(project_root: Path, report: TimelineReport) -> Path:
    from infra import storage
    p = timeline_path(project_root, report.up_to_chapter)
    storage.write_json(p, report.to_dict())
    return p


def load_timeline(project_root: Path, up_to_chapter: int) -> TimelineReport | None:
    from infra import storage
    data = storage.read_json(timeline_path(project_root, up_to_chapter), default=None)
    if not data:
        return None
    events = [
        TimelineEvent(
            chapter=int(e.get("chapter") or 0),
            label=str(e.get("label") or ""),
            ordinal=(float(e["ordinal"]) if e.get("ordinal") is not None else None),
            description=str(e.get("description") or ""),
            source=str(e.get("source") or ""),
        )
        for e in (data.get("events") or [])
        if isinstance(e, dict)
    ]
    incs = [
        Inconsistency(
            chapter=int(i.get("chapter") or 0),
            description=str(i.get("description") or ""),
            severity=str(i.get("severity") or "mid"),
            evidence=[str(x) for x in (i.get("evidence") or []) if x],
        )
        for i in (data.get("inconsistencies") or [])
        if isinstance(i, dict)
    ]
    return TimelineReport(
        up_to_chapter=int(data.get("up_to_chapter") or up_to_chapter),
        events=events,
        inconsistencies=incs,
        time_span=str(data.get("time_span") or ""),
        model=str(data.get("model") or ""),
        latency_s=float(data.get("latency_s") or 0.0),
    )


__all__ = [
    "TimelineEvent",
    "Inconsistency",
    "TimelineReport",
    "check_timeline",
    "save_timeline",
    "load_timeline",
    "timeline_path",
    "parse_time_label",
]
