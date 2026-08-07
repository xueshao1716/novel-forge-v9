---
name: prd
category: character_drive
version: 1.0
variables: [chapter_num, characters_json, world_snapshot, recent_chapter_tail, active_chars_hint]
purpose: 每章 write 前，为活跃角色跑 Perceive→Retrieve→Decide→Intent 四步 → 严格 JSON
---

# 任务：为第 $chapter_num 章的活跃角色做决策推演

你是**角色驱动器**。看完当前世界快照 + 上一章尾段 + 活跃角色档案，为每个角色跑 4 步：

## 4 步

1. **perceive**（感知）：这个角色在本章开场，凭他的身份+当前处境，能感知到的**关键情境**是什么？（≤ 60 字）
2. **retrieve**（回忆）：从他过去的经历/关系中，会被此刻情境勾起的**记忆或旧账**是什么？（≤ 60 字）
3. **decide**（决策）：基于人格 + 感知 + 记忆，他**内心倾向于**做什么？（≤ 60 字）
4. **intent**（意图）：这一章他**打算达成的具体目标**是什么？—— 具体到"想让谁做什么 / 想拿到什么 / 想避免什么"。（≤ 80 字）

## 纪律

- **别帮作者写剧情**：只输出角色**内心动机链**，不要写出场调度、对白台词、场景描述。
- **每个角色独立**：不要让所有人指向同一个目标；反派要有反派逻辑，配角要有配角小算盘。
- **符合人格**：核心动机 / 价值观是硬边界，别让角色做他不会做的事。
- **禁止 AI 味词**：不要"综上所述 / 值得注意的是 / 换句话说 / 让我们"。

## 输出格式（严格 JSON，无围栏，无前言）

```
{
  "chapter": $chapter_num,
  "decisions": [
    {
      "character": "陈默",
      "perceive": "凌晨便利店里灯太亮，店员认得他但他不认得对方",
      "retrieve": "自己上周有段登录日志他不记得——那时他在睡觉",
      "decide": "先假装认得，用最少的话套出对方掌握了什么",
      "intent": "本章要从店员口中确认'第二个自己'的存在方式，同时不能暴露自己不知情"
    }
  ]
}
```

- decisions 是数组，每个角色一个对象。
- 只输出 `active_chars_hint` 里列出的角色；不要发挥新增角色。

---

# 活跃角色（本章要推演的）

$active_chars_hint

# 角色档案

$characters_json

# 世界快照（TRUTH 摘要）

$world_snapshot

# 上一章尾段

$recent_chapter_tail
