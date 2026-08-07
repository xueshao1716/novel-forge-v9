# v9 编辑部架构 blueprint

**目标**：让 v8 的单大脑 pipeline 升级成"编辑部 + 生命体 + 元认知 + 结构化知识库"四层。

**根本变化**：v8 的 `write_draft → review → polish` 三阶段是同一个 LLM 换 3 个 prompt。v9 拆成 **8 个角色 + 元认知调度**，每个角色有自己的 prompt / role name / 期望输出，通过 COORD 装配。

**不动 v8 现有代码**。v9 = 新增 `domain_v9/` package，通过 `cli/main.py` 挂 `v9-*` 命令。老 `write/review/polish` 保留，跑对比。

---

## 目录

```
domain_v9/
├── editorial/          # 编辑部（V20 8 角色 + COORD）
│   ├── __init__.py
│   ├── roles.py        # RoleDef / RoleSet 数据结构
│   ├── coord.py        # COORD: decompose_task + select_mode + assemble_roles
│   ├── runner.py       # run_role / parallel_run / synthesize
│   └── modes.py        # 三维决策矩阵（协作 × 验证 × 增强）
├── soul/               # 生命体（SYMBIOSIS 3.0）
│   ├── __init__.py
│   ├── genes.py        # EMOTION_GENES / SOUL_GENES / WORLD_GENES
│   ├── symbiont.py     # SoulSymbiont(wound/yearning/mask/evolution)
│   └── injection.py    # 把角色 soul 注入到 prompt context
├── metacog/            # 元认知
│   ├── __init__.py
│   ├── imbalance.py    # ImbalanceType + detect()
│   ├── regulator.py    # 1to2 / 2to1 / bidirectional_sync 修复建议
│   └── bridge.py       # 输入 v8 AuditReport，输出 imbalance + fix_hints
└── knowledge/          # SQLite 知识层
    ├── __init__.py
    ├── schema.sql      # characters / foreshadowings / timeline / relationships
    ├── store.py        # KnowledgeStore(open/upsert/query)
    ├── ingest.py       # 从 md snapshot / observation 抽事实 → 库
    └── query.py        # 给 pipeline 用的高层查询 API

cli/
├── v9_commands.py      # v9-write / v9-audit / v9-kb  三个子命令
```

---

## 8 角色定义

| 代号 | 全称 | 阶段 | 输入 | 输出 |
|---|---|---|---|---|
| COORD | Coordinator | S0 | 章节意图 | RoleSet + ModeConfig |
| IDEA | 创意架构师 | S1 draft | 意图+上下文+soul | 章节结构提案（3 版） |
| EXEC | 执行工程师 | S2 draft | IDEA 选中版 | 完整章节初稿 |
| CHALLENGE | 挑刺质疑者 | S3 review | 初稿 | 攻击性质疑列表（≥5 条） |
| FACT | 事实核查员 | S3 review | 初稿+knowledge_db | 事实矛盾列表 |
| LOGIC | 逻辑验证员 | S3 review | 初稿+timeline | 时间线/因果链问题 |
| ORCHE | 全局统筹师 | S4 polish | 初稿+3 份 review | 修订版 |
| HUMAN | 人性化设计师 | S5 finalize | 修订版 | 去 AI 味 + 风格锁定的终版 |

**并行**：IDEA 3 版并行；CHALLENGE + FACT + LOGIC 并行。ORCHE 和 HUMAN 串行。

## 三维决策矩阵

| 维度 | 快 | 标准 | 深 |
|---|---|---|---|
| 协作模式 | S 简化（只跑 EXEC+HUMAN） | B 直接（8 角色标准链） | A 中心化（COORD 逐轮仲裁） |
| 验证级别 | Lite（跳过 FACT/LOGIC） | Standard（3 review 齐上） | Pro（+ reader_panel + 二轮 CHALLENGE） |
| 能力增强 | Lite（不注入 soul） | Standard（注入主角 soul） | Pro（全角色 soul + genre 特化） |

CLI: `v9-write --chapter N --preset fast|standard|deep`

---

## SoulSymbiont schema

每个角色的灵魂档案，落到 `state/souls/<char_name>.json`：

```json
{
  "name": "陈默",
  "wound_core": {"event": "父亲车祸时他在游戏机厅", "age": 12, "body_memory": "游戏机音效引发心悸", "repeat_pattern": "回避冲突"},
  "yearning_engine": {"surface": "变强", "deep": "被承认存在", "fear_admit": "承认自己脆弱"},
  "mask_construction": {"outer": "冷酷学霸", "behavior": "少说话多观察", "language_fingerprint": "用问句反弹"},
  "evolution_drive": {"stage": "试探", "next_stage": "连接", "trigger_needed": "遇到能看穿面具的人"}
}
```

**注入方式**：在 IDEA/EXEC 的 prompt 里追加 `{soul_context}` 变量，`injection.render_soul(char_name)` 返回一段自然语言描述。

## 元认知 imbalance

4 类 imbalance（v3.0 定义）：

- `output_volume_low`：章节字数远低于目标 → 触发"营养 1→2"：让 EXEC 从 IDEA 拿更多情节骨架
- `character_depth_shallow`：角色行为浅表 → 触发"营养 2→1"：让 IDEA 从 soul 拿更多灵魂张力
- `integration_low`：情节与人物脱节 → 触发 bidirectional_sync：让 ORCHE 重排
- `rumination_stuck`：章节反复修改无进展 → 触发 evolution：mutation 一个新 prompt 变体

**输入**：v8 `audit.AuditReport`（26 维 + 规则）→ `metacog.detect(report) → List[ImbalanceType]`  
**输出**：`fix_hints: {role_to_recall, prompt_variant, extra_context}`

## SQLite 知识层

4 张表（schema.sql）：

```sql
CREATE TABLE characters (
  name TEXT PRIMARY KEY, first_chapter INT, last_seen_chapter INT,
  soul_json TEXT,  -- SoulSymbiont serialize
  status TEXT      -- alive/dead/off_screen
);
CREATE TABLE foreshadowings (
  id INTEGER PRIMARY KEY, planted_chapter INT, description TEXT,
  paid_off_chapter INT NULL, status TEXT  -- open/paid/abandoned
);
CREATE TABLE timeline (
  id INTEGER PRIMARY KEY, chapter INT, event TEXT,
  in_story_time TEXT,  -- "第3天上午"
  location TEXT, character_ids TEXT
);
CREATE TABLE relationships (
  a TEXT, b TEXT, kind TEXT,   -- enemy/lover/ally/mentor
  since_chapter INT, notes TEXT,
  PRIMARY KEY (a, b, kind)
);
```

**填充**：`ingest.from_observation(project, chapter_num)` 读 v8 已有的 `observations/*.json`（Observer 抽的 6 类事实）→ 分派到 4 张表。

**查询**：`query.who_alive_at(chapter)`, `open_foreshadowings_before(chapter)`, `relationships_of(name)` —— 给 IDEA/EXEC/FACT/LOGIC 用。

---

## 集成到 CLI

新增 3 个命令：

- `v9-write --chapter N --preset fast|standard|deep` —— 完整编辑部管线
- `v9-audit --chapter N` —— 只跑元认知（吃 v8 audit 报告 + knowledge_db 校验）
- `v9-kb {ingest|query|dump} --chapter N` —— 知识库操作

**不改** v8 的 write/review/polish/audit 命令。

## 验收

跑 `v9-write --chapter 6 --preset standard`，对比：

- v8 write+review+polish 产出 `ch6.md` / `ch6_review.md` / `ch6_final.md`
- v9-write 产出 `ch6_v9.md` + 8 角色轨迹 `ch6_v9_trace.json` + imbalance 报告 `ch6_v9_metacog.md`

主观打分 + 老公直觉判断。
