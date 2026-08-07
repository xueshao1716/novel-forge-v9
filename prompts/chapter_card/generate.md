---
name: generate
category: chapter_card
version: 1.0
variables: [chapter_num, act_position, target_wc, intent_focus, intent_tone, predator_ratio, plant_ratio, hooks_to_plant, hooks_to_resolve, prev_summary, active_hooks, character_states, world_snippets]
purpose: 章节写作卡生成 —— 冲突/爽点/结算/钩子
---

# 任务：为第 $chapter_num 章生成写作卡

你是**章节卡编辑**。基于章节意图 + 上下文，产出一张结构化写作卡，让写手照着卡片直接下笔就能出稿。严格 JSON 输出。

## 章节定位

- 三幕位置：**$act_position**（opening=开场铺垫 / rising=上升 / climax=高潮 / falling=下降 / resolution=收束）
- 目标字数：**$target_wc**
- 焦点：$intent_focus
- 语气：$intent_tone
- 爽感浓度：$predator_ratio · 伏笔浓度：$plant_ratio

## 意图指令

### 本章要新埋的伏笔
$hooks_to_plant

### 本章要兑现/推进的旧伏笔
$hooks_to_resolve

## 上下文摘要

### 上一章尾段
$prev_summary

### 当前活跃伏笔（供参考）
$active_hooks

### 主要角色状态
$character_states

### 世界/规则片段
$world_snippets

## 写作卡纪律

1. **conflict**（冲突）：本章最强的对立张力。要有具体对立双方（谁 vs 谁 vs 什么）。**踩读者情绪临界点**——太轻让读者无聊弃读，太狠让读者压抑弃读。代价要小到"本章还爽"，痛感要重到"读者记住这一刻"。≤ 80 字。
2. **payoff**（爽点）：本章要让读者"过瘾"或"揪心"的那一下——反杀、揭穿、逆转、突破、崩溃……不是"最后主角赢了"这种笼统。**优先制造"读者会加书架"的情绪，不追求故事完整度**。≤ 80 字。
3. **settlement**（结算）：本章结束时局势变成了什么样？谁得到了什么、失去了什么、暴露了什么？**如果有情感投射的具体物件/承诺/关系被触碰，一定要写出来**（比如某只招财猫被砸、某个刚许下的承诺被迫食言）。≤ 80 字。
4. **hook**（结尾钩子）：让读者非翻下一章不可的悬念。要有信息落差或情绪未解，不是"欲知后事如何"式的空喊。≤ 60 字。
5. **禁止 AI 味词**：不用"综上所述 / 值得注意的是 / 让我们 / 首先其次最后"。
6. **禁止"故事完整度"陷阱**：不要让主角在本章解决所有问题、把代价降到零、把冲突圆满收尾。**"读者留存"永远压倒"故事完整"**。

## 输出格式（严格 JSON，无围栏，无前言）

```
{
  "chapter": $chapter_num,
  "conflict": "陈默在便利店寻找登录痕迹，正撞见第二个自己的目击者小林——她认识他，他却不认识她。",
  "payoff": "小林说漏一句：'上次你借的那本书还没还。'——陈默意识到另一个自己在他生活里活得比他久。",
  "settlement": "陈默拿到第二个自己活动的第二个地点，恐惧从'我被跟着'升级为'我在被替换'。",
  "hook": "他掏出口袋钥匙——那不是他的。"
}
```

`conflict / payoff / settlement / hook` 四个字段都必须给，非空。
