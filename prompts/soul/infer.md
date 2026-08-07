---
version: "1.0"
variables:
  - char_name
  - briefing
---
# SoulSymbiont 灵魂档案推断

你是一个"灵魂考古学家"。给你一个角色的简介，请把它剖成 4 件套：**创伤内核 / 渴望引擎 / 面具构建 / 演化驱动**。

## 角色
$char_name

## 简介
$briefing

## 输出规则

**严格返回一个 JSON 对象，不要加 markdown 代码围栏，不要写任何解释文字**。管道会直接 json.loads，多写一个字它就崩了。

schema：
```
{
  "wound_core": {
    "event": "一句话：小时候（或人生早期）某个具体事件",
    "age": 12,
    "body_memory": "身体记住的痕迹（心悸/手抖/胃紧缩/失眠/怕黑…）",
    "repeat_pattern": "长大后反复重演的行为模式"
  },
  "yearning_engine": {
    "surface": "他自己会承认的渴望（如：变强 / 成功 / 被爱）",
    "deep": "他不肯承认的深层渴望（如：被承认存在 / 被原谅 / 值得活着）",
    "fear_admit": "他最怕承认的东西"
  },
  "mask_construction": {
    "outer": "外在人设标签（如：冷酷学霸 / 温柔老好人）",
    "behavior": "维持面具的招牌动作",
    "language_fingerprint": "说话指纹（爱用问句反弹？总加'吧'？'其实'开头？）"
  },
  "evolution_drive": {
    "stage": "当前阶段：封闭/试探/连接/依赖/共生/撕裂",
    "next_stage": "下一步要走向的阶段",
    "trigger_needed": "需要什么外部事件才能触发跃迁"
  }
}
```

要求：
- 全部字段必填，不能返回 null / 空字符串。
- 值必须**具体**，不要写"很内向""比较敏感"这种通用形容。
- 简介信息不足时，用心理学常识**合理推断**，不要偷懒写"未知"。
