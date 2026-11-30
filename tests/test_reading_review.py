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
        response = client.get("/wiki/reading-review?week=2026-11-25")
        assert response.status_code == 200
        html = response.text
        assert "2 份已读登记" in html and "查看 PDF" in html and "暂无知识页" in html
        assert html.index("Printed PDF") < html.index("Local notes")
        assert "AI 整理摘要" in html and "Batching can hide scheduling overhead." in html
        assert 'href="/wiki/page/batching"' in html
        assert 'href="/wiki/graph?day=2026-11-23"' in html
        for missing in ("Sunday note", "Unread note", "Recycled note", "Ordinary neighbor",
                        "Draft concept"):
            assert missing not in html
        assert f"/item/{unread}" not in html
        assert "Sunday note" in client.get("/wiki/reading-review?week=2026-11-22").text
        assert '<details class="panel" id="original" open>' in client.get(
            f"/item/{text}?original=1"
        ).text

        graph = client.get("/wiki/graph.json?day=2026-11-23").json()
        roles = {
            node["id"]: node["review_role"] for node in graph["nodes"] if "review_role" in node
        }
        assert roles == {material_slug: "material", "batching": "evidence"}
        regular_graph = client.get("/wiki/graph.json").json()
        assert regular_graph["edges"] == graph["edges"]
        assert all("review_role" not in node for node in regular_graph["nodes"])
        assert client.get("/wiki/reading-review?week=invalid").status_code == 422
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0
