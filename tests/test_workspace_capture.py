"""The main form saves, queues and curates without inventing a reading event."""

import re
from contextlib import closing

from fastapi.testclient import TestClient

from secondbrain import db
from secondbrain.web.app import create_app


def capture(client, app, path, *, entry, action):
    page = client.get(path)
    assert page.status_code == 200
    token = re.search(r'name="token" value="([^"]+)"', page.text)[1]
    response = client.post(
        "/quick-capture", data={"token": token, "entry": entry, "confirm": action},
        follow_redirects=False,
    )
    assert response.status_code == 303
    location = response.headers["location"]
    assert location.startswith("/capture/result/")
    task = app.state.tasks.get(location.rsplit("/", 1)[1])
    task.thread.join(timeout=5)
    assert task.status == "done", task.error
    return task.result["capture_item_id"], client.get(location)


def test_save_queue_curate_and_review(monkeypatch):
    monkeypatch.setenv("SB_LLM_BACKEND", "fake")
    app = create_app()
    with TestClient(app) as client:
        later_form = client.get("/?state=later")
        later_token = re.search(r'name="token" value="([^"]+)"', later_form.text)[1]
        rejected = client.post(
            "/quick-capture",
            data={"token": later_token, "entry": "No hidden authorization.", "confirm": "yes"},
        )
        assert rejected.status_code == 409
        saved, saved_page = capture(client, app, "/", entry="Save this outside reading.",
                                    action="save")
        queued, queued_page = capture(client, app, "/?state=later", entry="Read this another day.",
                                      action="save")
        with closing(db.connect()) as conn:
            assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0
            assert db.item_detail(conn, saved)["read_at"] is None
            assert [row["id"] for row in db.reading_list_items(conn)] == [queued]
        assert "已保存" in saved_page.text and "查看待读" in queued_page.text

        material, result = capture(client, app, "/", action="yes",
                                   entry="Curate a connection between batching and memory.")
        assert "已整理" in result.text and "新增" in result.text
        assert f"/wiki/page/material-{material}" in result.text
        assert f"/wiki/page/material-{material}" in client.get("/").text
        assert f"/item/{material}" not in client.get("/wiki/reading-review").text
        wiki = client.get("/wiki/graph.json").json()
        assert any(n["material_id"] == material and n["knowledge_status"] == "curated"
                   for n in wiki["nodes"])
        with closing(db.connect()) as conn:
            assert db.item_detail(conn, material)["read_at"] is None
            assert conn.execute(
                "SELECT changes_json FROM wiki_ingests WHERE item_id = ?", (material,)
            ).fetchone()[0]

        client.post(f"/item/{material}/reading", data={"state": "read"})
        review = client.get("/wiki/reading-review").text
        assert f"/wiki/page/material-{material}" in review and "新增主题" in review


def test_legacy_add_pages_and_secondary_navigation_use_the_main_workspace():
    with TestClient(create_app()) as client:
        assert client.get("/add", follow_redirects=False).headers["location"] == "/"
        old_paper = client.get("/quick-capture?mode=paper", follow_redirects=False)
        assert old_paper.headers["location"] == "/?state=read&paper=1"
        assert 'name="query"' in client.get(old_paper.headers["location"]).text
        assert '<details id="batch-import" class="capture-batch" open>' in client.get(
            "/?batch=1"
        ).text

        for path, target in (("/later", "/later"), ("/materials", "/materials")):
            html = client.get(path).text
            assert 'aria-label="阅读列表视图"' in html
            assert f'href="{target}" aria-current="page"' in html
            assert 'href="/add"' not in html

        week = "2026-11-23"
        review = client.get(f"/wiki/reading-review?week={week}").text
        assert f'href="/wiki/sync?week={week}"' in review
        preview = client.get(f"/wiki/sync?week={week}").text
        assert f'href="/wiki/reading-review?week={week}">返回回顾' in preview
        assert f'action="/wiki/sync?week={week}"' in preview
        assert 'href="/materials"' not in preview
        assert 'href="/wiki?manage=1">返回知识库' in client.get("/wiki/sync").text
