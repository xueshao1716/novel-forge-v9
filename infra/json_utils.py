"""infra/json_utils — LLM JSON 输出解析统一兜底。

问题背景：多个 domain 模块（summary/character/layer/audit/reflector）都要解析
LLM 返回的 JSON，遇到 LLM 在字符串值里输出未转义的裸双引号会崩。此模块把
「抠 markdown 代码块 → 尝试直接解析 → 兜底转义引号重试」的统一逻辑抽出来。

对外契约::

    from infra.json_utils import loads_lenient, extract_json_object, extract_json_array

    obj = loads_lenient(payload)             # 直接 dict/list，遇裸引号会自动修
    obj = extract_json_object(llm_output)    # 从含 ```json``` / 前后废话的文本抠出 {…}
    arr = extract_json_array(llm_output)     # 抠 […]

严格性：本模块只做 LLM 输出的可控修复，绝不对用户可信数据放宽解析。
"""
from __future__ import annotations

import json
from typing import Any


def _sanitize_inner_quotes(payload: str) -> str:
    """把 JSON 字符串值内部的裸双引号转义。

    识别策略：字符扫描；遇到未转义的 `"` 时，向前跳过空白，若下一个非空白字符
    属于 `, } ] :` 则视为字符串结尾，保留；否则视为字符串内容里的裸引号，
    转义为 `\\"`。
    """
    out: list[str] = []
    in_string = False
    escaped = False
    i = 0
    n = len(payload)
    while i < n:
        c = payload[i]
        if escaped:
            out.append(c)
            escaped = False
            i += 1
            continue
        if c == "\\":
            out.append(c)
            escaped = True
            i += 1
            continue
        if c == '"':
            if not in_string:
                in_string = True
                out.append(c)
                i += 1
                continue
            # in_string==True：判断这个 " 是结尾还是内容
            j = i + 1
            while j < n and payload[j] in " \t\r\n":
                j += 1
            nxt = payload[j] if j < n else ""
            if nxt in (",", "}", "]", ":"):
                in_string = False
                out.append(c)
            else:
                out.append('\\"')
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _strip_code_fence(text: str) -> str:
    """去掉 ```json ... ``` 包裹。"""
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def loads_lenient(payload: str) -> Any:
    """`json.loads` + 兜底。直接吃已提取好的 JSON 片段。"""
    try:
        return json.loads(payload)
    except json.JSONDecodeError:
        return json.loads(_sanitize_inner_quotes(payload))


def extract_json_object(text: str) -> dict[str, Any]:
    """从 LLM 输出里抠第一个完整的 `{...}` 对象，用花括号平衡扫描，兼容字符串中的括号。"""
    text = _strip_code_fence(text)
    start = text.find("{")
    if start == -1:
        raise ValueError(f"未找到 JSON 对象：{text[:400]}")
    depth = 0
    in_str = False
    escape = False
    for i in range(start, len(text)):
        c = text[i]
        if escape:
            escape = False
            continue
        if c == "\\":
            escape = True
            continue
        if c == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                payload = text[start:i + 1]
                return loads_lenient(payload)
    # 没闭合，退化到旧策略
    r = text.rfind("}")
    if r <= start:
        raise ValueError(f"JSON 未闭合：{text[:400]}")
    return loads_lenient(text[start:r + 1])


def extract_json_array(text: str) -> list[Any]:
    """从 LLM 输出里抠第一个到最后一个 `[...]`，兜底解析。"""
    text = _strip_code_fence(text)
    l = text.find("[")
    r = text.rfind("]")
    if l == -1 or r == -1 or r <= l:
        raise ValueError(f"未找到 JSON 数组：{text[:400]}")
    payload = text[l:r + 1]
    return loads_lenient(payload)


__all__ = [
    "loads_lenient",
    "extract_json_object",
    "extract_json_array",
    "_sanitize_inner_quotes",  # 保留导出，便于测试
]
