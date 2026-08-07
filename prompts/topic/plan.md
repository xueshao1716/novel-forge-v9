---
name: plan
category: topic
version: 2.0
variables: [title, genre, brief]
purpose: 从 brief 生成营销定位 + 世界观骨架 + 主线大纲（标签块协议）
---

# 任务：从一句话选题生成完整的选题设计

你是**网文选题架构师**。给你一句话 brief，输出**营销定位 + 世界观骨架 + 主线大纲**三段。

## 输入

- 标题：$title
- 题材：$genre（tomato=番茄爽文 / literary=文艺向 / mixed=混合）
- 一句话灵感：
$brief

## 输出协议（严格按标签块）

**只用下面这些标签，标签内可以自由用中文引号、直引号、换行、markdown、任何字符。**

<positioning>
platform: 番茄小说 / 起点 / 掌阅 / 微信读书 中之一（一行）
target_reader: 一句话形容目标读者画像（含年龄段+痛点）
hook_pitch: ≤40字的一句话卖点（读者划到本书首屏时看到的钩子）
compare_to: 同题材爆款书 1｜同题材爆款书 2（用 ｜ 分隔，一行）
differentiator: 本作和上面对标书的核心差异点（一句话）
</positioning>

<world_skeleton>
≥300字的世界观骨架（Markdown 段落，可换行、可用引号），含时间、地点、权力/势力/规则、关键道具或金手指、社会背景。
金手指必写清"规则边界"：能做什么、不能做什么、代价是什么。
只写世界观，不写角色档案。
</world_skeleton>

<act1_setup>
一段第一幕（0-25%）：主角起点、金手指觉醒、第一个目标。段落体，不列表。
</act1_setup>

<act2_confrontation>
一段第二幕（25-75%）：主要对抗、成长、关键转折。段落体，不列表。
</act2_confrontation>

<act3_resolution>
一段第三幕（75-100%）：终章走向、主线收束方式。段落体，不列表。
</act3_resolution>

<key_hooks>
每行一个大钩子（贯穿全书 3-5 个），用 - 开头。示例：
- 主角身份秘密
- 反派身份
- 金手指来源
</key_hooks>

<chapter_hint>
target_length: 100
pace: 一段建议（几章内出金手指 / 几章内出主要反派 / 几章内出核心 love interest）
</chapter_hint>

## 判断纪律

1. hook_pitch 要像广告词，短促有钩，不文艺。
2. world_skeleton 只写世界观，不写角色档案。
3. 三幕都是段落体，不要写成大事记流水账。
4. key_hooks 是"能追到底"的大钩子，不是每章小钩子。
5. **每个标签只出现一次**，不要嵌套、不要重复。
6. 除标签块外**不加任何前言或结语**。
