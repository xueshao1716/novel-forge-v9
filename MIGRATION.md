# v8 → v9 迁移指南

## TL;DR

- **v9 是 v8 的超集** —— domain/ 保持原样，新增 domain_v9/ 装 4 个新子系统
- **零侧挂** —— 不再有 v3_adapter 式的 sys.path 桥梁；v9 通过标准 Python `import` 复用 v8 domain 模块
- **v8 CLI 命令全保留** —— 无破坏性变更
- **落盘并存** —— v8 章文 `ch{N}.md`，v9 章文 `ch{N}_v9.md`

## 从 v8 项目迁到 v9

如果你有一个 v8 项目在 `BOOKS/<name>/`，直接把项目目录拷过来即可用：

```bash
cp -r /path/to/v8/BOOKS/mybook /path/to/v9/BOOKS/mybook
cd /path/to/v9
python -m cli.main v9-audit mybook --ch 1     # 无破坏地审已有章
python -m cli.main v9-write mybook --ch 6 --preset standard   # 用 v9 编辑部续写
```

`TRUTH/` / `CHAPTERS/` / `RUNTIME/` / `STATE/` 结构与 v8 完全一致。

## 命令新增

| v8 有的命令 | v9 新增的对应命令 | 差别 |
|---|---|---|
| `write` | `v9-write` | 7 角色编辑部协作 + 灵魂上下文，落盘为 `ch{N}_v9.md` |
| `audit` | `v9-audit` | 附加 metacog 失衡检测 + FixHint，`--with-layer-check` 可加 5 层一致性 |
| — | `v9-kb` | 新知识库：SQLite 4 表（角色/伏笔/时间线/关系）+ 一致性检查 |
| write + audit + observe + anti-detect + layer + panel（多条） | `v9-full` | **一条命令跑完全链路** |

## Python API 变化

### v8 用法

```python
from domain.chapter import write_chapter
from domain.audit import rule_audit, llm_audit
```

### v9 增量用法（可与 v8 混用）

```python
from domain_v9 import pipeline_v9

# 一站式
result = pipeline_v9.run_full_pipeline_v9(
    project="mybook", chapter_num=6,
    target_words=3000, preset="standard",
    active_chars=["陈默", "钟晚棠"],
    soul_char_names=["陈默"],
)

# 或分段用
prep = pipeline_v9.prep_chapter_v9("mybook", 6)
write = pipeline_v9.write_chapter_v9("mybook", 6, prep["intent"].focus, preset="standard")
audit = pipeline_v9.audit_chapter_v9("mybook", 6, include_layer_check=True)
fin = pipeline_v9.finalize_chapter_v9("mybook", 6, do_panel=True)
```

### 编辑部单独用

```python
from domain_v9.editorial import run_editorial
result = run_editorial(
    chapter_num=1, chapter_intent="第一次相遇",
    target_words=2500, preset="standard",
    context_dict={"prev_summary": "", "characters_ctx": "", "soul_context": ""},
)
```

### 灵魂上下文单独用

```python
from domain_v9.soul import render_soul_context
snippet = render_soul_context(project_root, ["陈默", "钟晚棠"], depth="standard")
```

### metacog 元认知单独用

```python
from domain_v9.metacog import audit_to_metacog_report
report = audit_to_metacog_report(
    project_path=root, chapter_num=1,
    rule_report=rule_report, llm_report=llm_report,
    target_words=3000, revision_count=0,
)
if not report["healthy"]:
    for hint in report["fix_hints"]:
        print(hint["role"], hint["hint"])
```

### 知识库单独用

```python
from domain_v9.knowledge import KnowledgeStore, ingest_observation

with KnowledgeStore(root / "RUNTIME/knowledge.db") as kb:
    ingest_observation(kb, project_root=root)
    for row in kb.list_rows("characters", limit=20):
        print(row)
```

## LLM 配置（继承 v8 环境）

`.env` 完全兼容。默认走火山方舟 Agent Plan v3：

```env
LLM_PROVIDER=ark
LLM_BASE_URL=https://ark.cn-beijing.volces.com/api/plan/v3
LLM_API_KEY=your-ark-key
LLM_MODEL=doubao-seed-1-6-flash-260615
```

降级链已内置：doubao → glm-5-2-flash → minimax → deepseek，任何单点挂了 pipeline 不感知。

## 破坏性变化

**无**。v8 现有 CLI 命令、Python API、落盘结构一律保留。v9 只是"往 v8 上加"。

## 已知限制

- `v9-full` 单章耗时随 preset 增长明显：fast ≈ 1min，standard ≈ 4min，deep ≈ 8min
- v9 编辑部 prompt 目前只有中文版；国际化留待后续
- 知识库 4 表 schema 已冻结；扩表需要写 migration
