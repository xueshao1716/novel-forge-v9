<p align="center">
  <img src="docs/logo-xiaoyu-hd.png" width="72" alt="小语 AI">
  <br>
  <b style="color:#c8a44a">小语 · AI</b>
</p>

# novel-forge v9

> AI 中文网文写作管道。v9 = v8 clean-arch 基线 + 编辑部/灵魂/元认知/知识库四大新子系统 + 全链路一站式命令。

## 从 v8 到 v9 变了什么

### 新增 domain_v9/ 四大子系统（原生 Python，零 sys.path 侧挂）

- **editorial/** — COORD 分派 + 7 角色（IDEA×3 / EXEC / CHALLENGE / FACT / LOGIC / ORCHE / HUMAN）+ fast/standard/deep 三预设
- **soul/** — SoulSymbiont 灵魂上下文：Working Memory / Personality / Deep Values / Relations 四件套 + 基因库
- **metacog/** — 元认知：4 类失衡检测（过审 / 欠审 / 视角失衡 / 修订耗尽）+ 结构化 FixHint
- **knowledge/** — SQLite 4 表（characters / foreshadowings / timeline / relationships）+ ingest + 一致性检查

### 全链路一站式命令

`v9-full` 一条命令跑完一整章：
```
prep(intent → context → card → character-drive → summary)
→ write(编辑部 7 角色协作)
→ audit(rule + llm + metacog)
→ finalize(observe → anti-detect → panel? → layer-evolve)
```

### v8 全部能力保留

所有 v8 命令（write / audit / revise / reaudit / layer / observe / anti-detect / panel / reflect-truth 等 26 条）原样保留，v9 通过 `run_full_pipeline_v9` **直接 import** 使用它们，**不做侧挂、不做 v3_adapter 式旁挂**。

## 测试

```bash
pytest tests/ -q --ignore=tests/integration
# 371 passed, 3 skipped（v8 311 零回归 + v9 60）
```

- `tests/unit/` — v8 单元 311
- `tests/unit_v9/` — v9 单元 60（editorial 15 / soul 12 / knowledge 8 / metacog 9 / pipeline 8 / pipeline_v9_full 7 / +1）

## CLI 命令新增

| 命令 | 功能 |
|---|---|
| `v9-write` | 编辑部写章（COORD + 7 角色 + 灵魂上下文） |
| `v9-audit` | rule + llm audit → metacog 失衡检测 + FixHint（支持 `--with-layer-check`） |
| `v9-kb` | 知识库：init / ingest / list / check |
| `v9-full` | **一站式全链路**：prep → write → audit → finalize，一条命令跑完一章 |

## 端到端真 LLM 验收（tomato-demo）

- **ch1 standard preset**：9 次 LLM 调用 / 224s / 2468 字，LOGIC 真捕获时间线 bug，HUMAN 最终稿承认超时并进入剧情
- **ch2 fast preset（v9-full）**：完整跑通 prep→write→audit→finalize，intent 语义对齐世界观（"钟晚棠追查断指线索"），metacog 健康 ✅，anti-detect L1=0 L2=2 ✅ 通过

LLM 降级链实测：doubao → glm-5-2-flash / minimax-m3 → glm-5-2-260617 → deepseek-v4-pro 全自动兜住。

## 目录结构

```
novel-forge-v9/
├── cli/main.py              # 全部 CLI 命令（v8 + v9）
├── domain/                  # v8 clean-arch domain（27 模块）
├── domain_v9/               # v9 新子系统
│   ├── editorial/           # 编辑部
│   ├── soul/                # 灵魂系统
│   ├── metacog/             # 元认知
│   ├── knowledge/           # 知识库
│   └── pipeline_v9.py       # 全链路集成层
├── infra/                   # LLM 客户端 / storage / logging
├── prompts/                 # v8 + v9 所有 prompt 模板
├── tests/
│   ├── unit/                # v8 单元 311
│   └── unit_v9/             # v9 单元 60
└── BOOKS/                   # 项目实例（.env 里 NF_BOOKS_DIR 可覆盖）
```

## 关键设计原则（v8→v9 硬教训）

1. **禁 sys.path 侧挂** —— v9 domain 层原生 import v8 domain 模块，不搭 adapter 桥梁
2. **domain 零外部 IO** —— openai / httpx / requests 全部走 `infra.llm.get_client().complete_full(role=...)`
3. **落盘并存** —— v8 章文 `ch{N}.md` / v9 章文 `ch{N}_v9.md`，便于对比不覆盖
4. **降级自动兜底** —— LLM provider 全链降级由 `infra.llm.client` 兜住，pipeline 层不感知
