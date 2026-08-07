---
name: cast_deep
category: character
version: 1.0
variables: [genre, protagonist_brief, count]
purpose: 深度批量生成角色（含关系网 + 现实缺陷）
---

# 任务：批量生成 $count 个角色

## 题材
$genre

## 主角简述
$protagonist_brief

## 硬要求（每个角色）

- **name**: 中文姓名
- **role**: `protagonist` / `antagonist` / `support` / `foil` / `mentor` 之一
- **personality**: 一句话，含**矛盾对立**（如"表面温和/骨子暴戾"）
- **goals**: 想要什么（表层 + 深层）
- **fears**: 最怕什么（不是抽象恐惧，是具体场景）
- **quirks**: 一个只属于他的小习惯（吃饭前拆筷子对齐 / 说话前咳一声）
- **relationships**: `{"角色名": "关系描述"}`，至少 1 项，与主角/其他角色的具体关系
- **realism_imperfection**: 一个"不完美"的地方（外貌瑕疵 / 认知偏差 / 生理弱点），让他像人不像模板

## 输出

严格 JSON 数组，无 markdown 包裹，无前言无总结：

```json
[
  { "name": "...", "role": "...", ... },
  ...
]
```
