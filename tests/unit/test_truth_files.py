"""tests/unit/test_truth_files.py — domain/truth 原生 CRUD 单测。

覆盖：
1. load 空文件返回 ''
2. list_truth_files 幂等排序
3. update_truth_file 覆盖模式
4. update_truth_file 追加模式带 chapter_hint
5. update_truth_file 同章重复追加不重复 header
6. snapshot_truth 拷贝 TRUTH 全量 + 元数据
7. diff_truth 检测变更
8. diff_truth 空 diff（无变化）
9. read_snapshot dataclass 契约
10. domain/truth 零 banned imports
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from domain import truth


@pytest.fixture(autouse=True)
def _root(monkeypatch, tmp_path):
    monkeypatch.setenv("NF_PROJECT_ROOT", str(tmp_path))
    yield


def _init(project: str = "smoke") -> Path:
    from domain import project as proj
    return proj.create_project(project, genre="都市", brief="test")


class TestLoadUpdate:
    def test_load_empty_returns_empty(self):
        _init()
        # world.md 由 project.create_project 初始化（有骨架）
        assert truth.load_truth_file("smoke", "world").startswith("#")

    def test_load_missing_returns_empty(self):
        _init()
        # 不存在的 name 应返回空串
        assert truth.load_truth_file("smoke", "nonexistent") == ""

    def test_update_full_overwrite(self):
        _init()
        truth.update_truth_file("smoke", "world", "# World\n\n手改内容\n")
        assert "手改内容" in truth.load_truth_file("smoke", "world")

    def test_update_with_chapter_hint_appends(self):
        _init()
        truth.update_truth_file(
            "smoke", "plot", "- ch3 埋钩：钥匙", chapter_hint=3,
        )
        text = truth.load_truth_file("smoke", "plot")
        assert "## Chapter 3" in text
        assert "- ch3 埋钩：钥匙" in text

    def test_update_chapter_hint_dedupe_header(self):
        _init()
        truth.update_truth_file("smoke", "plot", "- a", chapter_hint=1)
        truth.update_truth_file("smoke", "plot", "- b", chapter_hint=1)
        text = truth.load_truth_file("smoke", "plot")
        assert text.count("## Chapter 1") == 1
        assert "- a" in text and "- b" in text

    def test_update_accepts_name_with_md_suffix(self):
        _init()
        truth.update_truth_file("smoke", "world.md", "# W\n\n手改\n")
        assert "手改" in truth.load_truth_file("smoke", "world")


class TestList:
    def test_list_truth_files_returns_sorted_stems(self):
        _init()
        names = truth.list_truth_files("smoke")
        # 6+1 骨架都在
        for k in truth.TRUTH_FILES:
            assert k in names
        assert names == sorted(names)


class TestSnapshotDiff:
    def test_snapshot_copies_all_md(self):
        _init()
        snap_dir = truth.snapshot_truth("smoke", label="baseline")
        assert snap_dir.exists()
        assert (snap_dir / "TRUTH").is_dir()
        # 6+1 md 都在
        for k in truth.TRUTH_FILES:
            assert (snap_dir / "TRUTH" / f"{k}.md").exists()
        # 元数据
        meta = json.loads((snap_dir / "_truth_meta.json").read_text(encoding="utf-8"))
        assert meta["kind"] == "truth"
        assert meta["label"] == "baseline"

    def test_diff_detects_change(self):
        _init()
        snap_dir = truth.snapshot_truth("smoke", label="pre")
        snap_id = snap_dir.name
        truth.update_truth_file("smoke", "world", "- 新增一行", chapter_hint=1)
        d = truth.diff_truth("smoke", snap_id)
        assert "新增一行" in d
        assert "world.md" in d

    def test_diff_empty_when_unchanged(self):
        _init()
        snap_dir = truth.snapshot_truth("smoke", label="pre")
        d = truth.diff_truth("smoke", snap_dir.name)
        assert d == ""

    def test_diff_raises_when_snapshot_missing(self):
        _init()
        with pytest.raises(FileNotFoundError):
            truth.diff_truth("smoke", "not_a_real_snap")


class TestSnapshotDataclass:
    def test_read_snapshot_returns_dataclass(self):
        _init()
        snap = truth.read_snapshot("smoke")
        assert isinstance(snap, truth.TruthSnapshot)
        # world 骨架已初始化
        assert snap.world.startswith("#")
        cov = snap.coverage()
        assert set(cov.keys()) == set(truth.TRUTH_FILES)
        # health_score 是 0-1
        assert 0.0 <= snap.health_score() <= 1.0


class TestNoBannedImports:
    def test_domain_truth_no_http_openai(self):
        import domain.truth as mod
        src = Path(mod.__file__).read_text(encoding="utf-8")
        for banned in (
            "import openai", "from openai",
            "import httpx", "from httpx",
            "import requests", "from requests",
            "v3_adapter",
        ):
            assert banned not in src, f"domain/truth 不允许 `{banned}`"
