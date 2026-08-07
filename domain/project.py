"""domain/project — 项目级用例（协调 chapter/character/state/storage）。

这一层是"application service"：接收 CLI 输入 → 组合 domain 原语 → 调用 infra 落盘。

`create_project` 支持两种调用：

- 原生（推荐）::

      create_project("smoke", genre="都市", brief="打工人觉醒异能")

- 兼容旧 CLI（第二参传 briefing dict）::

      create_project("smoke", {"genre": "都市", "brief": "..."})

不管哪种，都会：

1. 建目录骨架（含 TRUTH/ RUNTIME/observations/ RUNTIME/reflections/）
2. 写 6+1 个初始 TRUTH/*.md（world/characters/plot/props/rules/timeline/canon）
3. 写 briefing.json（带 created_at）
"""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from domain.chapter import DraftResult, PolishResult, ReviewResult
from domain.state import ChapterState, ChapterStatus
from infra import storage
from infra.logging import get_logger

log = get_logger(__name__)


# ---------------------------------------------------------------------------
# TRUTH 初始骨架 —— 6 + 1
# ---------------------------------------------------------------------------
_TRUTH_INITIAL: dict[str, str] = {
    "world": (
        "# World\n\n"
        "> 世界设定、地点、势力、物理规则\n"
        "> 由 observer/reflector 章末自动追加，人可手动补写。\n\n"
    ),
    "characters": (
        "# Characters\n\n"
        "> 角色档案（外貌、性格、身份、关系）\n"
        "> 每章新出现的角色由 observer 抽 → reflector 判归 → 追加。\n\n"
    ),
    "plot": (
        "# Plot\n\n"
        "> 主线剧情节点、章节梗概、伏笔埋设/兑现\n"
        "> 每章末由 reflector 追加钩子清单。\n\n"
    ),
    "props": (
        "# Props\n\n"
        "> 关键道具、物品、资源\n\n"
    ),
    "rules": (
        "# Rules\n\n"
        "> 内在规则、异能设定、限制条件（例：能力冷却、施法代价）\n\n"
    ),
    "timeline": (
        "# Timeline\n\n"
        "> 时间线大事记（按发生时间排序）\n\n"
    ),
    "canon": (
        "# Canon\n\n"
        "> 板上钉钉的正典事实（伏笔已回收 / 世界观定论）\n\n"
    ),
}


def _init_truth_files(project_root: Path) -> list[Path]:
    """在 TRUTH/ 下写 6+1 个初始 md。已存在则跳过（幂等）。"""
    truth_dir = project_root / "TRUTH"
    truth_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, body in _TRUTH_INITIAL.items():
        p = truth_dir / f"{name}.md"
        if not p.exists():
            p.write_text(body, encoding="utf-8")
            written.append(p)
    return written


# ---------------------------------------------------------------------------
# 项目 CRUD
# ---------------------------------------------------------------------------
def create_project(
    project_id: str,
    briefing_or_genre=None,
    *,
    genre: str | None = None,
    brief: str = "",
    title: str = "",
) -> Path:
    """建项目骨架 + 写 briefing.json + 初始化 TRUTH。幂等。

    两种调用：

    - 新签名（推荐）::

          create_project("smoke", genre="都市", brief="打工人觉醒异能")

    - 兼容 dict::

          create_project("smoke", {"genre": "都市", "brief": "...", ...})
    """
    briefing: dict
    if isinstance(briefing_or_genre, dict):
        briefing = dict(briefing_or_genre)
        if genre:
            briefing["genre"] = genre
    else:
        # briefing_or_genre 是 str 或 None，都当 genre 兜底
        raw_genre = briefing_or_genre if isinstance(briefing_or_genre, str) else None
        briefing = {
            "title": title or project_id,
            "genre": genre or raw_genre or "",
            "brief": brief,
        }

    briefing.setdefault("title", title or project_id)
    briefing.setdefault("created_at", _now_iso())

    root = storage.ensure_project(project_id)
    _init_truth_files(root)
    storage.write_json(root / "briefing.json", briefing)
    log.info("project created: %s", root)
    return root


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def load_briefing(project: str | Path) -> dict:
    root = storage.project_path(str(project)) if isinstance(project, str) else project
    return storage.read_json(root / "briefing.json", default={})


# ---------------------------------------------------------------------------
# 状态机持久化
# ---------------------------------------------------------------------------
def _state_file(project: Path) -> Path:
    return project / "STATE" / "chapter_states.json"


def load_state(project: str | Path, chapter_id: str) -> ChapterState:
    root = storage.project_path(str(project)) if isinstance(project, str) else project
    data = storage.read_json(_state_file(root), default={})
    rec = data.get(chapter_id)
    if not rec:
        return ChapterState(chapter_id=chapter_id, status=ChapterStatus.PLANNED)
    return ChapterState(
        chapter_id=chapter_id,
        status=ChapterStatus(rec["status"]),
        metadata=rec.get("metadata", {}),
    )


def save_state(project: str | Path, state: ChapterState) -> None:
    root = storage.project_path(str(project)) if isinstance(project, str) else project
    path = _state_file(root)
    data = storage.read_json(path, default={})
    data[state.chapter_id] = {
        "status": state.status.value,
        "metadata": state.metadata,
        "updated_at": storage.now_iso(),
    }
    storage.write_json(path, data)


def transition_state(project: str | Path, chapter_id: str, target: ChapterStatus) -> ChapterState:
    """加载 → 转 → 存。IllegalTransition 抛出。"""
    st = load_state(project, chapter_id)
    new_st = st.transition_to(target)
    save_state(project, new_st)
    log.info("state: %s %s → %s", chapter_id, st.status.value, target.value)
    return new_st


# ---------------------------------------------------------------------------
# 章节文件读写
# ---------------------------------------------------------------------------
def chapter_path(project: Path, chapter_num: int, variant: str = "") -> Path:
    tag = f"_{variant}" if variant else ""
    return project / "CHAPTERS" / f"ch{chapter_num:03d}{tag}.md"


def read_chapter(project: str | Path, chapter_num: int, variant: str = "") -> str:
    root = storage.project_path(str(project)) if isinstance(project, str) else project
    p = chapter_path(root, chapter_num, variant)
    return p.read_text(encoding="utf-8") if p.exists() else ""


def write_chapter(
    project: str | Path,
    chapter_num: int,
    content: str,
    variant: str = "",
) -> Path:
    root = storage.project_path(str(project)) if isinstance(project, str) else project
    p = chapter_path(root, chapter_num, variant)
    storage.atomic_write_text(p, content)
    return p


def save_review(project: str | Path, chapter_num: int, review: ReviewResult) -> Path:
    root = storage.project_path(str(project)) if isinstance(project, str) else project
    p = root / "RUNTIME" / "reviews" / f"ch{chapter_num:03d}_review.md"
    storage.atomic_write_text(p, review.report)
    return p


def save_draft_result(project: str | Path, draft: DraftResult) -> Path:
    return write_chapter(project, draft.chapter_num, draft.content, variant="")


def save_polish_result(project: str | Path, polish: PolishResult) -> Path:
    return write_chapter(project, polish.chapter_num, polish.content, variant="polished")


def save_character_matrix(project: str | Path, cast: list) -> Path:
    root = storage.project_path(str(project)) if isinstance(project, str) else project
    p = root / "TRUTH" / "character_matrix.json"
    payload = [asdict(c) if hasattr(c, "__dataclass_fields__") else dict(c) for c in cast]
    storage.write_json(p, payload)
    return p


__all__ = [
    "create_project", "load_briefing",
    "load_state", "save_state", "transition_state",
    "chapter_path", "read_chapter", "write_chapter",
    "save_review", "save_draft_result", "save_polish_result",
    "save_character_matrix",
]
