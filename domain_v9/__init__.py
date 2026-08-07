"""domain_v9 — 编辑部 + 生命体 + 元认知 + 结构化知识库（v9 新增，不动 v8）。

v9 关键设计：
    - 零 sys.path 侧挂，通过标准 Python import 复用 v8 domain 模块
    - domain 层零外部 IO，LLM 走 infra.llm.get_client()
    - 与 v8 完全兼容，可混用

主要子系统：
    - editorial : COORD + 7 角色写作编辑部
    - soul      : SoulSymbiont 灵魂档案 + 基因库
    - metacog   : 元认知失衡诊断 + FixHint
    - knowledge : SQLite 4 表结构化知识库

集成 API：
    from domain_v9 import pipeline_v9
    result = pipeline_v9.run_full_pipeline_v9(project, ch, ...)
"""
from . import editorial, knowledge, metacog, pipeline_v9, soul

__all__ = ["editorial", "knowledge", "metacog", "pipeline_v9", "soul"]

__version__ = "9.0.0"
