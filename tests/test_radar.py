"""tests/test_radar.py — domain/radar 单元测试。

原则：
- 全 mock infra.http_fetcher.fetch，绝不打真实网络
- 校验 HTTP 成功、HTTP 失败降级、HTML 无法解析降级、写盘、summary/report 结构
"""
from __future__ import annotations

from unittest.mock import patch

import pytest

from domain import radar as radar_mod
from domain.radar import Radar, SourceResult, TrendReport
from infra.http_fetcher import HttpFetchError, HttpResponse


# ---------------------------------------------------------------------------
# 环境隔离：project_root / report_dir 都指向 tmp_path
# ---------------------------------------------------------------------------
@pytest.fixture
def radar_instance(tmp_path, monkeypatch):
    monkeypatch.setenv("NF_PROJECT_ROOT", str(tmp_path))
    report_dir = tmp_path / "BOOKS" / "_global" / "radar_reports"
    return Radar(report_dir=report_dir)


# ---------------------------------------------------------------------------
# 基础契约
# ---------------------------------------------------------------------------
def test_radar_loads_default_config(radar_instance):
    r = radar_instance
    # 4 大平台源都加载了
    assert set(r._sources_cfg.keys()) == {
        "qidian_rank", "fanqie_rank", "douban_novel", "zhihu_topic"
    }
    # 30+ 个标签分类
    tags_total = sum(len(v) for v in r._tag_categories.values())
    assert tags_total >= 27  # v7 有 27+，容忍配置微调
    # 三大分类必在
    assert set(r._tag_categories.keys()) >= {"题材", "设定", "节奏"}


def test_report_dir_created(tmp_path, monkeypatch):
    monkeypatch.setenv("NF_PROJECT_ROOT", str(tmp_path))
    r = Radar()
    assert r.report_dir.exists()
    assert r.report_dir.is_dir()
    # 应在 BOOKS/_global/radar_reports 下
    assert "radar_reports" in str(r.report_dir)


# ---------------------------------------------------------------------------
# 扫描：全部 HTTP 成功
# ---------------------------------------------------------------------------
def _fake_qidian_html():
    return (
        '<div><h4><a href="/1">书名A</a></h4>'
        '<span class="tag">玄幻</span><span class="tag">系统</span></div>'
        '<div><h4><a href="/2">书名B</a></h4>'
        '<span class="tag">都市</span></div>'
    )


def _fake_fanqie_html():
    return (
        '<a class="item-title" href="/1">爆款番茄书1</a>'
        '<a class="item-title" href="/2">爆款番茄书2</a>'
    )


def _fake_douban_html():
    return (
        '<a class="title-text" title="经典小说X">x</a>'
        '<a class="title-text" title="经典小说Y">y</a>'
    )


def _fake_zhihu_html():
    return (
        '<h2 class="ContentItem-title"><span>网文话题一</span></h2>'
        '<h2 class="ContentItem-title"><span>网文话题二</span></h2>'
    )


def _dispatch_fake(url, **kwargs):
    if "qidian" in url:
        return HttpResponse(url=url, status=200, text=_fake_qidian_html())
    if "fanqie" in url:
        return HttpResponse(url=url, status=200, text=_fake_fanqie_html())
    if "douban" in url:
        return HttpResponse(url=url, status=200, text=_fake_douban_html())
    if "zhihu" in url:
        return HttpResponse(url=url, status=200, text=_fake_zhihu_html())
    raise AssertionError(f"unexpected url: {url}")


def test_scan_all_http_success(radar_instance):
    with patch.object(radar_mod, "fetch", side_effect=_dispatch_fake) as m:
        report = radar_instance.scan()
    assert m.call_count == 4
    assert isinstance(report, TrendReport)
    assert set(report.sources.keys()) == {
        "qidian_rank", "fanqie_rank", "douban_novel", "zhihu_topic"
    }
    for src in report.sources.values():
        assert isinstance(src, SourceResult)
        assert src.error is None
        assert len(src.data) >= 1
    assert "扫描 4 个源，成功 4" in report.summary


# ---------------------------------------------------------------------------
# 扫描：HTTP 失败必须降级
# ---------------------------------------------------------------------------
def test_scan_http_error_falls_back(radar_instance):
    def always_fail(url, **kwargs):
        raise HttpFetchError("simulated network down", url=url)

    with patch.object(radar_mod, "fetch", side_effect=always_fail):
        report = radar_instance.scan()

    # 所有源都应降级但仍返回数据（fallback）
    for key, src in report.sources.items():
        assert src.error is not None, f"{key} 应记录降级原因"
        assert "simulated network down" in src.error
        assert len(src.data) >= 1, f"{key} 应有 fallback 数据"

    assert "降级 4" in report.summary


def test_scan_http_ok_but_html_unparseable_falls_back(radar_instance):
    """HTTP 200 但 HTML 里啥都匹配不出来 → 走降级。"""
    def empty_html(url, **kwargs):
        return HttpResponse(url=url, status=200, text="<html>nothing</html>")

    with patch.object(radar_mod, "fetch", side_effect=empty_html):
        report = radar_instance.scan()

    for key, src in report.sources.items():
        assert src.error == "HTML 无法解析", f"{key} 应因解析失败降级"
        assert len(src.data) >= 1


def test_scan_partial_failure(radar_instance):
    """一半源正常，一半源挂掉——各自处理。"""
    def mixed(url, **kwargs):
        if "qidian" in url or "fanqie" in url:
            return _dispatch_fake(url)
        raise HttpFetchError("dead", url=url)

    with patch.object(radar_mod, "fetch", side_effect=mixed):
        report = radar_instance.scan()

    assert report.sources["qidian_rank"].error is None
    assert report.sources["fanqie_rank"].error is None
    assert report.sources["douban_novel"].error is not None
    assert report.sources["zhihu_topic"].error is not None
    assert "成功 2" in report.summary
    assert "降级 2" in report.summary


# ---------------------------------------------------------------------------
# 分析
# ---------------------------------------------------------------------------
def test_analyze_titles_extracts_patterns(radar_instance):
    titles = [
        {"title": "重生之我在都市当BOSS", "tags": ["重生", "都市"]},
        {"title": "我靠系统横扫诸天", "tags": ["系统", "无敌"]},
        {"title": "穿越之开局一座山", "tags": ["穿越", "系统"]},
    ]
    out = radar_instance.analyze_titles(titles)
    assert out["total_samples"] == 3
    assert "重生开局" in out["patterns"]
    assert "系统流" in out["patterns"]
    assert "穿越设定" in out["patterns"]
    # tag_freq 是 [(tag, count), ...]
    top_tags = [t for t, _ in out["tag_freq"]]
    assert "系统" in top_tags
    assert out["trend_insight"] != "数据不足以形成趋势判断"


def test_analyze_titles_empty():
    r = Radar.__new__(Radar)  # 免配置最小构造
    out = Radar.analyze_titles(r, [])
    assert out["trend_insight"] == "无榜单数据"


# ---------------------------------------------------------------------------
# 报告 & 摘要
# ---------------------------------------------------------------------------
def test_write_report_persists_markdown(radar_instance):
    with patch.object(radar_mod, "fetch", side_effect=_dispatch_fake):
        report = radar_instance.scan(project_context="测试书名")
    path = radar_instance.write_report(report)
    assert path.exists()
    content = path.read_text(encoding="utf-8")
    assert "# 题材趋势简报" in content
    assert "测试书名" in content
    assert "扫描源状态" in content


def test_report_markdown_shows_fallback_warning(radar_instance):
    def always_fail(url, **kwargs):
        raise HttpFetchError("boom", url=url)
    with patch.object(radar_mod, "fetch", side_effect=always_fail):
        report = radar_instance.scan()
    assert "⚠️ 降级" in report.report_markdown
    assert "boom" in report.report_markdown


def test_summary_is_chinese(radar_instance):
    with patch.object(radar_mod, "fetch", side_effect=_dispatch_fake):
        report = radar_instance.scan()
    # 摘要以时间戳开头，中间必是中文
    assert report.summary.startswith("[题材雷达")
    assert "扫描" in report.summary


# ---------------------------------------------------------------------------
# 关键 clean-architecture 契约：domain 不 import requests/httpx
# ---------------------------------------------------------------------------
def test_domain_radar_does_not_import_requests():
    """AST 级检查：domain/radar 不能 import requests / httpx / urllib。"""
    import ast
    import inspect

    src = inspect.getsource(radar_mod)
    tree = ast.parse(src)
    forbidden = {"requests", "httpx", "urllib"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.add(node.module.split(".")[0])

    leaked = imported & forbidden
    assert not leaked, f"domain/radar 违规 import: {leaked}"
    assert "infra" in imported, "必须走 infra.http_fetcher"
