"""cli/main.py — v8 单入口。

用法::

    novel-forge init <project> --genre 都市异能 --brief "..."
    novel-forge write <project> --ch 1 --mode deep
    novel-forge review <project> --ch 1 --mode deep
    novel-forge polish <project> --ch 1
    novel-forge audit <project> --ch 1
    novel-forge characters <project> --count 8 --mode deep
    novel-forge state <project> --ch 1
    novel-forge reflect <project> --ch 1
    novel-forge doctor    # 环境自检
    novel-forge cost      # 成本汇总
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# 保证从项目根运行也能 import
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

from infra.logging import get_logger, setup_logging


def _add_common_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("project", help="项目名或路径（相对 BOOKS/ 或绝对路径）")


def _add_chapter_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--ch", type=int, required=True, help="章节号")


def _add_mode_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--mode", choices=["quick", "deep"], default="deep",
                   help="quick=省 token 快版本; deep=完整版本（默认）")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="novel-forge",
        description="AI 小说锻造炉 v8 (clean architecture)",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="开 DEBUG 日志")
    sub = parser.add_subparsers(dest="cmd", required=True)

    # init
    p = sub.add_parser("init", help="新建项目骨架 + briefing")
    _add_common_args(p)
    p.add_argument("--genre", required=True, help="题材（都市/仙侠/末世...）")
    p.add_argument("--brief", default="", help="主角/故事一句话简述")
    p.add_argument("--title", default="", help="书名")

    # write
    p = sub.add_parser("write", help="写正文")
    _add_common_args(p); _add_chapter_args(p); _add_mode_arg(p)
    p.add_argument("--title", default="", help="章节标题")
    p.add_argument("--intent", default="", help="意图（可从 truth 编译，也可手填）")
    p.add_argument("--context", default="", help="上下文")
    p.add_argument("--card", default="", help="分镜卡")
    p.add_argument("--from-native", action="store_true",
                   help="自动跑 intent → context → card 三步后再 write（原生管道）")

    # review / polish / audit / reflect
    p = sub.add_parser("review", help="审稿")
    _add_common_args(p); _add_chapter_args(p); _add_mode_arg(p)
    p = sub.add_parser("polish", help="润稿（默认基于 review 报告）")
    _add_common_args(p); _add_chapter_args(p)
    p.add_argument("--no-review", action="store_true", help="不用 review 报告，直接洗")
    p.add_argument("--style", default="literary", choices=["literary", "tomato"],
                   help="润稿口味：literary=文艺向（默认）/ tomato=番茄爽文")
    p = sub.add_parser("audit", help="26 维审计")
    _add_common_args(p); _add_chapter_args(p)
    p.add_argument("--rules-only", action="store_true", help="只跑规则审计，不调 LLM")

    # revise (基于 audit 报告做定向修订)
    p = sub.add_parser("revise", help="基于 audit 报告修订章节 → CHAPTERS/ch*_revised.md")
    _add_common_args(p); _add_chapter_args(p)
    p.add_argument("--hints", default="", help="额外修订提示（可空）")

    # reaudit (对修订稿复审)
    p = sub.add_parser("reaudit", help="对修订稿复审，对比 issues 是否已解决")
    _add_common_args(p); _add_chapter_args(p)

    # journal (查看流水)
    p = sub.add_parser("journal", help="查看 evolution.jsonl 流水")
    _add_common_args(p)
    p.add_argument("--ch", type=int, default=None, help="过滤章节号（可空）")
    p.add_argument("--type", dest="event_type", default=None,
                   help="过滤事件类型：audit / revise / reaudit / observe / ...")
    p.add_argument("--stats", action="store_true", help="输出统计而不是逐行流水")

    p = sub.add_parser("reflect", help="章末复盘")
    _add_common_args(p); _add_chapter_args(p)

    # observe (章末抽事实)
    p = sub.add_parser("observe", help="章末抽 6 类事实 → RUNTIME/observations/")
    _add_common_args(p); _add_chapter_args(p)
    p.add_argument("--source", choices=["polished", "draft", "auto"], default="auto",
                   help="事实抽自哪个文件；auto=有 polished 用 polished，否则 draft")

    # reflect-truth (事实 → TRUTH delta)
    p = sub.add_parser("reflect-truth", help="事实 → TRUTH 增量（不同于 reflect 的 playbook）")
    _add_common_args(p); _add_chapter_args(p)
    p.add_argument("--dry-run", action="store_true", help="只算 delta，不改 TRUTH/*.md")

    # layer (5 层共进化)
    p = sub.add_parser("layer", help="5 层共进化：init / evolve / check")
    _add_common_args(p)
    p.add_argument("action", choices=["init", "evolve", "check"],
                   help="init=冷启 5 层；evolve=章末增量演进；check=完成度评分")
    p.add_argument("--ch", type=int, default=0,
                   help="evolve 时必填，指定用哪一章演进（默认取最新有正文的章）")

    # character-drive (每章角色决策推演)
    p = sub.add_parser("character-drive", help="每章 write 前跑 Perceive→Retrieve→Decide→Intent")
    _add_common_args(p); _add_chapter_args(p)
    p.add_argument("--chars", default="",
                   help="活跃角色名，逗号分隔；留空由 LLM 自选")

    # characters
    p = sub.add_parser("characters", help="批量生成角色矩阵")
    _add_common_args(p); _add_mode_arg(p)
    p.add_argument("--count", type=int, default=8)

    # plot-plan
    p = sub.add_parser("plot-plan", help="LLM 生成前 N 章主线骨架 → TRUTH/plot.md")
    _add_common_args(p)
    p.add_argument("--chapters", type=int, default=10, help="规划的章节数（默认 10）")

    # topic-plan
    p = sub.add_parser("topic-plan", help="从 brief 生成营销定位 + 世界观骨架 + 主线大纲 → world.md/briefing.json")
    _add_common_args(p)

    # radar
    p = sub.add_parser("radar", help="章节六维结构化打分 → RUNTIME/radar/chNNN.json")
    _add_common_args(p); _add_chapter_args(p)
    p.add_argument("--no-save", action="store_true", help="只打印雷达图，不落盘")

    # state
    p = sub.add_parser("state", help="查看/迁移章节状态")
    _add_common_args(p); _add_chapter_args(p)
    p.add_argument("--to", help="目标状态（DRAFTING/WRITTEN/REVIEWED/POLISHED/PUBLISHED/ARCHIVED）")

    # book
    p = sub.add_parser("book", help="书级看板（所有章节状态汇总）")
    _add_common_args(p)

    # intent (原生编译章节意图)
    p = sub.add_parser("intent", help="原生编译章节意图 → RUNTIME/intents/")
    _add_common_args(p); _add_chapter_args(p)

    # context (原生编译章节上下文)
    p = sub.add_parser("context", help="原生编译章节上下文 → RUNTIME/contexts/")
    _add_common_args(p); _add_chapter_args(p)

    # card (原生生成章节写作卡)
    p = sub.add_parser("card", help="原生生成章节写作卡 → RUNTIME/cards/")
    _add_common_args(p); _add_chapter_args(p)
    p.add_argument("--target-wc", type=int, default=3500, help="目标字数（默认 3500）")
    p.add_argument("--total-chapters", type=int, default=None,
                   help="总章数，用于推断三幕位置")

    # summary (前文滚动摘要，长文能力核心)
    p = sub.add_parser("summary", help="前文滚动摘要 → RUNTIME/summaries/upto_ch{N:03d}.json")
    _add_common_args(p)
    p.add_argument("--up-to", type=int, required=True, dest="up_to", help="截止章节号（含）")
    p.add_argument("--window", type=int, default=5, help="滚动窗口（默认 5 章）")
    p.add_argument("--mode", default="rolling", choices=["rolling"], help="目前只支持 rolling")
    p.add_argument("--force", action="store_true", help="忽略缓存，强制重算")
    p.add_argument("--facts", action="store_true", help="额外打印 key_facts")

    # timeline (时间线校验)
    p = sub.add_parser("timeline", help="时间线校验 → RUNTIME/timeline/upto_ch{N:03d}.json")
    _add_common_args(p)
    p.add_argument("--up-to", type=int, required=True, dest="up_to", help="截止章节号（含）")
    p.add_argument("--llm-fallback", action="store_true",
                   help="规则解析率过低时请 LLM 兜底（role=timeline）")
    p.add_argument("--force", action="store_true", help="忽略缓存，强制重算")

    # genre (查看题材规则)
    p = sub.add_parser("genre", help="查看/列出题材规则")
    p.add_argument("--list", action="store_true", help="列出所有可用题材")
    p.add_argument("--show", default=None, help="显示指定题材的规则详情")

    # anti-detect (三级禁词扫描 + 可选改写)
    p = sub.add_parser("anti-detect", help="三级禁词扫描 → 报告；带 --rewrite 时 LLM 改写命中处")
    _add_common_args(p); _add_chapter_args(p)
    p.add_argument("--rewrite", action="store_true", help="LLM 改写 L1+L2 命中处并落回 CHAPTERS/")
    p.add_argument("--source", default="chapter",
                   choices=["chapter", "revised", "polished"],
                   help="扫描哪份稿：chapter（默认草稿）/ revised / polished")

    # panel (3 视角读者面板)
    p = sub.add_parser("panel", help="3 视角读者面板（编辑/毒舌/普通读者）")
    _add_common_args(p); _add_chapter_args(p)
    p.add_argument("--personas", default="",
                   help="逗号分隔的角色列表（默认 editor,savage,common）")

    # ---- v9 编辑部（COORD+7 角色+SoulSymbiont+metacog）----
    p = sub.add_parser("v9-write", help="v9 编辑部写章（COORD+7 角色+灵魂上下文）")
    _add_common_args(p); _add_chapter_args(p)
    p.add_argument("--intent", default="", help="章节意图文本（不给则从 RUNTIME/intents/ 读）")
    p.add_argument("--target-words", type=int, default=3000)
    p.add_argument("--preset", choices=["fast", "standard", "deep"], default="standard")
    p.add_argument("--souls", default="",
                   help="逗号分隔的角色名（注入 SoulSymbiont 上下文）")
    p.add_argument("--soul-depth", choices=["lite", "standard", "pro"], default="standard")
    p.add_argument("--prev-summary", default="", help="前文滚动摘要文本")
    p.add_argument("--characters-ctx", default="", help="人物矩阵上下文文本")

    p = sub.add_parser("v9-audit", help="v9 审计：rule+llm audit → metacog 失衡检测+FixHint")
    _add_common_args(p); _add_chapter_args(p)
    p.add_argument("--target-words", type=int, default=3000)
    p.add_argument("--revision-count", type=int, default=0)
    p.add_argument("--use-v8-draft", action="store_true",
                   help="审 ch{N}.md 而非 ch{N}_v9.md")
    p.add_argument("--skip-llm-audit", action="store_true",
                   help="只跑 rule_audit + metacog，不调 LLM")
    p.add_argument("--with-layer-check", action="store_true",
                   help="附带跑 5 层演进一致性检查")

    p = sub.add_parser("v9-kb", help="v9 知识库：ingest 角色/伏笔/时间线/关系 到 SQLite")
    _add_common_args(p)
    p.add_argument("action", choices=["init", "ingest", "list", "check"],
                   help="init=建表；ingest=从 TRUTH 抽入库；list=按表列出；check=一致性检查")
    p.add_argument("--table", choices=["characters", "foreshadowings", "timeline", "relationships"],
                   help="list 时的表名")

    p = sub.add_parser("v9-full", help="v9 全链路一站式：prep→write→audit→finalize（一条命令跑完一章）")
    _add_common_args(p); _add_chapter_args(p)
    p.add_argument("--target-words", type=int, default=3000)
    p.add_argument("--preset", choices=["fast", "standard", "deep"], default="standard")
    p.add_argument("--active-chars", default="",
                   help="逗号分隔本章活跃角色名（喂给 character-drive）")
    p.add_argument("--souls", default="",
                   help="逗号分隔角色名（SoulSymbiont 上下文注入 editorial）")
    p.add_argument("--soul-depth", choices=["lite", "standard", "pro"], default="standard")
    p.add_argument("--do-panel", action="store_true", help="章末加跑 3 视角读者面板")
    p.add_argument("--do-llm-audit", action="store_true", help="audit 阶段跑 llm_audit（花钱）")
    p.add_argument("--anti-detect-rewrite", action="store_true",
                   help="若禁词超标，LLM 改写命中处")
    p.add_argument("--skip-preflight", action="store_true",
                   help="跳过 preflight（世界规划/角色设定就位检查）—— 仅在明确知道自己在干什么时用")

    # doctor
    sub.add_parser("doctor", help="环境自检")
    # cost
    sub.add_parser("cost", help="成本汇总")

    return parser


# ---------------------------------------------------------------------------
# 命令处理
# ---------------------------------------------------------------------------
def cmd_init(args) -> int:
    from domain import project as proj
    root = proj.create_project(
        args.project,
        genre=args.genre,
        brief=args.brief,
        title=args.title or args.project,
    )
    print(f"✅ 项目已创建：{root}")
    print(f"   TRUTH 骨架已就位（world/characters/plot/props/rules/timeline/canon）")
    print(f"   下一步：novel-forge characters {args.project} --count 8")
    return 0


def cmd_write(args) -> int:
    from domain import project as proj
    from domain.chapter import write_draft
    from domain.state import ChapterStatus

    intent, context, card = args.intent, args.context, args.card
    if getattr(args, "from_native", False) or getattr(args, "from_v3", False):
        # v3_adapter 侧挂已废，from_v3 兼容保留，走原生 intent/context/card
        from domain.intent import compile_intent, save_intent
        from domain.context import compile_context, save_context
        from domain.chapter_card import generate_card, save_card
        try:
            it = compile_intent(args.project, args.ch)
            save_intent(args.project, args.ch, it)
            cx = compile_context(args.project, args.ch, it)
            save_context(args.project, args.ch, cx)
            cd = generate_card(args.project, args.ch, it, cx)
            save_card(args.project, args.ch, cd)
            intent = json.dumps(it.__dict__, ensure_ascii=False, indent=2, default=str)
            context = json.dumps(cx.__dict__, ensure_ascii=False, indent=2, default=str)
            card = f"# 冲突\n{cd.conflict}\n\n# 爽点\n{cd.payoff}\n\n# 结算\n{cd.settlement}\n\n# 钩子\n{cd.hook}"
        except Exception as e:
            get_logger(__name__).warning("原生 intent/context/card 编译失败：%s", e)

    # 允许从 PLANNED / DRAFTING(重写) / WRITTEN(重来) 起步
    from domain.state import IllegalTransition
    try:
        proj.transition_state(args.project, f"ch{args.ch:03d}", ChapterStatus.DRAFTING)
    except IllegalTransition:
        # 已经在 DRAFTING 就跳过；其他状态想重写先手动 state --to DRAFTING
        pass
    result = write_draft(
        chapter_num=args.ch,
        title=args.title or f"第{args.ch}章",
        intent=intent, context=context, card=card,
        mode=args.mode,
    )
    p = proj.save_draft_result(args.project, result)
    proj.transition_state(args.project, f"ch{args.ch:03d}", ChapterStatus.WRITTEN)
    print(f"✅ 草稿已写：{p}")
    print(f"   字数 {result.word_count}, 模型 {result.model}, 耗时 {result.latency_s}s")
    return 0


def cmd_review(args) -> int:
    from domain import project as proj
    from domain.chapter import review_draft
    from domain.state import ChapterStatus
    draft = proj.read_chapter(args.project, args.ch)
    if not draft.strip():
        print(f"❌ 未找到 ch{args.ch:03d}.md", file=sys.stderr)
        return 2
    r = review_draft(chapter_num=args.ch, draft_content=draft, mode=args.mode)
    p = proj.save_review(args.project, args.ch, r)
    proj.transition_state(args.project, f"ch{args.ch:03d}", ChapterStatus.REVIEWED)
    print(f"✅ 评审已存：{p}")
    print(f"   模型 {r.model}, 耗时 {r.latency_s}s")
    return 0


def cmd_polish(args) -> int:
    from domain import project as proj
    from domain.chapter import polish_draft
    from domain.state import ChapterStatus
    draft = proj.read_chapter(args.project, args.ch)
    if not draft.strip():
        print(f"❌ 未找到 ch{args.ch:03d}.md", file=sys.stderr)
        return 2
    review_text = None
    if not args.no_review:
        root = _resolve_project(args.project)
        review_path = root / "RUNTIME" / "reviews" / f"ch{args.ch:03d}_review.md"
        if review_path.exists():
            review_text = review_path.read_text(encoding="utf-8")
    result = polish_draft(
        chapter_num=args.ch,
        draft_content=draft,
        review_report=review_text,
        style=getattr(args, "style", "literary"),
    )
    p = proj.save_polish_result(args.project, result)
    proj.transition_state(args.project, f"ch{args.ch:03d}", ChapterStatus.POLISHED)
    print(f"✅ 洗稿已存：{p}")
    print(f"   字数 {result.word_count}, 依赖评审={result.based_on_review}, 口味={getattr(args, 'style', 'literary')}, 模型 {result.model}")
    return 0


def cmd_audit(args) -> int:
    from domain import project as proj
    from domain.audit import llm_audit, rule_audit
    from infra.storage.evolution_journal import append_journal
    draft = proj.read_chapter(args.project, args.ch)
    if not draft.strip():
        print(f"❌ 未找到 ch{args.ch:03d}.md", file=sys.stderr)
        return 2
    rr = rule_audit(draft)
    print("=== 规则审计 ===")
    print(rr.summary())
    if rr.ai_tell_hits:
        print("AI 味命中：", rr.ai_tell_hits)
    if args.rules_only:
        return 0
    lr = llm_audit(chapter_num=args.ch, draft=draft)
    root = _resolve_project(args.project)
    p = root / "RUNTIME" / "reviews" / f"ch{args.ch:03d}_audit26.md"
    from infra import storage
    storage.atomic_write_text(p, lr.dimensions)
    print(f"✅ 26 维审计已存：{p}")

    # 抽总分记 journal
    from domain.audit import _extract_overall_score  # noqa: 内部工具
    score = _extract_overall_score(lr.dimensions)
    append_journal(args.project, args.ch, "audit", {
        "overall_score": score,
        "model": lr.model,
        "latency_s": lr.latency_s,
        "ai_tell_hits": rr.ai_tell_hits,
        "path": str(p),
    })
    return 0


def cmd_revise(args) -> int:
    """基于已存的 audit 报告修订章节。"""
    from domain import project as proj
    from domain.revise import revise_chapter, save_revision
    from infra.storage.evolution_journal import append_journal

    root = _resolve_project(args.project)
    if not root.exists():
        print(f"❌ 项目不存在：{root}", file=sys.stderr)
        return 2

    audit_path = root / "RUNTIME" / "reviews" / f"ch{args.ch:03d}_audit26.md"
    if not audit_path.exists():
        print(
            f"❌ 未找到 audit 报告：{audit_path}\n"
            f"   请先跑：novel-forge audit {args.project} --ch {args.ch}",
            file=sys.stderr,
        )
        return 2

    draft = proj.read_chapter(args.project, args.ch, variant="polished") \
        or proj.read_chapter(args.project, args.ch)
    if not draft.strip():
        print(f"❌ 未找到 ch{args.ch:03d} 正文", file=sys.stderr)
        return 2

    audit_md = audit_path.read_text(encoding="utf-8")
    result = revise_chapter(
        args.ch, draft, audit_md,
        extra_hints=getattr(args, "hints", "") or "",
    )
    if not result.revised_text:
        print("⚠ LLM 未返回有效修订正文（可能超时/被拦截）", file=sys.stderr)
        append_journal(args.project, args.ch, "revise", {
            "model": result.model,
            "issues_addressed": 0,
            "ok": False,
        })
        return 3

    save_revision(root, result)
    print(f"✅ 修订已存：CHAPTERS/ch{args.ch:03d}_revised.md")
    print(f"   {result.summary()}")
    if result.issues_addressed:
        print("   已落实 issues：")
        for i in result.issues_addressed[:10]:
            print(f"     - {i}")

    append_journal(args.project, args.ch, "revise", {
        "model": result.model,
        "latency_s": result.latency_s,
        "issues_addressed": len(result.issues_addressed),
        "weak_dimensions": result.weak_dimensions,
        "tokens": result.tokens,
        "ok": True,
    })
    return 0


def cmd_reaudit(args) -> int:
    """对已生成的修订稿做复审。"""
    from domain.audit import reaudit_chapter
    from domain.revise import extract_issues_from_audit, revised_chapter_path
    from infra.storage.evolution_journal import append_journal

    root = _resolve_project(args.project)
    if not root.exists():
        print(f"❌ 项目不存在：{root}", file=sys.stderr)
        return 2

    revised_p = revised_chapter_path(root, args.ch)
    if not revised_p.exists():
        print(
            f"❌ 未找到修订稿：{revised_p}\n"
            f"   请先跑：novel-forge revise {args.project} --ch {args.ch}",
            file=sys.stderr,
        )
        return 2

    audit_path = root / "RUNTIME" / "reviews" / f"ch{args.ch:03d}_audit26.md"
    original_md = audit_path.read_text(encoding="utf-8") if audit_path.exists() else ""
    revised_text = revised_p.read_text(encoding="utf-8")

    issues, _ = extract_issues_from_audit(original_md)
    rep = reaudit_chapter(args.ch, revised_text, original_md, original_issues=issues)

    from infra import storage
    out_p = root / "RUNTIME" / "reviews" / f"ch{args.ch:03d}_reaudit.md"
    storage.atomic_write_text(out_p, rep.dimensions or "(空)")
    print(f"✅ 复审已存：{out_p}")
    print(
        f"   总分 {rep.overall_score} · "
        f"已解决 {len(rep.resolved_issues)} / 部分 {len(rep.partially_resolved_issues)} / "
        f"未解决 {len(rep.unresolved_issues)}"
    )

    append_journal(args.project, args.ch, "reaudit", {
        "overall_score": rep.overall_score,
        "resolved": len(rep.resolved_issues),
        "partially_resolved": len(rep.partially_resolved_issues),
        "unresolved": len(rep.unresolved_issues),
        "model": rep.model,
        "latency_s": rep.latency_s,
        "tokens": rep.tokens,
        "path": str(out_p),
    })
    return 0


def cmd_journal(args) -> int:
    """查看/统计 evolution.jsonl。"""
    from infra.storage.evolution_journal import journal_stats, read_journal

    if args.stats:
        stats = journal_stats(args.project)
        print(f"=== journal 统计：{args.project} ===")
        print(f"总条数: {stats['total']}")
        print(f"按事件: {stats['by_event']}")
        print(f"章节: {stats['chapters']}")
        print(f"平均 audit 总分: {stats['avg_scores']['audit']}")
        print(f"平均 reaudit 总分: {stats['avg_scores']['reaudit']}")
        if stats['revision_rounds']:
            print("修订轮次：")
            for ch, n in sorted(stats['revision_rounds'].items()):
                print(f"   ch{ch:03d}: {n} 轮")
        return 0

    events = read_journal(args.project, chapter_num=args.ch, event_type=args.event_type)
    if not events:
        print("(无匹配记录)")
        return 0
    for ev in events:
        ts = ev.get("ts", "")
        ch = ev.get("chapter")
        ch_s = f"ch{ch:03d}" if isinstance(ch, int) else "-"
        payload = ev.get("payload") or {}
        # 挑关键字段展示
        keys_to_show = ("overall_score", "model", "issues_addressed", "resolved",
                        "unresolved", "ok", "note")
        pretty = " ".join(f"{k}={payload[k]}" for k in keys_to_show if k in payload)
        print(f"{ts}  {ch_s:<6} {ev.get('event', ''):<10} {pretty}")
    return 0


def cmd_observe(args) -> int:
    """章末抽 6 类事实 → RUNTIME/observations/ch{N:03d}_facts.json"""
    from domain import project as proj
    from domain.observer import observe_chapter, save_facts

    root = _resolve_project(args.project)
    if not root.exists():
        print(f"❌ 项目不存在：{root}", file=sys.stderr)
        return 2

    # 选源
    source = args.source
    polished = proj.read_chapter(args.project, args.ch, variant="polished")
    draft = proj.read_chapter(args.project, args.ch)
    if source == "polished":
        text = polished
    elif source == "draft":
        text = draft
    else:  # auto
        text = polished or draft

    if not text.strip():
        print(f"❌ 未找到 ch{args.ch:03d} 正文（尝试过 polished/draft）", file=sys.stderr)
        return 2

    facts = observe_chapter(args.ch, text)
    p = save_facts(root, facts)
    print(f"✅ 事实已抽取：{p}")
    print(
        f"   新角色 {len(facts.new_characters)} · 新地点 {len(facts.new_locations)} · "
        f"新道具 {len(facts.new_props)} · 时间点 {len(facts.time_markers)} · "
        f"埋钩 {len(facts.hooks_planted)} · 回收 {len(facts.hooks_resolved)}"
    )
    if facts.model:
        print(f"   模型 {facts.model}, 耗时 {facts.latency_s}s")

    from infra.storage.evolution_journal import append_journal
    append_journal(args.project, args.ch, "observe", {
        "model": facts.model,
        "latency_s": facts.latency_s,
        "total_facts": facts.total(),
        "hooks_planted": len(facts.hooks_planted),
        "hooks_resolved": len(facts.hooks_resolved),
    })
    return 0


def cmd_reflect_truth(args) -> int:
    """事实 → TRUTH 增量。区别于 cmd_reflect（那是 playbook 复盘）。"""
    from domain.observer import load_facts, observe_chapter, save_facts
    from domain.reflector import apply_delta, read_truth_snapshot, reflect_facts, save_delta
    from domain import project as proj

    root = _resolve_project(args.project)
    if not root.exists():
        print(f"❌ 项目不存在：{root}", file=sys.stderr)
        return 2

    facts = load_facts(root, args.ch)
    if facts is None:
        # 试着自动补跑 observe
        text = proj.read_chapter(args.project, args.ch, variant="polished") \
            or proj.read_chapter(args.project, args.ch)
        if not text.strip():
            print(
                f"❌ 未找到事实文件也没有 ch{args.ch:03d} 正文，"
                f"先跑 observe 或 write。",
                file=sys.stderr,
            )
            return 2
        print(f"ℹ️  未找到事实文件，先跑 observe...")
        facts = observe_chapter(args.ch, text)
        save_facts(root, facts)

    snap = read_truth_snapshot(root)
    delta = reflect_facts(args.ch, facts, snap)
    save_delta(root, delta)

    if args.dry_run:
        print(f"🧪 dry-run：delta 共 {delta.total_ops()} 条 op，涉及文件 {delta.files_touched()}")
        for k, ops in delta.updates.items():
            for op in ops:
                print(f"  [{k}] {op['line']}")
        return 0

    stats = apply_delta(root, delta)
    if not stats:
        print(f"⚠ 反射器判定本章无需变更 TRUTH（可能事实为空或全部已在快照里）")
    else:
        print(f"✅ TRUTH 已更新：")
        for f, n in stats.items():
            print(f"   - {f}.md +{n} 行")
    if delta.notes:
        print(f"   notes: {delta.notes}")
    if delta.model:
        print(f"   模型 {delta.model}, 耗时 {delta.latency_s}s")
    return 0


def cmd_reflect(args) -> int:
    from domain import project as proj
    from domain.reflect import reflect_chapter
    root = _resolve_project(args.project)
    draft = proj.read_chapter(args.project, args.ch)
    final = proj.read_chapter(args.project, args.ch, variant="polished") or draft
    review_path = root / "RUNTIME" / "reviews" / f"ch{args.ch:03d}_review.md"
    review = review_path.read_text(encoding="utf-8") if review_path.exists() else ""
    r = reflect_chapter(chapter_num=args.ch, draft=draft, final=final, review_report=review)
    p = root / "RUNTIME" / f"ch{args.ch:03d}_reflect.md"
    from infra import storage
    storage.atomic_write_text(p, r.playbook_delta)
    print(f"✅ 复盘已存：{p}")
    return 0


def cmd_layer(args) -> int:
    """5 层共进化：init / evolve / check。"""
    from domain import project as proj
    from domain.layer import (
        LAYER_ORDER,
        check_layers,
        evolve_layers,
        initialize_layers,
        read_layer_state,
    )

    root = _resolve_project(args.project)
    if not root.exists():
        print(f"❌ 项目不存在：{root}", file=sys.stderr)
        return 2

    if args.action == "init":
        briefing = proj.load_briefing(args.project)
        if not briefing:
            print(f"❌ 项目未初始化 briefing。先 novel-forge init {args.project}", file=sys.stderr)
            return 2
        state = initialize_layers(args.project, briefing)
        print(f"✅ 5 层已冷启 → {root / 'LAYERS'}")
        for key in LAYER_ORDER:
            layer = state.get(key)
            print(f"   - {key:<10} completeness={layer.completeness:>3} · {len(layer.content)} 字")
        return 0

    if args.action == "evolve":
        ch = args.ch
        if ch <= 0:
            # 自动挑最新有正文的章
            chapters = sorted((root / "CHAPTERS").glob("ch*_polished.md")) or \
                       sorted((root / "CHAPTERS").glob("ch*.md"))
            if not chapters:
                print("❌ 没找到章节正文，无法演进。", file=sys.stderr)
                return 2
            import re as _re
            m = _re.match(r"ch(\d+)", chapters[-1].stem)
            ch = int(m.group(1)) if m else 0
            print(f"ℹ️  自动选定 ch{ch:03d} 用于演进")
        text = proj.read_chapter(args.project, ch, variant="polished") \
            or proj.read_chapter(args.project, ch)
        if not text.strip():
            print(f"❌ ch{ch:03d} 无正文", file=sys.stderr)
            return 2
        before = read_layer_state(root)
        state = evolve_layers(args.project, ch, text)
        print(f"✅ 5 层已演进（用 ch{ch:03d}）")
        for key in LAYER_ORDER:
            b, a = before.get(key), state.get(key)
            arrow = "→" if b.completeness != a.completeness else "="
            tag = "  (变)" if a.last_updated_ch == ch else ""
            print(f"   - {key:<10} {b.completeness:>3} {arrow} {a.completeness:>3}{tag}")
        return 0

    if args.action == "check":
        report = check_layers(args.project)
        print(f"=== 5 层体检：{args.project} ===")
        for key in LAYER_ORDER:
            r = report[key]
            print(f"\n▸ {key} (completeness={r['completeness']})")
            for s in r.get("strengths") or []:
                print(f"   + {s}")
            for g in r.get("gaps") or []:
                print(f"   - {g}")
            if r.get("suggestion"):
                print(f"   → {r['suggestion']}")
        summary = report.get("summary") or {}
        print(
            f"\n汇总：平均 {summary.get('average')} · "
            f"最低层 {summary.get('min_layer')}({summary.get('min_score')}) · "
            f"可进入连续写作={'YES' if summary.get('ready_for_writing') else 'NO'}"
        )
        if report.get("model"):
            print(f"（模型 {report['model']}, 耗时 {report['latency_s']}s）")
        return 0

    return 2


def cmd_character_drive(args) -> int:
    """每章 write 前跑角色决策推演。"""
    from domain.character_drive import run_character_drive

    root = _resolve_project(args.project)
    if not root.exists():
        print(f"❌ 项目不存在：{root}", file=sys.stderr)
        return 2
    active = [s.strip() for s in (args.chars or "").split(",") if s.strip()]
    decisions = run_character_drive(args.project, args.ch, active_chars=active or None)
    from domain.character_drive import decisions_path
    p = decisions_path(root, args.ch)
    print(f"✅ 角色决策已写：{p}")
    print(f"   共 {decisions.total()} 位角色 · 模型 {decisions.model} · 耗时 {decisions.latency_s}s")
    for d in decisions.decisions:
        print(f"   - {d.character}")
        if d.intent:
            print(f"     意图：{d.intent}")
    return 0


def cmd_characters(args) -> int:
    from domain import project as proj
    from domain.character import generate_cast
    briefing = proj.load_briefing(args.project)
    if not briefing:
        print(f"❌ 项目未初始化。先 novel-forge init {args.project}", file=sys.stderr)
        return 2
    cast = generate_cast(
        genre=briefing.get("genre", "都市"),
        protagonist_brief=briefing.get("brief", ""),
        count=args.count,
        mode=args.mode,
    )
    p = proj.save_character_matrix(args.project, cast)
    print(f"✅ 生成 {len(cast)} 个角色 → {p}")
    for c in cast:
        print(f"  - {c.name}（{c.role}）：{c.personality[:40]}")
    return 0


def cmd_plot_plan(args) -> int:
    """LLM 生成前 N 章主线骨架，写入 TRUTH/plot.md 的 `## Main Skeleton` 段。"""
    from domain.plot_plan import plan_chapters, save_plot
    from domain import project as proj

    briefing = proj.load_briefing(args.project)
    if not briefing:
        print(f"❌ 项目未初始化。先 novel-forge init {args.project}", file=sys.stderr)
        return 2

    root = _resolve_project(args.project)
    world_path = root / "TRUTH" / "world.md"
    cm_path = root / "TRUTH" / "character_matrix.json"

    if not world_path.exists() or world_path.stat().st_size < 200:
        print(f"❌ 世界观未就位：{world_path}\n   先补写 world.md（至少 200 字节）再规划主线。", file=sys.stderr)
        return 2
    if not cm_path.exists():
        print(f"❌ 角色矩阵未就位：{cm_path}\n   先跑 novel-forge characters {args.project} --count 6", file=sys.stderr)
        return 2

    print(f"📋 正在规划 {args.project} 前 {args.chapters} 章主线...")
    try:
        skeletons = plan_chapters(args.project, chapters=args.chapters)
    except Exception as e:
        print(f"❌ plot-plan 失败：{type(e).__name__}: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc(file=sys.stderr)
        return 2

    if not skeletons:
        print(f"❌ LLM 未返回有效骨架（可能 LLM 输出的 JSON 数组解析后为空，检查 debug 日志）", file=sys.stderr)
        return 2

    plot_path = save_plot(args.project, skeletons)
    print(f"✅ 已生成 {len(skeletons)} 章骨架 → {plot_path}")
    for s in skeletons:
        print(f"  · Ch{s.chapter:03d} 「{s.title}」 [{s.time_anchor}] {s.goal[:40]}")
    return 0


def cmd_topic_plan(args) -> int:
    """从 brief 一步生成营销定位 + 世界观骨架 + 主线大纲，覆写 world.md、合并 briefing.json。"""
    from domain.topic import plan_topic, save_topic_plan
    from domain import project as proj

    briefing = proj.load_briefing(args.project)
    if not briefing:
        print(f"❌ 项目未初始化。先 novel-forge init {args.project}", file=sys.stderr)
        return 2

    title = briefing.get("title", args.project)
    genre = briefing.get("genre", "tomato")
    brief = briefing.get("brief", "")
    if not brief.strip():
        print("❌ briefing.brief 为空。init 时至少给一句 --brief。", file=sys.stderr)
        return 2

    root = _resolve_project(args.project)
    print(f"📋 正在为 {args.project} 生成选题设计（title={title!r} genre={genre}）...")
    try:
        plan = plan_topic(title=title, genre=genre, brief=brief)
    except Exception as e:
        print(f"❌ topic-plan 失败：{type(e).__name__}: {e}", file=sys.stderr)
        return 2

    paths = save_topic_plan(root, plan)
    print(f"✅ 选题设计已生成（{plan.latency_s:.1f}s, model={plan.model}）")
    print(f"  · positioning: {plan.positioning.get('hook_pitch', '')[:60]}")
    print(f"  · 对标：{plan.positioning.get('compare_to', [])}")
    print(f"  · world.md：{paths['world']} ({paths['world'].stat().st_size} bytes)")
    print(f"  · briefing.json 已合并 positioning + main_plot + chapter_hint")
    print(f"  · 下一步：novel-forge characters {args.project} --count 6 → novel-forge plot-plan {args.project}")
    return 0


def cmd_radar(args) -> int:
    """六维结构化打分，输出雷达图 + JSON。"""
    from domain.radar import score_chapter, save_radar, format_radar_text

    root = _resolve_project(args.project)
    try:
        score = score_chapter(chapter_num=args.ch, project=root)
    except Exception as e:
        print(f"❌ radar 失败：{type(e).__name__}: {e}", file=sys.stderr)
        return 2

    print(format_radar_text(score))
    if not args.no_save:
        out = save_radar(root, score)
        print(f"\n→ {out}")
    return 0


def cmd_state(args) -> int:
    from domain import project as proj
    from domain.state import ChapterStatus, IllegalTransition
    cid = f"ch{args.ch:03d}"
    if args.to:
        try:
            target = ChapterStatus(args.to)
        except ValueError:
            print(f"❌ 未知状态 {args.to}. 可选：{[s.value for s in ChapterStatus]}", file=sys.stderr)
            return 2
        try:
            new = proj.transition_state(args.project, cid, target)
            print(f"✅ {cid} → {new.status.value}")
        except IllegalTransition as e:
            print(f"❌ {e}", file=sys.stderr)
            return 2
    else:
        st = proj.load_state(args.project, cid)
        print(f"{cid}: {st.status.value}")
        if st.metadata:
            print("  metadata:", json.dumps(st.metadata, ensure_ascii=False))
    return 0


def cmd_book(args) -> int:
    """book-level 看板：扫描项目下所有章节状态、字数、审计分。"""
    import re
    from domain import project as proj
    from domain.state import ChapterStatus

    root = _resolve_project(args.project)
    if not root.exists():
        print(f"❌ 项目不存在：{root}", file=sys.stderr)
        return 2

    chapters_dir = root / "CHAPTERS"
    reviews_dir = root / "RUNTIME" / "reviews"
    obs_dir = root / "RUNTIME" / "observations"
    refl_dir = root / "RUNTIME" / "reflections"

    # 收集所有章节号
    ch_nums: set[int] = set()
    if chapters_dir.exists():
        for f in chapters_dir.glob("ch*.md"):
            m = re.match(r"ch(\d+)", f.stem)
            if m:
                ch_nums.add(int(m.group(1)))

    if not ch_nums:
        print(f"(项目 {args.project} 尚无章节)")
        return 0

    print(f"=== 书级看板：{args.project} ===")
    print(f"{'章节':<8} {'状态':<12} {'草稿字':>7} {'成稿字':>7} {'审计':>8} {'AI 味':>6} {'事实':>5} {'TRUTH':>6} {'修订':>4}")
    print("-" * 80)

    # 一次性拉 journal 里的 revise 计数，避免每章 IO
    try:
        from infra.storage.evolution_journal import journal_stats
        revision_rounds = journal_stats(args.project).get("revision_rounds") or {}
    except Exception:
        revision_rounds = {}

    total_final_chars = 0
    audit_scores: list[int] = []
    total_facts = 0
    total_truth_ops = 0
    for n in sorted(ch_nums):
        cid = f"ch{n:03d}"
        st = proj.load_state(args.project, cid)
        draft = chapters_dir / f"{cid}.md"
        polished = chapters_dir / f"{cid}_polished.md"
        audit = reviews_dir / f"{cid}_audit26.md"
        obs_file = obs_dir / f"{cid}_facts.json"
        refl_file = refl_dir / f"{cid}_delta.json"
        draft_chars = len(draft.read_text(encoding="utf-8")) if draft.exists() else 0
        final_chars = len(polished.read_text(encoding="utf-8")) if polished.exists() else 0
        total_final_chars += final_chars
        audit_score = "-"
        ai_hits = "-"
        if audit.exists():
            txt = audit.read_text(encoding="utf-8")
            m = re.search(r"总分[^\d]*(\d+)\s*/\s*(\d+)", txt)
            if m:
                audit_score = f"{m.group(1)}/{m.group(2)}"
                try:
                    audit_scores.append(int(m.group(1)))
                except ValueError:
                    pass
            m = re.search(r"AI\s*味命中[:：=]?\s*(\d+)", txt)
            if m:
                ai_hits = m.group(1)
        # 事实数
        facts_count: int | str = "-"
        if obs_file.exists():
            try:
                data = json.loads(obs_file.read_text(encoding="utf-8"))
                facts_count = (
                    len(data.get("new_characters") or []) +
                    len(data.get("new_locations") or []) +
                    len(data.get("new_props") or []) +
                    len(data.get("time_markers") or []) +
                    len(data.get("hooks_planted") or []) +
                    len(data.get("hooks_resolved") or [])
                )
                total_facts += int(facts_count)
            except (json.JSONDecodeError, ValueError):
                pass
        # TRUTH 变更次数
        truth_ops: int | str = "-"
        if refl_file.exists():
            try:
                data = json.loads(refl_file.read_text(encoding="utf-8"))
                truth_ops = sum(len(v) for v in (data.get("updates") or {}).values())
                total_truth_ops += int(truth_ops)
            except (json.JSONDecodeError, ValueError):
                pass
        print(
            f"{cid:<8} {st.status.value:<12} {draft_chars:>7} {final_chars:>7} "
            f"{audit_score:>8} {ai_hits:>6} {facts_count!s:>5} {truth_ops!s:>6} "
            f"{revision_rounds.get(n, 0):>4}"
        )

    print("-" * 80)
    print(f"共 {len(ch_nums)} 章，成稿总字数 {total_final_chars:,}")
    print(f"累计事实 {total_facts} 条 · TRUTH 累计变更 {total_truth_ops} 次")
    if audit_scores:
        avg = sum(audit_scores) / len(audit_scores)
        print(f"平均审计分：{avg:.1f}/260（{len(audit_scores)} 章有审计）")
    return 0


def cmd_doctor(_args) -> int:
    ok = True
    print("=== v9 环境自检 ===")
    for var in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"):
        val = os.getenv(var)
        if val:
            display = val[:12] + "..." if var == "LLM_API_KEY" else val
            print(f"  ✓ {var} = {display}")
        else:
            print(f"  ✗ {var} 未设置")
            ok = False
    v7 = os.getenv("NF_V7_ROOT", "")
    if v7 and Path(v7).exists():
        print(f"  ℹ v7 归档目录 {v7}（仅参考，v8 已完全独立）")
    # 试加载 openai
    try:
        import openai  # noqa
        print(f"  ✓ openai SDK {openai.__version__}")
    except ImportError:
        print("  ✗ openai SDK 未安装：pip install openai")
        ok = False
    # 试加载一个 prompt
    try:
        from infra.prompt_loader import load_prompt
        load_prompt("chapter/draft_deep")
        print("  ✓ prompts/ 加载正常")
    except Exception as e:
        print(f"  ✗ prompt 加载失败：{e}")
        ok = False
    return 0 if ok else 1


def cmd_intent(args) -> int:
    from domain.intent import compile_intent, save_intent
    root = _resolve_project(args.project)
    if not root.exists():
        print(f"❌ 项目不存在：{root}", file=sys.stderr)
        return 2
    it = compile_intent(root, args.ch)
    p = save_intent(root, it)
    print(f"✅ 意图已编译：{p}")
    print(f"   {it.summary()}")
    if it.hooks_to_plant:
        print(f"   要埋 {len(it.hooks_to_plant)} 个新钩子")
    if it.hooks_to_resolve:
        print(f"   要兑现 {len(it.hooks_to_resolve)} 个旧钩子: {it.hooks_to_resolve}")
    return 0


def cmd_context(args) -> int:
    from domain.context import compile_context, save_context
    from domain.intent import load_intent
    root = _resolve_project(args.project)
    if not root.exists():
        print(f"❌ 项目不存在：{root}", file=sys.stderr)
        return 2
    intent = load_intent(root, args.ch)
    if intent is None:
        print("ℹ 未找到 intent，将无 intent 指导编译上下文（建议先跑 intent）")
    ctx = compile_context(root, args.ch, intent=intent)
    p = save_context(root, ctx)
    print(f"✅ 上下文已编译：{p}")
    print(f"   {ctx.summary()}")
    return 0


def cmd_card(args) -> int:
    from domain.chapter_card import generate_card, save_card
    from domain.context import load_context
    from domain.intent import load_intent
    root = _resolve_project(args.project)
    if not root.exists():
        print(f"❌ 项目不存在：{root}", file=sys.stderr)
        return 2
    intent = load_intent(root, args.ch)
    ctx = load_context(root, args.ch)
    if intent is None or ctx is None:
        print("⚠ intent 或 context 缺失，卡片质量会显著下降（建议先跑 intent + context）")
    card = generate_card(
        root, args.ch,
        intent=intent, context=ctx,
        target_wc=args.target_wc,
        total_chapters=args.total_chapters,
    )
    p = save_card(root, card)
    print(f"✅ 写作卡已生成：{p}")
    print(f"   模型 {card.model} · 耗时 {card.latency_s}s")
    errs = card.validate()
    if errs:
        print(f"   ⚠ 字段不完整：{', '.join(errs)}")
    print()
    print(card.summary())
    return 0


def cmd_cost(_args) -> int:
    from collections import defaultdict
    proj_root = Path(os.getenv("NF_PROJECT_ROOT", "./BOOKS")).resolve()
    ledger = proj_root / "_global" / "cost_ledger.jsonl"
    if not ledger.exists():
        print("(无成本记录)")
        return 0
    by_model: dict = defaultdict(lambda: {"calls": 0, "in": 0, "out": 0})
    total_calls = 0
    for line in ledger.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        m = rec["model"]
        by_model[m]["calls"] += 1
        by_model[m]["in"] += rec.get("prompt_tokens", 0)
        by_model[m]["out"] += rec.get("completion_tokens", 0)
        total_calls += 1
    print(f"=== 成本汇总（共 {total_calls} 次调用）===")
    print(f"{'model':<30} {'calls':>6} {'in_tokens':>10} {'out_tokens':>10}")
    for m, d in sorted(by_model.items()):
        print(f"{m:<30} {d['calls']:>6} {d['in']:>10} {d['out']:>10}")
    return 0


def cmd_summary(args) -> int:
    """滚动前文摘要 → RUNTIME/summaries/upto_ch{N:03d}.json"""
    from domain.summary import summarize_chapters, key_facts
    root = _resolve_project(args.project)
    if not root.exists():
        print(f"❌ 项目不存在：{root}", file=sys.stderr)
        return 2
    sm = summarize_chapters(
        root, args.up_to,
        mode=args.mode,
        window_size=args.window,
        force=args.force,
    )
    print(f"✅ 滚动摘要已生成/加载：截至 ch{args.up_to}")
    print(f"   {sm.summary()}")
    if sm.overall_arc:
        print(f"   主线：{sm.overall_arc}")
    if sm.active_conflicts:
        print(f"   活跃冲突 {len(sm.active_conflicts)} 条：")
        for c in sm.active_conflicts:
            print(f"     · {c}")
    if sm.recent_hooks:
        print(f"   未兑现钩子 {len(sm.recent_hooks)} 条：")
        for h in sm.recent_hooks:
            print(f"     · [{h.get('urgency', 'mid')}] {h.get('id', '')}: {h.get('description', '')}")
    if sm.suggested_focus:
        print(f"   建议聚焦：{sm.suggested_focus}")
    if args.facts:
        kf = key_facts(root, args.up_to)
        if kf:
            print(f"\n   key_facts（{len(kf)} 条）：")
            for x in kf:
                print(f"     · {x}")
    return 0


def cmd_timeline(args) -> int:
    """时间线校验 → RUNTIME/timeline/upto_ch{N:03d}.json"""
    from domain.timeline import check_timeline
    root = _resolve_project(args.project)
    if not root.exists():
        print(f"❌ 项目不存在：{root}", file=sys.stderr)
        return 2
    report = check_timeline(
        root, args.up_to,
        llm_fallback=args.llm_fallback,
        force=args.force,
    )
    print(f"✅ 时间线校验完成：截至 ch{args.up_to}")
    print(f"   {report.summary()}")
    if report.inconsistencies:
        print(f"\n   矛盾列表：")
        for inc in report.inconsistencies:
            print(f"     · [{inc.severity}] ch{inc.chapter}: {inc.description}")
            if inc.evidence:
                print(f"       证据：{'  |  '.join(inc.evidence)}")
    else:
        print(f"   ✓ 未发现矛盾")
    highs = report.high_severity()
    if highs:
        print(f"\n   ⚠ 有 {len(highs)} 条 severity=high 的矛盾，建议先修复再继续写")
        return 1
    return 0


# ---------------------------------------------------------------------------
def cmd_genre(args) -> int:
    from domain.genre import list_available_genres, load_genre_rules
    if args.list or not args.show:
        genres = list_available_genres()
        if not genres:
            print("（未安装任何题材，配置目录 config/genres/*.yaml）")
            return 0
        print("可用题材：")
        for g in genres:
            print(f"  · {g}")
        return 0
    try:
        rules = load_genre_rules(args.show)
    except (FileNotFoundError, ValueError) as e:
        print(f"❌ {e}")
        return 1
    print(f"# 题材：{args.show}")
    print(f"必需元素：{', '.join(rules.required_elements) or '（无）'}")
    print(f"禁区元素：{', '.join(rules.forbidden_elements) or '（无）'}")
    print(f"语气提示：{', '.join(rules.tone_hints) or '（无）'}")
    print(f"节奏提示：{', '.join(rules.pacing_hints) or '（无）'}")
    if rules.example_hooks:
        print("示例钩子：")
        for h in rules.example_hooks:
            print(f"  - {h}")
    return 0


def cmd_anti_detect(args) -> int:
    from domain import project as proj
    from domain.anti_detect import scan_text, rewrite_hits
    root = _resolve_project(args.project)
    # 读源稿
    if args.source == "revised":
        p = root / "CHAPTERS" / f"ch{args.ch:03d}_revised.md"
    elif args.source == "polished":
        p = root / "CHAPTERS" / f"ch{args.ch:03d}_polished.md"
    else:
        p = root / "CHAPTERS" / f"ch{args.ch:03d}.md"
    if not p.exists():
        print(f"❌ 找不到源稿：{p}")
        return 1
    text = p.read_text(encoding="utf-8")
    report = scan_text(text)
    print(f"扫描 {p.name}（{len(text)} 字）")
    print(f"  L1 硬禁词命中：{report.tier1_count}")
    print(f"  L2 高风险命中：{report.tier2_count}")
    print(f"  L3 可疑填充：{report.tier3_count}")
    if report.hits[:5]:
        print("  前 5 条命中：")
        for h in report.hits[:5]:
            print(f"    · [L{h.tier}] {h.term} @ pos={h.position}")
    if args.rewrite and (report.tier1_count or report.tier2_count):
        print("→ LLM 改写 L1+L2 命中处...")
        try:
            new_text = rewrite_hits(text, report, target_tiers=(1, 2))
        except Exception as e:
            print(f"❌ 改写失败：{e}")
            return 1
        out = root / "CHAPTERS" / f"ch{args.ch:03d}_antidetect.md"
        out.write_text(new_text, encoding="utf-8")
        print(f"✅ 已写：{out}")
        # 复扫
        r2 = scan_text(new_text)
        print(f"复扫：L1={r2.tier1_count} L2={r2.tier2_count} L3={r2.tier3_count}")
    return 0


# ---------------------------------------------------------------------------
# v9 编辑部
# ---------------------------------------------------------------------------
def cmd_v9_write(args) -> int:
    from domain_v9 import pipeline_v9

    root = _resolve_project(args.project)

    # intent 兜底：--intent 未给则读 RUNTIME/intents/ch{N:03d}.json
    intent_text = args.intent or ""
    if not intent_text:
        intent_fp = root / "RUNTIME" / "intents" / f"ch{args.ch:03d}.json"
        if intent_fp.exists():
            try:
                data = json.loads(intent_fp.read_text(encoding="utf-8"))
                intent_text = json.dumps(data, ensure_ascii=False, indent=2)
            except Exception as e:
                print(f"⚠️  读 intent 失败：{e}", file=sys.stderr)
    if not intent_text:
        print("❌ 未提供 --intent 且未找到 RUNTIME/intents/ch{N}.json", file=sys.stderr)
        return 2

    souls = [x.strip() for x in (args.souls or "").split(",") if x.strip()]

    res = pipeline_v9.write_chapter_v9(
        root,
        chapter_num=args.ch,
        chapter_intent=intent_text,
        target_words=args.target_words,
        preset=args.preset,
        prev_summary=args.prev_summary or "",
        characters_ctx=args.characters_ctx or "",
        soul_char_names=souls or None,
        soul_depth=args.soul_depth,
    )
    print(f"✅ v9 章节已写：{res['final_path']}")
    print(f"   preset={res['preset']} mode={res['mode']} words={res['word_count']}")
    print(f"   trace：{res['trace_path']}")
    return 0


def cmd_v9_audit(args) -> int:
    from domain_v9 import pipeline_v9

    root = _resolve_project(args.project)
    try:
        out = pipeline_v9.audit_chapter_v9(
            root,
            chapter_num=args.ch,
            target_words=args.target_words,
            revision_count=args.revision_count,
            use_v9_draft=not args.use_v8_draft,
            skip_llm_audit=args.skip_llm_audit,
            include_layer_check=args.with_layer_check,
        )
    except FileNotFoundError as e:
        print(f"❌ {e}", file=sys.stderr)
        return 2

    meta = out["metacog"]
    print(f"✅ v9 audit ch{args.ch:03d} 完成  source={out['source_file']}")
    print(f"   健康：{'✅' if meta['healthy'] else '⚠️ 失衡'}")
    imbs = meta.get("imbalances", [])
    hints = meta.get("fix_hints", [])
    if imbs:
        print(f"   失衡（{len(imbs)}）：")
        for i in imbs:
            desc = i.get("description") or i.get("kind") or i.get("type") or ""
            print(f"     - [{i.get('type', '?')}] {desc}")
    if hints:
        print(f"   修复建议（{len(hints)}）：")
        for h in hints:
            print(f"     - {h.get('role', '?')}: {h.get('hint', '')}")
    if out.get("layer_check"):
        lc = out["layer_check"]
        healthy = lc.get("summary", {}).get("healthy") if isinstance(lc, dict) else None
        print(f"   五层一致性：{'✅' if healthy else '⚠️ 有断裂'}")
    print(f"   报告已落：RUNTIME/metacog/ch{args.ch:03d}.json")
    return 0


def cmd_v9_full(args) -> int:
    from domain_v9 import pipeline_v9

    root = _resolve_project(args.project)
    active_chars = [x.strip() for x in (args.active_chars or "").split(",") if x.strip()]
    souls = [x.strip() for x in (args.souls or "").split(",") if x.strip()]

    try:
        result = pipeline_v9.run_full_pipeline_v9(
            root, chapter_num=args.ch,
            target_words=args.target_words,
            preset=args.preset,
            active_chars=active_chars or None,
            soul_char_names=souls or None,
            soul_depth=args.soul_depth,
            do_panel=args.do_panel,
            do_llm_audit=args.do_llm_audit,
            anti_detect_rewrite=args.anti_detect_rewrite,
            skip_preflight=args.skip_preflight,
        )
    except Exception as e:
        print(f"❌ v9-full 失败：{e}", file=sys.stderr)
        return 2

    rep = result["report"]
    print(f"✅ v9 全链路 ch{args.ch:03d} 完成")
    print(f"   prep 步骤：{' → '.join(rep['prep_steps'])}")
    print(f"   写章：preset={rep['preset']}  字数={rep['word_count']}  {rep['final_path']}")
    print(f"   metacog 健康：{'✅' if rep['metacog_healthy'] else '⚠️'}")
    ad = rep.get("anti_detect") or {}
    if ad:
        print(f"   禁词扫描：L1={ad.get('tier1', 0)} L2={ad.get('tier2', 0)} L3={ad.get('tier3', 0)}  "
              f"{'✅通过' if ad.get('passed') else '⚠️超标'}")
    print(f"   finalize 步骤：{' → '.join(rep['finalize_steps'])}")

    # reflect-truth 详情：让"章章相扣"真的可见
    rt = rep.get("reflect_truth")
    rt_err = rep.get("reflect_truth_error")
    if rt:
        ops = rt.get("total_ops", 0)
        applied = rt.get("applied") or {}
        touched = rt.get("files_touched") or []
        if ops > 0 and applied:
            files_str = " ".join(f"{k}+{v}" for k, v in applied.items())
            print(f"   TRUTH 沉淀：{ops} ops → {files_str}")
        elif ops > 0:
            print(f"   TRUTH 沉淀：{ops} ops 拟写入 {','.join(touched)}（apply 返回空，检查磁盘）")
        else:
            print(f"   TRUTH 沉淀：本章无新增事实")
    elif rt_err:
        print(f"   ⚠️  TRUTH 沉淀失败：{rt_err[:120]}")
    elif "reflect-truth" not in rep["finalize_steps"]:
        print(f"   ⚠️  TRUTH 沉淀未执行（可能 observe 失败）")

    # timeline 详情：让世界观矛盾早暴露
    tl = rep.get("timeline")
    tl_err = rep.get("timeline_error")
    if tl:
        highs = tl.get("high_severity_count", 0)
        events = tl.get("events_count", 0)
        incs = tl.get("inconsistencies_count", 0)
        icon = "⚠️" if highs > 0 else "✅"
        print(f"   时间线：{icon} 事件={events} 矛盾={incs} 高危={highs}")
        for item in tl.get("high_severity_items", [])[:3]:
            print(f"     · ch{item['chapter']}: {item['desc']}")
    elif tl_err:
        print(f"   ⚠️  时间线校验失败：{tl_err[:120]}")

    # layer.evolve 报错（不阻塞主流程但要可见）
    le_err = rep.get("layer_evolve_error")
    if le_err:
        print(f"   ⚠️  layer.evolve 失败（不阻塞）：{le_err[:120]}")

    print(f"   报告：{result['report_path']}")
    return 0


def cmd_v9_kb(args) -> int:
    from domain_v9.knowledge import KnowledgeStore, ingest_observation

    root = _resolve_project(args.project)
    db_path = root / "RUNTIME" / "knowledge.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)

    if args.action == "init":
        with KnowledgeStore(db_path):
            pass
        print(f"✅ 知识库已建：{db_path}")
        return 0

    if args.action == "ingest":
        # 扫 RUNTIME/observations/ 全部章节
        obs_dir = root / "RUNTIME" / "observations"
        if not obs_dir.exists():
            print(f"❌ 无 observations 目录：{obs_dir}", file=sys.stderr)
            return 2
        total = {"characters": 0, "events": 0, "foreshadowings": 0, "payoffs": 0, "relationships": 0}
        with KnowledgeStore(db_path) as store:
            for fp in sorted(obs_dir.glob("ch*.json")):
                # 从文件名抠章号
                try:
                    ch_num = int(fp.stem.replace("ch", "").lstrip("0") or "0")
                except ValueError:
                    continue
                stats = ingest_observation(store, root, ch_num)
                for k, v in stats.items():
                    total[k] = total.get(k, 0) + v
                print(f"  ch{ch_num:03d}: {stats}")
        print(f"✅ 全量 ingest 完成  合计：{total}")
        return 0

    if args.action == "list":
        table = args.table or "characters"
        with KnowledgeStore(db_path) as store:
            cur = store.conn.execute(f"SELECT * FROM {table} LIMIT 100")
            rows = cur.fetchall()
            cols = [d[0] for d in cur.description]
        print(f"{table}（{len(rows)} 行，最多显示 100）")
        for row in rows:
            print("  " + " | ".join(f"{c}={row[i]}" for i, c in enumerate(cols)))
        return 0

    if args.action == "check":
        with KnowledgeStore(db_path) as store:
            issues = []
            # 检查：未回收的伏笔
            cur = store.conn.execute(
                "SELECT id, description, planted_chapter FROM foreshadowings WHERE status='open'"
            )
            open_fs = cur.fetchall()
            if open_fs:
                issues.append(f"⚠️ {len(open_fs)} 个未回收伏笔")
                for id_, desc, ch in open_fs[:5]:
                    issues.append(f"    - #{id_} ch{ch:03d}: {desc[:40]}")
            if not issues:
                print("✅ 一致性检查通过")
            else:
                print("\n".join(issues))
        return 0

    print(f"❌ 未知动作：{args.action}", file=sys.stderr)
    return 2


def cmd_panel(args) -> int:
    from domain import project as proj
    from domain.reader_panel import panel_review, save_panel
    root = _resolve_project(args.project)
    p = root / "CHAPTERS" / f"ch{args.ch:03d}.md"
    if not p.exists():
        print(f"❌ 找不到章节稿：{p}")
        return 1
    text = p.read_text(encoding="utf-8")
    personas = [x.strip() for x in args.personas.split(",") if x.strip()] or None
    report = panel_review(text, chapter_num=args.ch, personas=personas)
    out = save_panel(root, report)
    print(f"✅ 面板报告已写：{out}")
    for pr in report.persona_reviews:
        print(f"\n【{pr.role}】{pr.verdict}")
        if pr.highlights:
            print(f"  亮点：{'; '.join(pr.highlights[:2])}")
        if pr.concerns:
            print(f"  问题：{'; '.join(pr.concerns[:2])}")
        if pr.quotable_line:
            print(f"  金句：{pr.quotable_line}")
    return 0


# ---------------------------------------------------------------------------
COMMANDS = {
    "init": cmd_init, "write": cmd_write, "review": cmd_review,
    "polish": cmd_polish, "audit": cmd_audit, "reflect": cmd_reflect,
    "revise": cmd_revise, "reaudit": cmd_reaudit, "journal": cmd_journal,
    "observe": cmd_observe, "reflect-truth": cmd_reflect_truth,
    "layer": cmd_layer, "character-drive": cmd_character_drive,
    "characters": cmd_characters, "plot-plan": cmd_plot_plan, "topic-plan": cmd_topic_plan, "radar": cmd_radar, "state": cmd_state, "book": cmd_book,
    "intent": cmd_intent, "context": cmd_context, "card": cmd_card,
    "summary": cmd_summary, "timeline": cmd_timeline,
    "genre": cmd_genre, "anti-detect": cmd_anti_detect, "panel": cmd_panel,
    "v9-write": cmd_v9_write, "v9-audit": cmd_v9_audit, "v9-kb": cmd_v9_kb,
    "v9-full": cmd_v9_full,
    "doctor": cmd_doctor, "cost": cmd_cost,
}


def _now() -> str:
    from infra.storage import now_iso
    return now_iso()


def _resolve_project(name: str) -> Path:
    from infra import storage
    return storage.project_path(name)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    setup_logging(level="DEBUG" if args.verbose else None)
    return COMMANDS[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
