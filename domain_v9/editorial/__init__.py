"""domain_v9/editorial — v9 编辑部（COORD + 7 角色）。"""
from .roles import RoleDef, RoleSet, ROLES
from .modes import (
    ModeConfig,
    PRESETS,
    CollaborationMode,
    ValidationLevel,
    AbilityEnhancement,
)
from .runner import run_editorial, EditorialResult, RoleOutput, parallel_run, run_role
from .coord import TaskSpec, decompose_task, select_mode, assemble_roles

__all__ = [
    "RoleDef",
    "RoleSet",
    "ROLES",
    "ModeConfig",
    "PRESETS",
    "CollaborationMode",
    "ValidationLevel",
    "AbilityEnhancement",
    "TaskSpec",
    "decompose_task",
    "select_mode",
    "assemble_roles",
    "run_editorial",
    "EditorialResult",
    "RoleOutput",
    "parallel_run",
    "run_role",
]
