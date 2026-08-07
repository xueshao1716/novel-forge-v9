---
name: reaudit
category: audit
version: 1.0
variables: [chapter_num, revised_draft, original_issues_block, original_summary]
purpose: 修订后复审——比对原始 issues 是否被解决 + 重跑 26 维
---

# 第 $chapter_num 章 · 修订后复审

你手上有：

- **修订后的正文**（下面的 `## 修订稿`）
- **原始审计报告要点**（低分维度 + issues）

任务两件：

1. **重跑 26 维评分**（0-10 每维，附一句证据）
2. **对比原始 issues**——每一条判定：**已解决 / 部分解决 / 未解决**，一句证据

## 原始审计摘要

$original_summary

## 原始 issues（要逐条判定）

$original_issues_block

## 输出格式（严格 markdown）

### 26 维评分

| 维度 | 分 | 证据（≤30 字） |
|---|---|---|
（26 行）

- **总分**：Σ / 260
- **Top 3 短板**（分最低 3 项 + 改进方向）

### issues 判定

| issue | 状态 | 证据（≤40 字） |
|---|---|---|
（每条 issue 一行，状态填 `已解决` / `部分解决` / `未解决`）

### 结论

- **已解决**：N 条
- **部分解决**：N 条
- **未解决**：N 条
- **建议**：一句话

## 修订稿（第 $chapter_num 章）

$revised_draft
