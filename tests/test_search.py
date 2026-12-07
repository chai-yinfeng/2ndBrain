"""库内检索（ADR 0034）：FTS5 索引、主题/链接扩展、单篇整理接入；仅临时目录与 fake 后端。"""

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from secondbrain import config, db
from secondbrain.cli import app
from secondbrain.llm.fake import FakeBackend
from secondbrain.llm.schemas import RelatedVerdicts, SearchTerms
from secondbrain.models import FilterSettings
from secondbrain.urls import content_hash
from secondbrain.wiki import related, search
from secondbrain.wiki.ingest import ingest_item
from secondbrain.wiki.related import material_item, terms_messages
from secondbrain.wiki.store import Page, new_meta, open_wiki
from secondbrain.wiki.topics import create_topic

TODAY = date(2026, 12, 1)
NOW = datetime(2026, 12, 1, 10, tzinfo=UTC)
runner = CliRunner()


def add(wiki, slug, title, body="", *, kind="concept", **meta):
    data = new_meta(title, kind, TODAY)
    data.update(meta)
    page = Page(slug, data, f"# {title}\n\n{body}\n")
    wiki.save_page(page)
    return page


@pytest.fixture
def wiki(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SB_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SB_LLM_BACKEND", "fake")
    wiki = open_wiki(config.wiki_dir(), config.raw_dir())
    create_topic(wiki, "storage", "存储系统", "数据如何落盘", today=TODAY)
    add(wiki, "kv-cache", "KV cache", "注意力的键值缓存，用显存换计算。",
        summary="缓存注意力键值", aliases=["键值缓存"])
    add(wiki, "lsm-tree", "LSM tree", "Log-structured merge trees batch writes in memory.",
        topics=["[[storage]]"])
    add(wiki, "b-tree", "B-tree", "平衡树索引，页式存储。", topics=["[[storage]]"])
    add(wiki, "raft", "Raft", "Consensus for replicated logs.\n\n## 关联依据\n\n"
        "- [[lsm-tree|LSM tree]]：日志复制后写入存储引擎。\n")
    add(wiki, "secret", "Secret page", "公开正文。\n\n## 个人笔记\n\n私密想法 zebra")
    wiki.reload_pages()
    return wiki


def new_material(conn, title, text):
    item_id, _, _ = db.persist_material(
        conn,
        db.NewItem(
            source_id=None, url="", url_canonical=f"text:{title}",
            content_hash=content_hash(title, text), title=title, author=None, summary=None,
            content=text, original_text=text, extract_method="manual_text",
            published_at=None, completeness="full", origin_kind="text", origin_locator=title,
        ),
        NOW,
    )
    conn.commit()
    return item_id


def slugs(result):
    return [hit.page.slug for hit in result.hits]


def test_chinese_english_and_alias_queries(wiki):
    assert slugs(search.search(wiki, ["缓存"], 10))[0] == "kv-cache"
    assert slugs(search.search(wiki, ["键值缓存"], 10))[0] == "kv-cache"  # 别名与正文
    assert slugs(search.search(wiki, ["KV"], 10)) == ["kv-cache"]  # 两字符英文
    assert "lsm-tree" in slugs(search.search(wiki, ["write"], 10))  # porter：writes
    assert slugs(search.search(wiki, ["存储"], 10))[0] in {"b-tree", "storage"}
    hit = search.search(wiki, ["缓存"], 10).hits[0]
    assert hit.sources == [search.DIRECT] and hit.rank is not None
    assert "缓存" in hit.snippet


def test_private_sections_and_markers_are_not_indexed(wiki):
    add(wiki, "marked", "Marked", "<!-- wiki-ingest:start material-7:abc -->\n可见内容")
    wiki.reload_pages()
    assert search.search(wiki, ["ingest"], 10).hits == []
    assert "<!--" not in search.search(wiki, ["可见内容"], 10).hits[0].snippet
    assert search.search(wiki, ["zebra"], 10).hits == []
    assert search.search(wiki, ["私密想法"], 10).hits == []
    assert "secret" in slugs(search.search(wiki, ["公开正文"], 10))


def test_results_follow_page_changes_and_index_rebuilds(wiki):
    assert search.search(wiki, ["gossip"], 10).hits == []
    page = wiki.pages["raft"]
    page.body = "# Raft\n\nGossip and consensus.\n"
    wiki.save_page(page)
    add(wiki, "new-page", "Gossip protocol", "Epidemic broadcast.")
    wiki.reload_pages()
    assert set(slugs(search.search(wiki, ["gossip"], 10))) == {"raft", "new-page"}
    wiki.pages["new-page"].path.unlink()
    wiki.reload_pages()
    assert slugs(search.search(wiki, ["gossip"], 10)) == ["raft"]
    search.index_path().unlink()
    assert slugs(search.search(wiki, ["gossip"], 10)) == ["raft"]  # 删除后自动重建
    assert search.rebuild_index(wiki) == sum(p.is_visible for p in wiki.pages.values())


def test_topic_and_link_expansion_marks_sources(wiki):
    result = search.search(wiki, ["consensus"], 10)
    by_slug = {hit.page.slug: hit.sources for hit in result.hits}
    assert slugs(result)[0] == "raft" and by_slug["raft"] == [search.DIRECT]
    assert by_slug["lsm-tree"] == [search.LINK]
    assert "b-tree" not in by_slug  # 扩展只走一步，不从扩展页继续
    result = search.search(wiki, ["merge"], 10)
    by_slug = {hit.page.slug: hit.sources for hit in result.hits}
    assert by_slug["lsm-tree"] == [search.DIRECT]
    assert by_slug["b-tree"] == [search.TOPIC] and by_slug["raft"] == [search.LINK]
    literal = search.search(wiki, ["merge"], 10, literal=[wiki.pages["lsm-tree"]])
    assert literal.hits[0].sources == [search.DIRECT, search.LITERAL]
    # 未被检索命中的字面提及页排在直接命中之后、扩展之前
    literal = search.search(wiki, ["merge"], 10, literal=[wiki.pages["secret"]])
    assert slugs(literal)[:2] == ["lsm-tree", "secret"]
    assert literal.hits[1].sources == [search.LITERAL]


def test_limit_records_omitted_counts(wiki):
    result = search.search(wiki, ["merge"], 1)
    assert slugs(result) == ["lsm-tree"]
    assert result.omitted[search.TOPIC] == 1 and result.omitted[search.LINK] == 1
    assert "未纳入 1" in result.summary_line()
    assert search.search(wiki, ["merge"], 0).hits == []


def test_fake_query_terms_are_deterministic():
    payload = {"title": "Paging for KV 缓存管理", "text": "Virtual memory paging.", "tldr": None}
    messages = terms_messages(material_item(payload))
    first, _ = FakeBackend().complete_json(messages, SearchTerms, "cheap")
    second, _ = FakeBackend().complete_json(messages, SearchTerms, "cheap")
    assert first.terms == second.terms == ["Paging", "for", "缓存管理", "Virtual", "memory",
                                           "paging"]
    assert SearchTerms.model_validate({"terms": ["a", 3, " ", None]}).terms == ["a"]


def test_ingest_uses_search_and_records_query_cost(wiki):
    add(wiki, "virtual-memory", "Virtual memory", "Demand paging maps pages to frames.")
    add(wiki, "swap", "Swap space", "Backs evicted memory.\n\n## 关联依据\n\n"
        "- [[virtual-memory|Virtual memory]]：换出页的落点。\n")
    conn = db.connect()
    text = "Paging the attention keys like an operating system does. Raft is unrelated."
    row = db.item_detail(conn, new_material(conn, "Paged attention", text))
    stages = []
    assert ingest_item(conn, wiki, FakeBackend(), None, row, FilterSettings(), TODAY,
                       estimate_only=True)[0] is None
    result, _, messages = ingest_item(
        conn, wiki, FakeBackend(), None, row, FilterSettings(), TODAY,
        on_usage=lambda stage, _: stages.append(stage),
    )
    conn.close()
    assert stages == ["WIKI_QUERY", "WIKI_RELATED", "WIKI"]  # 只判定一次，不再扩展
    payload = json.loads(messages[-1]["content"].split("\n", 1)[1])
    related = {page["slug"]: page for page in payload["related_pages"]}
    assert search.LITERAL in related["raft"]["match"]  # 字面提及作为来源合并
    assert search.DIRECT in related["virtual-memory"]["match"]  # 只有检索能找到
    assert related["virtual-memory"]["snippet"]
    assert "swap" not in related  # 只经关联依据相连的页不再被扩展进来
    assert result.related["rounds"]["检索"]["通过"] >= 1
    assert "检索候选" in result.related["summary"]


def judge_with(rejected=(), missing=(), calls=None):
    def judge(candidates):
        if calls is not None:
            calls.append([c["title"] for c in candidates])
        return RelatedVerdicts(verdicts=[
            {"id": c["id"], "related": c["title"] not in rejected, "reason": "理由"}
            for c in candidates if c["title"] not in missing
        ])
    return judge


def test_judge_filters_candidates_without_expansion(wiki):
    calls = []
    selection = related.select(
        wiki, FilterSettings(), ["merge"], [], judge_with(calls=calls)
    )
    # 只有一次判定；与 LSM tree 同主题的 B-tree、有关联依据的 Raft 不再被扩展送判
    assert calls == [["LSM tree"]]
    assert [p.page.slug for p in selection.pages] == ["lsm-tree"]
    assert list(selection.rounds) == ["检索"]
    calls.clear()
    selection = related.select(
        wiki, FilterSettings(), ["merge"], [], judge_with(rejected={"LSM tree"}, calls=calls)
    )
    assert calls == [["LSM tree"]] and selection.pages == []
    selection = related.select(
        wiki, FilterSettings(), ["merge"], [wiki.pages["kv-cache"]],
        judge_with(missing={"KV cache"}),
    )
    assert selection.rounds["检索"]["未判定"] == 1
    assert "kv-cache" not in [p.page.slug for p in selection.pages]


def test_judge_budget_and_limit_are_recorded(wiki):
    for i in range(12):
        add(wiki, f"merge-{i}", f"Merge note {i}", "merge " * 30, summary="合并" * 40)
    wiki.reload_pages()
    s = FilterSettings()
    s.wiki.related_judge_chars = 1000
    calls = []
    selection = related.select(wiki, s, ["merge"], [], judge_with(calls=calls))
    stats = selection.rounds["检索"]
    assert stats["超出预算"] == stats["候选"] - stats["送判"] > 0
    assert len(calls[0]) == stats["送判"]
    s = FilterSettings()
    s.wiki.related_pages = 2
    selection = related.select(wiki, s, ["merge"], [], judge_with())
    assert len(selection.pages) == 2 and selection.rounds["检索"]["超出上限"] == 11
    assert "超出上限 11" in selection.summary_line()


def test_empty_library_skips_retrieval_calls(tmp_path, monkeypatch):
    monkeypatch.setenv("SB_DATA_DIR", str(tmp_path))
    wiki = open_wiki(config.wiki_dir(), config.raw_dir())
    conn = db.connect()
    row = db.item_detail(conn, new_material(conn, "Lonely", "Nothing to relate to."))
    stages = []
    ingest_item(conn, wiki, FakeBackend(), None, row, FilterSettings(), TODAY,
                on_usage=lambda stage, _: stages.append(stage))
    conn.close()
    assert stages == ["WIKI"]


def test_mentioned_in_uses_word_boundaries_and_acronym_case(wiki):
    add(wiki, "tpu", "TPU", aliases=["Tensor Processing Unit"])
    add(wiki, "tao", "TAO")
    add(wiki, "zero", "ZeRO")
    add(wiki, "rag", "rag-pattern", aliases=["rag"])
    wiki.reload_pages()

    def found(text):
        return {page.slug for page in wiki.mentioned_in(text, 20)}

    assert not found("the output of storage; Lintao Zhang; Y. Tao; near-zero waste") & {
        "tpu", "tao", "zero", "rag"}
    assert {"tpu", "tao", "zero", "rag"} <= found("TPU, TAO and ZeRO; a rag system")
    assert "tpu" in found("a tensor processing unit")  # 多词名称不区分大小写
    assert "kv-cache" in found("讨论键值缓存的分页")  # 中文仍按子串


def test_cli_search_and_rebuild(wiki):
    result = runner.invoke(app, ["wiki", "search", "consensus"])
    assert result.exit_code == 0, result.output
    assert "Raft（raft）· 直接命中" in result.output and "链接扩展" in result.output
    assert "片段：" in result.output
    rebuilt = runner.invoke(app, ["wiki", "search", "--rebuild"])
    assert rebuilt.exit_code == 0 and "已重建检索索引" in rebuilt.output
    assert runner.invoke(app, ["wiki", "search"]).exit_code != 0


def test_metrics_without_topics_summarizes_unassigned():
    from secondbrain.wiki.organize_metrics import outlier_lines, outliers

    nodes = {f"p{i}": {"type": "concept", "title": f"P{i}", "topics": set()} for i in range(8)}
    links = {frozenset((f"p{i}", f"p{i + 1}")) for i in range(7)}
    report = outliers({"nodes": nodes, "links": links})
    entries = [entry for entry in report if entry["kind"] == "unassigned"]
    assert len(entries) == 1 and "全部 8 页" in entries[0]["item"]
    assert "P0、P1、P2、P3、P4 等" in "\n".join(outlier_lines(report))


def test_literal_candidates_carry_material_mention(wiki):
    seen = []

    def judge(candidates):
        seen.extend(candidates)
        return RelatedVerdicts(verdicts=[
            {"id": c["id"], "related": True, "reason": "r"} for c in candidates
        ])

    text = "开头无关。" + "填充。" * 400 + "后文用 LSM tree 合并写入。"
    related.select(wiki, FilterSettings(), [], wiki.mentioned_in(text, 12), judge,
                   material_text=text)
    entry = next(c for c in seen if c["title"] == "LSM tree")
    assert "LSM tree 合并写入" in entry["material_mention"]
    assert entry["material_mention"].startswith("…")
