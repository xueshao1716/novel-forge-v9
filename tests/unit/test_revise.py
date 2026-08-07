"""tests/unit/test_revise.py — revise 自动修订器单测。

策略：
1. dataclass + issues 抽取（多种 audit 形态）
2. LLM mock — 正常 markdown 输出解析成 issues_addressed + revised_text
3. 无 issues 也能跑（走 weak_dimensions）
4. LLM 失败降级（返回空 revised_text，不炸）
5. LLM 输出不含"## 修订说明"块的兜底
6. save / load 落盘往返
7. domain 层禁 openai / httpx / requests
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from domain.audit import LLMAuditReport
from domain.revise import (
    RevisionResult,
    extract_issues_from_audit,
    load_revision,
    revise_chapter,
    revised_chapter_path,
    revision_path,
    save_revision,
)
from infra.llm import LLMError, reset_client
from infra.prompt_loader import clear_cache


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://fake.example/v1")
    monkeypatch.setenv("LLM_MODEL", "test-default-model")
    monkeypatch.setenv("LLM_MAX_RETRIES", "1")
    monkeypatch.setenv("LLM_TIMEOUT", "5")
    monkeypatch.setenv("NF_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("LLM_LOG_COST", "0")
    reset_client()
    clear_cache()
    yield
    reset_client()
    clear_cache()


DRAFT = (
    "他站在门口。\n"
    "他看着雨。\n"
    "他走进屋子。\n"
    "他坐下。\n"
    "他闭上眼睛。\n"
) * 20


AUDIT_MD = """# 审计报告

| 维度 | 分 | 证据 |
|---|---|---|
| 开场吸附力 | 4 | 缺少画面感 |
| 章末钩子 | 3 | 没留悬念 |
| 对白节奏 | 7 | 尚可 |
| 动词精准 | 8 | 优秀 |

- 总分：120 / 260
- **Top 3 最短板**：
  - 章末钩子：请加一个"下一秒门被推开"的收束
  - 开场吸附力：把镜头从人物内心先拉到具体动作
  - AI 味清理：删掉"总而言之"
"""


def _mock_client(revised_body: str, notes: str = "", *, model="reviser-model", latency=1.2):
    if notes:
        content = f"## 修订说明\n{notes}\n\n{revised_body}"
    else:
        content = revised_body
    client = MagicMock()
    client.complete_full.return_value = {
        "content": content,
        "reasoning_content": "",
        "model": model,
        "finish_reason": "stop",
        "usage": {"prompt_tokens": 100, "completion_tokens": 500, "total_tokens": 600},
        "latency_s": latency,
    }
    return client


class TestExtractIssues:
    def test_from_markdown_string(self):
        issues, weak = extract_issues_from_audit(AUDIT_MD)
        assert "章末钩子" in weak
        assert "开场吸附力" in weak
        # 高分维度不进 weak
        assert "动词精准" not in weak
        # Top 3 短板条目会进 issues
        assert any("章末钩子" in i for i in issues)

    def test_from_dict_shortcut(self):
        payload = {
            "issues": ["主体生命矛盾缺失", "章末无钩子"],
            "weak_dimensions": ["章末钩子"],
        }
        issues, weak = extract_issues_from_audit(payload)
        assert "主体生命矛盾缺失" in issues
        assert weak == ["章末钩子"]

    def test_from_llm_audit_report(self):
        rep = LLMAuditReport(chapter_num=1, dimensions=AUDIT_MD, model="m")
        issues, weak = extract_issues_from_audit(rep)
        assert "章末钩子" in weak
        assert issues  # 有 top 3 内容

    def test_empty_report(self):
        assert extract_issues_from_audit(None) == ([], [])
        assert extract_issues_from_audit("") == ([], [])
        assert extract_issues_from_audit({}) == ([], [])


class TestRevisionResultDataclass:
    def test_default(self):
        r = RevisionResult(chapter_num=2)
        assert r.chapter_num == 2
        assert r.revised_text == ""
        assert r.issues_addressed == []
        assert r.tokens == {}


class TestReviseChapter:
    def test_empty_draft_returns_empty(self):
        r = revise_chapter(1, "", AUDIT_MD)
        assert r.revised_text == ""
        assert r.chapter_num == 1

    def test_happy_path_llm_output_parsed(self):
        revised_body = "他抬手，指节发白。窗外雨突然停了——门却在这时被推开。" * 5
        notes = (
            "- 针对 issue「章末钩子」：在结尾补了'门被推开'的收束\n"
            "- 针对低分维度「开场吸附力」：把开头改成动作特写\n"
        )
        client = _mock_client(revised_body, notes=notes)
        with patch("domain.revise.get_client", return_value=client):
            r = revise_chapter(3, DRAFT, AUDIT_MD)
        _, kwargs = client.complete_full.call_args
        assert kwargs["role"] == "reviser"
        assert r.chapter_num == 3
        assert "被推开" in r.revised_text
        assert len(r.issues_addressed) == 2
        assert r.model == "reviser-model"
        assert r.tokens["total_tokens"] == 600
        assert "章末钩子" in r.weak_dimensions

    def test_no_revision_notes_falls_back(self):
        """LLM 没输出「## 修订说明」时，全文当正文，issues_addressed 兜底用 audit issues。"""
        client = _mock_client("这就是修订后的整章正文，没有说明块。" * 5)
        with patch("domain.revise.get_client", return_value=client):
            r = revise_chapter(2, DRAFT, AUDIT_MD)
        assert r.revised_text.startswith("这就是修订后的整章正文")
        # 兜底：从 audit 抽的 issues 会顶上去
        assert r.issues_addressed  # 非空

    def test_llm_failure_returns_empty_but_keeps_weak(self):
        client = MagicMock()
        client.complete_full.side_effect = LLMError("boom")
        with patch("domain.revise.get_client", return_value=client):
            r = revise_chapter(1, DRAFT, AUDIT_MD)
        assert r.revised_text == ""
        # 即使 LLM 失败，weak_dimensions 仍在（是本地抽的）
        assert "章末钩子" in r.weak_dimensions

    def test_works_with_dict_audit(self):
        client = _mock_client("修订后的正文。" * 5, notes="- 补强了动作")
        payload = {"issues": ["主体没动作"], "weak_dimensions": ["动词精准"]}
        with patch("domain.revise.get_client", return_value=client):
            r = revise_chapter(4, DRAFT, payload)
        # prompt 里应带上 issues
        _, kwargs = client.complete_full.call_args
        assert "主体没动作" in kwargs["prompt"]
        assert r.issues_addressed == ["补强了动作"]

    def test_extra_hints_passed_through(self):
        client = _mock_client("修订正文。" * 5)
        with patch("domain.revise.get_client", return_value=client):
            revise_chapter(1, DRAFT, AUDIT_MD, extra_hints="必须保留主角名字'陈默'。")
        _, kwargs = client.complete_full.call_args
        assert "陈默" in kwargs["prompt"]


class TestSaveLoadRevision:
    def test_roundtrip(self, tmp_path):
        result = RevisionResult(
            chapter_num=5,
            revised_text="这是修订后的正文。" * 10,
            issues_addressed=["补了钩子", "改了开场"],
            weak_dimensions=["章末钩子"],
            revision_notes="- 补了钩子\n- 改了开场",
            latency_s=1.5,
            model="mm",
            tokens={"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
        )
        p = save_revision(tmp_path, result)
        assert p == revision_path(tmp_path, 5)
        assert p.exists()
        assert revised_chapter_path(tmp_path, 5).exists()
        loaded = load_revision(tmp_path, 5)
        assert loaded is not None
        assert loaded.chapter_num == 5
        assert "修订后的正文" in loaded.revised_text
        assert loaded.issues_addressed == ["补了钩子", "改了开场"]
        assert loaded.model == "mm"
        assert loaded.tokens["total_tokens"] == 30

    def test_load_missing_returns_none(self, tmp_path):
        assert load_revision(tmp_path, 99) is None

    def test_save_skips_raw(self, tmp_path):
        import json as _json
        r = RevisionResult(chapter_num=1, revised_text="正文", raw="a" * 5000)
        save_revision(tmp_path, r)
        data = _json.loads(revision_path(tmp_path, 1).read_text(encoding="utf-8"))
        assert "raw" not in data
        assert "revised_text" not in data  # 正文单独存 md


class TestReviseNoBannedImports:
    def test_no_llm_lib_direct(self):
        import domain.revise as mod
        src = Path(mod.__file__).read_text(encoding="utf-8")
        for banned in (
            "import openai", "from openai",
            "import httpx", "from httpx",
            "import requests", "from requests",
            "v3_adapter",
        ):
            assert banned not in src, f"domain 层不应出现 `{banned}`"

    def test_no_hardcoded_model(self):
        import domain.revise as mod
        src = Path(mod.__file__).read_text(encoding="utf-8")
        for banned in ("deepseek-", "glm-5-", "minimax-m3-", "Bearer "):
            assert banned not in src, f"domain 层不应硬编码 `{banned}`"
