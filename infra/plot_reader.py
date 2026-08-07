"""infra/plot_reader — 从 TRUTH/plot.md 精确抠 `### Ch{N:03d}` 段和 `## Main Skeleton` 段。

用途：让 intent / context 阶段拿到"当章骨架"，而不是被关键词过滤掉。
"""
from __future__ import annotations

import re
from pathlib import Path


_CH_HEADER_RE = re.compile(r"^### Ch(\d{3})\s*·?\s*(.*)$", re.MULTILINE)


def read_chapter_skeleton(plot_md: str, chapter_num: int) -> str:
    """从 plot.md 抠出 `### Ch{N:03d} · <title>` 段落全文。

    找不到返回空串。段落终止于下一个 `### Ch` 或 `## ` 顶级标题。
    """
    if not plot_md:
        return ""

    tag = f"### Ch{chapter_num:03d}"
    idx = plot_md.find(tag)
    if idx < 0:
        return ""

    # 找下一个 `\n### Ch` 或 `\n## ` 作为终止
    tail_starts: list[int] = []
    for m in _CH_HEADER_RE.finditer(plot_md, idx + len(tag)):
        tail_starts.append(m.start())
        break
    next_top = plot_md.find("\n## ", idx + len(tag))
    if next_top >= 0:
        tail_starts.append(next_top + 1)

    end = min(tail_starts) if tail_starts else len(plot_md)
    return plot_md[idx:end].strip()


def read_main_skeleton_section(plot_md: str, max_chars: int = 6000) -> str:
    """从 plot.md 抠出 `## Main Skeleton` 整段，最长截 max_chars。

    找不到返回空串。段落终止于下一个 `## `（顶级章节，如 `## Chapter N`）。
    """
    if not plot_md:
        return ""

    marker = "## Main Skeleton"
    idx = plot_md.find(marker)
    if idx < 0:
        return ""

    # 找下一个 `\n## `（不是 `\n### `）作为终止
    search_from = idx + len(marker)
    while True:
        next_top = plot_md.find("\n## ", search_from)
        if next_top < 0:
            end = len(plot_md)
            break
        end = next_top + 1
        break

    text = plot_md[idx:end].strip()
    if len(text) > max_chars:
        text = text[:max_chars] + "\n...(truncated)"
    return text


def read_chapter_skeleton_from_project(project_root: Path, chapter_num: int) -> str:
    """从项目根读 plot.md 并抠 `### Ch{N}` 段，找不到返回空串。"""
    plot_path = project_root / "TRUTH" / "plot.md"
    if not plot_path.exists():
        return ""
    try:
        text = plot_path.read_text(encoding="utf-8")
    except OSError:
        return ""
    return read_chapter_skeleton(text, chapter_num)


__all__ = [
    "read_chapter_skeleton",
    "read_main_skeleton_section",
    "read_chapter_skeleton_from_project",
]
