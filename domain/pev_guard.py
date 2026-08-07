"""domain/pev_guard — PEV（Plan-Execute-Verify）循环的强制终止条件。

来自 Harness Engineering 02 节："终止条件必须是一等公民"。
设计要点：
- 默认上限 3 次连续失败 → 抛 PevExhausted
- 失败判定来自两个来源：
    1. 章节结构校验 (validators.validate_chapter_structure)
    2. radar 评分（单维 ≤4 或总分 < PASS_THRESHOLD）
- 历史记录写 BOOK/RUNTIME/pev_log.json，给日报/失败分析用

用法（CLI 层）::

    from domain.pev_guard import PevGuard
    guard = PevGuard(project_root, chapter_num=ch, max_attempts=3)
    while guard.attempts_left:
        try:
            draft = write_chapter_v9(...)
            report = validate_chapter_structure(draft, target_words=3000)
            score = score_chapter(chapter_num=ch, draft_content=draft)
            guard.record(draft, report, score)
            if guard.passed:
                break
        except PevExhausted as e:
            # 上报人工 / 切更深的模型
            raise
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


# 通过阈值：总分 / 满分（v9 七维，每维 10 分 = 70 满分）
PASS_THRESHOLD = 42  # 60% 合格线（可项目级覆盖）
# 雷达硬 fail 数上限（单章雷达里 ≤4 分维度数）—— 防某章刷到 7 维全 4 分
MAX_HARD_FAILS = 3


@dataclass
class AttemptRecord:
    """单次 PEV 尝试的结构化记录。"""
    attempt: int
    timestamp: float
    validation_ok: bool
    validation_codes: list[str]
    radar_total: int
    radar_hard_fails: int           # 单维 ≤4 的维度数
    fail_trace_summary: str         # 一句话总结主要问题
    model: str = ""
    latency_s: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PevState:
    """整个 PEV 循环的状态。"""
    chapter_num: int
    max_attempts: int
    attempts: list[AttemptRecord] = field(default_factory=list)
    passed: bool = False
    final_draft_path: str | None = None
    failure_reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


class PevExhausted(Exception):
    """PEV 循环耗尽：连续 max_attempts 次未通过，触发人工/HITL。"""
    def __init__(self, state: PevState):
        self.state = state
        super().__init__(
            f"PEV 终止 ch{state.chapter_num}：连续 {len(state.attempts)} 次未通过 "
            f"(最后原因：{state.failure_reason or '-'})"
        )


class PevGuard:
    """单章节 PEV 循环的看门狗。

    用法：
        guard = PevGuard(project_root, chapter_num=ch, max_attempts=3)
        draft = write_chapter_v9(...)
        guard.record(draft=draft, validation=val_report, score=radar_score,
                     model=..., latency_s=...)
        if not guard.passed and guard.attempts_left == 0:
            raise PevExhausted(guard.state)
    """
    def __init__(
        self,
        project_root: Path | str,
        chapter_num: int,
        max_attempts: int = 3,
        pass_threshold: int = PASS_THRESHOLD,
    ):
        self.root = Path(project_root)
        self.state = PevState(
            chapter_num=chapter_num,
            max_attempts=max_attempts,
        )
        self.pass_threshold = pass_threshold
        self._latest_draft_path: str | None = None

    @property
    def attempts_left(self) -> int:
        return max(0, self.state.max_attempts - len(self.state.attempts))

    @property
    def passed(self) -> bool:
        return self.state.passed

    def _build_fail_summary(self, validation, score) -> tuple[str, int]:
        """构造一句话失败总结 + 雷达硬 fail 数。"""
        hard_fails = sum(1 for v in score.scores.values() if v <= 4)
        msg_parts = []
        if not validation.ok and validation.codes:
            msg_parts.append(f"结构:{','.join(validation.codes[:2])}")
        for ft in (score.fail_trace or [])[:2]:
            if ft.get("severity") == "high":
                msg_parts.append(f"{ft['where']}:{ft['dim']}")
        if not msg_parts:
            msg_parts.append(f"总分{score.total}/{self.pass_threshold}")
        return " | ".join(msg_parts), hard_fails

    def record(
        self,
        *,
        draft: str,
        validation,           # ValidationReport
        score,                # RadarScore
        model: str = "",
        latency_s: float = 0.0,
        draft_path: Path | str | None = None,
    ) -> AttemptRecord:
        """记录一次尝试并更新状态。"""
        attempt_no = len(self.state.attempts) + 1
        summary, hard_fails = self._build_fail_summary(validation, score)
        rec = AttemptRecord(
            attempt=attempt_no,
            timestamp=time.time(),
            validation_ok=validation.ok,
            validation_codes=list(validation.codes or []),
            radar_total=score.total,
            radar_hard_fails=hard_fails,
            fail_trace_summary=summary,
            model=model or score.model,
            latency_s=latency_s or score.latency_s,
        )
        self.state.attempts.append(rec)

        # 通过判定（PEV 02 节铁律）
        # 必须两条都过：结构 OK + 雷达总分过线 + 雷达硬 fail 不超限
        validation_pass = validation.ok
        score_pass = (
            score.total >= self.pass_threshold
            and hard_fails <= MAX_HARD_FAILS
        )
        if validation_pass and score_pass:
            self.state.passed = True
            if draft_path:
                self._latest_draft_path = str(draft_path)
                self.state.final_draft_path = str(draft_path)
        else:
            reasons = []
            if not validation_pass:
                reasons.append(f"结构校验:{','.join(validation.codes[:3])}")
            if not score_pass:
                reasons.append(
                    f"雷达 total={score.total}/{self.pass_threshold} "
                    f"hard_fails={hard_fails}/{MAX_HARD_FAILS}"
                )
            self.state.failure_reason = "; ".join(reasons)

        self._persist_log()
        return rec

    def enforce_or_raise(self) -> None:
        """如果 attempts 用尽且未通过，抛 PevExhausted。"""
        if self.state.passed:
            return
        if self.attempts_left == 0:
            self._persist_log()
            raise PevExhausted(self.state)

    def _persist_log(self) -> None:
        log_dir = self.root / "RUNTIME"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "pev_log.json"
        history: list[dict] = []
        if log_path.exists():
            try:
                d = json.loads(log_path.read_text(encoding="utf-8"))
                history = d.get("history", [])
            except Exception:
                history = []
        # 同章覆盖（防止长跑膨胀）
        history = [h for h in history if h.get("chapter_num") != self.state.chapter_num]
        history.append(self.state.to_dict())
        # 只保留最近 50 章的 PEV 记录
        history = history[-50:]
        log_path.write_text(
            json.dumps({"updated_at": time.time(), "history": history},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


__all__ = [
    "PevGuard",
    "PevState",
    "AttemptRecord",
    "PevExhausted",
    "PASS_THRESHOLD",
    "MAX_HARD_FAILS",
]