"""M17 第十块：批次关联维护与“待关联”状态（ADR 0035）；仅临时目录与 fake 后端。"""

import json

import pytest
from fastapi.testclient import TestClient
from test_organize import TODAY, _finish, add, page_text, runner, spy, topics_of
from test_organize import env as env  # noqa: F401

from secondbrain import config, db, ops
from secondbrain.cli import app
from secondbrain.web.app import create_app
from secondbrain.wiki import maintenance, organize
from secondbrain.wiki.relations import set_relation


def payload_of(messages):
    content = messages[-1]["content"]
    return json.loads(content[content.index("\n{") + 1:])


def new_pages(wiki):
    """标记已维护之后新增的页面：一页可归入已有主题，两页需要新主题。"""
    add(wiki, "kv-eviction", "KV cache eviction", summary="淘汰 KV cache",
        body="# KV cache eviction\n\n与 LSM compaction 的合并策略做了对比。\n")
    add(wiki, "lsm-tree", "LSM tree", summary="日志结构合并树")
    add(wiki, "lsm-compaction", "LSM compaction", summary="LSM 的文件合并")
    wiki.reload_pages()


# ---------- 待关联的定义 ----------


def test_pending_tracks_new_and_changed_pages_but_not_personal_notes(env):
    wiki = env["wiki"]
    assert maintenance.load_state() is None
    assert set(maintenance.pending(wiki)) == set(maintenance.current(wiki))  # 无记录：全部待关联
    assert "全库重整" in maintenance.hint(wiki)
    assert "inference" not in maintenance.current(wiki)  # 主题页不计
    assert organize.mark_maintained() == len(maintenance.current(wiki))
    assert maintenance.pending(wiki) == [] and maintenance.hint(wiki) is None
    page = wiki.pages["kv-cache"]
    page.body = page.body.replace("PRIVATE-NOTE", "改过的个人笔记")
    wiki.save_page(page)
    wiki.reload_pages()
    assert maintenance.pending(wiki) == []  # 个人笔记不算内容变化
    page.body = page.body.replace("SECRET-BODY", "改过的正文")
    wiki.save_page(page)
    add(wiki, "new-page", "New page")
    wiki.reload_pages()
    assert maintenance.pending(wiki) == ["kv-cache", "new-page"]
    assert maintenance.hint(wiki).startswith("有 2 页待关联")


def test_lost_or_invalid_state_degrades_to_all_pending_and_batch_refuses(env):
    wiki = env["wiki"]
    organize.mark_maintained()
    maintenance.state_path().write_text("{broken", encoding="utf-8")
    assert maintenance.load_state() is None
    assert len(maintenance.pending(wiki)) == len(maintenance.current(wiki))
    with pytest.raises(organize.OrganizeError, match="尚无关联维护记录"):
        organize.preview(batch=True)
    maintenance.state_path().unlink()
    with pytest.raises(organize.OrganizeError, match="全库重整"):
        organize.estimate(batch=True)


def test_batch_refuses_without_topics_or_pending_pages(env):
    wiki = env["wiki"]
    organize.mark_maintained()
    with pytest.raises(organize.OrganizeError, match="没有待关联页面"):
        organize.preview(batch=True)
    payload = organize.organize_payload(wiki, None)
    add(wiki, "new-page", "New page")
    wiki.reload_pages()
    with pytest.raises(organize.OrganizeError, match="还没有主题"):
        organize.batch_scope(wiki, {**payload, "topics": []})


# ---------- 批次流程 ----------


def test_batch_stages_only_touch_pending_pages_and_send_no_full_catalog(env, monkeypatch):
    wiki = env["wiki"]
    organize.mark_maintained()
    new_pages(wiki)
    calls = spy(monkeypatch)
    proposal = organize.preview(batch=True)
    assert proposal["mode"] == "batch"
    assert set(proposal["scope"]) == {"kv-eviction", "lsm-tree", "lsm-compaction"}
    by_schema = {}
    for messages, schema, _ in calls:
        by_schema.setdefault(schema, []).append(payload_of(messages))
    assert set(by_schema) >= {"OrganizeAssignments", "OrganizePlan", "OrganizeTopicLinks"}
    assign = by_schema["OrganizeAssignments"][0]
    assert {page["slug"] for page in assign["pages"]} == set(proposal["scope"])
    assert assign["topics"][0]["members"] == ["KV cache"]  # 成员只给标题
    text = json.dumps(assign, ensure_ascii=False)
    for other in ("Efficient Memory Management", "Orca", "Continuous batching", "SECRET-BODY"):
        assert other not in text  # 不发全库目录，也不发正文
    # 第二步只发没有主题的页面（本批未归属页 + 之前遗留的未归属页）。
    unassigned = {page["slug"] for page in by_schema["OrganizePlan"][0]["unassigned"]}
    assert "kv-eviction" not in unassigned and "kv-cache" not in unassigned
    assert {"lsm-tree", "lsm-compaction"} <= unassigned
    focus = set(proposal["focus"])
    for payload in by_schema["OrganizeTopicLinks"]:
        assert payload["focus"] and set(payload["focus"]) <= focus
    assert all({link["source"], link["target"]} & focus for link in proposal["links"])
    for candidate in proposal["bridge_candidates"]:
        assert {candidate["a"], candidate["b"]} & focus
    for candidate in proposal["merge_candidates"]:
        assert {candidate["a"], candidate["b"]} & focus
    topics = {topic["slug"]: topic for topic in proposal["topics"]}
    assert topics["inference"]["members"] == ["kv-eviction"]
    assert topics["inference"]["reasons"]["kv-eviction"]
    new = [topic for topic in proposal["topics"] if topic.get("new")]
    assert new and {"lsm-tree", "lsm-compaction"} <= set(new[0]["members"])
    assert any(c["a"] == "kv-eviction" or c["b"] == "kv-eviction"
               for c in proposal["bridge_candidates"])  # 跨主题提及证据
    stages = {stage["stage"] for stage in proposal["stages"]}
    assert {"assign", "batch_topics", "topic_links"} <= stages and "topics" not in stages


def test_apply_marks_scope_and_written_pages_and_keeps_append_only(env):
    wiki = env["wiki"]
    organize.mark_maintained()
    new_pages(wiki)
    proposal = organize.preview(batch=True)
    chosen = [topic["id"] for topic in proposal["topics"]]
    result = organize.apply(proposal["id"], chosen, today=TODAY)
    wiki.reload_pages()
    assert topics_of(wiki, "kv-eviction") == ["[[inference]]"]
    assert topics_of(wiki, "kv-cache") == ["[[inference]]"]  # 已有归属不动
    assert result["maintained"] >= 3
    assert maintenance.pending(wiki) == []  # 写入改动的旧页面也不会变成待关联
    assert organize.get_proposal(proposal["id"])["status"] == "applied"


def test_dismiss_marks_unchanged_scope_only(env):
    wiki = env["wiki"]
    organize.mark_maintained()
    new_pages(wiki)
    proposal = organize.preview(batch=True)
    page = wiki.pages["lsm-tree"]
    page.body += "\n预览后又改的正文\n"
    wiki.save_page(page)
    wiki.reload_pages()
    assert organize.dismiss(proposal["id"]) == 2
    assert maintenance.pending(wiki) == ["lsm-tree"]
    assert organize.get_proposal(proposal["id"])["status"] == "dismissed"
    with pytest.raises(organize.OrganizeError, match="尚未处理"):
        organize.dismiss(proposal["id"])
    assert topics_of(wiki, "kv-eviction") is None  # 驳回不写入


def test_full_reorganize_apply_creates_maintenance_state(env):
    wiki = env["wiki"]
    proposal = organize.preview()
    assert proposal["mode"] == "full" and set(proposal["scope"]) == set(
        maintenance.current(wiki))
    organize.apply(proposal["id"], [], today=TODAY)  # 什么都不选也算已处理
    wiki.reload_pages()
    assert maintenance.load_state() is not None and maintenance.pending(wiki) == []


def test_batch_respects_human_blocks(env):
    wiki = env["wiki"]
    new_pages(wiki)
    set_relation(wiki, "kv-eviction", "inference", "block", "不归入", today=TODAY)
    set_relation(wiki, "kv-eviction", "lsm-compaction", "block", "不要连接", today=TODAY)
    organize.mark_maintained()
    for slug in ("kv-eviction", "lsm-tree", "lsm-compaction"):
        state = maintenance.load_state()
        state.pop(slug)
        maintenance._save(state)
    wiki.reload_pages()
    proposal = organize.preview(batch=True)
    assert all("kv-eviction" not in topic["members"] for topic in proposal["topics"]
               if topic["slug"] == "inference")
    assert ("assign", "人工禁止关联") in {(e["stage"], e["reason"]) for e in proposal["rejected"]}
    assert not any({c["a"], c["b"]} == {"kv-eviction", "lsm-compaction"}
                   for c in proposal["bridge_candidates"])
    organize.apply(proposal["id"], today=TODAY)
    assert "[[inference]]" not in (topics_of(wiki, "kv-eviction") or [])
    assert "[[kv-eviction" not in page_text(wiki, "lsm-compaction")
    assert "[[lsm-compaction" not in page_text(wiki, "kv-eviction")


def test_search_hits_add_evidence_for_focus_pages_only(env):
    wiki = env["wiki"]
    add(wiki, "eviction", "Cache eviction", topics=["[[inference]]"])
    add(wiki, "lsm", "LSM tree")
    create = organize.create_topic
    create(wiki, "storage", "存储", "存储引擎", today=TODAY)
    for slug in ("lsm",):
        page = wiki.pages[slug]
        page.meta["topics"] = ["[[storage]]"]
        wiki.save_page(page)
    wiki.reload_pages()
    members = {"inference": {"eviction", "kv-cache"}, "storage": {"lsm"}}
    found, _, counts = organize.bridge_candidates(
        wiki, members, focus={"lsm"},
        search_hits=lambda page: [("eviction", "Cache eviction：命中片段")],
    )
    assert [(c["a"], c["b"], c["kind"]) for c in found] == [("eviction", "lsm", "search")]
    assert found[0]["evidence"][0]["text"] == "Cache eviction：命中片段"
    found, _, _ = organize.bridge_candidates(
        wiki, members, focus={"kv-cache"},
        search_hits=lambda page: [("eviction", "x")],  # 同主题：不是跨主题候选
    )
    assert found == []


# ---------- CLI / Web / 批量整理提示 ----------


def test_cli_batch_flow(env):
    wiki = env["wiki"]
    refused = runner.invoke(app, ["wiki", "organize", "--batch", "--yes"])
    assert refused.exit_code != 0 and "尚无关联维护记录" in refused.output
    marked = runner.invoke(app, ["wiki", "organize", "--mark-maintained"])
    assert marked.exit_code == 0 and "记为已维护" in marked.output
    new_pages(wiki)
    result = runner.invoke(app, ["wiki", "organize", "--batch", "--yes"])
    assert result.exit_code == 0, result.output
    assert "批次维护：3 个待关联页" in result.output and "只列本批相关" in result.output
    proposal_id = organize.list_proposals()[0]["id"]
    assert organize.get_proposal(proposal_id)["samples"] == 3  # 批次维护默认 3 份样本
    assert "（3 份样本）" in result.output  # 预估与默认值一致
    assert "批次" in runner.invoke(app, ["wiki", "organize", "--list"]).output
    dismissed = runner.invoke(app, ["wiki", "organize", "--dismiss", proposal_id])
    assert dismissed.exit_code == 0 and "3 个页面记为已维护" in dismissed.output
    both = runner.invoke(app, ["wiki", "organize", "--batch", "--list"])
    assert both.exit_code != 0


def test_web_batch_preview_and_dismiss(env):
    wiki = env["wiki"]
    client = TestClient(create_app())
    assert "尚无关联维护记录" in client.get("/wiki/organize").text
    organize.mark_maintained()
    new_pages(wiki)
    page = client.get("/wiki/organize").text
    assert "有 3 页待关联" in page and "生成批次维护提案" in page
    assert '<option value="3" selected>3</option>' in page  # 批次入口默认 3 份
    response = client.post("/wiki/organize/preview", data={"mode": "batch"},
                           follow_redirects=False)
    assert response.status_code == 303
    task = _finish(client.app.state.tasks.get("wiki-organize"))
    assert task.status == "done", task.error
    proposal_id = task.result["proposal_id"]
    assert organize.get_proposal(proposal_id)["mode"] == "batch"
    assert organize.get_proposal(proposal_id)["samples"] == 3  # 表单未给样本数时默认 3
    assert "驳回提案" in client.get(f"/wiki/organize?id={proposal_id}").text
    response = client.post("/wiki/organize/dismiss", data={"id": proposal_id},
                           follow_redirects=False)
    assert response.status_code == 303
    assert "已驳回" in client.get("/wiki/organize").text
    assert maintenance.pending(wiki) == []


def test_batch_ingest_ends_with_pending_hint(env):
    organize.mark_maintained()
    first, _ = env["ids"]
    conn = db.connect()
    conn.execute("UPDATE items SET reading_state = 'read' WHERE id = ?", (first,))
    conn.commit()
    conn.close()
    lines = []
    summary = ops.ingest_items([first], lines.append)
    assert summary.created or summary.updated, lines
    assert any(line.startswith("有 ") and "sb wiki organize --batch" in line for line in lines)
    assert config.data_dir().joinpath(maintenance.STATE_FILE).exists()


def test_mention_evidence_matches_acronyms_case_sensitively(env):
    wiki = env["wiki"]
    organize.create_topic(wiki, "training", "训练", "训练并行", today=TODAY)
    add(wiki, "zero", "ZeRO（Zero Redundancy Optimizer）", topics=["[[training]]"])
    add(wiki, "hicache", "HiCache", topics=["[[inference]]"],
        body="# HiCache\n\n用 zero-copy 传输在显存与内存之间搬运 page。\n")
    add(wiki, "fsdp", "FSDP", topics=["[[inference]]"],
        body="# FSDP\n\n思路与 ZeRO 的分区相同。\n")
    wiki.reload_pages()
    members = {"training": {"zero"}, "inference": {"hicache", "fsdp", "kv-cache"}}
    found, _, _ = organize.bridge_candidates(wiki, members)
    pairs = {(c["a"], c["b"]) for c in found}
    assert ("hicache", "zero") not in pairs  # zero-copy 不是 ZeRO
    assert ("fsdp", "zero") in pairs


def test_default_samples_batch_three_full_one(env):
    organize.mark_maintained()
    new_pages(env["wiki"])
    assert organize.estimate(batch=True)["samples"] == 3
    assert organize.estimate()["samples"] == 1
    assert organize.preview()["samples"] == 1  # 全库重整默认不变
    assert organize.preview(batch=True, samples=1)["samples"] == 1  # 显式指定优先
