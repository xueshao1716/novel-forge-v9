---
name: draft_quick
category: chapter
version: 1.1
variables: [chapter_num, title, intent, context, card, genre_rules]
purpose: 快速模式写正文（迭代草稿用，token 更省，v1.1 支持题材规则）
---

# 第 $chapter_num 章《$title》草稿

## 意图
$intent

## 上下文
$context

## 分镜卡
$card

$genre_rules

---

## 写作要求

- **人称铁律：全篇第三人称**（他/她/名字/身份指代），严禁任何第一人称叙述；代词节制，主语用名字/身份/动作交替。
- 2400–2900 汉字
- 结尾必须有钩子
- 短句为主，对话独立段
- 至少一个具体物件承载伏笔
- 不用"总而言之/首先/其次"这类词

只输出正文，从 `# 第X章 标题` 开始，无前言无总结。
