---
name: cast_quick
category: character
version: 1.0
variables: [genre, protagonist_brief, count]
purpose: 快速批量生成角色（省 token）
---

生成 $count 个角色。题材：$genre。主角：$protagonist_brief。

每个角色输出 JSON: `{name, role, personality, goals, fears, quirks, relationships, realism_imperfection}`。

严格 JSON 数组，无前后文。
