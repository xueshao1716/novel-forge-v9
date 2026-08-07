#!/usr/bin/env python3
"""novel-forge-v9 watchdog —— 异常即报、常态静默。

设计哲学（来自 webnovel-writer 那篇的启发）：
- 大部分时间什么也不用报
- 只在以下 4 种异常情况才推：
    1. PevExhausted：连续 3 次失败抛异常（最严重）
    2. Radar total < WARN_THRESHOLD：单章质量告警
    3. fail_trace 非空 + 至少 1 个 high severity：结构化失败信号有定位靶子
    4. chapter_card 本章没生成（前置失败）
- 全部没异常 → 输出 [SILENT]（hermes cron 静默约定）

用法：
    手动：python3 scripts/daily_watchdog.py v9-e2e-2026-07-15
    cron：hermes cron prompt 里调用 + 推送给 origin
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
BOOKS = REPO_ROOT / "BOOKS"
DEFAULT_PROJECT = "v9-e2e-2026-07-15"

# 阈值（项目级可在 BOOK/PROJECT.md 覆盖，这里写硬默认值）
WARN_TOTAL = 35           # 单章总分 < 35 才告警
MAX_DAYS_INACTIVE = 7     # 超过 7 天没新章告警
HIGH_FAIL_RATIO = 0.3     # fail_trace 里 high 占比 > 30% 才告警


def _silent() -> str:
    """hermes cron 静默约定。"""
    return "[SILENT]"


def _scan_project(project: str) -> str:
    root = BOOKS / project
    if not root.exists():
        return f"[异常] 项目不存在：{root}"

    chapters_dir = root / "CHAPTERS"
    radar_dir = root / "RUNTIME" / "radar"
    pev_log = root / "RUNTIME" / "pev_log.json"

    alerts: list[str] = []

    # 1) PevExhausted（最近一轮）
    if pev_log.exists():
        try:
            log = json.loads(pev_log.read_text(encoding="utf-8"))
            history = log.get("history", [])
            if history:
                last = history[-1]
                if not last.get("passed") and len(last.get("attempts", [])) >= 3:
                    alerts.append(
                        f"🔴 ch{last['chapter_num']:03d} PEV 耗尽："
                        f"连续 {len(last['attempts'])} 次失败，"
                        f"最后原因：{last.get('failure_reason', '?')[:80]}"
                    )
        except Exception as e:
            alerts.append(f"⚠️ pev_log.json 读失败：{e}")

    # 2) 各章 radar 总分
    if radar_dir.exists():
        for rp in sorted(radar_dir.glob("ch*.json")):
            try:
                r = json.loads(rp.read_text(encoding="utf-8"))
                ch = r.get("chapter_num", "?")
                total = r.get("total", 0)
                if total < WARN_TOTAL:
                    alerts.append(
                        f"🟡 ch{ch:03d} 雷达总分 {total} < {WARN_TOTAL}：{r.get('verdict', '')[:60]}"
                    )

                # 3) 结构化失败信号有 high 维度
                ft = r.get("fail_trace") or []
                highs = [x for x in ft if x.get("severity") == "high"]
                if highs and len(highs) / max(len(ft), 1) > HIGH_FAIL_RATIO:
                    desc = "; ".join(f"{x['where']}:{x['dim']}({x['score']})" for x in highs[:3])
                    alerts.append(f"🟡 ch{ch:03d} 高严重失败：{desc}")
            except Exception as e:
                alerts.append(f"⚠️ {rp.name} 读失败：{e}")

    # 4) 长时间没新章
    if chapters_dir.exists():
        md_files = list(chapters_dir.glob("ch*_v9.md")) + list(chapters_dir.glob("ch*.md"))
        if md_files:
            newest = max(md_files, key=lambda p: p.stat().st_mtime)
            days_idle = (datetime.now(timezone.utc).timestamp() - newest.stat().st_mtime) / 86400
            if days_idle > MAX_DAYS_INACTIVE:
                alerts.append(
                    f"🟡 已 {days_idle:.1f} 天没新章（最新：{newest.name}）"
                )

    # 没有异常 → 静默
    if not alerts:
        return _silent()

    # 报告
    last_ch = max(
        (int(p.stem.split("_")[0][2:]) for p in chapters_dir.glob("ch*_v9.md") if p.stem[:2] == "ch"),
        default=0,
    )
    return (
        f"🚨 novel-forge v9 异常报告 · {project}\n"
        f"最新章节：ch{last_ch:03d} · 当前时间 {datetime.now().strftime('%m-%d %H:%M')}\n"
        f"\n" + "\n".join(alerts) +
        f"\n\n详情：cat {root}/RUNTIME/pev_log.json / {radar_dir}/ch*.json"
    )


if __name__ == "__main__":
    project = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_PROJECT
    print(_scan_project(project))