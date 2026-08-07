# v7 → v8 迁移指南

## TL;DR

- **v7 目录不删**，v8 通过 `NF_V7_ROOT` 侧挂复用 v3 真函数（`foundation/`, `pipeline/`）
- 项目文件（`BOOKS/<name>/`）**两个版本兼容**——v8 用同一套 SUBJECT/TRUTH/CHAPTERS 结构
- CLI 命令名换了：`forge.py v7-init` → `novel-forge init`

## 命令映射

| v7 命令 | v8 命令 | 说明 |
|---|---|---|
| `python forge.py init <p>` | `novel-forge init <p> --genre X --brief Y` | 建骨架 + briefing 一步完成 |
| `python forge.py characters <p>` | `novel-forge characters <p> --count 8` | mode 默认 deep |
| `python forge.py topic` | `novel-forge init` 的 `--genre` 参数 | 合并入 init |
| `python forge.py review CH1.md` | `novel-forge review <p> --ch 1` | 项目化 |
| `python forge.py deep-review` | `novel-forge review --mode deep` | 用 mode 区分 |
| `python forge.py v7-reflect <p>` | `novel-forge reflect <p> --ch N` | 章号必填 |
| `python forge.py v7-intent / v7-context / v7-chapter-card` | `novel-forge write --from-v3` | 编译合并进 write |
| `python forge.py v7-snapshot` | `novel-forge state <p> --ch N --to REVIEWED` | 状态迁移触发 |
| `python forge.py state / v7-plot / v7-truth` | 计划中 | Phase 2 |

## 配置迁移

**v7**：
```json
// config.json（明文进 git，P0 事故）
{ "llm": { "api_key": "sk-...", "base_url": "...", "model": "..." } }
```

**v8**：
```bash
# .env（gitignore 保护）
LLM_API_KEY=sk-...
LLM_BASE_URL=https://ark.cn-beijing.volces.com/api/plan/v3
LLM_MODEL=doubao-seed-1-6-flash
NF_MODEL_REVIEW=minimax-m3
NF_MODEL_POLISH=glm-5-2-260617
```

## 项目文件兼容

v7 项目直接放进 v8 `BOOKS/` 就能用，只要有：
```
<project>/
├── briefing.json
├── TRUTH/*.json
├── CHAPTERS/ch*.md
```

v8 会自动补 `STATE/`（章节状态机持久化）和 `RUNTIME/` 结构。

## v3 真函数继续可用

v8 不重写 v3 的 `foundation/*` 和 `pipeline/*`。
所有调用走 `infra.v3_adapter`，10 处 API 错配已在 adapter 里统一修好：

```python
from infra import v3_adapter
truth = v3_adapter.truth_manager("/path/to/project")
v3_adapter.plot_register("/path/to/project", "hook_id", 3, "描述")
```

## 数据流对比

**v7**（伪代码）：
```
forge.py cmd_v7_init → foundation.truth_files_v2.init_truth → 直接写盘
                    → pipeline.bootstrap_book.init_book → 直接调 openai
```

**v8**：
```
cli.main.cmd_init → domain.project.create_project → infra.storage.ensure_project
                                                   → infra.storage.write_json
cli.main.cmd_write → domain.chapter.write_draft → infra.llm.get_client()
                                                → infra.prompt_loader.load_prompt
                                                → domain.project.save_draft_result
```

## Prompt 迁移

v7 的 prompt 嵌在 `pipeline/draft_generator.py` 等 py 文件里。
v8 剥到 `prompts/`：

| v7 位置 | v8 位置 |
|---|---|
| `pipeline/draft_generator.py` 的字符串 | `prompts/chapter/draft_deep.md` |
| `pipeline/reviewer.py` 的字符串 | `prompts/chapter/review_deep.md` |
| `foundation/audit_26d.py` 的 LLM 段 | `prompts/audit/dim26.md` |
| `pipeline/reflect.py` 的字符串 | `prompts/reflect/chapter_delta.md` |

改 prompt 不改代码，改完立刻生效（`clear_cache()` 或重启进程）。

## 目录布局差异

**v7**：
```
foundation/ pipeline/ qc/ radar/ reader_sim/ studio/
forge.py (54KB 单入口)
config.json (明文 key)
```

**v8**：
```
cli/main.py (13KB, argparse 子命令)
domain/{state,truth,plot,chapter,character,audit,reflect}/
infra/{llm,prompt_loader,v3_adapter,storage,logging}/
prompts/{chapter,character,audit,reflect}/
tests/unit/
.env (git 忽略)
```

## 什么还没迁

- `radar/`（题材趋势扫描）：Phase 2 接入
- `reader_sim/`（读者仿真）：Phase 2 接入
- `studio/`（强制工作流）：Phase 3 重设计，v7 的流水线 CLI 会变成 v8 的 pipeline 编排
- `qc/` 里除 26 维之外的模块（auditor/reviser/reaudit/observer/reflector/immune/adversarial）：
  这些是 v3 沉淀，v8 通过 `v3_adapter` 按需调用即可

## 迁移单章测试建议

```bash
# 用 v7 老项目的一章做回归
cp -r /mnt/d/xinyu-zool/novel-forge-v7/BOOKS/novel_v7_full_run BOOKS/regression
novel-forge review BOOKS/regression --ch 1 --mode deep
novel-forge polish BOOKS/regression --ch 1
diff <(novel-forge audit BOOKS/regression --ch 1 --rules-only) \
     <(cd ../novel-forge-v7 && python forge.py review ...)
```
