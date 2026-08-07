---
name: check
category: layer
version: 1.0
variables: [layers_snapshot]
purpose: 对 5 层做完成度评分 + 改进建议 → 严格 JSON
---

# 任务：给 5 层做体检

你是**层引擎审查官**。看完下面 5 层的当前内容，为每一层给出：

- **completeness**（0-100）：这层"就绪度"—— 是否足够支撑接下来的连续写作
- **strengths**：本层写得扎实的地方（1-3 条）
- **gaps**：本层缺什么、需要作者补什么（1-3 条）
- **suggestion**：下一步最该做的一件事（≤ 40 字）

## 打分标准

- **voice**：文风一致性、语气识别度、句式多样性、对白与叙述区分度
- **world**：内在逻辑自洽、丰富度、独创性、尺度是否适配题材
- **characters**：深度、辨识度、动机清晰、弧线可延展
- **outline**：主线结构、伏笔密度、节奏曲线、支线整合
- **canon**：边界清晰、可执行、覆盖题材红线

## 阈值参考

- voice / world ≥ 70 可以放心量产
- characters / outline ≥ 65 可以进入连续写作
- canon 只要 ≥ 40 且覆盖题材红线即可

## 输出格式（严格 JSON，无围栏）

```
{
  "voice":      {"completeness": 72, "strengths": ["..."], "gaps": ["..."], "suggestion": "..."},
  "world":      {"completeness": 65, "strengths": ["..."], "gaps": ["..."], "suggestion": "..."},
  "characters": {"completeness": 70, "strengths": ["..."], "gaps": ["..."], "suggestion": "..."},
  "outline":    {"completeness": 60, "strengths": ["..."], "gaps": ["..."], "suggestion": "..."},
  "canon":      {"completeness": 55, "strengths": ["..."], "gaps": ["..."], "suggestion": "..."}
}
```

## 硬约束

- 打分要真实。看不到内容或内容 < 100 字的层，completeness 上限 40。
- 禁止 AI 味词："综上所述 / 值得注意的是 / 换句话说 / 让我们 / 首先其次最后"。

---

# 5 层当前快照

$layers_snapshot
