"""tests/unit/test_snapshot.py — infra/storage/snapshot 单测。

覆盖：
1. snapshot_before_chapter 建目录 + 拷 CHAPTERS/TRUTH/STATE
2. rollback 恢复删除的章节文件
3. rollback 找不到快照抛 FileNotFoundError
4. list_snapshots 只列 chapter 级快照，不混 truth-only
5. snapshot 元数据字段齐
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from infra.storage import snapshot as snap


@pytest.fixture(autouse=True)
def _root(monkeypatch, tmp_path):
    monkeypatch.setenv("NF_PROJECT_ROOT", str(tmp_path))
    yield


def _init(project: str = "snap_smoke") -> Path:
    from domain import project as proj
    root = proj.create_project(project, genre="都市", brief="test")
    # 写点章节 + STATE 数据方便验证
    (root / "CHAPTERS" / "ch001.md").write_text("原始 ch1\n", encoding="utf-8")
    (root / "STATE" / "chapter_states.json").write_text(
        json.dumps({"ch001": {"status": "WRITTEN"}}), encoding="utf-8",
    )
    return root


class TestSnapshotBeforeChapter:
    def test_snapshot_returns_id_and_creates_dirs(self):
        _init()
        sid = snap.snapshot_before_chapter("snap_smoke", 2, label="pre")
        assert sid.startswith("ch002_")
        assert "pre" in sid
        from infra import storage
        root = storage.project_path("snap_smoke")
        d = root / "RUNTIME" / "snapshots" / sid
        assert d.is_dir()
        # 三目录都拷了
        assert (d / "CHAPTERS" / "ch001.md").exists()
        assert (d / "TRUTH").is_dir()
        assert (d / "STATE" / "chapter_states.json").exists()

    def test_snapshot_meta_fields(self):
        _init()
        sid = snap.snapshot_before_chapter("snap_smoke", 2, label="pre")
        from infra import storage
        root = storage.project_path("snap_smoke")
        meta = json.loads(
            (root / "RUNTIME" / "snapshots" / sid / "_snapshot_meta.json").read_text(encoding="utf-8")
        )
        assert meta["snapshot_id"] == sid
        assert meta["chapter"] == 2
        assert meta["label"] == "pre"
        assert set(meta["dirs_copied"]) <= {"CHAPTERS", "TRUTH", "STATE"}
        assert "created_at" in meta


class TestRollback:
    def test_rollback_restores_deleted_chapter(self):
        _init()
        sid = snap.snapshot_before_chapter("snap_smoke", 2, label="pre")
        from infra import storage
        root = storage.project_path("snap_smoke")
        # 删掉章节 + 改 state
        (root / "CHAPTERS" / "ch001.md").unlink()
        (root / "STATE" / "chapter_states.json").write_text("{}", encoding="utf-8")
        # 回滚
        snap.rollback("snap_smoke", sid)
        assert (root / "CHAPTERS" / "ch001.md").exists()
        assert (root / "CHAPTERS" / "ch001.md").read_text(encoding="utf-8") == "原始 ch1\n"
        state = json.loads((root / "STATE" / "chapter_states.json").read_text(encoding="utf-8"))
        assert state == {"ch001": {"status": "WRITTEN"}}

    def test_rollback_missing_raises(self):
        _init()
        with pytest.raises(FileNotFoundError):
            snap.rollback("snap_smoke", "nope")


class TestListSnapshots:
    def test_list_returns_only_chapter_snapshots(self):
        _init()
        sid = snap.snapshot_before_chapter("snap_smoke", 2, label="pre")
        # 顺手做一个 truth-only snapshot（domain/truth），不该混进来
        from domain import truth
        truth.snapshot_truth("snap_smoke", label="truth_only")

        got = snap.list_snapshots("snap_smoke")
        ids = [x["snapshot_id"] for x in got]
        assert sid in ids
        # 每条都有 chapter 字段（我们只列 chapter 级）
        assert all("chapter" in x for x in got)
        # truth-only 快照不该出现
        assert not any(x["snapshot_id"].startswith("truth_") for x in got)
