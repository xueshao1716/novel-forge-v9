# Novel-Forge v8 架构设计

## 立场

v7 = "v3 大教堂 + v6 外挂"，本身没有骨架。v8 给它一根骨架，其余都是可拆的肉。

## 四层单边界

```
┌──────────────────────────────────────────────┐
│  cli/    argparse 子命令，只做参数解析      │
├──────────────────────────────────────────────┤
│  domain/ 纯业务逻辑，无 IO 无 LLM 直连      │
│         ├─ state    章节状态机               │
│         ├─ truth    真相文件模型             │
│         ├─ plot     伏笔模型                 │
│         ├─ chapter  写/审/洗用例             │
│         ├─ character 角色矩阵                │
│         ├─ audit    规则 + LLM 审计          │
│         ├─ reflect  章末复盘                 │
│         └─ project  项目服务（应用层）       │
├──────────────────────────────────────────────┤
│  infra/  所有副作用                          │
│         ├─ llm/         LLMClient（唯一出口）│
│         ├─ prompt_loader/ 模板加载缓存      │
│         ├─ v3_adapter/   v7/v3 真函数适配   │
│         ├─ storage/      文件系统读写       │
│         └─ logging/      logging 配置       │
├──────────────────────────────────────────────┤
│  prompts/  资源化的 prompt 模板             │
└──────────────────────────────────────────────┘
```

## 关键决策

### 1. 单 LLM 出口
`infra/llm/client.LLMClient` 是唯一的 openai SDK 消费者。
所有 domain / cli 代码只 `from infra.llm import get_client, LLMTimeoutError`。
好处：
- 超时/重试/成本日志一处生效
- 换 provider 只改一个文件
- 测试用 `MagicMock(client._openai...)` 就够

### 2. --mode=quick|deep 消解双风格
v7 有 wrapper 版（快）+ 模块版（严）两条命令树。v8 合成一个命令加 flag。
每个用例接受 `mode: Literal["quick","deep"]`，对应不同 prompt 模板。

### 3. Prompts 资源化
所有 prompt 从代码剥出来到 `prompts/<category>/<name>.md`，
YAML frontmatter 声明版本 + 变量。改 prompt 不 diff 代码。

### 4. v3 收口在 adapter
v7 修的 10 处 v3 API 错配散落各处；v8 集中到 `infra/v3_adapter/__init__.py`：
- 签名修正
- 类型转换（Path/str）
- 必填参数默认值（balance/control）
- lru_cache 复用实例

domain 层调 `v3_adapter.compile_intent(...)`，v3 API 一变只动 adapter。

### 5. 状态机不可变
`ChapterState.transition_to(target)` 返回新对象。非法转换抛 `IllegalTransition`。
`LEGAL_TRANSITIONS` 是显式声明的字典，property test 全组合覆盖。

### 6. 原子写
`infra.storage.atomic_write_text` 先写 `<name>.<tmp>` 再 `os.replace`，
防写坏 briefing/state/truth。

### 7. 成本日志强制
每次 LLM 调用（无论成功失败）都追加一行到 `BOOKS/_global/cost_ledger.jsonl`，
`novel-forge cost` 汇总。可通过 `LLM_LOG_COST=0` 关。

### 8. 无强制新依赖
只加 `python-dotenv`（1 文件） + `tenacity`（重试） + `pyyaml`（prompt fm）。
不引入 typer/click（argparse 够用）、不引入 transitions（状态机 30 行就搞定）。

## 演化方向

- **Phase 2**：加 `pipeline` 编排层（write→review→polish 一键跑）
- **Phase 3**：`infra.storage` 改成接口 + 文件/DB 双实现
- **Phase 4**：`prompts/` 加 `_meta.json` 记录 A/B 实验分组
- **Phase 5**：`domain/qc` 落 v7 26 维审计的规则版本（现在只有 AI 味词表）
