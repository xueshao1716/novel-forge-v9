"""tests/unit/test_reaudit.py — 修订后复审单测。

策略：
1. AuditReport dataclass 默认值
2. LLM mock：markdown 输出解析 resolved/partial/unresolved + 总分
3. 无 issues 情况（原始 audit 没抽出 issue，模型也只做 26 维）
4. LLM 失败降级
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from domain.audit import AuditReport, LLMAuditReport, reaudit_chapter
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


REVISED = "他抬手，指节发白，门被推开。" * 30

REAUDIT_OUTPUT = """### 26 维评分

| 维度 | 分 | 证据 |
|---|---|---|
| 开场吸附力 | 7 | 动作先行 |
| 章末钩子 | 8 | 门被推开 |
| 对白节奏 | 7 | ok |
| 动词精准 | 8 | 好 |

- 总分：188 / 260
- Top 3 短板：AI 味清理 / 感官在场 / 段落切分

### issues 判定

| issue | 状态 | 证据 |
|---|---|---|
| 章末钩子：请加一个"下一秒门被推开"的收束 | 已解决 | 结尾门推开 |
| 开场吸附力：把镜头从人物内心先拉到具体动作 | 部分解决 | 改了但还可以更狠 |
| AI 味清理：删掉"总而言之" | 未解决 | 仍有一处 |

### 结论

- 已解决：1 条
- 部分解决：1 条
- 未解决：1 条
- 建议：再清一遍 AI 味套话
"""


def _mock_client(content=REAUDIT_OUTPUT, model="reaudit-model", latency=2.5):
    client = MagicMock()
    client.complete_full.return_value = {
        "content": content,
        "reasoning_content": "",
        "model": model,
        "finish_reason": "stop",
        "usage": {"prompt_tokens": 200, "completion_tokens": 800, "total_tokens": 1000},
        "latency_s": latency,
    }
    return client


class TestAuditReportDataclass:
    def test_default(self):
        r = AuditReport(chapter_num=1)
        assert r.chapter_num == 1
        assert r.resolved_issues == []
        assert r.partially_resolved_issues == []
        assert r.unresolved_issues == []
        assert r.overall_score is None


class TestReauditChapter:
    def test_empty_text_returns_empty_report(self):
        r = reaudit_chapter(1, "", None)
        assert isinstance(r, AuditReport)
        assert r.dimensions == ""
        assert r.overall_score is None

    def test_happy_path_parses_verdicts_and_score(self):
        original = LLMAuditReport(
            chapter_num=3,
            dimensions="""| 维度 | 分 | 证据 |
|---|---|---|
| 章末钩子 | 3 | 没留悬念 |
| 开场吸附力 | 4 | 缺画面感 |

- 总分：120 / 260
""",
            model="orig",
        )
        client = _mock_client()
        with patch("domain.audit.get_client", return_value=client):
            r = reaudit_chapter(3, REVISED, original)
        _, kwargs = client.complete_full.call_args
        assert kwargs["role"] == "reaudit"
        assert r.chapter_num == 3
        assert r.overall_score == 188.0
        assert len(r.resolved_issues) == 1
        assert len(r.partially_resolved_issues) == 1
        assert len(r.unresolved_issues) == 1
        assert "已解决" not in r.unresolved_issues[0]
        assert r.model == "reaudit-model"

    def test_llm_failure_downgrades_to_unresolved(self):
        client = MagicMock()
        client.complete_full.side_effect = LLMError("boom")
        with patch("domain.audit.get_client", return_value=client):
            r = reaudit_chapter(
                1,
                REVISED,
                None,
                original_issues=["main issue", "second issue"],
            )
        assert r.overall_score is None
        # LLM 挂了，原始 issues 兜底进 unresolved
        assert r.unresolved_issues == ["main issue", "second issue"]

    def test_no_issue_table_treated_as_all_unresolved(self):
        """模型只输出 26 维不输出 issue 判定表时，原始 issues 全部当未解决。"""
        content = """### 26 维评分

| 维度 | 分 | 证据 |
|---|---|---|
| 开场 | 7 | ok |

- 总分：170 / 260
"""
        client = _mock_client(content=content)
        with patch("domain.audit.get_client", return_value=client):
            r = reaudit_chapter(1, REVISED, None, original_issues=["a", "b"])
        assert r.overall_score == 170.0
        assert r.unresolved_issues == ["a", "b"]
        assert r.resolved_issues == []

    def test_no_original_issues_still_returns_score(self):
        client = _mock_client()
        with patch("domain.audit.get_client", return_value=client):
            r = reaudit_chapter(2, REVISED, None)
        # 没原始 issues 也能跑，返回 26 维总分
        assert r.overall_score == 188.0

    def test_accepts_dict_original_audit(self):
        client = _mock_client()
        original = {
            "issues": ["主角没动作"],
            "weak_dimensions": ["动词精准"],
            "dimensions": "",
        }
        with patch("domain.audit.get_client", return_value=client):
            r = reaudit_chapter(1, REVISED, original)
        _, kwargs = client.complete_full.call_args
        # 传入 prompt 里应含 issue 内容
        assert "主角没动作" in kwargs["prompt"]
        assert r.overall_score == 188.0
