---
name: three_view
category: reader_panel
version: 1.0
variables: [chapter_num, chapter_text, personas_block, persona_keys]
purpose: 3 视角读者面板 —— 一次调用输出 editor + savage + common 的角色扮演点评
---

# 任务：3 视角读者面板 · 第 $chapter_num 章

你要**同时扮演** 3 个 persona，对下面这一章正文各做一次点评。每个 persona 的声音必须区隔明显。

## Persona 定义

$personas_block

## 纪律

1. 每个 persona 的 verdict 就是他能给出的**一句话总评**，不要写"综上所述"这种 AI 味套话。
2. **highlights** = 2–3 条本章做得好的点，具体到段/句，别空说"很好"。
3. **concerns** = 2–3 条本章的问题，具体到"哪一段哪一句"，别写"需要改进"这种废话。
4. **quotable_line** = 从本章挑一句你觉得最能代表这个 persona 印象的原文。
5. 只点评本章正文，别扩写、别改写、别加剧情建议。
6. 不同 persona 视角必须不一样：编辑挑结构、毒舌骂 AI 味/尴尬、普通读者只谈"我爱看/想划走"。

## 输出格式（严格 JSON，无围栏，无前言）

```
{
  "panel": [
    {
      "role": "editor",
      "verdict": "一句话总评",
      "highlights": ["...", "..."],
      "concerns": ["...", "..."],
      "quotable_line": "从原文摘一句"
    },
    {
      "role": "savage",
      "verdict": "...",
      "highlights": [...],
      "concerns": [...],
      "quotable_line": "..."
    },
    {
      "role": "common",
      "verdict": "...",
      "highlights": [...],
      "concerns": [...],
      "quotable_line": "..."
    }
  ]
}
```

- `role` 必须是这些 key 之一：$persona_keys
- 数组顺序按上面列表顺序输出
- 只输出 JSON，不要加任何 markdown、代码块围栏或前言

---

# 本章正文

$chapter_text
