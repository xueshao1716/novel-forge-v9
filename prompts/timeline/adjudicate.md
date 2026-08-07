---
name: adjudicate
category: timeline
version: 1.0
variables: [up_to_chapter, events]
purpose: 规则解析率过低时兜底 — 让 LLM 从事件列表里判时间跨度和明显矛盾
---

# 任务：时间线兜底裁判（截至第 $up_to_chapter 章）

你是**时间线校验员**。规则解析器对下面这些事件的时间字串拿不准，请你补一刀。

## 输入：按章号排列的事件

$events

## 输出（严格 JSON，无围栏，无前言）

```
{
  "time_span": "从 X 到 Y，跨度约 N 天/小时（自然语言，≤ 40 字）",
  "inconsistencies": [
    {
      "chapter": 3,
      "description": "第 3 章说凌晨两点，但第 2 章已经到早上八点，跨章时间回退",
      "severity": "high",
      "evidence": ["ch2:早上八点", "ch3:凌晨两点"]
    }
  ]
}
```

## 硬约束

- 只在明显矛盾时报（穿越、时间倒流、"昨天死的人今天出现"、跨章大幅时间回退）。
- severity ∈ {low, mid, high}。high 只留给"逻辑上不可能"的情况。
- 拿不准就 `inconsistencies: []`。
- 禁止用"综上所述 / 值得注意的是"等 AI 味词。
