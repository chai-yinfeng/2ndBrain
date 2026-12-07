"""M17 显示：知识地图、主题矩阵、相连页面分组、未读相关性（ADR 0033「显示」）。

仅临时 vault / SQLite 与 fake 后端，不调用模型。
"""

from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from secondbrain import config, db
from secondbrain.urls import content_hash
from secondbrain.web.app import create_app
from secondbrain.wiki.atlas import build_atlas, grouped_connections, topic_matrix
from secondbrain.wiki.lint import lint
from secondbrain.wiki.relations import set_relation
from secondbrain.wiki.store import Page, new_meta, open_wiki
from secondbrain.wiki.topics import create_topic, rebuild_derived, unread_related

TODAY = date(2026, 12, 1)
NOW = datetime(2026, 12, 1, 10, tzinfo=UTC)
STORAGE = ["[[storage]]"]


def add(wiki, slug, title=None, *, kind="concept", body=None, topics=None, **meta):
    data = new_meta(title or slug, kind, TODAY)
    data.update(meta)
    if topics is not None:
        data["topics"] = topics
    page = Page(slug, data, body if body is not None else f"# {title or slug}\n")
    wiki.save_page(page)
    return page


def material(conn, title, summary=None):
    item_id, _, _ = db.persist_material(
        conn,
        db.NewItem(
            source_id=None, url="", url_canonical=f"text:{title}",
            content_hash=content_hash(title, title), title=title, author=None,
            summary=summary, content=title, original_text=title, extract_method="manual_text",
            published_at=None, completeness="full", origin_kind="text", origin_locator=title,
        ),
        NOW,
    )
    conn.commit()
    return item_id


@pytest.fixture
def empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SB_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SB_LLM_BACKEND", "fake")
    return open_wiki(config.wiki_dir(), config.raw_dir())


@pytest.fixture
def env(empty):
    wiki = empty
    conn = db.connect()
    first = material(conn, "Dynamo paper")
    second = material(conn, "Bigtable paper on LSM tree")
    unread = material(conn, "Notes on LSM tree compaction", "Uses consistent hashing too")
    plain = material(conn, "Weekend recipes")
    for item_id in (first, second, unread, plain):
        db.add_to_reading_list(conn, item_id, NOW)
    db.mark_read(conn, first, NOW)
    conn.close()
    create_topic(wiki, "storage", "分布式存储", "存储系统的分区与复制", today=TODAY)
    create_topic(wiki, "inference", "推理服务", today=TODAY)
    create_topic(wiki, "empty-topic", "空的主题", today=TODAY)
    add(wiki, "consistent-hashing", "Consistent hashing", topics=STORAGE,
        sources=[first, second], aliases=["一致性哈希"])
    add(wiki, "lsm", "LSM tree", topics=STORAGE, sources=[second],
        body="# LSM tree\n\n与 [[kv-cache]] 的写放大类比。\n")
    add(wiki, "dynamo", "Dynamo", kind="entity", topics=["[[storage]]", "[[inference]]"])
    add(wiki, "kv-cache", "KV cache", topics=["[[inference]]"])
    add(wiki, f"material-{first}", "Dynamo 论文", kind="material", material_kind="paper",
        material_id=first, sources=[first], topics=STORAGE,
        body="# Dynamo 论文\n\n## 关联依据\n\n- [[consistent-hashing]]：用一致性哈希分区\n"
             "- [[lsm]]\n")
    add(wiki, f"material-{second}", "Bigtable 论文", kind="material", material_kind="paper",
        material_id=second, sources=[second], topics=STORAGE,
        body="# Bigtable 论文\n\n[[consistent-hashing]]\n")
    add(wiki, "draft-idea", "Draft idea", topics=STORAGE, knowledge_status="draft")
    add(wiki, "old-idea", "Old idea", topics=STORAGE, trashed=True)
    add(wiki, "blocked-idea", "Blocked idea", topics=STORAGE)
    add(wiki, "orphan-idea", "Orphan idea")
    wiki.reload_pages()
    set_relation(wiki, "blocked-idea", "storage", "block", "不属于该主题")
    wiki.reload_pages()
    rebuild_derived(wiki)
    wiki.reload_pages()
    return {"wiki": wiki, "ids": (first, second, unread, plain)}


def states(ids):
    first, second, *_ = ids
    return {first: "read", second: "unread"}


# ---------- 地图数据 ----------


def test_atlas_groups_counts_and_order(env):
    wiki, ids = env["wiki"], env["ids"]
    atlas = build_atlas(wiki, states(ids))
    assert [block["slug"] for block in atlas["topics"]] == ["storage", "inference", "empty-topic"]
    storage = atlas["topics"][0]
    assert storage["title"] == "分布式存储" and storage["summary"] == "存储系统的分区与复制"
    assert storage["counts"] == {"concept": 2, "entity": 1, "material": 2}
    assert storage["url"] == "/wiki/page/storage"
    # 被 ≥2 份材料支持的排前并标记；其余按支持数、标题。
    knowledge = [(e["slug"], e["support"], e["shared"]) for e in storage["knowledge"]]
    assert knowledge == [("consistent-hashing", 2, True), ("lsm", 1, False), ("dynamo", 0, False)]
    assert storage["knowledge"][0]["aliases"] == ["一致性哈希"]
    first, second, *_ = ids
    materials = {e["slug"]: e["reading_title"] for e in storage["materials"]}
    assert materials == {f"material-{first}": "已读", f"material-{second}": "未读"}
    assert atlas["topics"][2]["size"] == 0


def test_atlas_excludes_hidden_trashed_and_blocked(env):
    atlas = build_atlas(env["wiki"], {})
    storage = atlas["topics"][0]
    slugs = {e["slug"] for e in storage["knowledge"] + storage["materials"]}
    assert not slugs & {"draft-idea", "old-idea", "blocked-idea"}
    unassigned = [e["slug"] for e in atlas["unassigned"]]
    assert "orphan-idea" in unassigned and "blocked-idea" in unassigned
    assert not set(unassigned) & {"draft-idea", "old-idea", "storage", "lsm", "kv-cache"}
    assert all(e["reading_title"] == "未登记" for e in storage["materials"])


def test_atlas_neighbors_count_shared_members_and_links(env):
    atlas = build_atlas(env["wiki"], {})
    blocks = {block["slug"]: block for block in atlas["topics"]}
    # 共享 dynamo；lsm → kv-cache 为成员间链接。
    assert blocks["storage"]["neighbors"] == [
        {"slug": "inference", "title": "推理服务", "count": 2, "shared": 1, "linked": 1},
    ]
    assert blocks["inference"]["neighbors"][0]["slug"] == "storage"
    assert blocks["empty-topic"]["neighbors"] == []


def test_atlas_without_topics(empty):
    add(empty, "alone", "Alone")
    empty.reload_pages()
    atlas = build_atlas(empty, {})
    assert atlas["topics"] == [] and [e["slug"] for e in atlas["unassigned"]] == ["alone"]


# ---------- 主题矩阵 ----------


def test_topic_matrix_rows_columns_and_reasons(env):
    wiki, (first, second, *_) = env["wiki"], env["ids"]
    matrix = topic_matrix(wiki, wiki.pages["storage"])
    assert [row["slug"] for row in matrix["rows"]] == [f"material-{second}", f"material-{first}"]
    assert [(c["slug"], c["count"]) for c in matrix["columns"]] == [
        ("consistent-hashing", 2), ("lsm", 1),
    ]
    cell = matrix["cells"][f"material-{first}"]["consistent-hashing"]
    assert cell["reasons"] == [{
        "from": f"material-{first}", "text": "用一致性哈希分区", "from_title": "Dynamo 论文",
    }]
    assert matrix["cells"][f"material-{first}"]["lsm"]["reasons"] == []
    assert "lsm" not in matrix["cells"][f"material-{second}"]


def test_topic_matrix_empty(env):
    wiki = env["wiki"]
    matrix = topic_matrix(wiki, wiki.pages["inference"])
    assert matrix == {"rows": [], "columns": [], "cells": {}}


# ---------- 相连页面分组 ----------


def test_grouped_connections_by_kind_with_reasons(env):
    wiki, (first, *_) = env["wiki"], env["ids"]
    groups = grouped_connections(wiki, wiki.pages["lsm"])
    assert [group["group"] for group in groups] == ["topic", "concept", "material"]
    by_group = {group["group"]: group["items"] for group in groups}
    assert [(i["slug"], i["direction"]) for i in by_group["topic"]] == [("storage", "所属主题")]
    assert [(i["slug"], i["direction"]) for i in by_group["concept"]] == [("kv-cache", "链接到")]
    assert [(i["slug"], i["direction"]) for i in by_group["material"]] == [
        (f"material-{first}", "被链接"),
    ]
    hashing = grouped_connections(wiki, wiki.pages["consistent-hashing"])
    materials = next(group["items"] for group in hashing if group["group"] == "material")
    dynamo = next(item for item in materials if item["slug"] == f"material-{first}")
    assert dynamo["reasons"] == [{
        "from": f"material-{first}", "text": "用一致性哈希分区", "from_title": "Dynamo 论文",
    }]
    topic = grouped_connections(wiki, wiki.pages["storage"])
    assert all(item["direction"] == "主题成员" for group in topic for item in group["items"])


# ---------- 体检 ----------


def test_lint_counts_topic_membership_as_connection(env):
    report = lint(env["wiki"])
    assert "storage" not in report.orphans and "storage" not in report.empty_topics
    assert "dynamo" not in report.orphans and "kv-cache" not in report.orphans
    assert "orphan-idea" in report.orphans
    assert "blocked-idea" in report.orphans  # 人工禁止的归属不算连接
    assert report.empty_topics == ["empty-topic"]
    assert "empty-topic" not in report.orphans


# ---------- 未读相关性 ----------


def test_unread_related_with_and_without_summary(env):
    wiki = env["wiki"]
    related = unread_related(wiki, "Notes on LSM tree", "Uses consistent hashing too")
    assert {p["slug"] for p in related["pages"]} == {"lsm", "consistent-hashing"}
    assert related["topics"] == [{"slug": "storage", "title": "分布式存储"}]
    title_only = unread_related(wiki, "Notes on LSM tree")
    assert [p["slug"] for p in title_only["pages"]] == ["lsm"]
    assert unread_related(wiki, "Weekend recipes", "") == {"pages": [], "topics": []}
    # 主题页本身不作为相关知识。
    assert unread_related(wiki, "分布式存储 survey")["pages"] == []


def test_unread_related_limit(env):
    wiki = env["wiki"]
    text = "LSM tree, consistent hashing, KV cache and Dynamo"
    assert len(unread_related(wiki, text)["pages"]) == 3


# ---------- Web ----------


def test_web_map_empty_state(empty):
    html = TestClient(create_app()).get("/wiki/map").text
    assert 'id="atlas-empty"' in html and 'href="/wiki/organize"' in html
    assert 'href="/wiki/map" aria-current="page">地图' in html


def test_web_map_with_topics(env):
    client = TestClient(create_app())
    html = client.get("/wiki/map").text
    assert html.index('id="topic-storage"') < html.index('id="topic-inference"')
    assert 'href="#topic-inference"' in html and "推理服务（2）" in html
    assert 'id="topic-unassigned"' in html and "Orphan idea" in html
    assert 'class="shared"' in html and "2 份材料" in html
    assert 'href="/wiki/graph?topic=storage"' in html and 'id="atlas-filter"' in html
    assert "已读" in html and "Draft idea" not in html and "Old idea" not in html
    assert client.get("/wiki").status_code == 200


def test_web_topic_page_matrix_and_pending(env):
    first, second, unread, plain = env["ids"]
    html = TestClient(create_app()).get("/wiki/page/storage").text
    assert '<table class="topic-matrix"' in html and "<caption" in html
    assert 'scope="row"' in html and 'scope="col"' in html
    assert "Dynamo 论文 × Consistent hashing：用一致性哈希分区（来自《Dynamo 论文》）" in html
    assert 'aria-live="polite"' in html
    assert 'href="/wiki/graph?topic=storage"' in html
    pending = html.split('id="topic-pending-title"', 1)[1]
    assert "Notes on LSM tree compaction" in pending and "Weekend recipes" not in pending
    # 已有可见材料页的材料不进入待读相关性。
    assert "Bigtable paper on LSM tree" not in pending
    empty = TestClient(create_app()).get("/wiki/page/inference").text
    assert "暂无矩阵" in empty and '<table class="topic-matrix"' not in empty


def test_web_concept_page_crumbs_and_grouped_connections(env):
    html = TestClient(create_app()).get("/wiki/page/consistent-hashing").text
    assert 'aria-label="所属主题"' in html and 'href="/wiki/page/storage">分布式存储' in html
    assert "主题（1）" in html and "资料（2）" in html
    assert "用一致性哈希分区<span class=\"reason-source\">（来自《Dynamo 论文》）" in html
    assert "人工关联" in html


def test_web_reading_list_related_line(env):
    html = TestClient(create_app()).get("/later").text
    rows = {
        part.split('"', 1)[0]: part
        for part in html.split('data-item-id="')[1:]
    }
    first, second, unread, plain = env["ids"]
    assert "相关知识：" in rows[str(unread)] and "主题：" in rows[str(unread)]
    assert 'href="/wiki/page/lsm">LSM tree' in rows[str(unread)]
    assert "相关知识" not in rows[str(plain)]
    assert "相关知识" not in rows[str(second)]  # 已有可见材料页
    assert "推荐" not in rows[str(unread)]


def test_web_graph_topic_param(env):
    html = TestClient(create_app()).get("/wiki/graph?topic=storage&color=topic").text
    assert '<option value="storage" selected>' in html
    assert 'value="topic" checked' in html and 'id="legend-topic"' in html
    assert 'href="/wiki/graph" aria-current="page">图谱' in html
