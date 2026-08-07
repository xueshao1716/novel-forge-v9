"""domain_v9/pipeline_v9.py — v9 全链路端到端集成层。

v8 全部原生能力 + v9 四子系统 一站式串联，无 sys.path 侧挂，无 v3_adapter。

对外 API：
    prep_chapter_v9(project, ch, ...)        —— 前置：intent/context/card/character-drive/summary
    write_chapter_v9(project, ch, intent, ...)  —— editorial 7 角色写章 + soul 上下文
    finalize_chapter_v9(project, ch, ...)    —— 后置：observe/anti-detect/panel/layer-evolve
    audit_chapter_v9(project, ch, ...)       —— rule + llm audit + metacog 失衡+FixHint
    run_full_pipeline_v9(project, ch, ...)   —— 一条命令跑全链路

不依赖 CLI 层。
"""
from __future__ import annotations

import json
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from infra import storage
from infra.logging import get_logger

from .editorial import run_editorial
from .metacog import audit_to_metacog_report
from .soul import render_soul_context

logger = get_logger(__name__)

__all__ = [
    "prep_chapter_v9",
    "write_chapter_v9",
    "audit_chapter_v9",
    "finalize_chapter_v9",
    "run_full_pipeline_v9",
]


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _project_root(project: str | Path) -> Path:
    p = Path(project)
    if p.is_absolute() or (p.exists() and (p / "TRUTH").exists()):
        return p
    return storage.project_path(str(project))


def _serialize(obj: Any) -> Any:
    if is_dataclass(obj) and not isinstance(obj, type):
        return asdict(obj)
    if hasattr(obj, "to_dict"):
        return obj.to_dict()
    return obj


def _load_briefing(root: Path) -> dict[str, Any]:
    for name in ("briefing.json", "TRUTH/briefing.json"):
        p = root / name
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
    return {}


def _world_rules_text(root: Path) -> str:
    """从 briefing.json 抠 world_rules 列表，格式化成 editorial/audit 可直接注入的文本块。

    - 没 world_rules 字段返回空串（老项目静默兜住）。
    - 有则按 1-N 编号排版 + 附 world_rules_note（如有）。
    - 输出上限 2500 字，防止 prompt 爆。
    """
    briefing = _load_briefing(root)
    rules = briefing.get("world_rules") or []
    if not rules:
        return ""
    lines = [f"{i+1}. {r}" for i, r in enumerate(rules) if isinstance(r, str) and r.strip()]
    if not lines:
        return ""
    text = "\n".join(lines)
    note = briefing.get("world_rules_note")
    if isinstance(note, str) and note.strip():
        text = f"{text}\n\n> {note.strip()}"
    if len(text) > 2500:
        text = text[:2500] + "\n...(truncated)"
    return text


# ---------------------------------------------------------------------------
# soul 上下文组装
# ---------------------------------------------------------------------------
def build_soul_context(
    project: str | Path,
    char_names: list[str],
    depth: str = "standard",
) -> str:
    """给 editorial 注入的角色灵魂 snippet 集合。空/缺失静默兜住。"""
    if not char_names:
        return ""
    root = _project_root(project)
    return render_soul_context(root, char_names, depth=depth)


# ---------------------------------------------------------------------------
# 前置：intent / context / card / character-drive / summary
# ---------------------------------------------------------------------------
def prep_chapter_v9(
    project: str | Path,
    chapter_num: int,
    *,
    active_chars: list[str] | None = None,
    target_words: int = 3000,
    skip_summary: bool = False,
    skip_character_drive: bool = False,
) -> dict[str, Any]:
    """全套章前准备。返回各步骤产物路径。"""
    from domain.intent import compile_intent
    from domain.context import compile_context
    from domain.chapter_card import generate_card
    from domain.character_drive import run_character_drive
    from domain.summary import summarize_chapters, save_summary
    from domain.layer import read_layer_state

    root = _project_root(project)
    briefing = _load_briefing(root)
    layer_state = read_layer_state(root)

    out: dict[str, Any] = {"chapter_num": chapter_num, "steps": []}

    # 1) intent
    intent = compile_intent(
        project=root,
        chapter_num=chapter_num,
        layer_state=layer_state,
        briefing=briefing or None,
    )
    out["intent_focus"] = getattr(intent, "focus", "")
    out["steps"].append("intent")
    logger.info("prep ch%03d intent 完成 focus=%r", chapter_num, out["intent_focus"][:60])

    # 2) context
    ctx = compile_context(project=root, chapter_num=chapter_num, intent=intent)
    out["steps"].append("context")

    # 3) card
    card = generate_card(
        project=root, chapter_num=chapter_num,
        intent=intent, context=ctx, target_wc=target_words,
    )
    out["steps"].append("card")

    # 4) character-drive（可选）
    if not skip_character_drive:
        try:
            decisions = run_character_drive(
                project=root, chapter_num=chapter_num,
                active_chars=active_chars,
            )
            out["character_drive_chars"] = [
                getattr(d, "name", str(d))
                for d in getattr(decisions, "decisions", []) or []
            ]
            out["steps"].append("character-drive")
        except Exception as e:
            logger.warning("character-drive ch%03d 失败：%s", chapter_num, e)

    # 5) 前文滚动摘要（写第 N 章 → summarize 到 N-1）
    if not skip_summary and chapter_num > 1:
        try:
            summary = summarize_chapters(project=root, up_to_chapter=chapter_num - 1)
            save_summary(root, summary)
            out["steps"].append("summary")
        except Exception as e:
            logger.warning("summary upto ch%03d 失败：%s", chapter_num - 1, e)

    out["intent"] = intent
    out["context"] = ctx
    out["card"] = card
    return out


def _intent_to_text(intent: Any) -> str:
    """把 ChapterIntent 转成塞给 editorial 的意图文本。"""
    if not intent:
        return ""
    if isinstance(intent, str):
        return intent
    if is_dataclass(intent) and not isinstance(intent, type):
        d = asdict(intent)
    elif hasattr(intent, "__dict__"):
        d = {k: v for k, v in intent.__dict__.items() if not k.startswith("_")}
    else:
        return str(intent)
    lines = []
    for k in ("focus", "tone", "target_wc", "hooks_to_plant", "hooks_to_resolve",
              "growth_target", "conflict", "climax"):
        v = d.get(k)
        if v:
            lines.append(f"- {k}: {v}")
    return "\n".join(lines) or json.dumps(d, ensure_ascii=False)


def _prev_summary_text(root: Path, chapter_num: int) -> str:
    """读上一章的 scroll summary，不存在返回空。"""
    if chapter_num <= 1:
        return ""
    p = root / "RUNTIME" / "summaries" / f"upto_ch{chapter_num - 1:03d}.json"
    if not p.exists():
        return ""
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        parts = []
        for k in ("scroll", "recent_bullets", "key_facts"):
            v = d.get(k)
            if v:
                parts.append(f"【{k}】" + (v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)))
        return "\n".join(parts)
    except Exception:
        return ""


def _characters_ctx_text(root: Path, chapter_num: int) -> str:
    """读本章 character-drive 决策快照做 editorial 的 characters_ctx。"""
    p = root / "RUNTIME" / "decisions" / f"ch{chapter_num:03d}.json"
    if not p.exists():
        return ""
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        parts = []
        for dec in d.get("decisions", []):
            name = dec.get("name", "?")
            intent = dec.get("intent", "")
            emotion = dec.get("emotion", "")
            parts.append(f"- {name}｜意图：{intent}｜情绪：{emotion}")
        return "\n".join(parts)
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# 主 flow：写章
# ---------------------------------------------------------------------------
def write_chapter_v9(
    project: str | Path,
    chapter_num: int,
    chapter_intent: str,
    *,
    target_words: int = 3000,
    preset: str = "standard",
    prev_summary: str = "",
    characters_ctx: str = "",
    soul_char_names: list[str] | None = None,
    soul_depth: str = "standard",
) -> dict[str, Any]:
    """v9 编辑部写章。返回 {final_path, trace_path, chapter_num, mode, word_count}。"""
    root = _project_root(project)

    # 1) soul 上下文
    soul_context = build_soul_context(root, soul_char_names or [], depth=soul_depth)

    # 1.5) world_rules —— briefing.json 里的世界观硬约束（金手指机制/世界铁律）
    #      每章都强注入，优先级高于骨架（骨架错的应由校验器报回来改）
    world_rules = _world_rules_text(root)

    # 2) 抽当章骨架 —— 作为编辑部所有角色的最高硬约束
    chapter_skeleton = ""
    try:
        from infra.plot_reader import read_chapter_skeleton_from_project
        chapter_skeleton = read_chapter_skeleton_from_project(root, chapter_num) or ""
    except Exception:
        chapter_skeleton = ""

    # 3) 跑编辑部
    result = run_editorial(
        chapter_num=chapter_num,
        chapter_intent=chapter_intent,
        target_words=target_words,
        preset=preset,
        context_dict={
            "prev_summary": prev_summary,
            "characters_ctx": characters_ctx,
            "soul_context": soul_context,
            "chapter_skeleton": chapter_skeleton,
            "world_rules": world_rules,
        },
    )

    # 3) 落盘：CHAPTERS/ch{N:03d}_v9.md
    chapters_dir = root / "CHAPTERS"
    chapters_dir.mkdir(parents=True, exist_ok=True)
    final_path = chapters_dir / f"ch{chapter_num:03d}_v9.md"
    final_path.write_text(result.final_content or "", encoding="utf-8")

    # 4) trace + per-role 输出 → RUNTIME/v9_trace/ch{N:03d}.json
    trace_dir = root / "RUNTIME" / "v9_trace"
    trace_dir.mkdir(parents=True, exist_ok=True)
    trace_path = trace_dir / f"ch{chapter_num:03d}.json"
    trace_payload = {
        "chapter_num": chapter_num,
        "preset": preset,
        "target_words": target_words,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": {
            "collab": result.mode_config.collab.value,
            "validation": result.mode_config.validation.value,
            "ability": result.mode_config.ability.value,
        },
        "trace": result.trace,
        "per_role": {
            code: {
                "content_preview": (ro.content or "")[:400],
                "content_chars": len(ro.content or ""),
                "latency_s": ro.latency_s,
                "model": ro.model,
            }
            for code, ro in result.per_role_outputs.items()
        },
        "soul_char_names": soul_char_names or [],
    }
    trace_path.write_text(
        json.dumps(trace_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    word_count = len(result.final_content or "")
    logger.info(
        "v9 write ch%03d done: preset=%s words=%d file=%s",
        chapter_num, preset, word_count, final_path,
    )
    return {
        "chapter_num": chapter_num,
        "preset": preset,
        "final_path": str(final_path),
        "trace_path": str(trace_path),
        "word_count": word_count,
        "mode": trace_payload["mode"],
    }


# ---------------------------------------------------------------------------
# PEV 循环：write → validate → radar → decide 重写（来自 Harness Engineering 02 节）
# ---------------------------------------------------------------------------
def write_with_pev_v9(
    project: str | Path,
    chapter_num: int,
    chapter_intent: str,
    *,
    target_words: int = 3000,
    preset: str = "standard",
    prev_summary: str = "",
    characters_ctx: str = "",
    soul_char_names: list[str] | None = None,
    soul_depth: str = "standard",
    max_attempts: int = 3,
    pass_threshold: int = 42,
    include_radar: bool = True,
) -> dict[str, Any]:
    """v9 写章 + PEV 循环。

    区别于 write_chapter_v9：
    - 写完一章 → validate_chapter_structure（确定性）
    - 然后 radar 七维打分（语义层）
    - PevGuard 决策：通过 → 收尾；失败 → 重写（最多 max_attempts 次）
    - 全失败 → 抛 PevExhausted，由调用方决定 HITL 还是切换更深的模型

    返回 dict 含：write_outputs（每轮落盘路径）、final_path、guard_state。
    """
    from domain.validators import validate_chapter_structure
    from domain.radar import score_chapter, save_radar, format_radar_text
    from domain.pev_guard import PevGuard, PevExhausted

    root = _project_root(project)
    guard = PevGuard(
        root, chapter_num=chapter_num,
        max_attempts=max_attempts,
        pass_threshold=pass_threshold,
    )

    write_outputs: list[dict] = []
    radar_text_blocks: list[str] = []

    for attempt_idx in range(max_attempts):
        attempt_no = attempt_idx + 1
        logger.info(
            "v9 PEV ch%03d attempt %d/%d 开始",
            chapter_num, attempt_no, max_attempts,
        )
        # 1) 写章
        write_out = write_chapter_v9(
            root, chapter_num, chapter_intent,
            target_words=target_words,
            preset=preset,
            prev_summary=prev_summary,
            characters_ctx=characters_ctx,
            soul_char_names=soul_char_names,
            soul_depth=soul_depth,
        )
        draft = (root / "CHAPTERS" / f"ch{chapter_num:03d}_v9.md").read_text(encoding="utf-8")

        # 2) 确定性校验（先于 LLM judge）
        val_report = validate_chapter_structure(draft, target_words=target_words)

        # 3) 雷达打分（语义层）
        if include_radar:
            try:
                score = score_chapter(
                    chapter_num=chapter_num,
                    draft_content=draft,
                    project=root,
                )
                # 雷达本身也落盘一份
                save_radar(root, score)
                radar_text_blocks.append(format_radar_text(score))
            except Exception as e:
                logger.warning("radar ch%03d attempt %d 失败：%s", chapter_num, attempt_no, e)
                from domain.radar import RadarScore
                score = RadarScore(chapter_num=chapter_num, total=0, verdict=f"雷达失败：{e}")
        else:
            from domain.radar import RadarScore
            score = RadarScore(chapter_num=chapter_num, total=pass_threshold + 1)
            score.scores = {d: 6 for d in [
                "hook", "pacing", "character", "conflict",
                "ai_taste", "skeleton_fidelity", "retention_hook",
            ]}

        # 4) PevGuard 记账
        attempt_draft_path = root / "CHAPTERS" / f"ch{chapter_num:03d}_v9.md"
        rec = guard.record(
            draft=draft,
            validation=val_report,
            score=score,
            model=getattr(score, "model", "") or "unknown",
            latency_s=getattr(score, "latency_s", 0.0),
            draft_path=attempt_draft_path,
        )
        write_outputs.append({
            "attempt": attempt_no,
            "word_count": write_out.get("word_count"),
            "final_path": write_out.get("final_path"),
            "validation_ok": val_report.ok,
            "validation_codes": list(val_report.codes),
            "radar_total": score.total,
            "radar_fail_count": sum(1 for v in (score.scores or {}).values() if v <= 4),
            "fail_trace_summary": rec.fail_trace_summary,
        })

        # 5) 决策：通过就停，没通过且还有余量就重写
        if guard.passed:
            logger.info("v9 PEV ch%03d 第 %d 次通过", chapter_num, attempt_no)
            break

        if guard.attempts_left > 0:
            logger.warning(
                "v9 PEV ch%03d 第 %d 次未通过：%s，还有 %d 次重试机会",
                chapter_num, attempt_no, rec.fail_trace_summary, guard.attempts_left,
            )
        else:
            logger.error(
                "v9 PEV ch%03d 连续 %d 次未通过，最终失败：%s",
                chapter_num, len(guard.state.attempts), guard.state.failure_reason,
            )
            raise PevExhausted(guard.state)

    return {
        "chapter_num": chapter_num,
        "attempts_used": len(guard.state.attempts),
        "passed": guard.passed,
        "final_path": guard.state.final_draft_path,
        "guard_state": guard.state.to_dict(),
        "write_outputs": write_outputs,
        "radar_text_blocks": radar_text_blocks,
    }




# ---------------------------------------------------------------------------
# audit + metacog flow
# ---------------------------------------------------------------------------
def audit_chapter_v9(
    project: str | Path,
    chapter_num: int,
    *,
    target_words: int = 3000,
    revision_count: int = 0,
    use_v9_draft: bool = True,
    skip_llm_audit: bool = False,
    include_layer_check: bool = False,
) -> dict[str, Any]:
    """rule/llm audit → metacog + 可选 layer check。"""
    from domain.audit import rule_audit, llm_audit

    root = _project_root(project)
    fname = f"ch{chapter_num:03d}_v9.md" if use_v9_draft else f"ch{chapter_num:03d}.md"
    p = root / "CHAPTERS" / fname
    if not p.exists():
        raise FileNotFoundError(f"章节稿不存在：{p}")

    text = p.read_text(encoding="utf-8")

    rule_report = rule_audit(text)
    llm_report = None
    if not skip_llm_audit:
        llm_report = llm_audit(chapter_num=chapter_num, draft=text)

    meta_report = audit_to_metacog_report(
        project_path=root,
        chapter_num=chapter_num,
        rule_report=rule_report,
        llm_report=llm_report,
        target_words=target_words,
        revision_count=revision_count,
    )

    layer_report = None
    if include_layer_check:
        try:
            from domain.layer import check_layers
            layer_report = check_layers(root)
        except Exception as e:
            logger.warning("layer check 失败：%s", e)

    return {
        "chapter_num": chapter_num,
        "source_file": str(p),
        "rule_report": _serialize(rule_report),
        "llm_report": _serialize(llm_report) if llm_report is not None else None,
        "metacog": meta_report,
        "layer_check": layer_report,
    }


# ---------------------------------------------------------------------------
# 后置：observe / anti-detect / panel / layer evolve
# ---------------------------------------------------------------------------
def finalize_chapter_v9(
    project: str | Path,
    chapter_num: int,
    *,
    use_v9_draft: bool = True,
    do_observe: bool = True,
    do_reflect_truth: bool = True,
    do_timeline: bool = True,
    do_anti_detect: bool = True,
    do_panel: bool = False,
    do_layer_evolve: bool = True,
    anti_detect_rewrite: bool = False,
) -> dict[str, Any]:
    """章末闭环：抽事实/事实沉淀 TRUTH/时间线校验/扫禁词/读者面板/演进五层。"""
    from domain.observer import observe_chapter
    from domain.anti_detect import scan_text, rewrite_hits
    from domain.reader_panel import panel_review, save_panel
    from domain.layer import evolve_layers

    root = _project_root(project)
    fname = f"ch{chapter_num:03d}_v9.md" if use_v9_draft else f"ch{chapter_num:03d}.md"
    p = root / "CHAPTERS" / fname
    if not p.exists():
        raise FileNotFoundError(f"章节稿不存在：{p}")
    text = p.read_text(encoding="utf-8")

    out: dict[str, Any] = {"chapter_num": chapter_num, "source_file": str(p), "steps": []}

    if do_observe:
        try:
            facts = observe_chapter(chapter_num, text, project_root=root)
            out["observe_facts"] = _serialize(facts)
            out["steps"].append("observe")
        except Exception as e:
            logger.warning("observe ch%03d 失败：%s", chapter_num, e)
            out["observe_error"] = str(e)

    # reflect-truth：把 observe 抽到的新事实（新角色/新地点/新规则）沉淀进 TRUTH/*.md
    # 这是「每章之间不脱节」的关键——ch1 编出的"星云科技/王立群"要进 canon，ch2 才不会又改
    if do_reflect_truth and "observe" in out["steps"]:
        try:
            from domain.reflector import apply_delta, read_truth_snapshot, reflect_facts, save_delta
            from domain.observer import load_facts
            facts = load_facts(root, chapter_num)
            if facts is not None:
                snap = read_truth_snapshot(root)
                delta = reflect_facts(chapter_num, facts, snap)
                save_delta(root, delta)
                stats = apply_delta(root, delta)
                out["reflect_truth"] = {
                    "total_ops": delta.total_ops(),
                    "files_touched": list(delta.files_touched()),
                    "applied": stats,
                }
                out["steps"].append("reflect-truth")
        except Exception as e:
            logger.warning("reflect-truth ch%03d 失败：%s", chapter_num, e)
            out["reflect_truth_error"] = str(e)

    # timeline：校验前 N 章的时间线是否有回退/复活/日期矛盾
    # ch1 的"2020年11月7日"跟 world.md"2028年3月"矛盾，这里应该报出来
    if do_timeline:
        try:
            from domain.timeline import check_timeline
            report = check_timeline(root, chapter_num, force=True)
            highs = report.high_severity() if hasattr(report, "high_severity") else [
                i for i in report.inconsistencies if i.severity == "high"
            ]
            out["timeline"] = {
                "events_count": len(report.events),
                "inconsistencies_count": len(report.inconsistencies),
                "high_severity_count": len(highs),
                "high_severity_items": [
                    {"chapter": i.chapter, "desc": i.description, "evidence": i.evidence}
                    for i in highs
                ],
            }
            out["steps"].append("timeline")
        except Exception as e:
            logger.warning("timeline ch%03d 失败：%s", chapter_num, e)
            out["timeline_error"] = str(e)

    if do_anti_detect:
        try:
            report = scan_text(text)
            out["anti_detect"] = {
                "passed": report.passed,
                "tier1": report.tier1_count,
                "tier2": report.tier2_count,
                "tier3": report.tier3_count,
            }
            out["steps"].append("anti-detect")
            if anti_detect_rewrite and not report.passed:
                new_text = rewrite_hits(text, report)
                if new_text and new_text != text:
                    p.write_text(new_text, encoding="utf-8")
                    text = new_text
                    r2 = scan_text(new_text)
                    out["anti_detect_rewritten"] = {
                        "passed": r2.passed,
                        "tier1": r2.tier1_count,
                        "tier2": r2.tier2_count,
                        "tier3": r2.tier3_count,
                    }
                    out["steps"].append("anti-detect-rewrite")
        except Exception as e:
            logger.warning("anti-detect ch%03d 失败：%s", chapter_num, e)
            out["anti_detect_error"] = str(e)

    if do_panel:
        try:
            report = panel_review(text, chapter_num=chapter_num)
            panel_out = save_panel(root, report)
            out["panel_path"] = str(panel_out)
            out["steps"].append("panel")
        except Exception as e:
            logger.warning("panel ch%03d 失败：%s", chapter_num, e)
            out["panel_error"] = str(e)

    if do_layer_evolve:
        try:
            evolve_layers(project=root, chapter_num=chapter_num, chapter_text=text)
            out["steps"].append("layer-evolve")
        except Exception as e:
            logger.warning("layer evolve ch%03d 失败：%s", chapter_num, e)
            out["layer_evolve_error"] = str(e)

    return out


# ---------------------------------------------------------------------------
# 一站式全链路
# ---------------------------------------------------------------------------
def preflight_v9(root: Path, chapter_num: int) -> list[str]:
    """开跑前的规划检查。返回缺失项列表，为空说明可以跑。

    规则：
    - 每一章开跑前都必须存在 TRUTH/character_matrix.json 且非空
      （避免每章脑补主角/配角）
    - 第 1 章开跑前 TRUTH/world.md 必须已被人补写过（长度 > 骨架模板）
      —— 骨架模板由 domain.project.init 生成，长度约 90-130 字节。
      我们用 200 字节做阈值：明显被写过内容才算过。
    - 第 2 章及以后：world 可以缺，因为可能通过 observer/reflect 慢慢长
      出来（但会打 warning）。

    返回：`list[str]` —— 每项一条问题的可读描述 + 修复命令建议。
    """
    problems: list[str] = []

    # 1. 角色矩阵（每章硬门）
    cm_path = root / "TRUTH" / "character_matrix.json"
    cm_ok = False
    if cm_path.exists():
        try:
            data = json.loads(cm_path.read_text(encoding="utf-8"))
            if isinstance(data, list) and len(data) > 0:
                cm_ok = True
            elif isinstance(data, dict) and data.get("characters"):
                cm_ok = True
        except (json.JSONDecodeError, OSError):
            pass
    if not cm_ok:
        problems.append(
            f"缺少角色矩阵：{cm_path}\n"
            f"   修复：novel-forge characters {root.name} --count 8"
        )

    # 2. 世界观（仅第1章硬门；后续章节仅提醒）
    world_path = root / "TRUTH" / "world.md"
    world_size = world_path.stat().st_size if world_path.exists() else 0
    WORLD_MIN_BYTES = 200  # 骨架 4 行注释 ~130 字节；人工填过一定 > 200
    if chapter_num == 1 and world_size < WORLD_MIN_BYTES:
        problems.append(
            f"世界观未规划：{world_path}（{world_size} bytes，模板未填）\n"
            f"   修复：编辑 {world_path}，写入时代/地点/科技水平/势力/物理规则等，"
            f"或用 LLM 一次性从 briefing 展开"
        )

    # 3. 主线骨架（仅第1章硬门；后续章节仅提醒）
    #    plot.md 里必须有 `## Main Skeleton` 段（由 plot-plan 命令生成），
    #    否则模型没有整体线索，各章会自主发明主线（如 ch1 自主改成 "2024 天台"）。
    plot_path = root / "TRUTH" / "plot.md"
    plot_has_skeleton = False
    if plot_path.exists():
        try:
            plot_text = plot_path.read_text(encoding="utf-8")
            if "## Main Skeleton" in plot_text:
                plot_has_skeleton = True
        except OSError:
            pass
    if chapter_num == 1 and not plot_has_skeleton:
        problems.append(
            f"主线未规划：{plot_path}（缺少 `## Main Skeleton` 段）\n"
            f"   修复：novel-forge plot-plan {root.name} --chapters 10"
        )

    return problems


def run_full_pipeline_v9(
    project: str | Path,
    chapter_num: int,
    *,
    target_words: int = 3000,
    preset: str = "standard",
    active_chars: list[str] | None = None,
    soul_char_names: list[str] | None = None,
    soul_depth: str = "standard",
    do_panel: bool = False,
    do_llm_audit: bool = False,
    anti_detect_rewrite: bool = False,
    skip_preflight: bool = False,
) -> dict[str, Any]:
    """v9 全链路：preflight → prep → write → audit → finalize。

    单条命令跑完一整章。返回每一段的落盘路径与关键指标。
    """
    root = _project_root(project)
    started_at = datetime.now(timezone.utc).isoformat()

    # 0) preflight —— 世界规划/角色设定是否已就位
    if not skip_preflight:
        problems = preflight_v9(root, chapter_num)
        if problems:
            msg_lines = [
                "❌ v9 preflight 拦截 —— 世界规划/角色设定未就位，拒绝开跑：",
                "",
            ]
            for i, p in enumerate(problems, 1):
                msg_lines.append(f"[{i}] {p}")
                msg_lines.append("")
            msg_lines.append("规划完成后重跑本命令。若确要跳过检查，加 --skip-preflight。")
            raise RuntimeError("\n".join(msg_lines))

    # 1) 前置
    prep = prep_chapter_v9(
        root, chapter_num,
        active_chars=active_chars,
        target_words=target_words,
    )
    intent_text = _intent_to_text(prep.get("intent"))
    prev_summary = _prev_summary_text(root, chapter_num)
    characters_ctx = _characters_ctx_text(root, chapter_num)

    # 1.5) 骨架 vs 世界铁律 校验（只报告，不阻断）
    world_rules_violations: list = []
    try:
        from domain_v9.knowledge.world_rules_check import (
            check_skeleton_against_rules,
            format_violations_report,
        )
        world_rules_violations = check_skeleton_against_rules(root, chapter_num)
        if world_rules_violations:
            logger.warning(
                f"⚠️  ch{chapter_num:03d} 骨架发现 {len(world_rules_violations)} 处违反世界铁律：\n"
                + format_violations_report(world_rules_violations)
            )
        else:
            logger.info(f"✅ ch{chapter_num:03d} 骨架与世界铁律一致")
    except Exception as e:
        logger.warning(f"world_rules_check 跳过（{e}）")

    # 2) 写章
    write_out = write_chapter_v9(
        root, chapter_num, intent_text,
        target_words=target_words,
        preset=preset,
        prev_summary=prev_summary,
        characters_ctx=characters_ctx,
        soul_char_names=soul_char_names,
        soul_depth=soul_depth,
    )

    # 3) audit + metacog
    audit_out = audit_chapter_v9(
        root, chapter_num,
        target_words=target_words,
        skip_llm_audit=not do_llm_audit,
        include_layer_check=False,
    )

    # 4) 后置闭环
    fin_out = finalize_chapter_v9(
        root, chapter_num,
        do_observe=True,
        do_anti_detect=True,
        do_panel=do_panel,
        do_layer_evolve=True,
        anti_detect_rewrite=anti_detect_rewrite,
    )

    # 落盘全链路报告
    report_dir = root / "RUNTIME" / "v9_full"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f"ch{chapter_num:03d}.json"
    report = {
        "chapter_num": chapter_num,
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "preset": preset,
        "target_words": target_words,
        "prep_steps": prep.get("steps", []),
        "final_path": write_out.get("final_path"),
        "word_count": write_out.get("word_count"),
        "mode": write_out.get("mode"),
        "metacog_healthy": audit_out.get("metacog", {}).get("healthy"),
        "anti_detect": fin_out.get("anti_detect"),
        "reflect_truth": fin_out.get("reflect_truth"),
        "reflect_truth_error": fin_out.get("reflect_truth_error"),
        "timeline": fin_out.get("timeline"),
        "timeline_error": fin_out.get("timeline_error"),
        "layer_evolve_error": fin_out.get("layer_evolve_error"),
        "observe_error": fin_out.get("observe_error"),
        "finalize_steps": fin_out.get("steps", []),
        "world_rules_violations": world_rules_violations,
    }
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    logger.info("v9 full pipeline ch%03d done: %s", chapter_num, report_path)
    return {"report": report, "report_path": str(report_path),
            "prep": {k: v for k, v in prep.items() if k not in ("intent", "context", "card")},
            "write": write_out, "audit": audit_out, "finalize": fin_out}
