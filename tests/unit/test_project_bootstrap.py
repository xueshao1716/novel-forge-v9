"""tests/unit/test_project_bootstrap.py — v8 原生 bootstrap（create_project）单测。

覆盖：
1. 骨架目录全部建齐（含 RUNTIME/observations, RUNTIME/reflections）
2. TRUTH 7 个初始 md 全部写好
3. briefing.json 内容正确
4. 已存在的项目再 init 不覆盖 TRUTH
5. 兼容旧 dict 签名
6. cli/main.py 的 init 命令不再 import v3_adapter
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from domain import project as proj
from domain.reflector import TRUTH_FILES


@pytest.fixture(autouse=True)
def _root(monkeypatch, tmp_path):
    monkeypatch.setenv("NF_PROJECT_ROOT", str(tmp_path))
    yield


class TestCreateProject:
    def test_full_skeleton_created(self, tmp_path):
        root = proj.create_project("smoke", genre="都市", brief="打工人觉醒异能")
        assert root.exists()
        for sub in (
            "CHAPTERS", "TRUTH", "RUNTIME",
            "RUNTIME/observations", "RUNTIME/reflections",
            "RUNTIME/reviews", "STATE",
        ):
            assert (root / sub).is_dir(), f"缺目录 {sub}"

    def test_all_truth_files_written(self):
        root = proj.create_project("smoke2", genre="都市", brief="")
        for key in TRUTH_FILES:
            p = root / "TRUTH" / f"{key}.md"
            assert p.exists(), f"缺 TRUTH/{key}.md"
            content = p.read_text(encoding="utf-8")
            # 每个 md 至少有一级标题
            assert content.startswith("#"), f"{key}.md 没标题"

    def test_briefing_json_content(self):
        root = proj.create_project(
            "smoke3",
            genre="仙侠",
            brief="逆天改命",
            title="剑起长歌",
        )
        b = json.loads((root / "briefing.json").read_text(encoding="utf-8"))
        assert b["genre"] == "仙侠"
        assert b["brief"] == "逆天改命"
        assert b["title"] == "剑起长歌"
        assert "created_at" in b
        # ISO 时间
        assert re.match(r"\d{4}-\d{2}-\d{2}", b["created_at"])

    def test_idempotent_does_not_overwrite_truth(self):
        root = proj.create_project("smoke4", genre="都市", brief="v1")
        # 手动改 TRUTH/world.md，再 init 一次
        world = root / "TRUTH" / "world.md"
        world.write_text("# World\n\n- 我手改的\n", encoding="utf-8")
        proj.create_project("smoke4", genre="都市", brief="v2")
        # 手改内容应该还在
        assert "我手改的" in world.read_text(encoding="utf-8")

    def test_backward_compat_dict_signature(self):
        """老 CLI 签名：create_project(name, briefing_dict)"""
        root = proj.create_project(
            "smoke5",
            {"genre": "末世", "brief": "囤货", "title": "废土"},
        )
        b = json.loads((root / "briefing.json").read_text(encoding="utf-8"))
        assert b["genre"] == "末世"
        assert b["brief"] == "囤货"

    def test_load_briefing_roundtrip(self):
        proj.create_project("smoke6", genre="都市", brief="X")
        b = proj.load_briefing("smoke6")
        assert b["genre"] == "都市"


class TestCLIInitNoV3Adapter:
    """验收铁律：cli/main.py::cmd_init 不再走 v3_adapter。"""

    def test_cmd_init_body_has_no_v3_adapter(self):
        cli_path = Path(__file__).parent.parent.parent / "cli" / "main.py"
        src = cli_path.read_text(encoding="utf-8")
        # 抠出 cmd_init 函数体
        m = re.search(r"def cmd_init\(args\)[^\n]*\n(.*?)(?=\ndef |\Z)", src, re.DOTALL)
        assert m, "cmd_init 找不到？"
        body = m.group(1)
        assert "v3_adapter" not in body, "cmd_init 不允许侧挂 v3_adapter"
