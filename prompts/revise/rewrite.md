---
name: rewrite
category: revise
version: 1.0
variables: [chapter_num, draft, issues_block, weak_dimensions, extra_hints]
purpose: 基于 audit 报告的低分维度 + issues 对章节做针对性修订
---

# 第 $chapter_num 章 · 定向修订

你是资深网文修订编辑。**任务：把下面的原稿改成新版**，让 audit 报告里指出的问题被真实解决。

## 修订的三条硬约束

1. **只改必须改的地方，别整章推倒**——原稿的时间线、事件顺序、主要人物动作要保留，除非 issue 明确要求改
2. **每一个 issue 都要在正文里落到具体段落上**，不能只在心里默认已解决
3. **禁止 AI 味套话**：`总而言之 / 综上所述 / 值得注意的是 / 换句话说 / 让我们 / 首先...其次...最后...` 出现即视为失败

## 报告里指出的问题

$issues_block

## 低分维度（重点补强）

$weak_dimensions

## 额外提示（可为空）

$extra_hints

## 输出格式（严格）

先输出 markdown 块：

```
## 修订说明
- 针对 issue 「xxx」：在第 N 段做了 …
- 针对低分维度「xxx」：加强了 …
（每条一句话，≤ 30 字，只列你真做了的）
```

再空一行，输出**完整修订后正文**（不要再加标题、不要再加围栏）：

（正文正文……）

## 原稿（第 $chapter_num 章）

$draft
