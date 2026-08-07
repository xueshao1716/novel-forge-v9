---
name: extract_facts
category: observer
version: 1.0
variables: [chapter_num, chapter_text]
purpose: 从章节正文抽 6 类事实 → 严格 JSON
---

# 任务：抽取第 $chapter_num 章的 6 类事实

你是**观察者**，只做一件事：读完下面这章的正文，抽出**可以被下一章直接引用的具体事实**，输出严格 JSON。

## 6 类事实

1. **new_characters**：本章首次出场的角色（不是已知人物再次出现）
   - `name`：角色名（人物具体称呼；如"陌生男人"暂用外貌简写作 name）
   - `first_seen_chapter`：$chapter_num
   - `hint`：本章为他透露的关键身份线索（≤ 30 字）
2. **new_locations**：本章首次出现的地点
   - `name`：地点名
   - `first_seen_chapter`：$chapter_num
   - `hint`：地点特征（≤ 30 字）
3. **new_props**：本章新出现或首次动用的关键道具/物品
   - `name`
   - `owner`：当前持有人（不确定填 "unknown"）
   - `chapter`：$chapter_num
   - `note`：作用/来源（≤ 30 字）
4. **time_markers**：本章标记的时间点/日期/时段
   - `label`：例如"凌晨两点四十七分"、"三日后"
   - `chapter`：$chapter_num
   - `context`：与之关联的事件（≤ 30 字）
5. **hooks_planted**：本章**埋下的伏笔**（悬念、承诺、可疑现象、未解之谜）
   - `id`：短标识（英文小写下划线，≤ 20 字），例如 `second_self_at_711`
   - `description`：一句话
   - `chapter_planted`：$chapter_num
6. **hooks_resolved**：本章**回收了前面章节埋下的伏笔**（如没有则空数组）
   - `id`：与之前 `hooks_planted.id` 对应（如你不知道对应 id 可留空字符串）
   - `description`：如何被回收（≤ 40 字）
   - `chapter_resolved`：$chapter_num

## 输出格式（严格 JSON，只输出 JSON，不加代码块围栏、不加前言）

```
{
  "chapter": $chapter_num,
  "new_characters": [...],
  "new_locations": [...],
  "new_props": [...],
  "time_markers": [...],
  "hooks_planted": [...],
  "hooks_resolved": [...]
}
```

## 硬约束

- **只写正文里真实存在的东西**。你没读到的，就不写。
- 如某类为空就给空数组，不要瞎编。
- 描述里禁止用"综上所述 / 值得注意的是 / 换句话说 / 让我们"。

---

# 章节正文（第 $chapter_num 章）

$chapter_text
