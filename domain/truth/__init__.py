"""domain/truth — TRUTH 领域模型 + 原生 CRUD。

v8 使用 markdown TRUTH（reflector 决定的 6+1）::

    world / characters / plot / props / rules / timeline / canon

对外契约（domain 层，纯逻辑 + 通过 infra.storage 落盘，零 http/openai）::

    load_truth_file(project, name) -> str
    update_truth_file(project, name, content, chapter_hint=None) -> None
    list_truth_files(project) -> list[str]
    snapshot_truth(project, label) -> Path
    diff_truth(project, snapshot_id) -> str
"""
from __future__ import annotations

import difflib
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from infra import storage


# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
TRUTH_FILES: tuple[str, ...] = (
    "world",
    "characters",
    "plot",
    "props",
    "rules",
    "timeline",
    "canon",
)
TRUTH_MARKDOWN = "canon.md"  # 兼容旧名（v7 里 canon 是 md）


# ---------------------------------------------------------------------------
# dataclass —— TruthSnapshot（v8 原生：markdown 全景）
# ---------------------------------------------------------------------------
@dataclass
class TruthSnapshot:
    """一次快照下的真相文件全景。v8 用 markdown，7 个字段对应 6+1。"""

    world: str = ""
    characters: str = ""
    plot: str = ""
    props: str = ""
    rules: str = ""
    timeline: str = ""
    canon: str = ""

    def as_dict(self) -> dict[str, str]:
        return {k: getattr(self, k) for k in TRUTH_FILES}

    def coverage(self) -> dict[str, bool]:
        """哪些 truth 文件非空。"""
        return {k: bool((getattr(self, k) or "").strip()) for k in TRUTH_FILES}

    def health_score(self) -> float:
        c = self.coverage()
        return sum(c.values()) / len(c) if c else 0.0


# ---------------------------------------------------------------------------
# 路径工具
# ---------------------------------------------------------------------------
def _project_root(project: str | Path) -> Path:
    if isinstance(project, Path):
        return project
    return storage.project_path(str(project))


def _truth_dir(project: str | Path) -> Path:
    d = _project_root(project) / "TRUTH"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _normalize_name(name: str) -> str:
    """去掉 .md / .json 后缀，统一成 stem。"""
    n = name.strip()
    if n.endswith(".md"):
        n = n[:-3]
    elif n.endswith(".json"):
        n = n[:-5]
    return n


# ---------------------------------------------------------------------------
# CRUD —— 单文件
# ---------------------------------------------------------------------------
def load_truth_file(project: str | Path, name: str) -> str:
    """读某个 TRUTH 文件的全文，不存在返回 ''。

    name 可传 'world' / 'world.md' 均可。
    """
    stem = _normalize_name(name)
    p = _truth_dir(project) / f"{stem}.md"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def update_truth_file(
    project: str | Path,
    name: str,
    content: str,
    chapter_hint: int | None = None,
) -> None:
    """写 TRUTH 文件。

    - 不传 chapter_hint：**整文件覆盖**（atomic）。
    - 传 chapter_hint：把 content 当"本章要追加的段落"，追加到 `## Chapter N` section 下；
      同 section 已存在则直接接在末尾（**永不覆盖**已有条目）。
    """
    stem = _normalize_name(name)
    truth_dir = _truth_dir(project)
    p = truth_dir / f"{stem}.md"

    if chapter_hint is None:
        # 整文件覆盖
        storage.atomic_write_text(p, content if content.endswith("\n") else content + "\n")
        return

    # 追加模式，复用 reflector 的 `## Chapter N` 语义
    section = f"## Chapter {int(chapter_hint)}"
    existing = p.read_text(encoding="utf-8") if p.exists() else f"# {stem.title()}\n\n"
    if existing and not existing.endswith("\n"):
        existing += "\n"

    parts: list[str] = []
    if section not in existing:
        parts.append(f"\n{section}\n")
    parts.append(content.rstrip("\n"))
    chunk = "\n".join(parts) + "\n"
    storage.atomic_write_text(p, existing + chunk)


def list_truth_files(project: str | Path) -> list[str]:
    """列出 TRUTH 下已存在的 md（stem 排序后返回）。"""
    d = _truth_dir(project)
    out: list[str] = []
    for f in sorted(d.glob("*.md")):
        out.append(f.stem)
    return out


# ---------------------------------------------------------------------------
# 全景读取（reflector 也会用，这里给一份 dataclass 版本）
# ---------------------------------------------------------------------------
def read_snapshot(project: str | Path) -> TruthSnapshot:
    """把 6+1 个 TRUTH/*.md 读成 TruthSnapshot dataclass。"""
    return TruthSnapshot(**{k: load_truth_file(project, k) for k in TRUTH_FILES})


# ---------------------------------------------------------------------------
# 快照 + diff
# ---------------------------------------------------------------------------
def _snapshots_root(project: str | Path) -> Path:
    d = _project_root(project) / "RUNTIME" / "snapshots"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _make_snap_id(label: str) -> str:
    ts = datetime.now(timezone.utc).astimezone().strftime("%Y%m%d_%H%M%S")
    clean = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in label.strip()) or "snap"
    return f"truth_{ts}_{clean}"


def snapshot_truth(project: str | Path, label: str = "baseline") -> Path:
    """给当前 TRUTH 目录整体拍一份快照到 RUNTIME/snapshots/<snap_id>/TRUTH/。

    返回快照目录（不是 TRUTH 子目录）的绝对 Path。
    """
    src = _truth_dir(project)
    snaps = _snapshots_root(project)
    snap_id = _make_snap_id(label)
    snap_dir = snaps / snap_id
    snap_dir.mkdir(parents=True, exist_ok=True)
    dst = snap_dir / "TRUTH"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)

    # 元数据
    storage.write_json(
        snap_dir / "_truth_meta.json",
        {
            "kind": "truth",
            "snap_id": snap_id,
            "label": label,
            "files": sorted(f.name for f in dst.glob("*.md")),
            "created_at": storage.now_iso(),
        },
    )
    return snap_dir


def diff_truth(project: str | Path, snapshot_id: str) -> str:
    """当前 TRUTH vs 指定快照的 unified diff（合并所有 md）。

    找不到快照抛 FileNotFoundError。
    """
    snap_dir = _snapshots_root(project) / snapshot_id
    if not snap_dir.exists():
        raise FileNotFoundError(f"truth 快照不存在: {snapshot_id}")

    old_dir = snap_dir / "TRUTH"
    new_dir = _truth_dir(project)

    # 联合两边的 md 文件名
    names: set[str] = set()
    for d in (old_dir, new_dir):
        if d.exists():
            names.update(f.name for f in d.glob("*.md"))

    diff_chunks: list[str] = []
    for name in sorted(names):
        old_text = (old_dir / name).read_text(encoding="utf-8") if (old_dir / name).exists() else ""
        new_text = (new_dir / name).read_text(encoding="utf-8") if (new_dir / name).exists() else ""
        if old_text == new_text:
            continue
        diff_chunks.extend(
            difflib.unified_diff(
                old_text.splitlines(keepends=True),
                new_text.splitlines(keepends=True),
                fromfile=f"snapshot:{snapshot_id}/{name}",
                tofile=f"current/{name}",
                n=3,
            )
        )
    return "".join(diff_chunks)


__all__ = [
    "TRUTH_FILES",
    "TRUTH_MARKDOWN",
    "TruthSnapshot",
    "load_truth_file",
    "update_truth_file",
    "list_truth_files",
    "read_snapshot",
    "snapshot_truth",
    "diff_truth",
]
