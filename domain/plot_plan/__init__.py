"""domain/plot_plan — 主线骨架规划。

作用：读 world.md / character_matrix.json / briefing → LLM 生成前 N 章骨架 → 写 plot.md。

流程：
    1. `plan_chapters(project, chapters=10)` —— LLM 出 N 章骨架
    2. `save_plot(project, skeleton, chapters)` —— 写入 TRUTH/plot.md（保留 reflector 追加的钩子）

设计取舍：
- plot.md 分两段：`## Main Skeleton`（本模块写）+ `## Chapter N`（reflector 追加），互不覆盖
- 每次 plot-plan 覆盖 `## Main Skeleton` 段，reflector 追加段保留
- LLM 返回按 chapter 排序（我们做二次排序防止乱序）
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from infra.llm import get_client
from infra.prompt_loader import load_prompt
from infra.json_utils import extract_json_array

logger = logging.getLogger(__name__)


SKELETON_HEADER = "## Main Skeleton"
"""plot.md 里主线骨架段的标记。plot-plan 覆盖这段；reflector 追加在这段之后。"""


@dataclass
class ChapterSkeleton:
    chapter: int
    title: str
    goal: str
    beat: list[str] = field(default_factory=list)
    hook_setup: list[str] = field(default_factory=list)
    hook_resolve: list[str] = field(default_factory=list)
    time_anchor: str = ""
    location: str = ""
    conflict: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


def _project_root(project: str | Path) -> Path:
    from infra import storage
    if isinstance(project, Path):
        return project
    return storage.project_path(str(project))


def _read_briefing(root: Path) -> str:
    """读 briefing.json 转成人类可读的段。"""
    from domain import project as proj
    try:
        data = proj.load_briefing(root)
    except Exception:
        data = {}
    if not data:
        return "（未提供 briefing）"
    lines = []
    for key in ("genre", "title", "brief", "protagonist", "premise", "notes"):
        v = data.get(key)
        if v:
            lines.append(f"- {key}: {v}")
    return "\n".join(lines) if lines else json.dumps(data, ensure_ascii=False)


def _read_world(root: Path) -> str:
    p = root / "TRUTH" / "world.md"
    if not p.exists():
        raise FileNotFoundError(f"world.md 不存在：{p}。先补写世界观再规划主线。")
    return p.read_text(encoding="utf-8")


def _read_characters(root: Path) -> str:
    p = root / "TRUTH" / "character_matrix.json"
    if not p.exists():
        raise FileNotFoundError(f"character_matrix.json 不存在：{p}。先跑 characters 命令。")
    return p.read_text(encoding="utf-8")


def _read_genre(root: Path) -> str:
    """从 briefing.json 读 genre，否则返回 tomato。"""
    from domain import project as proj
    try:
        data = proj.load_briefing(root)
        return str(data.get("genre", "tomato"))
    except Exception:
        return "tomato"


def plan_chapters(
    project: str | Path,
    chapters: int = 10,
) -> list[ChapterSkeleton]:
    """LLM 生成前 N 章骨架。"""
    root = _project_root(project)
    world = _read_world(root)
    characters = _read_characters(root)
    briefing = _read_briefing(root)
    genre = _read_genre(root)

    tmpl = load_prompt("plot/plan")
    prompt = tmpl.render(
        chapters=chapters,
        world=world,
        characters=characters,
        briefing=briefing,
        genre=genre,
    )
    client = get_client()
    resp = client.complete_full(
        prompt=prompt,
        role="plot_plan",
        system="你是网文主线设计师。严格输出 JSON 数组，不加前后文，不加 markdown 围栏。",
    )
    raw = resp.get("content", "") if isinstance(resp, dict) else str(resp)

    logger.info(
        "plot_plan LLM 返回 content=%d 字符 finish=%s reasoning=%d 字符",
        len(raw),
        resp.get("finish_reason") if isinstance(resp, dict) else "?",
        len(resp.get("reasoning_content") or "") if isinstance(resp, dict) else 0,
    )
    if len(raw) < 50:
        logger.warning("plot_plan LLM 返回内容过短，raw=%r", raw)

    try:
        payload = extract_json_array(raw)
    except ValueError as e:
        raise RuntimeError(f"plot_plan LLM 输出无法解析为 JSON 数组：{e}\n原始输出前 400 字：{raw[:400]}")

    skeletons: list[ChapterSkeleton] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        try:
            ch = int(item.get("chapter", 0))
        except (ValueError, TypeError):
            continue
        if ch <= 0:
            continue
        skeletons.append(ChapterSkeleton(
            chapter=ch,
            title=str(item.get("title", "")),
            goal=str(item.get("goal", "")),
            beat=[str(x) for x in item.get("beat", []) if x],
            hook_setup=[str(x) for x in item.get("hook_setup", []) if x],
            hook_resolve=[str(x) for x in item.get("hook_resolve", []) if x],
            time_anchor=str(item.get("time_anchor", "")),
            location=str(item.get("location", "")),
            conflict=str(item.get("conflict", "")),
            raw=item,
        ))

    skeletons.sort(key=lambda s: s.chapter)
    return skeletons


def _format_skeleton_section(skeletons: list[ChapterSkeleton]) -> str:
    """把 skeletons 序列化成 markdown。"""
    lines = [SKELETON_HEADER, ""]
    lines.append(f"> 由 `plot-plan` 生成的前 {len(skeletons)} 章骨架。每次 plot-plan 覆盖本段。")
    lines.append(f"> 章末 reflector 追加的钩子在下方 `## Chapter N` 段落。")
    lines.append("")

    for s in skeletons:
        lines.append(f"### Ch{s.chapter:03d} · {s.title}")
        if s.time_anchor:
            lines.append(f"- **时间**：{s.time_anchor}")
        if s.location:
            lines.append(f"- **地点**：{s.location}")
        if s.conflict:
            lines.append(f"- **冲突**：{s.conflict}")
        if s.goal:
            lines.append(f"- **目标**：{s.goal}")
        if s.beat:
            lines.append(f"- **节拍**：")
            for b in s.beat:
                lines.append(f"    - {b}")
        if s.hook_setup:
            lines.append(f"- **埋钩**：")
            for h in s.hook_setup:
                lines.append(f"    - {h}")
        if s.hook_resolve:
            lines.append(f"- **兑现**：")
            for h in s.hook_resolve:
                lines.append(f"    - {h}")
        lines.append("")

    return "\n".join(lines)


def save_plot(
    project: str | Path,
    skeletons: list[ChapterSkeleton],
) -> Path:
    """把 skeletons 写进 plot.md 的 `## Main Skeleton` 段，保留 reflector 追加的部分。"""
    root = _project_root(project)
    plot_path = root / "TRUTH" / "plot.md"
    plot_path.parent.mkdir(parents=True, exist_ok=True)

    old_text = plot_path.read_text(encoding="utf-8") if plot_path.exists() else ""
    header_lines: list[str] = []
    tail_lines: list[str] = []

    # 分三段：文件头（title/引言） + Main Skeleton（覆盖） + Chapter N reflector 追加段
    if old_text:
        # 找 SKELETON_HEADER 或 "## Chapter"
        skel_idx = old_text.find(SKELETON_HEADER)
        chap_idx = old_text.find("\n## Chapter ")
        if skel_idx >= 0:
            header_text = old_text[:skel_idx].rstrip() + "\n"
            # 骨架段结束：找下一个 "## " 顶级章节（Chapter）或到文件末尾
            after_skel = old_text[skel_idx:]
            chap_after = after_skel.find("\n## Chapter ")
            if chap_after >= 0:
                tail_text = after_skel[chap_after:].lstrip("\n")
            else:
                tail_text = ""
        elif chap_idx >= 0:
            header_text = old_text[:chap_idx].rstrip() + "\n"
            tail_text = old_text[chap_idx:].lstrip("\n")
        else:
            header_text = old_text.rstrip() + "\n"
            tail_text = ""
    else:
        header_text = "# Plot\n\n> 主线剧情节点、章节梗概、伏笔埋设/兑现\n> 每章末由 reflector 追加钩子清单。\n\n\n"
        tail_text = ""

    skeleton_section = _format_skeleton_section(skeletons)

    new_text = header_text + "\n" + skeleton_section + "\n" + tail_text
    # 归一化连续空行
    while "\n\n\n" in new_text:
        new_text = new_text.replace("\n\n\n", "\n\n")
    plot_path.write_text(new_text.rstrip() + "\n", encoding="utf-8")
    return plot_path


__all__ = [
    "ChapterSkeleton",
    "plan_chapters",
    "save_plot",
    "SKELETON_HEADER",
]
