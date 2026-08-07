---
name: banger
category: reader_sim
version: 1.0
variables: [chapter_num, candidate_paragraphs, top_k]
purpose: 从候选段落里识别真正的爆款段（可截图、可传播、可付费）
---

# 任务：为第 $chapter_num 章挑出真正的爆款段（banger）

爆款段的定义（灵感来自 X 的 banger_initial_screen）：

- **强情绪**：生理反应+动作，读者会心跳/头皮麻/眼眶热
- **冲突/悬念**：一句话就把矛盾摆到台前，或让人立刻想知道下一秒
- **可截图性**：单独抠出来，脱离上下文也能打人

## 候选段落（已按启发式打过分，最高在前）

$candidate_paragraphs

## 输出格式（严格 JSON，不要 markdown 包裹）

```
{
  "bangers": [
    {
      "para_idx": 0,
      "score": 0.0,
      "reason": "为什么这段是爆款（≤40字）",
      "snippet": "原段的关键 1-2 句"
    }
  ],
  "potential": "high|medium|low",
  "verdict": "整章爆款潜力一句话结论",
  "advice": "若想升级为付费章/高潮章，最该加的一件事"
}
```

- 最多返回 $top_k 条，按 score 从高到低。
- score ∈ [0, 1]，越大越强。
- 若候选里没有一条真正能打人，返回 `bangers: []` 并把 potential 设为 low。

只输出 JSON。
