#!/usr/bin/env python3
"""多章连跑 — ch2/ch3 自动带上前情 + reflect 规则。

用法::
    python3 scripts/multi_chapter.py <project> --from 2 --to 3
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
BOOKS = ROOT / "BOOKS"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _last_para(text: str, n: int = 3) -> str:
    """取文本最后 n 段，作为下一章的紧邻前情。"""
    paras = [p for p in text.split("\n\n") if p.strip() and not p.startswith("#")]
    return "\n\n".join(paras[-n:])


def _sh(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    print(f"$ {' '.join(cmd)}", flush=True)
    return subprocess.run(cmd, cwd=ROOT, **kw)


# ------ 章节规划（写成表，方便调整）--------
CHAPTERS = {
    1: {
        "title": "拂晓",
        "intent": "程序员陈默凌晨在公司调试，看到同事屏幕闪过不该有的人影。",
        "card": "开场通宵办公室。异样出现。主角犹豫。结尾要有让读者想翻下一章的钩子。",
    },
    2: {
        "title": "回声",
        "intent": "陈默从便利店回家后无法入睡，查看自己近三天的登录日志，发现有一段他不记得的活跃时间——那时他明明在睡觉。他试图向唯一还联系的大学同学发消息求证，但对方回复的语气不像本人。",
        "card": "地铁上/家中/凌晨的公寓。异样从公司外扩到日常生活。至少一处细节让读者怀疑：'不止他一个自己'。结尾钩子：另一个'他'在城市里做了什么。",
    },
    3: {
        "title": "两点",
        "intent": "陈默按照登录日志的时间戳，去了那台电脑真实连接过的第二处地点——一个24小时便利店的免费Wi-Fi。他在那里遇到店员——一个记得他但他不记得对方的年轻女孩，对方随口说的一句话，暴露了'另一个陈默'的存在方式。",
        "card": "凌晨便利店。人物首次登场（女店员）。信息交换而非独角戏。结尾：主角意识到威胁的规模比昨晚以为的大得多。",
    },
}


def build_context(project: str, chapter_num: int) -> str:
    """把 ch1..ch(n-1) 的信息拼成 context 字符串。"""
    parts = ["## 世界设定", "都市异能觉醒题材。主角陈默：程序员、疏离、观察者。已在 ch1 发现'第二个自己'。"]

    # 前情摘要（前一章 polished 尾段）
    prev = chapter_num - 1
    if prev >= 1:
        polished = BOOKS / project / "CHAPTERS" / f"ch{prev:03d}_polished.md"
        text = _read(polished)
        if text:
            parts.append(f"## 上一章（ch{prev}）结尾（原文最后三段）")
            parts.append(_last_para(text, 3))

    # reflect 规则（累积继承）
    playbook_parts = []
    for i in range(1, chapter_num):
        reflect = BOOKS / project / "RUNTIME" / f"ch{i:03d}_reflect.md"
        text = _read(reflect)
        if text:
            playbook_parts.append(f"### 来自 ch{i} 的规则")
            playbook_parts.append(text)
    if playbook_parts:
        parts.append("## Playbook（前面章节蒸馏出的写作规则，本章必须遵守）")
        parts.extend(playbook_parts)

    # 主角当前状态
    parts.append("## 主角当前状态")
    parts.append("陈默已经知道有'第二个自己'在城市里以他的身份活动。恐惧+失眠+职业性怀疑并存。")

    return "\n\n".join(parts)


def run_chapter(project: str, ch: int, mode: str = "deep") -> None:
    plan = CHAPTERS[ch]
    context = build_context(project, ch)
    print(f"\n{'=' * 70}\n📖 ch{ch}: {plan['title']}\n{'=' * 70}")
    print(f"context 长度: {len(context)} chars\n")

    # deep 模式：write 前先跑 character-drive，把决策拼进 context
    if mode == "deep":
        _sh([sys.executable, "-m", "cli.main", "character-drive", project,
             "--ch", str(ch)], check=False)  # 失败不阻塞主流程
        drive_json = BOOKS / project / "RUNTIME" / "character_drives" / f"ch{ch:03d}.json"
        if drive_json.exists():
            try:
                import json as _json
                data = _json.loads(drive_json.read_text(encoding="utf-8"))
                lines = ["## 角色驱动器（本章意图，write 时请让每个角色按此推进）"]
                for d in data.get("decisions", []):
                    lines.append(f"- **{d.get('character', '')}**")
                    if d.get("intent"):
                        lines.append(f"  · 本章意图：{d['intent']}")
                    if d.get("decide"):
                        lines.append(f"  · 决策倾向：{d['decide']}")
                if len(lines) > 1:
                    context = context + "\n\n" + "\n".join(lines)
                    print(f"↳ 角色驱动器拼入 context（+{len(lines)} 行）")
            except Exception as e:
                print(f"⚠ 角色驱动器结果解析失败：{e}")

        # 原生 intent → context → card 三段编译（不阻塞主流程）
        _sh([sys.executable, "-m", "cli.main", "intent", project,
             "--ch", str(ch)], check=False)
        _sh([sys.executable, "-m", "cli.main", "context", project,
             "--ch", str(ch)], check=False)
        card_res = _sh([sys.executable, "-m", "cli.main", "card", project,
                        "--ch", str(ch)], check=False)
        # 如果生成成功，把 card 作为 write 的 --card 输入
        card_json = BOOKS / project / "RUNTIME" / "cards" / f"ch{ch:03d}.json"
        if card_res.returncode == 0 and card_json.exists():
            try:
                import json as _json
                data = _json.loads(card_json.read_text(encoding="utf-8"))
                meta = data.get("meta", {}) or {}
                lines = [
                    f"[原生写作卡 · 三幕位置={meta.get('act_position', '?')} · 目标字数={meta.get('target_wc', '?')}]",
                    f"冲突: {data.get('conflict', '').strip()}",
                    f"爽点: {data.get('payoff', '').strip()}",
                    f"结算: {data.get('settlement', '').strip()}",
                    f"钩子: {data.get('hook', '').strip()}",
                    "",
                    "（人工卡兜底）",
                    plan["card"],
                ]
                plan = dict(plan)  # 局部覆盖，不改全局 CHAPTERS
                plan["card"] = "\n".join(lines)
                print(f"↳ 原生写作卡拼入 --card（{len(plan['card'])} chars）")
            except Exception as e:
                print(f"⚠ 原生写作卡解析失败，回退人工卡：{e}")

    # write
    _sh([
        sys.executable, "-m", "cli.main", "write", project,
        "--ch", str(ch), "--mode", mode,
        "--title", plan["title"],
        "--intent", plan["intent"],
        "--context", context,
        "--card", plan["card"],
    ], check=True)

    # review
    _sh([sys.executable, "-m", "cli.main", "review", project,
         "--ch", str(ch), "--mode", mode], check=True)

    # polish
    _sh([sys.executable, "-m", "cli.main", "polish", project, "--ch", str(ch)], check=True)

    # audit
    _sh([sys.executable, "-m", "cli.main", "audit", project, "--ch", str(ch)], check=True)

    # deep 模式：audit 后如果发现低分维度，自动 revise + reaudit（形成闭环）
    if mode == "deep":
        audit_md_path = BOOKS / project / "RUNTIME" / "reviews" / f"ch{ch:03d}_audit26.md"
        needs_revise = False
        if audit_md_path.exists():
            try:
                # 判断阈值：任一 26 维 < 8 触发修订
                from domain.revise import extract_issues_from_audit
                audit_md = audit_md_path.read_text(encoding="utf-8")
                _issues, weak = extract_issues_from_audit(audit_md)
                # 加一个 8 分阈值的扫描（extract 里用 6 分，这里更严格）
                import re as _re
                for m in _re.finditer(
                    r"^\|\s*[^\|]+?\s*\|\s*(\d+(?:\.\d+)?)\s*\|",
                    audit_md, flags=_re.MULTILINE,
                ):
                    try:
                        if float(m.group(1)) < 8:
                            needs_revise = True
                            break
                    except ValueError:
                        continue
            except Exception as e:
                print(f"⚠ audit 分析失败，跳过 revise：{e}")

        if needs_revise:
            print(f"↳ 检测到低分维度（<8），触发 revise + reaudit 闭环")
            r1 = _sh([sys.executable, "-m", "cli.main", "revise", project,
                      "--ch", str(ch)], check=False)
            if r1.returncode == 0:
                _sh([sys.executable, "-m", "cli.main", "reaudit", project,
                     "--ch", str(ch)], check=False)
        else:
            print(f"↳ audit 各维均 ≥ 8，跳过 revise")

    # deep 模式：audit 之后自动跑 observe + reflect-truth（原生 v8 闭环）
    if mode == "deep":
        _sh([sys.executable, "-m", "cli.main", "observe", project, "--ch", str(ch)], check=True)
        _sh([sys.executable, "-m", "cli.main", "reflect-truth", project, "--ch", str(ch)], check=True)

    # reflect (playbook)
    _sh([sys.executable, "-m", "cli.main", "reflect", project, "--ch", str(ch)], check=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("--from", dest="frm", type=int, default=2)
    ap.add_argument("--to", type=int, default=3)
    ap.add_argument("--mode", default="deep")
    args = ap.parse_args()

    for ch in range(args.frm, args.to + 1):
        if ch not in CHAPTERS:
            print(f"❌ ch{ch} 未在 CHAPTERS 表中定义", file=sys.stderr)
            return 2
        run_chapter(args.project, ch, args.mode)
    return 0


if __name__ == "__main__":
    sys.exit(main())
