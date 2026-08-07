"""infra/storage/snapshot — 写前快照 + 回滚。

比 domain/truth 的 snapshot 更"重"：
- domain/truth.snapshot_truth 只快照 TRUTH（用于 reflector 侧的诊断/diff）
- 这里的 snapshot_before_chapter 快照 CHAPTERS + TRUTH + STATE 全量目录（写章前保险）

存储：`RUNTIME/snapshots/<snapshot_id>/{CHAPTERS,TRUTH,STATE}/`
元数据：`RUNTIME/snapshots/<snapshot_id>/_snapshot_meta.json`
"""
from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from infra import storage


SNAP_DIRS: tuple[str, ...] = ("CHAPTERS", "TRUTH", "STATE")


def _project_root(project: str | Path) -> Path:
    return project if isinstance(project, Path) else storage.project_path(str(project))


def _snapshots_root(project: str | Path) -> Path:
    d = _project_root(project) / "RUNTIME" / "snapshots"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _make_snapshot_id(chapter_num: int, label: str) -> str:
    ts = datetime.now(timezone.utc).astimezone().strftime("%Y%m%d_%H%M%S")
    clean_label = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in label.strip()) or "baseline"
    return f"ch{int(chapter_num):03d}_{ts}_{clean_label}"


def snapshot_before_chapter(
    project: str | Path,
    chapter_num: int,
    label: str = "baseline",
) -> str:
    """写章前对 CHAPTERS + TRUTH + STATE 三目录整拷贝。返回 snapshot_id（不是 Path）。

    幂等：即使同一秒调两次，label 相同也会重生成 id（时间戳精度到秒，冲突概率极低）；
    如果真撞上就先删旧目录（这只影响回滚，不影响业务）。
    """
    root = _project_root(project)
    snap_id = _make_snapshot_id(chapter_num, label)
    snap_dir = _snapshots_root(project) / snap_id
    if snap_dir.exists():
        shutil.rmtree(snap_dir)
    snap_dir.mkdir(parents=True, exist_ok=True)

    copied: list[str] = []
    for name in SNAP_DIRS:
        src = root / name
        if src.exists():
            shutil.copytree(src, snap_dir / name)
            copied.append(name)

    meta: dict[str, Any] = {
        "snapshot_id": snap_id,
        "chapter": int(chapter_num),
        "label": label,
        "dirs_copied": copied,
        "created_at": storage.now_iso(),
    }
    storage.write_json(snap_dir / "_snapshot_meta.json", meta)
    return snap_id


def rollback(project: str | Path, snapshot_id: str) -> None:
    """回滚到指定快照：删掉当前 CHAPTERS/TRUTH/STATE，再从快照拷回。

    找不到快照抛 FileNotFoundError。
    """
    root = _project_root(project)
    snap_dir = _snapshots_root(project) / snapshot_id
    if not snap_dir.exists():
        raise FileNotFoundError(f"snapshot 不存在: {snapshot_id}")

    meta = storage.read_json(snap_dir / "_snapshot_meta.json", default={})
    dirs = meta.get("dirs_copied") or [
        d.name for d in snap_dir.iterdir() if d.is_dir() and not d.name.startswith("_")
    ]

    for name in dirs:
        src = snap_dir / name
        if not src.exists():
            continue
        dst = root / name
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst)


def list_snapshots(project: str | Path) -> list[dict]:
    """列出所有 chapter 级快照，按 snapshot_id 字典序（含时间戳，天然按时间排）。

    只列由 snapshot_before_chapter 建的（有 _snapshot_meta.json 的），
    避免和 domain/truth 的 truth-only 快照混淆。
    """
    root = _snapshots_root(project)
    if not root.exists():
        return []
    results: list[dict] = []
    for d in sorted(root.iterdir()):
        if not d.is_dir():
            continue
        meta_path = d / "_snapshot_meta.json"
        if not meta_path.exists():
            # 不是本模块建的（可能是 domain/truth 的 _truth_meta.json）
            continue
        meta = storage.read_json(meta_path, default={})
        # 只挑本模块 chapter 快照（有 chapter 字段）
        if "chapter" not in meta:
            continue
        meta["snapshot_id"] = meta.get("snapshot_id", d.name)
        results.append(meta)
    return results


__all__ = [
    "snapshot_before_chapter",
    "rollback",
    "list_snapshots",
    "SNAP_DIRS",
]
