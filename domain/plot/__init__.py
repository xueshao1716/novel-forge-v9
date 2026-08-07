"""domain/plot — 伏笔（Plot Hook）领域模型 + 原生 CRUD。

存储：`STATE/plot_registry.json`
状态：pending | resolved | abandoned

对外契约（domain 层，零 http/openai）::

    from domain.plot import PlotHook, HookStatus
    from domain.plot import register_hook, resolve_hook, abandon_hook, list_hooks
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Optional

from infra import storage


# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
class HookStatus(str, Enum):
    PENDING = "pending"      # 已埋，待兑现
    RESOLVED = "resolved"    # 已兑现
    ABANDONED = "abandoned"  # 废弃


# 兼容别名（旧代码可能用 PLANTED/RESOLVED 大写）
PENDING = HookStatus.PENDING
RESOLVED = HookStatus.RESOLVED
ABANDONED = HookStatus.ABANDONED


# ---------------------------------------------------------------------------
# dataclass
# ---------------------------------------------------------------------------
@dataclass
class PlotHook:
    """伏笔条目。

    - id: 唯一标识
    - description: 描述
    - chapter_planted: 埋点章
    - chapter_resolved: 兑现章（未兑现为 None）
    - status: pending / resolved / abandoned
    - note: 备注（兑现说明 / 废弃原因）
    - tags: 标签
    - created_at: ISO 时间
    """

    id: str
    description: str
    chapter_planted: int
    chapter_resolved: Optional[int] = None
    status: HookStatus = HookStatus.PENDING
    note: str = ""
    tags: list[str] = field(default_factory=list)
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    )

    def is_open(self) -> bool:
        return self.status == HookStatus.PENDING

    def age(self, current_chapter: int) -> int:
        return max(0, current_chapter - self.chapter_planted)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "PlotHook":
        raw_status = data.get("status", "pending")
        if isinstance(raw_status, HookStatus):
            status = raw_status
        else:
            status = HookStatus(str(raw_status).lower())
        return cls(
            id=str(data["id"]),
            description=str(data.get("description", "")),
            chapter_planted=int(data.get("chapter_planted", data.get("chapter_introduced", 0))),
            chapter_resolved=(
                int(data["chapter_resolved"]) if data.get("chapter_resolved") is not None else None
            ),
            status=status,
            note=str(data.get("note", data.get("notes", ""))),
            tags=list(data.get("tags", []) or []),
            created_at=str(data.get("created_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))),
        )


# ---------------------------------------------------------------------------
# 存储位置
# ---------------------------------------------------------------------------
REGISTRY_FILE = "plot_registry.json"


def _project_root(project: str | Path) -> Path:
    return project if isinstance(project, Path) else storage.project_path(str(project))


def _registry_path(project: str | Path) -> Path:
    root = _project_root(project)
    (root / "STATE").mkdir(parents=True, exist_ok=True)
    return root / "STATE" / REGISTRY_FILE


def _load_all(project: str | Path) -> dict[str, PlotHook]:
    p = _registry_path(project)
    data = storage.read_json(p, default={"hooks": []})
    out: dict[str, PlotHook] = {}
    for item in data.get("hooks", []) or []:
        try:
            hook = PlotHook.from_dict(item)
        except Exception:
            continue
        out[hook.id] = hook
    return out


def _save_all(project: str | Path, hooks: dict[str, PlotHook]) -> None:
    p = _registry_path(project)
    payload = {
        "version": 1,
        "updated_at": storage.now_iso(),
        "hooks": [h.to_dict() for h in hooks.values()],
    }
    storage.write_json(p, payload)


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------
def register_hook(
    project: str | Path,
    hook_id: str,
    chapter: int,
    description: str,
    *,
    tags: list[str] | None = None,
    note: str = "",
) -> PlotHook:
    """注册新伏笔。id 已存在则抛 ValueError。

    注：参数顺序 (hook_id, chapter, description) 与 v3 老 API 对齐，
    但走原生 STATE/plot_registry.json，不再侧挂 v7 源码。
    """
    hooks = _load_all(project)
    if hook_id in hooks:
        raise ValueError(f"伏笔已存在: {hook_id}")
    hook = PlotHook(
        id=hook_id,
        description=description,
        chapter_planted=int(chapter),
        tags=list(tags or []),
        note=note,
    )
    hooks[hook_id] = hook
    _save_all(project, hooks)
    return hook


def resolve_hook(
    project: str | Path,
    hook_id: str,
    chapter: int,
    note: str = "",
) -> PlotHook:
    """标记为已兑现。"""
    hooks = _load_all(project)
    if hook_id not in hooks:
        raise ValueError(f"伏笔不存在: {hook_id}")
    hook = hooks[hook_id]
    hook.status = HookStatus.RESOLVED
    hook.chapter_resolved = int(chapter)
    if note:
        hook.note = note
    _save_all(project, hooks)
    return hook


def abandon_hook(
    project: str | Path,
    hook_id: str,
    reason: str = "",
) -> PlotHook:
    """标记为废弃。"""
    hooks = _load_all(project)
    if hook_id not in hooks:
        raise ValueError(f"伏笔不存在: {hook_id}")
    hook = hooks[hook_id]
    hook.status = HookStatus.ABANDONED
    if reason:
        hook.note = f"放弃原因: {reason}"
    _save_all(project, hooks)
    return hook


def get_hook(project: str | Path, hook_id: str) -> PlotHook | None:
    return _load_all(project).get(hook_id)


def list_hooks(
    project: str | Path,
    status: HookStatus | str | None = None,
) -> list[PlotHook]:
    """列出伏笔，可按 status 过滤。返回按 (chapter_planted, id) 排序。"""
    hooks = list(_load_all(project).values())
    if status is not None:
        want = HookStatus(status) if not isinstance(status, HookStatus) else status
        hooks = [h for h in hooks if h.status == want]
    return sorted(hooks, key=lambda h: (h.chapter_planted, h.id))


# ---------------------------------------------------------------------------
# 兼容别名（老代码可能 import Hook / PlotRegistry）
# ---------------------------------------------------------------------------
Hook = PlotHook  # 兼容 v8 早期 domain/plot 里的 Hook 名


__all__ = [
    "HookStatus",
    "PlotHook",
    "Hook",
    "register_hook",
    "resolve_hook",
    "abandon_hook",
    "get_hook",
    "list_hooks",
    "REGISTRY_FILE",
]
