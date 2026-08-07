"""domain/layer — 5 层共进化引擎（v8 原生化）。

从 v7 的 `foundation/layer_engine.py` 剥离出干净版本：
- **5 层**：voice（叙事声音）/ world（世界观）/ characters（人物）/
  outline（大纲+伏笔）/ canon（禁区规则）
- **LayerState dataclass**：每层含 `content`（markdown）+ `completeness`
  （0-100）+ `last_updated_ch`（最近由哪一章更新）。
- **主函数**：
  * `initialize_layers(project, briefing)` — 冷启，一次给出五层初稿
  * `evolve_layers(project, chapter_num, chapter_text)` — 章末增量演进
  * `check_layers(project)` — 各层完成度评分 + 改进建议
- **存储**：`<project>/LAYERS/{voice,world,characters,outline,canon}.md`，
  每份 md 顶部有 YAML frontmatter 保存 `completeness` 和 `last_updated_ch`。

domain 层零 openai/httpx/requests import。LLM 走 `infra.llm.get_client()`，
prompt 走 `infra.prompt_loader.load_prompt()`。
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from infra import storage
from infra.llm import LLMError, get_client
from infra.prompt_loader import load_prompt

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
LAYER_ORDER: tuple[str, ...] = ("voice", "world", "characters", "outline", "canon")

LAYER_DESCRIPTIONS: dict[str, str] = {
    "voice": "叙事声音：文风、语气、叙事视角、句式偏好",
    "world": "世界观：地理/历史/势力/规则体系",
    "characters": "人物：主角/配角/反派，性格弧线/动机/关系",
    "outline": "大纲+伏笔：章节规划、伏笔网络、节奏曲线",
    "canon": "禁区规则：不可违背的硬事实与题材边界",
}

LAYER_HEADINGS: dict[str, str] = {
    "voice": "# 叙事声音",
    "world": "# 世界观",
    "characters": "# 人物",
    "outline": "# 大纲与伏笔",
    "canon": "# 禁区规则",
}


# ---------------------------------------------------------------------------
# dataclass
# ---------------------------------------------------------------------------
@dataclass
class LayerContent:
    """单层的状态。"""
    content: str = ""
    completeness: int = 0
    last_updated_ch: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LayerState:
    """5 层共进化状态。"""
    voice: LayerContent = field(default_factory=LayerContent)
    world: LayerContent = field(default_factory=LayerContent)
    characters: LayerContent = field(default_factory=LayerContent)
    outline: LayerContent = field(default_factory=LayerContent)
    canon: LayerContent = field(default_factory=LayerContent)

    def get(self, key: str) -> LayerContent:
        if key not in LAYER_ORDER:
            raise KeyError(f"未知层：{key}. 可选：{LAYER_ORDER}")
        return getattr(self, key)

    def set(self, key: str, layer: LayerContent) -> None:
        if key not in LAYER_ORDER:
            raise KeyError(f"未知层：{key}")
        setattr(self, key, layer)

    def to_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k).to_dict() for k in LAYER_ORDER}

    def all_completeness(self) -> dict[str, int]:
        return {k: getattr(self, k).completeness for k in LAYER_ORDER}


# ---------------------------------------------------------------------------
# 磁盘 I/O —— LAYERS/*.md 带 frontmatter
# ---------------------------------------------------------------------------
_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.DOTALL)


def layer_path(project_root: Path, key: str) -> Path:
    return project_root / "LAYERS" / f"{key}.md"


def _parse_layer_file(text: str) -> LayerContent:
    m = _FRONTMATTER_RE.match(text)
    if not m:
        # 兼容：没有 frontmatter 时，content 就是整个文本
        return LayerContent(content=text.strip(), completeness=0, last_updated_ch=0)
    fm_raw, body = m.group(1), m.group(2)
    try:
        fm = yaml.safe_load(fm_raw) or {}
    except yaml.YAMLError as e:
        log.warning("LAYERS frontmatter 解析失败: %s", e)
        fm = {}
    return LayerContent(
        content=body.strip(),
        completeness=int(fm.get("completeness", 0) or 0),
        last_updated_ch=int(fm.get("last_updated_ch", 0) or 0),
    )


def _dump_layer_file(layer: LayerContent) -> str:
    fm = yaml.safe_dump(
        {"completeness": int(layer.completeness), "last_updated_ch": int(layer.last_updated_ch)},
        allow_unicode=True,
        sort_keys=True,
    ).strip()
    body = layer.content.strip()
    return f"---\n{fm}\n---\n\n{body}\n"


def read_layer_state(project_root: Path) -> LayerState:
    """从 <project>/LAYERS/ 读回 5 层。文件不存在的层保留空默认值。"""
    state = LayerState()
    layers_dir = project_root / "LAYERS"
    if not layers_dir.exists():
        return state
    for key in LAYER_ORDER:
        p = layer_path(project_root, key)
        if p.exists():
            state.set(key, _parse_layer_file(p.read_text(encoding="utf-8")))
    return state


def write_layer_state(project_root: Path, state: LayerState) -> dict[str, Path]:
    """把 5 层写盘，返回 {key: path}。永远原子写。"""
    (project_root / "LAYERS").mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}
    for key in LAYER_ORDER:
        layer = state.get(key)
        p = layer_path(project_root, key)
        storage.atomic_write_text(p, _dump_layer_file(layer))
        paths[key] = p
    return paths


# ---------------------------------------------------------------------------
# LLM 输出解析
# ---------------------------------------------------------------------------
def _extract_json_object(text: str) -> dict[str, Any]:
    """从 LLM 输出里抠出第一个 JSON 对象，容忍 ```json 围栏 + 裸引号兜底。"""
    from infra.json_utils import extract_json_object as _impl
    try:
        return _impl(text)
    except ValueError as e:
        # 保留原有报错信息风格
        raise ValueError(f"未找到 JSON 对象：{text[:200]}") from e


def _clamp_completeness(v: Any, floor: int = 0, ceil: int = 100) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return floor
    return max(floor, min(ceil, n))


def _snapshot_for_prompt(state: LayerState, per_layer_cap: int = 1500) -> str:
    parts: list[str] = []
    for key in LAYER_ORDER:
        layer = state.get(key)
        body = layer.content.strip() or "（空）"
        if len(body) > per_layer_cap:
            body = body[:per_layer_cap] + "\n... (省略)"
        parts.append(
            f"### {key}.md（completeness={layer.completeness}, "
            f"last_updated_ch={layer.last_updated_ch}）\n{body}"
        )
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# 主入口 1：initialize_layers
# ---------------------------------------------------------------------------
def initialize_layers(project: str | Path, briefing: dict[str, Any]) -> LayerState:
    """从 briefing 冷启 5 层。**不覆盖**已经就绪的层。

    参数:
        project: 项目名或绝对路径
        briefing: dict，至少含 title/genre/brief

    返回:
        LayerState（写盘完毕）
    """
    project_root = _project_root(project)
    current = read_layer_state(project_root)

    tmpl = load_prompt("layer/init")
    prompt = tmpl.render(
        title=str(briefing.get("title") or ""),
        genre=str(briefing.get("genre") or ""),
        brief=str(briefing.get("brief") or ""),
        briefing_json=json.dumps(briefing, ensure_ascii=False, indent=2),
    )
    client = get_client()
    try:
        resp = client.complete_full(
            prompt=prompt,
            role="layer_engine",
            system="你是 5 层共进化引擎，只输出 JSON，不解释。",
        )
    except LLMError as e:
        log.warning("layer.initialize LLM 失败: %s，落回空 state", e)
        write_layer_state(project_root, current)
        return current

    try:
        data = _extract_json_object(resp["content"])
    except (ValueError, json.JSONDecodeError) as e:
        log.warning("layer.initialize JSON 解析失败: %s", e)
        write_layer_state(project_root, current)
        return current

    new_state = LayerState()
    for key in LAYER_ORDER:
        node = data.get(key) or {}
        # LLM 有时会直接把 content 写成字符串
        if isinstance(node, str):
            content = node
            completeness = 0
        elif isinstance(node, dict):
            content = str(node.get("content") or "").strip()
            completeness = _clamp_completeness(node.get("completeness", 0))
        else:
            content, completeness = "", 0

        prev = current.get(key)
        # 已经就绪（有内容）的层不覆盖，用旧的
        if prev.content.strip():
            new_state.set(key, prev)
            continue
        if not content:
            content = f"{LAYER_HEADINGS[key]}\n\n（待补充）"
            completeness = min(completeness, 20)
        new_state.set(
            key,
            LayerContent(
                content=content,
                completeness=completeness,
                last_updated_ch=0,
            ),
        )

    write_layer_state(project_root, new_state)
    return new_state


# ---------------------------------------------------------------------------
# 主入口 2：evolve_layers
# ---------------------------------------------------------------------------
def evolve_layers(
    project: str | Path,
    chapter_num: int,
    chapter_text: str,
) -> LayerState:
    """章末增量演进 5 层。

    参数:
        project: 项目名或绝对路径
        chapter_num: 本章编号
        chapter_text: 本章成稿（polished 或 draft）

    返回:
        LayerState（写盘完毕）
    """
    project_root = _project_root(project)
    current = read_layer_state(project_root)

    if not chapter_text or not chapter_text.strip():
        return current

    tmpl = load_prompt("layer/evolve")
    prompt = tmpl.render(
        chapter_num=chapter_num,
        chapter_text=chapter_text,
        layers_snapshot=_snapshot_for_prompt(current),
    )
    client = get_client()
    try:
        resp = client.complete_full(
            prompt=prompt,
            role="layer_engine",
            system="你是 5 层共进化引擎，只输出 JSON，不解释。",
        )
    except LLMError as e:
        log.warning("layer.evolve LLM 失败: %s，保留旧 state", e)
        return current

    try:
        data = _extract_json_object(resp["content"])
    except (ValueError, json.JSONDecodeError) as e:
        log.warning("layer.evolve JSON 解析失败: %s", e)
        return current

    new_state = LayerState()
    for key in LAYER_ORDER:
        prev = current.get(key)
        node = data.get(key) or {}
        if not isinstance(node, dict):
            new_state.set(key, prev)
            continue

        content = str(node.get("content") or "").strip()
        completeness = _clamp_completeness(node.get("completeness", prev.completeness))
        changed = bool(node.get("changed", False))

        if not content:
            # 空内容，保留旧的
            new_state.set(key, prev)
            continue

        # completeness 单调不降
        completeness = max(completeness, prev.completeness)

        # 判定这一层是否真的变了
        content_changed = content != prev.content.strip()
        if content_changed or changed:
            new_state.set(
                key,
                LayerContent(
                    content=content,
                    completeness=completeness,
                    last_updated_ch=chapter_num,
                ),
            )
        else:
            # 内容和 LLM 声明都没变，只更 completeness
            new_state.set(
                key,
                LayerContent(
                    content=prev.content,
                    completeness=completeness,
                    last_updated_ch=prev.last_updated_ch,
                ),
            )

    write_layer_state(project_root, new_state)
    return new_state


# ---------------------------------------------------------------------------
# 主入口 3：check_layers
# ---------------------------------------------------------------------------
def check_layers(project: str | Path) -> dict[str, Any]:
    """给 5 层做体检 → {layer: {completeness, strengths, gaps, suggestion}}。

    返回结构::

        {
            "voice": {"completeness": 65, "strengths": [...], "gaps": [...], "suggestion": "..."},
            ...
            "summary": {"average": 62, "min_layer": "canon", "min_score": 40,
                        "ready_for_writing": False},
            "model": "minimax-m3",
            "latency_s": 1.23,
        }
    """
    project_root = _project_root(project)
    state = read_layer_state(project_root)

    tmpl = load_prompt("layer/check")
    prompt = tmpl.render(layers_snapshot=_snapshot_for_prompt(state))
    client = get_client()

    empty_report: dict[str, Any] = {}
    for key in LAYER_ORDER:
        empty_report[key] = {
            "completeness": state.get(key).completeness,
            "strengths": [],
            "gaps": [],
            "suggestion": "",
        }

    try:
        resp = client.complete_full(
            prompt=prompt,
            role="layer_engine",
            system="你是 5 层共进化审查官，只输出 JSON，不解释。",
        )
    except LLMError as e:
        log.warning("layer.check LLM 失败: %s", e)
        return {**empty_report, "summary": _summarize(empty_report), "model": "", "latency_s": 0.0}

    try:
        data = _extract_json_object(resp["content"])
    except (ValueError, json.JSONDecodeError) as e:
        log.warning("layer.check JSON 解析失败: %s", e)
        return {
            **empty_report,
            "summary": _summarize(empty_report),
            "model": resp.get("model", ""),
            "latency_s": resp.get("latency_s", 0.0),
        }

    report: dict[str, Any] = {}
    for key in LAYER_ORDER:
        node = data.get(key) or {}
        if not isinstance(node, dict):
            node = {}
        completeness = _clamp_completeness(node.get("completeness", state.get(key).completeness))
        strengths = _coerce_str_list(node.get("strengths"))
        gaps = _coerce_str_list(node.get("gaps"))
        suggestion = str(node.get("suggestion") or "").strip()
        report[key] = {
            "completeness": completeness,
            "strengths": strengths,
            "gaps": gaps,
            "suggestion": suggestion,
        }

    result = {
        **report,
        "summary": _summarize(report),
        "model": resp.get("model", ""),
        "latency_s": resp.get("latency_s", 0.0),
    }
    return result


def _summarize(report: dict[str, Any]) -> dict[str, Any]:
    """给 check 结果算一个总结。"""
    scores = {k: int(report[k].get("completeness", 0)) for k in LAYER_ORDER if k in report}
    if not scores:
        return {"average": 0, "min_layer": "", "min_score": 0, "ready_for_writing": False}
    avg = int(round(sum(scores.values()) / len(scores)))
    min_layer, min_score = min(scores.items(), key=lambda kv: kv[1])
    # "可以进入连续写作"：voice+world ≥ 70, characters+outline ≥ 65, canon ≥ 40
    ready = (
        scores.get("voice", 0) >= 70
        and scores.get("world", 0) >= 70
        and scores.get("characters", 0) >= 65
        and scores.get("outline", 0) >= 65
        and scores.get("canon", 0) >= 40
    )
    return {
        "average": avg,
        "min_layer": min_layer,
        "min_score": min_score,
        "ready_for_writing": ready,
    }


def _coerce_str_list(v: Any) -> list[str]:
    if not v:
        return []
    if isinstance(v, str):
        return [v.strip()] if v.strip() else []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    return []


def _project_root(project: str | Path) -> Path:
    if isinstance(project, Path):
        return project
    return storage.project_path(project)


__all__ = [
    "LAYER_ORDER",
    "LAYER_DESCRIPTIONS",
    "LayerContent",
    "LayerState",
    "layer_path",
    "read_layer_state",
    "write_layer_state",
    "initialize_layers",
    "evolve_layers",
    "check_layers",
]
