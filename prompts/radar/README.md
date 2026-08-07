# prompts/radar/

v7 `radar/radar_engine.py` 里没有 LLM 调用，全部靠 HTTP 抓取 + 正则解析 +
规则统计，故 v8 `domain/radar` 移植后同样不需要 prompt 模板。

若未来给雷达加 LLM 二次总结（例如让模型基于 tag 分布写一段“本月赛道机会
点”），在这个目录新建 `<name>.md`，用 `infra.prompt_loader.load_prompt(
"radar/<name>")` 加载即可。约定见 `infra/prompt_loader/__init__.py`。
