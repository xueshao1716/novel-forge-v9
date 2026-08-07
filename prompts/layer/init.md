---
name: init
category: layer
version: 1.0
variables: [title, genre, brief, briefing_json]
purpose: 从 briefing 冷启动 5 层共进化 → 严格 JSON
---

# 任务：为《$title》冷启动 5 层设定

你是**层引擎**。基于 briefing 一次性给出 voice / world / characters / outline / canon 五层的初稿 + 完成度自评。

## 5 层含义

- **voice** —— 叙事声音：文风、语气、叙事视角、句式偏好、对白节奏
- **world** —— 世界观：地理/历史/势力/规则体系/修炼体系（若有）
- **characters** —— 主角、关键配角、反派：核心动机、性格弧、关系
- **outline** —— 大纲：前 20 章主线节点 + 长期伏笔网络 + 节奏曲线
- **canon** —— 禁区规则：绝对不能违背的硬事实、常识底线、题材边界

## 冷启纪律

1. **每层写成 markdown 段落**（≥ 200 字，≤ 1200 字），带小标题分点。
2. **可读性优先**：作者能直接拿去用，不用 JSON 里嵌 JSON。
3. **禁止 AI 味词**：不要"综上所述 / 值得注意的是 / 换句话说 / 让我们 / 首先其次最后"。
4. **completeness 自评**：0–100 的整数，代表这一层"就绪度"。冷启期建议 30–65 区间；不要给自己打 90+。
5. 五层要**互相自洽**：voice 定的调子要能撑起 world；characters 要在 world 里合理；outline 只用 world/characters 里已经出现的元素；canon 是从前四层里提炼出的"边界"。

## 输出格式（严格 JSON，无围栏，无前言）

```
{
  "voice":      {"content": "# 叙事声音\n...", "completeness": 55},
  "world":      {"content": "# 世界观\n...", "completeness": 50},
  "characters": {"content": "# 人物\n...", "completeness": 60},
  "outline":    {"content": "# 大纲与伏笔\n...", "completeness": 45},
  "canon":      {"content": "# 禁区规则\n...", "completeness": 40}
}
```

- 五个 key 缺一不可。
- `content` 是 markdown 字符串，可以含 `\n`。
- `completeness` 必须是 0–100 的整数。

---

# briefing

- 题材：$genre
- 一句话简介：$brief
- 完整 briefing.json：

$briefing_json
