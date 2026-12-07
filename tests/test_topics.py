"""M17：主题层与带理由的边（ADR 0033）；仅临时 vault / SQLite 与 fake 后端。"""

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
import yaml
from conftest import FIXTURES
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from secondbrain import config, db
from secondbrain.cli import app
from secondbrain.llm.schemas import PageCreate, PageUpdate, WikiPlan
from secondbrain.profile.loader import load_profile
from secondbrain.urls import content_hash
from secondbrain.web.app import create_app
from secondbrain.wiki.graph import build_graph, link_index
from secondbrain.wiki.ingest import apply_plan
from secondbrain.wiki.lint import lint, report_sections
from secondbrain.wiki.management import set_kind
from secondbrain.wiki.relations import set_relation
from secondbrain.wiki.rewrite import RewriteError, start_session
from secondbrain.wiki.store import Page, WikiError, new_meta, open_wiki, parse_page
from secondbrain.wiki.topics import (
    MEMBERS_END,
    MEMBERS_START,
    create_topic,
    page_topics,
    set_topics,
    sync_topic_members,
)

TODAY = date(2026, 12, 1)
NOW = datetime(2026, 12, 1, 10, tzinfo=UTC)
runner = CliRunner()


@pytest.fixture
def wiki(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SB_DATA_DIR", str(tmp_path))
    return open_wiki(config.wiki_dir(), config.raw_dir())


def add(wiki, slug, title=None, *, kind="concept", body=None, topics=None, **meta):
    data = new_meta(title or slug, kind, TODAY)
    data.update(meta)
    if topics is not None:
        data["topics"] = topics
    page = Page(slug, data, body if body is not None else f"# {title or slug}\n")
    wiki.save_page(page)
    return page


def snapshot(wiki) -> dict[str, bytes]:
    return {
        path.relative_to(wiki.root).as_posix(): path.read_bytes()
        for path in sorted(wiki.root.rglob("*.md"))
    }


def members_section(wiki, slug) -> str:
    text = wiki.pages[slug].path.read_text(encoding="utf-8")
    return text.split(MEMBERS_START, 1)[1].split(MEMBERS_END, 1)[0]


# ---------- 主题页与 frontmatter ----------


def test_create_topic_path_status_and_index(wiki):
    page = create_topic(wiki, "distributed-storage", "分布式存储", "存储系统", today=TODAY)
    assert page.path == wiki.root / "pages" / "topics" / "distributed-storage.md"
    assert page.type == "topic" and page.kind == "topic" and page.is_visible
    assert page.meta["knowledge_status"] == "curated"
    assert f"## 页面\n\n{MEMBERS_START}\n{MEMBERS_END}" in page.path.read_text(encoding="utf-8")
    index = wiki.index_path.read_text(encoding="utf-8")
    assert index.index("## 主题") < index.index("[[distributed-storage]]")
    assert "topic | 分布式存储" in wiki.log_path.read_text(encoding="utf-8")
    add(wiki, "kv-cache")
    before = snapshot(wiki)
    with pytest.raises(WikiError, match="已存在"):
        create_topic(wiki, "distributed-storage", "重复", today=TODAY)
    with pytest.raises(WikiError, match="已存在"):
        create_topic(wiki, "kv-cache", "KV", today=TODAY)
    assert snapshot(wiki) == before


def test_page_topics_accepts_wikilinks_and_bare_slugs(wiki):
    page = parse_page(
        "---\ntitle: X\ntopics: [\"[[storage]]\", \"network\", \"[[cache|缓存]]\", 3, \"\"]\n"
        "---\n\n# X\n",
        "x",
    )
    assert page.topics == ["storage", "network", "cache"]
    assert parse_page("---\ntopics: storage\n---\n", "y").topics == ["storage"]
    assert parse_page("---\ntitle: Z\n---\n", "z").topics == []


def test_page_topics_resolves_only_unique_visible_topic_pages(wiki):
    create_topic(wiki, "storage", "存储", today=TODAY)
    add(wiki, "plain")
    add(wiki, "dup-a", "Dup", kind="topic")
    add(wiki, "dup-b", "Dup", kind="topic")
    add(wiki, "hidden", kind="topic", trashed=True)
    member = add(wiki, "m", topics=["[[storage]]", "plain", "Dup", "missing", "hidden"])
    wiki.reload_pages()
    assert [page.slug for page in page_topics(wiki, wiki.pages["m"])] == ["storage"]
    assert member.kind == "concept"


# ---------- set_topics ----------


def test_set_topics_writes_frontmatter_and_derived_member_list(wiki):
    create_topic(wiki, "storage", "存储", today=TODAY)
    add(wiki, "kv-cache", "KV cache", body="# KV cache\n\n个人文字 [[storage]] 不变。\n")
    original_body = wiki.pages["kv-cache"].path.read_text(encoding="utf-8").split("---", 2)[2]
    assert set_topics(wiki, "KV cache", ["存储", "storage"], today=TODAY) == ["storage"]
    text = wiki.pages["kv-cache"].path.read_text(encoding="utf-8")
    assert yaml.safe_load(text.split("---", 2)[1])["topics"] == ["[[storage]]"]
    assert text.split("---", 2)[2] == original_body
    assert members_section(wiki, "storage") == "\n### 概念\n- [[kv-cache|KV cache]]\n"
    assert "主题归属：[[storage]]" in wiki.log_path.read_text(encoding="utf-8")
    assert set_topics(wiki, "kv-cache", [], today=TODAY) == []
    assert "topics" not in wiki.pages["kv-cache"].meta
    assert members_section(wiki, "storage") == "\n"


def test_set_topics_rejections_do_not_write(wiki):
    create_topic(wiki, "storage", "存储", today=TODAY)
    create_topic(wiki, "network", "网络", today=TODAY)
    add(wiki, "kv-cache")
    add(wiki, "dup-a", "Dup")
    add(wiki, "dup-b", "Dup")
    add(wiki, "gone", kind="topic", trashed=True)
    add(wiki, "old", trashed=True)
    before = snapshot(wiki)
    cases = [
        ("missing", ["storage"], "页面不存在"),
        ("Dup", ["storage"], "歧义"),
        ("kv-cache", ["nowhere"], "页面不存在"),
        ("kv-cache", ["storage", "dup-a"], "不是主题页"),
        ("kv-cache", ["gone"], "已回收"),
        ("storage", ["network"], "不嵌套"),
        ("storage", ["storage"], "不嵌套"),
        ("old", ["storage"], "已回收"),
    ]
    for page, topics, message in cases:
        with pytest.raises(WikiError, match=message):
            set_topics(wiki, page, topics, today=TODAY)
    assert snapshot(wiki) == before


# ---------- sync_topic_members ----------


def test_sync_groups_sorts_is_idempotent_and_keeps_human_text(wiki):
    create_topic(wiki, "storage", "存储", today=TODAY)
    path = wiki.pages["storage"].path
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace("## 页面", "人工导语，保持不变。\n\n## 页面")
        + "\n## 人工备注\n\n- 标记外的文字\n",
        encoding="utf-8",
    )
    add(wiki, "b-concept", "Beta", topics=["[[storage]]"])
    add(wiki, "a-concept", "alpha", topics=["storage"])
    add(wiki, "vllm", "vLLM", kind="entity", topics=["[[storage]]"])
    add(wiki, "material-3", "Paper|Title", kind="material", material_kind="paper",
        topics=["[[storage]]"])
    add(wiki, "draft", "Draft", topics=["[[storage]]"], knowledge_status="draft")
    add(wiki, "trashed", "Trashed", topics=["[[storage]]"], trashed=True)
    add(wiki, "withdrawn", "W", topics=["[[storage]]"],
        material_sync={"status": "withdrawn"})
    assert sync_topic_members(wiki) == ["storage"]
    assert members_section(wiki, "storage") == (
        "\n### 概念\n- [[a-concept|alpha]]\n- [[b-concept|Beta]]\n"
        "### 实体\n- [[vllm|vLLM]]\n### 论文\n- [[material-3|Paper｜Title]]\n"
    )
    updated = path.read_text(encoding="utf-8")
    assert "人工导语，保持不变。\n\n## 页面" in updated
    assert updated.endswith(f"{MEMBERS_END}\n\n## 人工备注\n\n- 标记外的文字\n")
    before = path.read_bytes()
    assert sync_topic_members(wiki) == []
    assert path.read_bytes() == before
    # 成员清单是真正的正文链接：link_index 能识别。
    outgoing = [page.slug for page in link_index(wiki)["storage"]["outgoing"]]
    assert outgoing == ["a-concept", "b-concept", "material-3", "vllm"]


def test_sync_adds_missing_section_and_skips_broken_markers(wiki):
    add(wiki, "external", "External", kind="topic", body="# External\n\n人工内容\n")
    add(wiki, "broken", "Broken", kind="topic",
        body=f"# Broken\n\n{MEMBERS_END}\n{MEMBERS_START}\n")
    add(wiki, "fenced", "Fenced", kind="topic",
        body=f"# F\n\n```\n{MEMBERS_START}\n{MEMBERS_END}\n```\n")
    add(wiki, "m", topics=["[[external]]", "[[broken]]"])
    broken = wiki.pages["broken"].path.read_bytes()
    changed = sync_topic_members(wiki)
    assert changed == ["external", "fenced"]
    text = wiki.pages["external"].path.read_text(encoding="utf-8")
    assert text.endswith(
        f"人工内容\n\n## 页面\n\n{MEMBERS_START}\n### 概念\n- [[m|m]]\n{MEMBERS_END}\n"
    )
    assert wiki.pages["broken"].path.read_bytes() == broken
    fenced = wiki.pages["fenced"].path.read_text(encoding="utf-8")
    assert fenced.count(MEMBERS_START) == 2  # 代码块中的标记不算，另起派生小节


def test_reindex_cli_and_web_apply_external_frontmatter_edits(wiki):
    create_topic(wiki, "storage", "存储", today=TODAY)
    page = add(wiki, "kv-cache", "KV cache")
    text = page.path.read_text(encoding="utf-8")
    page.path.write_text(text.replace("---\n", "---\ntopics:\n- '[[storage]]'\n", 1),
                         encoding="utf-8")
    result = runner.invoke(app, ["wiki", "reindex"])
    assert result.exit_code == 0, result.output
    wiki.reload_pages()
    assert members_section(wiki, "storage") == "\n### 概念\n- [[kv-cache|KV cache]]\n"
    page.path.write_text(text, encoding="utf-8")
    response = TestClient(create_app()).post("/wiki/reindex", follow_redirects=False)
    assert response.status_code == 303
    wiki.reload_pages()
    assert members_section(wiki, "storage") == "\n"


# ---------- 图谱边 ----------


def test_build_graph_edges_kind_reasons_and_topics(wiki):
    create_topic(wiki, "storage", "存储", today=TODAY)
    add(wiki, "other-topic", "Other", kind="topic")
    add(wiki, "dup-a", "Dup")
    add(wiki, "dup-b", "Dup")
    add(wiki, "b", "B", body=(
        "# B\n\n## 整理\n\n### 关联依据\n\n- [[a|A 页]]：B 依赖 A 的缓存结构。\n"
    ))
    add(wiki, "a", "A", topics=["[[storage]]"], body=(
        "# A\n\n[[b]] [[dup-a]]\n\n## 关联依据\n\n"
        "- [[b|B]]：共享同一个调度器\n"
        "- [[b]]: 半角冒号理由\n"
        "- [[b]]：共享同一个调度器\n"
        "- [[Dup]]：歧义目标不计\n"
        "- [[storage]]：属于存储主题\n"
        "```\n- [[b]]：代码块里的理由不计\n```\n"
        "## 其他\n\n- [[b]]：不在关联依据小节\n"
        "[[other-topic]]\n"
    ))
    sync_topic_members(wiki)
    graph = build_graph(wiki)
    edges = {(e["source"], e["target"]): e for e in graph["edges"]}
    assert edges[("a", "b")] == {
        "source": "a", "target": "b", "kind": "link", "reasons": [
            {"from": "a", "text": "共享同一个调度器"},
            {"from": "a", "text": "半角冒号理由"},
            {"from": "b", "text": "B 依赖 A 的缓存结构。"},
        ],
    }
    assert edges[("a", "storage")]["kind"] == "topic"
    assert edges[("a", "storage")]["reasons"] == [{"from": "a", "text": "属于存储主题"}]
    assert edges[("a", "other-topic")]["kind"] == "link"  # 普通链接到主题页不是归属
    assert edges[("a", "dup-a")]["reasons"] == []
    nodes = {node["id"]: node for node in graph["nodes"]}
    assert nodes["a"]["topics"] == ["storage"] and nodes["b"]["topics"] == []
    assert nodes["storage"]["topics"] == [] and nodes["storage"]["type"] == "topic"


def test_membership_edge_without_synced_list_and_blocked_membership(wiki):
    create_topic(wiki, "storage", "存储", today=TODAY)
    add(wiki, "m", topics=["[[storage]]"])
    wiki.reload_pages()
    graph = build_graph(wiki)  # 成员清单尚未派生时仍以 frontmatter 归属出边
    assert graph["edges"] == [
        {"source": "m", "target": "storage", "kind": "topic", "reasons": []}
    ]
    sync_topic_members(wiki)
    set_relation(wiki, "m", "storage", "block", "不属于", today=TODAY)
    wiki.reload_pages()
    graph = build_graph(wiki)
    assert graph["edges"] == []
    assert {node["id"]: node["topics"] for node in graph["nodes"]}["m"] == []
    sync_topic_members(wiki)
    assert members_section(wiki, "storage") == "\n"


def test_graph_json_exposes_new_fields(wiki):
    create_topic(wiki, "storage", "存储", today=TODAY)
    add(wiki, "a", "A", topics=["[[storage]]"], body="# A\n\n## 关联依据\n\n- [[b]]：理由\n")
    add(wiki, "b", "B")
    sync_topic_members(wiki)
    client = TestClient(create_app())
    data = json.loads(client.get("/wiki/graph.json").text)
    nodes = {node["id"]: node for node in data["nodes"]}
    assert nodes["storage"]["type"] == "topic" and nodes["a"]["topics"] == ["storage"]
    assert {(e["source"], e["target"]): (e["kind"], e["reasons"]) for e in data["edges"]} == {
        ("a", "b"): ("link", [{"from": "a", "text": "理由"}]),
        ("a", "storage"): ("topic", []),
    }
    page = client.get("/wiki/graph").text
    assert 'class="f-type" value="topic"' in page and "graph-dot topic" in page
    listing = client.get("/wiki?kind=topic").text
    assert "/wiki/page/storage" in listing and "/wiki/page/a\"" not in listing
    detail = client.get("/wiki/page/storage").text
    assert 'action="/wiki/category"' not in detail
    assert 'action="/wiki/category"' in client.get("/wiki/page/a").text


# ---------- lint / 类别 / 模型边界 ----------


def test_lint_reports_invalid_topics_and_unassigned_hint(wiki):
    add(wiki, "a")
    add(wiki, "plain")
    add(wiki, "b", topics=["[[missing]]", "plain"])
    report = lint(wiki)
    assert report.invalid_topics == {"b": ["missing（页面不存在）", "plain（不是主题页）"]}
    assert report.unassigned == []  # 尚无主题页时不提示
    create_topic(wiki, "storage", "存储", today=TODAY)
    add(wiki, "c", topics=["storage"])
    add(wiki, "nested", kind="topic", topics=["storage"])
    wiki.reload_pages()
    report = lint(wiki)
    assert report.unassigned == ["a", "b", "plain"]
    assert report.invalid_topics["nested"] == ["storage（主题页不能归属主题）"]
    problems = report.problems
    report.unassigned = []
    assert report.problems == problems  # 提示不计入问题数
    titles = [title for title, _ in report_sections(report)]
    assert "未归入任何主题的页面（提示）" in titles


def test_set_kind_cannot_target_or_change_topic_pages(wiki):
    create_topic(wiki, "storage", "存储", today=TODAY)
    add(wiki, "a")
    with pytest.raises(WikiError, match="未知"):
        set_kind(wiki, "a", "topic")
    before = snapshot(wiki)
    with pytest.raises(WikiError, match="主题页"):
        set_kind(wiki, "storage", "concept")
    assert snapshot(wiki) == before
    page = add(wiki, "manual", knowledge_kind="topic")
    assert page.kind == "concept"  # 手工写入 knowledge_kind: topic 也不会变成主题


def test_rewrite_refuses_topic_pages(wiki):
    create_topic(wiki, "storage", "存储", today=TODAY)
    with pytest.raises(RewriteError, match="主题页"):
        start_session("storage", "整理一下")


def test_ingest_cannot_create_or_update_topic_pages(wiki, tmp_path):
    conn = db.connect(tmp_path / "brain.db")
    try:
        title, text = "Storage paper", "Original material facts"
        item_id, _, _ = db.persist_material(
            conn,
            db.NewItem(
                source_id=None, url="", url_canonical=f"text:{title}",
                content_hash=content_hash(title, text), title=title, author=None,
                summary=None, content=text, original_text=text,
                extract_method="manual_text", published_at=None, completeness="full",
                origin_kind="text", origin_locator=title,
            ),
            NOW,
        )
        conn.commit()
        row = db.item_detail(conn, item_id)
    finally:
        conn.close()
    create_topic(wiki, "storage", "存储", today=TODAY)
    topic_before = wiki.pages["storage"].path.read_bytes()
    parsed = WikiPlan.model_validate({
        "summary": "s",
        "creates": [{"slug": "caching", "type": "topic", "title": "Caching", "summary": "x"}],
    })
    assert parsed.creates == [] and parsed.dropped
    plan = WikiPlan(
        summary="s",
        creates=[
            PageCreate(slug="storage", type="concept", title="Storage", summary="x", body="y"),
            PageCreate(slug="other", type="concept", title="存储", summary="x", body="y"),
        ],
        updates=[
            PageUpdate(slug="storage", action="append_section", section="S", text="T"),
            PageUpdate(slug="存储", action="add_links", links=["material-1"]),
            PageUpdate(slug="storage", action="add_aliases", aliases=["Store"]),
        ],
    )
    profile = load_profile(FIXTURES / "profile.md")
    result = apply_plan(wiki, plan, row, profile, TODAY)
    assert "storage" not in result.created + result.updated
    assert sum("主题页暂不接受模型修改" in reason for reason in result.rejected) == 3
    assert sum("已有页面类型为 topic" in reason for reason in result.rejected) == 2
    assert wiki.pages["storage"].path.read_bytes() == topic_before


# ---------- CLI ----------


def test_cli_topic_commands(wiki):
    add(wiki, "kv-cache", "KV cache")
    add(wiki, "batching", "Batching")
    result = runner.invoke(
        app, ["wiki", "topic", "create", "storage", "--title", "存储", "--summary", "存储系统"]
    )
    assert result.exit_code == 0, result.output
    assert "已新建主题：storage" in result.output
    duplicate = runner.invoke(app, ["wiki", "topic", "create", "storage", "--title", "X"])
    assert duplicate.exit_code != 0
    result = runner.invoke(app, ["wiki", "topic", "set", "kv-cache", "storage"])
    assert result.exit_code == 0, result.output
    assert "storage" in result.output
    refused = runner.invoke(app, ["wiki", "topic", "set", "kv-cache", "batching"])
    assert refused.exit_code != 0
    result = runner.invoke(app, ["wiki", "topic", "list"])
    assert result.exit_code == 0, result.output
    assert "storage · 存储 · 1 个页面" in result.output
    assert "未归入任何主题：1 个页面" in result.output
    result = runner.invoke(app, ["wiki", "topic", "clear", "kv-cache"])
    assert result.exit_code == 0, result.output
    wiki.reload_pages()
    assert "topics" not in wiki.pages["kv-cache"].meta
    assert "未归入任何主题：2 个页面" in runner.invoke(app, ["wiki", "topic", "list"]).output
