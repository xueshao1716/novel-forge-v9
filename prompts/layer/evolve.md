---
name: evolve
category: layer
version: 1.0
variables: [chapter_num, chapter_text, layers_snapshot]
purpose: 章末增量演进 5 层 → 严格 JSON
---

# 任务：用第 $chapter_num 章的正文，增量演进 5 层

你是**层引擎**。第 $chapter_num 章已经写完，你要判断这一章**给 5 层各带来了什么新信息 / 校正 / 补丁**，并给出更新后的层内容 + 新的完成度。

## 5 层演进规则

- **voice** —— 只有当本章暴露了新的语气/句式偏好、或修正了原来定的调子时才动。多数章节保持不变。
- **world** —— 本章出现的新地点、新势力、新规则要合并进 world；已有条目**不要覆盖**，只做补写/修订。
- **characters** —— 本章新出场的人加进去；已有角色如果在本章有关系变化 / 动机推进 / 弧线转折，追加说明；避免删除历史信息。
- **outline** —— 若本章的实际走向与原计划有出入，修正后续大纲；若本章埋了新伏笔或回收了旧伏笔，反映到伏笔网络里。
- **canon** —— 本章"落定"的硬事实（伏笔已回收 / 世界观明确表态）追加到 canon。canon 只加不减。

## 演进纪律

1. 每层给完整的**新版 markdown**（不是 diff）；对没变化的层，可以原样返回 layers_snapshot 里的内容。
2. **只加不覆盖**：不要因为章内小细节，把原有描述全推翻；要给出可读的"叠加"版。
3. **completeness 单调不降**：如果本章确实推进了这一层，可以 +3~+15；如果本章对这一层无信息，保持原值。canon 若无回收 hooks 可微升，不宜跳变。
4. **禁止 AI 味词**：不要"综上所述 / 值得注意的是 / 换句话说 / 让我们 / 首先其次最后"。

## 输出格式（严格 JSON，无围栏，无前言）

```
{
  "voice":      {"content": "# 叙事声音\n...新版...", "completeness": 60, "changed": false},
  "world":      {"content": "# 世界观\n...新版...", "completeness": 62, "changed": true},
  "characters": {"content": "# 人物\n...新版...", "completeness": 68, "changed": true},
  "outline":    {"content": "# 大纲与伏笔\n...新版...", "completeness": 55, "changed": true},
  "canon":      {"content": "# 禁区规则\n...新版...", "completeness": 50, "changed": false}
}
```

- 五个 key 缺一不可。
- `changed`：本章是否**真的**改动了这一层内容（true/false，作者用来定位需要人工复核的层）。

---

# 5 层当前快照

$layers_snapshot

---

# 第 $chapter_num 章正文

$chapter_text
