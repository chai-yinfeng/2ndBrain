"""Read review uses local registration dates and recorded wiki provenance."""

from contextlib import closing
from datetime import date, datetime

from conftest import make_pdf
from fastapi.testclient import TestClient

from secondbrain import config, db, ops
from secondbrain.web.app import create_app
from secondbrain.wiki.store import Page, new_meta, open_wiki

MONDAY = date(2026, 11, 23)


def add(title, **kwargs):
    return ops.add_manual([], lambda _: None, title=title, **kwargs)["results"][0]["item_id"]


def test_reading_review_includes_local_materials_and_current_wiki_provenance():
    text = add("Local notes", text="An observation about batching and memory allocation.")
    pdf = add("Printed PDF", pdf=make_pdf(["PDF source for testing the weekly reading review."]))
    unread = add("Unread note", text="Not yet read by the user.")
    recycled = add("Recycled note", text="Kept on disk after being recycled.")
    older = add("Sunday note", text="Registered in the previous calendar week.")
    with closing(db.connect()) as conn:
        for item_id, registered in (
            (text, datetime(2026, 11, 23, 0)),
            (pdf, datetime(2026, 11, 23, 14)),
            (recycled, datetime(2026, 11, 23, 9)),
            (older, datetime(2026, 11, 22, 23, 59)),
        ):
            db.mark_read(conn, item_id, registered)
        conn.execute("UPDATE items SET processing_status = 'processed' WHERE id = ?", (text,))
        conn.execute(
            "INSERT INTO material_lifecycle (item_id, trashed, updated_at) VALUES (?, 1, ?)",
            (recycled, db.format_time(datetime(2026, 11, 23, 9))),
        )
        conn.commit()
    wiki = open_wiki(config.wiki_dir(), config.raw_dir())
    material_slug = f"material-{text}"
    wiki.save_page(Page(material_slug, {
        **new_meta("Local notes", "material", MONDAY), "material_id": text,
        "summary": "Batching can hide scheduling overhead.", "input_hash": "recorded-input",
    }, "# Local notes\n\n[[unrelated]]"))
    wiki.save_page(Page("batching", {
        **new_meta("Batching", "concept", MONDAY), "sources": [text],
    }, "# Batching"))
    wiki.save_page(Page("unrelated", new_meta("Ordinary neighbor", "concept", MONDAY), "# Link"))
    wiki.save_page(Page("draft", {
        **new_meta("Draft concept", "concept", MONDAY), "sources": [text],
        "knowledge_status": "draft",
    }, "# Draft"))

    with TestClient(create_app()) as client:
        response = client.get("/wiki/reading-review?week=2026-11-25&view=materials")
        assert response.status_code == 200
        html = response.text
        assert 'name="view" value="materials"' in html
        assert 'week=2026-11-16&amp;view=materials">前一周' in html
        assert 'week=2026-11-23&amp;view=concepts">按概念看' in html
        assert "这周更新的主题" not in html and ">上周<" not in html
        assert "2 份已读登记" in html and "暂无知识页" in html
        with closing(db.connect()) as conn:
            pdf_path = db.item_detail(conn, pdf)["resource_path"]
        assert f'href="/vault/{pdf_path}">Printed PDF</a>' in html
        assert f'href="/wiki/page/{material_slug}">Local notes</a>' in html
        assert html.index("Printed PDF") < html.index("Local notes")
        assert "AI 整理摘要" in html and "Batching can hide scheduling overhead." in html
        assert 'href="/wiki/page/batching"' in html
        assert 'href="/wiki/graph?day=2026-11-23"' in html
        for missing in ("Sunday note", "Unread note", "Recycled note", "Ordinary neighbor",
                        "Draft concept"):
            assert missing not in html
        assert f"/item/{unread}" not in html
        assert "Sunday note" in client.get(
            "/wiki/reading-review?week=2026-11-22&view=materials"
        ).text
        original = client.get(f"/item/{text}?original=1").text
        assert "An observation about batching and memory allocation." in original
        assert "管理材料" not in original and f'href="/item/{text}">材料详情' in original
        detail = client.get(f"/item/{text}").text
        assert "导入与抓取记录" in detail and '<details class="panel" id="original">' in detail
        assert "An observation about batching and memory allocation." not in detail

        graph = client.get("/wiki/graph.json?day=2026-11-23").json()
        roles = {
            node["id"]: node["review_role"] for node in graph["nodes"] if "review_role" in node
        }
        assert roles == {material_slug: "material", "batching": "evidence"}
        regular_graph = client.get("/wiki/graph.json").json()
        assert regular_graph["edges"] == graph["edges"]
        assert all("review_role" not in node for node in regular_graph["nodes"])
        assert client.get("/wiki/reading-review?week=invalid").status_code == 422
        assert client.get("/wiki/reading-review?view=invalid").status_code == 422
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0


def test_review_keeps_topic_changes_by_organization_week_and_links_older_reading():
    old = add("Earlier reading on memory", text="How to recover an earlier conversation.")
    new = add("New reading on memory", text="How to update a wiki from new sources.")
    removed = add("Recycled memory source", text="This source should not appear in the review.")
    wiki = open_wiki(config.wiki_dir(), config.raw_dir())
    wiki.save_page(Page("agent-memory", {
        **new_meta("Agent Memory", "concept", MONDAY), "sources": [old, new, removed],
    }, "# Agent Memory"))
    wiki.save_page(Page("draft-memory", {
        **new_meta("Unpublished interpretation", "concept", MONDAY),
        "sources": [new], "knowledge_status": "draft",
    }, "# Draft"))
    with closing(db.connect()) as conn:
        db.mark_read(conn, old, datetime(2026, 11, 4, 12))
        db.mark_read(conn, new, datetime(2026, 11, 20, 12))
        db.mark_read(conn, removed, datetime(2026, 11, 5, 12))
        conn.execute(
            "INSERT INTO material_lifecycle (item_id, trashed, updated_at) VALUES (?, 1, ?)",
            (removed, db.format_time(datetime(2026, 11, 5, 13))),
        )
        for stamp, excerpt in (
            (datetime(2026, 11, 23), "### New evidence about [[wiki|wiki maintenance]]."),
            (datetime(2026, 11, 26, 8), "A second change in the same week."),
            (datetime(2026, 11, 30), "A later clarification about retrieval."),
        ):
            db.record_ingest(conn, new, ["agent-memory", "draft-memory"], stamp, changes={
                "pages": [
                    {"slug": "agent-memory", "action": "updated", "excerpt": excerpt},
                    {"slug": "draft-memory", "action": "created", "excerpt": "Draft detail"},
                ],
            })
        conn.commit()

    with TestClient(create_app()) as client:
        response = client.get("/wiki/reading-review?week=2026-11-25")
        assert response.status_code == 200
        assert "0 份已读登记" in response.text
        assert 'week=2026-11-23&amp;view=materials">按材料看' in response.text
        assert "这一周没有已读登记" not in response.text
        assert "New evidence about wiki maintenance." in response.text
        assert "A second change in the same week." in response.text
        assert response.text.count('<a href="/wiki/page/agent-memory">Agent Memory</a>') == 2
        assert '<time datetime="2026-11-23">11月23日</time>' in response.text
        assert '<time datetime="2026-11-26">11月26日</time>' in response.text
        assert response.text.index('id="day-2026-11-26"') < response.text.index(
            'id="day-2026-11-23"'
        )
        assert "[[wiki|" not in response.text
        assert "A later clarification about retrieval." not in response.text
        assert "Draft detail" not in response.text
        assert f'href="/item/{new}?original=1">New reading on memory</a>' in response.text
        assert f'href="/item/{old}?original=1">Earlier reading on memory</a>' in response.text
        assert "Recycled memory source" not in response.text

        later = client.get("/wiki/reading-review?week=2026-12-01").text
        assert "A later clarification about retrieval." in later
        assert "New evidence about wiki maintenance." not in later
        detail = client.get(f"/item/{new}").text
        assert "相关材料" in detail
        assert f'href="/item/{old}?original=1">Earlier reading on memory</a>' in detail
        assert '共同主题 <a href="/wiki/page/agent-memory">Agent Memory</a>' in detail
        assert "Recycled memory source" not in detail
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0


def test_topic_history_migration_copies_available_latest_change():
    item = add("Existing source", text="A source already organized before this upgrade.")
    with closing(db.connect()) as conn:
        db.mark_read(conn, item, datetime(2026, 11, 22))
        db.record_ingest(conn, item, ["existing-topic"], datetime(2026, 11, 23), changes={
            "pages": [{"slug": "existing-topic", "action": "updated", "excerpt": "Old excerpt"}],
        })
        conn.execute("DROP TABLE wiki_ingest_history")
        conn.execute("PRAGMA user_version = 16")
        conn.commit()
    for _ in range(2):
        with closing(db.connect()) as conn:
            rows = db.wiki_ingests_between(conn, datetime(2026, 11, 23), datetime(2026, 11, 30))
            assert len(rows) == 1
            assert rows[0]["item_id"] == item
            assert "Old excerpt" in rows[0]["changes_json"]


def test_material_titles_follow_reading_context_and_keep_details_in_the_menu():
    url = "https://example.com/stored-article"
    item = ops.add_manual(
        [url], lambda _: None, title="Stored article", reference_only=True,
    )["results"][0]["item_id"]
    wiki = open_wiki(config.wiki_dir(), config.raw_dir())
    slug = f"material-{item}"
    meta = {**new_meta("Stored article", "material", MONDAY), "material_id": item}
    page = Page(slug, {**meta, "knowledge_status": "draft"}, "# Stored article")
    wiki.save_page(page)
    with closing(db.connect()) as conn:
        db.add_to_reading_list(conn, item)
    original_link = f'href="{url}" target="_blank" rel="noopener noreferrer"'
    with TestClient(create_app()) as client:
        for path in ("/later", "/materials"):
            result = client.get(path).text
            assert f'{original_link}>Stored article' in result
            assert f'href="/item/{item}">材料详情' in result
        page.meta["knowledge_status"] = "curated"
        wiki.save_page(page)
        later = client.get("/later").text
        assert f'{original_link}>Stored article' in later
        archive = client.get("/materials").text
        assert f'href="/wiki/page/{slug}">Stored article' in archive
        assert f'{original_link}>打开原文' in archive
        detail = client.get(f"/item/{item}").text
        assert '<details class="panel" id="material-management">' in detail
        assert 'hx-post="/item/' in detail and "/refetch" in detail
        assert "个人笔记与讨论引用" in detail
        assert '<details class="panel" id="material-management" open>' in client.get(
            f"/item/{item}?organize=1"
        ).text
