"""infra/storage — 项目文件系统结构 + 原子读写。

项目布局::

    BOOKS/<project>/
    ├── SUBJECT/         # 选题/主角/关系描述
    ├── CONTROL/         # briefing.json、配置
    ├── STATE/           # 章节状态机
    ├── TRUTH/           # 7+1 真相文件
    ├── LAYERS/          # 5 层设定
    ├── CHAPTERS/        # 成文
    ├── RUNTIME/         # 中间产物、快照、日志、成本
    │   ├── snapshots/
    │   ├── reviews/
    │   ├── logs/
    │   └── cost_ledger.jsonl
    ├── COUNCILS/        # 多智能体讨论产物
    ├── EXPORTS/         # 对外发布产物
    └── briefing.json
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_SUBDIRS = [
    "SUBJECT", "CONTROL", "STATE", "TRUTH", "LAYERS",
    "CHAPTERS", "RUNTIME", "RUNTIME/snapshots", "RUNTIME/reviews",
    "RUNTIME/logs", "RUNTIME/observations", "RUNTIME/reflections",
    "COUNCILS", "EXPORTS",
]


def books_root() -> Path:
    return Path(os.getenv("NF_PROJECT_ROOT", "./BOOKS")).resolve()


def project_path(name: str) -> Path:
    p = Path(name)
    if p.is_absolute():
        return p
    return books_root() / name


def ensure_project(name: str) -> Path:
    """建目录骨架，返回项目根 Path。幂等。"""
    root = project_path(name)
    for sub in DEFAULT_SUBDIRS:
        (root / sub).mkdir(parents=True, exist_ok=True)
    return root


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """原子写：先写临时文件再 rename，防写坏。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding=encoding) as f:
            f.write(content)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: Any, indent: int = 2) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=indent) + "\n")


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def snapshot_dir(project: Path, chapter_id: str, label: str) -> Path:
    ts = datetime.now(timezone.utc).astimezone().strftime("%Y%m%d_%H%M%S")
    d = project / "RUNTIME" / "snapshots" / f"{chapter_id}_{ts}_{label}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def copy_truth_files(project: Path, dst: Path) -> None:
    src = project / "TRUTH"
    if src.exists():
        shutil.copytree(src, dst / "TRUTH", dirs_exist_ok=True)
