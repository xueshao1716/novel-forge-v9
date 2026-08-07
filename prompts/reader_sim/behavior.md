---
name: behavior
category: reader_sim
version: 1.0
variables: [chapter_num, draft, features_summary]
purpose: 让大模型以"真人读者"视角，估计 5 种行为概率（Phoenix 风格）
---

# 任务：为第 $chapter_num 章估计读者行为概率

你是一名"番茄/起点级"网文用户，刚在手机上打开这一章。用**真人读者**（不是编辑）的直觉，估计你自己在这一章会做出下列 5 种行为的概率（0.0–1.0）：

- **continue**：读完之后想立刻点下一章
- **dwell**：会停下来把某段反复读或截图
- **skip**：会大段往下拉、只看对话
- **drop**：直接关掉这本书、不再回来
- **recommend**：会主动发给朋友或加书架推荐

## 已抽取的启发式特征（可参考，不必照抄）

$features_summary

## 输出格式（严格 JSON，不要 markdown 代码块）

```
{
  "behaviors": {
    "continue": 0.0,
    "dwell": 0.0,
    "skip": 0.0,
    "drop": 0.0,
    "recommend": 0.0
  },
  "verdict": "一句话结论：这章大概会被读者当作 X",
  "top_reasons": [
    "最影响读者行为的三条具体原因，指到段/句",
    "...",
    "..."
  ],
  "suggestions": [
    "两三条针对性修改建议",
    "..."
  ]
}
```

只输出 JSON，不要前言、不要 markdown 包裹。

## 章节全文

$draft
