"""M17 第二块：全库关联整理与单篇整理的多页共同维护（ADR 0033）；仅临时目录与 fake 后端。"""

import hashlib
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
from secondbrain.llm import fake
from secondbrain.llm.fake import FakeBackend
from secondbrain.llm.schemas import PageCreate, PageUpdate, WikiPlan
from secondbrain.profile.loader import load_profile
from secondbrain.urls import content_hash
from secondbrain.web.app import create_app
from secondbrain.wiki import organize
from secondbrain.wiki.graph import build_graph, relation_reasons
from secondbrain.wiki.ingest import apply_plan
from secondbrain.wiki.management import manage_pages
from secondbrain.wiki.relations import set_relation
from secondbrain.wiki.store import Page, new_meta, open_wiki
from secondbrain.wiki.topics import MEMBERS_END, MEMBERS_START, create_topic, set_topics

TODAY = date(2026, 12, 1)
NOW = datetime(2026, 12, 1, 10, tzinfo=UTC)
runner = CliRunner()


def material(conn, title, text="Original material facts"):
    item_id, _, _ = db.persist_material(
        conn,
        db.NewItem(
            source_id=None, url="", url_canonical=f"text:{title}",
            content_hash=content_hash(title, text), title=title, author=None,
            summary=None, content=text, original_text=text, extract_method="manual_text",
            published_at=None, completeness="full", origin_kind="text", origin_locator=title,
        ),
        NOW,
    )
    conn.commit()
    return item_id


def add(wiki, slug, title=None, *, kind="concept", body=None, **meta):
    data = new_meta(title or slug, kind, TODAY)
    data.update(meta)
    page = Page(slug, data, body if body is not None else f"# {title or slug}\n")
    wiki.save_page(page)
    return page


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SB_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SB_LLM_BACKEND", "fake")
    wiki = open_wiki(config.wiki_dir(), config.raw_dir())
    conn = db.connect()
    first = material(conn, "Efficient Memory Management for LLM Serving")
    second = material(conn, "Orca continuous batching", "Iteration-level scheduling facts")
    conn.close()
    create_topic(wiki, "inference", "大模型推理", "推理服务", today=TODAY)
    add(wiki, "kv-cache", "KV cache", summary="缓存注意力键值",
        body="# KV cache\n\nSECRET-BODY 正文不应发送。\n\n## 个人笔记\n\nPRIVATE-NOTE\n",
        topics=["[[inference]]"])
    add(wiki, "batching", "Continuous batching", summary="连续批处理")
    add(wiki, "paged-attention", "PagedAttention", body="# P\n\n[[kv-cache]]\n")
    add(wiki, "vllm", "vLLM", kind="entity")
    add(wiki, f"material-{first}", "Efficient Memory Management", kind="material",
        material_kind="paper", material_id=first, sources=[first])
    add(wiki, f"material-{second}", "Orca", kind="material", material_kind="paper",
        material_id=second, sources=[second])
    wiki.reload_pages()
    return {"wiki": wiki, "ids": (first, second)}


def use_plan(monkeypatch, plan):
    """阶段一只取 plan 的主题；plan 中的 links 交给每个主题的主题内链接调用（由代码校验归属）。"""
    monkeypatch.setattr(fake, "_organize_plan", lambda payload: plan)
    monkeypatch.setattr(fake, "_organize_topic_links",
                        lambda payload: {"links": plan.get("links", [])})


def spy(monkeypatch):
    calls = []
    original = FakeBackend.complete_json

    def recording(self, messages, schema, tier):
        calls.append((messages, schema.__name__, tier))
        return original(self, messages, schema, tier)

    monkeypatch.setattr(FakeBackend, "complete_json", recording)
    return calls


def page_text(wiki, slug):
    return wiki.pages[slug].path.read_text(encoding="utf-8")


def topics_of(wiki, slug):
    wiki.reload_pages()
    return wiki.pages[slug].meta.get("topics")


def snapshot(wiki):
    return {p.relative_to(wiki.root).as_posix(): p.read_bytes() for p in wiki.root.rglob("*.md")
            if p.name not in {"index.md", "log.md"}}


PLAN = {
    "summary": "按推理主线整理",
    "topics": [
        {"slug": "inference", "members": ["batching", "kv-cache"]},
        {"slug": "serving-systems", "title": "推理系统", "summary": "服务框架",
         "members": ["vllm", "batching", "paged-attention", "inference"]},
    ],
    "links": [
        {"source": "batching", "target": "vllm", "reason": "vLLM 实现了连续批处理"},
        {"source": "kv-cache", "target": "paged-attention", "reason": "已有链接不重复"},
        {"source": "batching", "target": "batching", "reason": "自身"},
        {"source": "batching", "reason": "缺目标"},
    ],
    "merges": [{"keep": "kv-cache", "duplicates": ["paged-attention"], "reason": "示例"}],
}


# ---------- 预览与提案 ----------


def test_preview_persists_sends_catalog_only_and_show_does_not_replay(env, monkeypatch):
    use_plan(monkeypatch, PLAN)
    calls = spy(monkeypatch)
    proposal = organize.preview()
    # 主题划分 → 每个有页面对的主题各一次主题内链接；没有证据候选与重复候选，不再调用。
    assert [call[1] for call in calls] == ["OrganizePlan", "OrganizeTopicLinks",
                                           "OrganizeTopicLinks"]
    assert calls[0][1:] == ("OrganizePlan", "strong")
    sent = "\n".join(message["content"] for message in calls[0][0])
    assert "SECRET-BODY" not in sent and "PRIVATE-NOTE" not in sent
    everything = "\n".join(m["content"] for call in calls for m in call[0])
    assert "SECRET-BODY" not in everything and "PRIVATE-NOTE" not in everything
    payload = json.loads(calls[0][0][1]["content"].split("\n", 1)[1])
    pages = {page["slug"]: page for page in payload["pages"]}
    first, _ = env["ids"]
    assert pages[f"material-{first}"]["sources"] == ["Efficient Memory Management for LLM Serving"]
    assert pages["kv-cache"]["topics"] == ["inference"]
    assert pages["paged-attention"]["links"] == 1 and "neighbors" not in pages["paged-attention"]
    topic_payload = json.loads(calls[2][0][1]["content"].split("\n", 1)[1])
    assert topic_payload["topic"]["slug"] == "serving-systems"
    assert [m["slug"] for m in topic_payload["members"]] == ["batching", "paged-attention", "vllm"]
    assert topic_payload["links"] == []
    assert "inference" not in pages
    assert payload["topics"] == [{"slug": "inference", "title": "大模型推理",
                                  "summary": "推理服务", "members": ["kv-cache"]}]
    path = config.data_dir() / "wiki_organize" / f"{proposal['id']}.json"
    assert json.loads(path.read_text(encoding="utf-8"))["fingerprint"] == proposal["fingerprint"]
    assert [item["id"] for item in proposal["topics"]] == ["t0", "t1"]
    assert [(item["id"], item["stage"]) for item in proposal["links"]] == [("l0", "topic_links")]
    assert any("links[3]" in line for line in proposal["dropped"])
    rejected = sorted(e["reason"] for e in proposal["rejected"] if e["stage"] == "topic_links")
    assert rejected == ["两端不都是该主题成员"] * 5  # 每个主题都收到同一批：跨主题与自身
    with db.connect() as conn:
        stages = [row[0] for row in conn.execute("SELECT stage FROM llm_calls")]
    assert stages == ["WIKI_ORGANIZE", "WIKI_ORGANIZE_TOPIC_LINKS", "WIKI_ORGANIZE_TOPIC_LINKS"]
    assert [stage["stage"] for stage in proposal["stages"]] == ["topics", "topic_links"]
    assert proposal["calls"] == 3 and proposal["skipped"] == []
    assert organize.get_proposal(proposal["id"]) == proposal
    assert organize.list_proposals()[0]["id"] == proposal["id"]
    assert len(calls) == 3  # 查看提案不重放调用
    organize.delete_proposal(proposal["id"])
    assert not path.exists() and organize.list_proposals() == []
    with pytest.raises(organize.OrganizeError):
        organize.get_proposal(proposal["id"])


def test_input_limit_and_cost_cap_refuse_before_calling(env, monkeypatch):
    calls = spy(monkeypatch)
    (config.CONFIG_DIR / "settings.yaml").write_text(
        "wiki:\n  organize_max_chars: 1000\n", encoding="utf-8"
    )
    with pytest.raises(organize.OrganizeError, match="organize_max_chars=1000"):
        organize.preview()
    with pytest.raises(organize.OrganizeError, match="organize_max_chars"):
        organize.estimate()
    (config.CONFIG_DIR / "settings.yaml").unlink()
    monkeypatch.setattr(organize, "estimate_ingest_cost", lambda *args, **kwargs: 99.0)
    with pytest.raises(organize.OrganizeError, match="max_cost_usd"):
        organize.preview()
    assert calls == [] and organize.list_proposals() == []


# ---------- 确认写入 ----------


def test_apply_all_appends_topics_links_and_never_merges(env, monkeypatch):
    wiki = env["wiki"]
    use_plan(monkeypatch, PLAN)
    proposal = organize.preview()
    result = organize.apply(proposal["id"], today=TODAY)
    wiki.reload_pages()
    assert result["created_topics"] == ["serving-systems"]
    created = wiki.pages["serving-systems"]
    assert created.meta["generated_by"] == "wiki_organize" and created.is_visible
    assert topics_of(wiki, "batching") == ["[[inference]]", "[[serving-systems]]"]
    assert topics_of(wiki, "kv-cache") == ["[[inference]]"]  # 已有归属不重复
    assert topics_of(wiki, "vllm") == ["[[serving-systems]]"]
    assert result["links"] == [{"source": "batching", "target": "vllm"}]
    assert "- [[vllm|vLLM]]：vLLM 实现了连续批处理" in page_text(wiki, "batching")
    skipped = {entry["id"]: entry["reason"] for entry in result["skipped"]}
    assert "主题页" in skipped["t1"]  # 主题页不能作为成员
    assert "机器关联" not in page_text(wiki, "paged-attention")
    # 阶段一的 merges 不采用（重复页由阶段三按候选对判定）；本库没有重复候选。
    assert proposal["merges"] == [] and result["merges_shown"] == 0
    members = page_text(wiki, "serving-systems").split(MEMBERS_START)[1].split(MEMBERS_END)[0]
    assert "[[batching|Continuous batching]]" in members and "[[vllm|vLLM]]" in members
    graph = build_graph(wiki)
    edge = next(e for e in graph["edges"] if {e["source"], e["target"]} == {"batching", "vllm"})
    assert edge["reasons"] == [{"from": "batching", "text": "vLLM 实现了连续批处理"}]
    assert "organize | 提案" in wiki.log_path.read_text(encoding="utf-8")
    saved = organize.get_proposal(proposal["id"])
    assert saved["status"] == "applied" and saved["result"] == result
    with pytest.raises(organize.OrganizeConflict):
        organize.apply(proposal["id"])  # 已写入后指纹改变，不能重复写入


def test_apply_selected_subset_only(env, monkeypatch):
    wiki = env["wiki"]
    use_plan(monkeypatch, PLAN)
    proposal = organize.preview()
    with pytest.raises(organize.OrganizeError, match="不属于"):
        organize.apply(proposal["id"], ["m0"])
    result = organize.apply(proposal["id"], ["l0"], today=TODAY)
    wiki.reload_pages()
    assert result["created_topics"] == [] and result["assigned"] == {}
    assert "serving-systems" not in wiki.pages
    assert result["links"] == [{"source": "batching", "target": "vllm"}]


def test_apply_rejects_changed_vault_without_writing(env, monkeypatch):
    wiki = env["wiki"]
    use_plan(monkeypatch, PLAN)
    proposal = organize.preview()
    path = wiki.pages["vllm"].path
    path.write_text(path.read_text(encoding="utf-8") + "\n外部编辑\n", encoding="utf-8")
    before = snapshot(wiki)
    with pytest.raises(organize.OrganizeConflict, match="重新生成"):
        organize.apply(proposal["id"])
    assert snapshot(wiki) == before
    assert organize.is_stale(organize.get_proposal(proposal["id"]))


def test_blocked_members_and_links_are_skipped(env, monkeypatch):
    wiki = env["wiki"]
    set_relation(wiki, "vllm", "inference", "block", "不属于该主题", today=TODAY)
    set_relation(wiki, "batching", "vllm", "block", "不要直接连接", today=TODAY)
    use_plan(monkeypatch, {
        "topics": [{"slug": "inference", "members": ["vllm", "batching"]}],
        "links": [{"source": "vllm", "target": "batching", "reason": "绕过禁止"}],
    })
    proposal = organize.preview()
    result = organize.apply(proposal["id"], today=TODAY)
    assert topics_of(wiki, "vllm") is None
    assert topics_of(wiki, "batching") == ["[[inference]]"]
    reasons = [entry["reason"] for entry in result["skipped"]]
    assert any("人工禁止" in reason and "vllm" in reason for reason in reasons)
    assert proposal["links"] == []  # 预览阶段即按人工禁止丢弃
    assert [(e["stage"], e["reason"]) for e in proposal["rejected"]] == [
        ("topic_links", "人工禁止关联")]
    assert "[[batching" not in page_text(wiki, "vllm")


def test_page_conflict_during_apply_is_reported_and_others_continue(env, monkeypatch):
    wiki = env["wiki"]
    use_plan(monkeypatch, PLAN)
    proposal = organize.preview()
    original = organize.create_topic

    def create_and_external_edit(*args, **kwargs):
        page = original(*args, **kwargs)
        path = wiki.root / "pages" / "entities" / "vllm.md"
        path.write_text(path.read_text(encoding="utf-8") + "\nObsidian 中的编辑\n", "utf-8")
        return page

    monkeypatch.setattr(organize, "create_topic", create_and_external_edit)
    result = organize.apply(proposal["id"], today=TODAY)
    assert [entry["slug"] for entry in result["conflicts"]] == ["vllm"]
    assert "Obsidian 中的编辑" in page_text(wiki, "vllm")
    assert topics_of(wiki, "vllm") is None
    assert topics_of(wiki, "batching") == ["[[inference]]", "[[serving-systems]]"]
    assert result["links"] == [{"source": "batching", "target": "vllm"}]


def test_machine_relation_reason_is_parsed_and_block_removes_it(env, monkeypatch):
    wiki = env["wiki"]
    use_plan(monkeypatch, {"topics": [{"slug": "inference", "members": ["batching", "vllm"]}],
                           "links": [
        {"source": "batching", "target": "vllm", "reason": "vLLM 实现了连续批处理"},
    ]})
    organize.apply(organize.preview()["id"], today=TODAY)
    wiki.reload_pages()
    assert relation_reasons(wiki, wiki.pages["batching"]) == [("vllm", "vLLM 实现了连续批处理")]
    page = add(wiki, "plain-links", body="# X\n\n## 机器关联\n\n- [[vllm]]\n")
    wiki.reload_pages()
    assert relation_reasons(wiki, wiki.pages[page.slug]) == []  # 旧格式只算链接
    set_relation(wiki, "vllm", "batching", "block", "不相关", today=TODAY)
    wiki.reload_pages()
    text = page_text(wiki, "batching")
    assert "[[vllm" not in text and "- vLLM：vLLM 实现了连续批处理" in text
    assert not any({e["source"], e["target"]} == {"batching", "vllm"}
                   for e in build_graph(wiki)["edges"])


# ---------- 第一块收尾：可见性变化后重建成员清单 ----------


def test_member_lists_follow_trash_restore_and_relation_block(env):
    wiki = env["wiki"]
    set_topics(wiki, "batching", ["inference"], today=TODAY)

    def members():
        wiki.reload_pages()
        return page_text(wiki, "inference").split(MEMBERS_START)[1].split(MEMBERS_END)[0]

    assert "[[batching|" in members()
    manage_pages(wiki, ["batching"], "trash")
    assert "[[batching|" not in members()
    manage_pages(wiki, ["batching"], "restore")
    assert "[[batching|" in members()
    set_relation(wiki, "batching", "inference", "block", "不属于", today=TODAY)
    assert "[[batching|" not in members()


def test_web_topic_page_hides_rewrite(env):
    client = TestClient(create_app())
    assert "按语境重整" not in client.get("/wiki/page/inference").text
    assert "按语境重整" in client.get("/wiki/page/kv-cache").text


# ---------- 单篇整理的多页共同维护 ----------


def test_ingest_leaves_topics_and_reasoned_links_to_batch_maintenance(env):
    """单篇整理只写内容与正文链接；主题归属与带理由的边交给批次维护（ADR 0035），
    已有的归属与关联依据不被改动。"""
    wiki = env["wiki"]
    first, _ = env["ids"]
    conn = db.connect()
    try:
        row = db.item_detail(conn, first)
    finally:
        conn.close()
    page = wiki.pages["paged-attention"]
    page.body += "\n## 关联依据\n\n- [[vllm|vLLM]]：已有理由\n"
    wiki.save_page(page)
    wiki.reload_pages()
    plan = WikiPlan(
        summary="s",
        creates=[PageCreate(slug="paging", type="concept", title="Paging", summary="分页",
                            body="分页说明。\n\n## 关联依据\n\n- [[kv-cache]]：模型写的理由",
                            topics=["inference"])],
        updates=[
            PageUpdate(slug="batching", action="set_topics", topics=["inference"]),
            PageUpdate(slug="paged-attention", action="add_links", links=["batching"],
                       reasons=["同一调度问题的另一方案"]),
            PageUpdate(slug="kv-cache", action="append_section", section="补充", text="新内容"),
        ],
    )
    profile = load_profile(FIXTURES / "profile.md")
    result = apply_plan(wiki, plan, row, profile, TODAY)
    wiki.reload_pages()
    assert "topics" not in wiki.pages["paging"].meta
    assert topics_of(wiki, "batching") is None
    assert topics_of(wiki, "kv-cache") == ["[[inference]]"]  # 已有归属保留
    rejected = "\n".join(result.rejected)
    assert rejected.count("批次维护") == 2
    text = page_text(wiki, "paged-attention")
    assert "- [[batching]]\n" in text and "另一方案" not in text  # 链接保留，理由不写
    assert "- [[vllm|vLLM]]：已有理由" in text  # 已有关联依据不动
    assert "相关页面" in page_text(wiki, "paging") and "[[kv-cache]]" in page_text(wiki, "paging")
    reasons = {(slug, target) for slug in ("paging", "paged-attention")
               for target, _ in relation_reasons(wiki, wiki.pages[slug])}
    assert reasons == {("paged-attention", "vllm")}


def test_ingest_messages_omit_topics_and_fake_plan_has_no_topics(env):
    from secondbrain.models import FilterSettings
    from secondbrain.wiki.ingest import ingest_messages

    wiki = env["wiki"]
    payload = {"id": 1, "title": "t", "key_points": [], "prerequisites": []}
    messages = ingest_messages(wiki, payload, [], FilterSettings())
    data = json.loads(messages[1]["content"].split("\n", 1)[1])
    assert "topics" not in data
    plan = fake._wiki_plan({
        "item": {"material_slug": "material-9", "title": "KV cache paper",
                 "text": "KV cache and PagedAttention"},
        "related_pages": [{"slug": "kv-cache", "type": "concept", "title": "KV cache"}],
    })
    assert not any(op["action"] == "set_topics" for op in plan["updates"])
    assert not any(op.get("topics") for op in plan["creates"])


# ---------- CLI 与 Web ----------


def test_cli_organize_flow(env):
    wiki = env["wiki"]
    cancelled = runner.invoke(app, ["wiki", "organize"], input="n\n")
    assert cancelled.exit_code == 0 and "未调用模型" in cancelled.output
    assert "不含正文和个人笔记" in cancelled.output
    result = runner.invoke(app, ["wiki", "organize", "--yes"])
    assert result.exit_code == 0, result.output
    proposal_id = organize.list_proposals()[0]["id"]
    assert f"--apply {proposal_id} --all" in result.output
    shown = runner.invoke(app, ["wiki", "organize", "--show", proposal_id])
    assert shown.exit_code == 0 and "## 主题及成员" in shown.output
    listed = runner.invoke(app, ["wiki", "organize", "--list"])
    assert proposal_id in listed.output
    refused = runner.invoke(app, ["wiki", "organize", "--apply", proposal_id])
    assert refused.exit_code != 0
    applied = runner.invoke(app, ["wiki", "organize", "--apply", proposal_id, "--all"])
    assert applied.exit_code == 0, applied.output
    assert "新建主题" in applied.output
    wiki.reload_pages()
    assert any(page.meta.get("generated_by") == "wiki_organize" for page in wiki.pages.values())
    deleted = runner.invoke(app, ["wiki", "organize", "--delete", proposal_id])
    assert deleted.exit_code == 0 and organize.list_proposals() == []
    assert runner.invoke(app, ["wiki", "organize", "--show", proposal_id]).exit_code != 0


def _finish(task):
    assert task is not None and task.thread is not None
    task.thread.join(timeout=10)
    assert not task.running
    return task


def test_web_organize_routes(env, monkeypatch):
    wiki = env["wiki"]
    use_plan(monkeypatch, PLAN)
    client = TestClient(create_app())
    assert 'href="/wiki/organize"' in client.get("/wiki").text
    page = client.get("/wiki/organize").text
    assert "已去掉个人笔记" in page and "生成提案" in page
    foreign = client.post("/wiki/organize/preview", headers={"Origin": "http://evil.example"})
    assert foreign.status_code == 403
    response = client.post("/wiki/organize/preview", follow_redirects=False)
    assert response.status_code == 303
    task = _finish(client.app.state.tasks.get("wiki-organize"))
    assert task.status == "done", task.error
    proposal_id = task.result["proposal_id"]
    fragment = client.get("/tasks/wiki-organize").text
    assert f"/wiki/organize?id={proposal_id}" in fragment
    detail = client.get(f"/wiki/organize?id={proposal_id}").text
    assert 'value="t0"' in detail and 'value="l0"' in detail and "疑似重复" in detail
    assert 'value="m0"' not in detail  # 重复页只读展示
    assert client.post("/wiki/organize/apply", data={"id": proposal_id}).status_code == 422
    response = client.post("/wiki/organize/apply", data={"id": proposal_id, "items": ["l0"]},
                           follow_redirects=False)
    assert response.status_code == 303
    applied = client.get(response.headers["location"]).text
    assert '<a href="/wiki/page/batching">Continuous batching</a>' in applied
    assert "[[vllm|vLLM]]" in page_text(wiki, "batching")
    assert "新增链接 1 条" in client.get(f"/wiki/organize?id={proposal_id}").text
    conflict = client.post("/wiki/organize/apply", data={"id": proposal_id, "items": ["l0"]})
    assert conflict.status_code == 409
    response = client.post("/wiki/organize/delete", data={"id": proposal_id},
                           follow_redirects=False)
    assert response.status_code == 303 and organize.list_proposals() == []
    assert client.get(f"/wiki/organize?id={proposal_id}").status_code == 404


def test_fake_organize_plan_is_deterministic(env):
    payload = organize.organize_payload(env["wiki"], None)
    plan = fake._organize_plan(payload)
    assert plan == fake._organize_plan(payload)
    assert any(topic["slug"] == "inference" for topic in plan["topics"])
    hashlib.sha256(yaml.safe_dump(plan).encode())  # 可序列化


# ---------- 分步关联整理（主题内链接、证据桥接、重复判定、费用、指标） ----------


def settings(text):
    (config.CONFIG_DIR / "settings.yaml").write_text(text, encoding="utf-8")


def three_topics(wiki):
    create_topic(wiki, "serving", "推理服务", "服务框架", today=TODAY)
    create_topic(wiki, "papers", "论文", "资料", today=TODAY)
    first, second = sorted(slug for slug in wiki.pages if slug.startswith("material-"))
    for slug, topic in (("vllm", "serving"), ("batching", "serving"), (first, "papers"),
                        (second, "papers")):
        set_topics(wiki, slug, [topic], TODAY)
    wiki.reload_pages()
    return first, second


def test_budget_stops_further_calls_and_keeps_proposal(env, monkeypatch):
    three_topics(env["wiki"])
    use_plan(monkeypatch, {"topics": []})
    monkeypatch.setattr(organize, "estimate_ingest_cost", lambda *args, **kwargs: 0.3)
    calls = spy(monkeypatch)
    proposal = organize.preview()
    # 0.3 + 进行中 0.3 > 0.5：只提交第一个主题内链接调用，其余记入 skipped。
    assert [call[1] for call in calls] == ["OrganizePlan", "OrganizeTopicLinks"]
    skipped = [entry for entry in proposal["skipped"] if entry["stage"] == "topic_links"]
    assert len(skipped) == 1 and all("max_cost_usd" in entry["reason"] for entry in skipped)
    assert all(isinstance(entry["key"], list) for entry in skipped)
    assert organize.get_proposal(proposal["id"])["skipped"] == proposal["skipped"]


def test_stage_call_failure_is_recorded_not_fatal(env, monkeypatch):
    three_topics(env["wiki"])
    use_plan(monkeypatch, {"topics": []})

    def boom(payload):
        if payload["topic"]["slug"] == "serving":
            raise fake.LLMError("网络中断")
        return {"links": []}

    monkeypatch.setattr(fake, "_organize_topic_links", boom)
    proposal = organize.preview()
    failed = [entry for entry in proposal["skipped"] if "模型调用失败" in entry["reason"]]
    assert [entry["key"] for entry in failed] == [[0, "serving"]]
    stage = next(stage for stage in proposal["stages"] if stage["stage"] == "topic_links")
    assert stage["calls"] == 2 and stage["errors"] == 1


def rewrite(wiki, slug, body, **meta):
    wiki.reload_pages()
    page = wiki.pages[slug]
    page.meta.update(meta)
    page.body = body
    wiki.save_page(page)


def evidence_vault(wiki):
    """inference{kv-cache} / serving{vllm, batching, rag} / papers{两篇资料}，含提及与共同来源。"""
    first, second = three_topics(wiki)
    add(wiki, "lease", "Cache lease", aliases=["lease"], topics=["[[papers]]"],
        body="# Cache lease\n\n缓存租约。\n")
    add(wiki, "chunk", "Storage chunk（存储块单元）", aliases=["chunk（GFS）"],
        topics=["[[papers]]"], body="# Storage chunk\n\n固定大小的块。\n")
    add(wiki, "gfs-paper", "GFS notes", topics=["[[inference]]"],
        body="# GFS notes\n\nGFS 用单 master 管理元数据。\n")
    add(wiki, "block-notes", "Block notes", topics=["[[inference]]"],
        body="# Block notes\n\n文件被切成存储块单元。\n")
    add(wiki, "rag", "RAG", summary="检索增强", topics=["[[serving]]"],
        body="# RAG\n\n检索增强生成。\n")
    rewrite(wiki, "kv-cache", sources=[int(first.split("-")[1])],
            body="# KV cache\n\n注意力缓存。vLLM 用分页方式管理 KV cache 显存。\n\n"
                 "## 个人笔记\n\nPRIVATE-NOTE 我觉得 Continuous batching 很重要。\n")
    rewrite(wiki, "vllm",
            body="# vLLM\n\n推理引擎，核心是 KV cache 的分页管理。storage 层另说，lease 也另说。\n")
    wiki.reload_pages()
    return first, second


def test_bridge_candidates_find_mentions_and_shared_sources(env):
    wiki = env["wiki"]
    first, second = evidence_vault(wiki)
    members, _ = organize._memberships(wiki, organize.organize_payload(wiki, None),
                                       {"topics": []})
    candidates, overflow, counts = organize.bridge_candidates(
        wiki, members, source_title=lambda item_id: f"资料{item_id}")
    pairs = {(c["a"], c["b"]): c for c in candidates}
    mutual = pairs[("kv-cache", "vllm")]
    assert mutual["kind"] == "mutual_mention" and mutual["strength"] == 3.0
    texts = [e["text"] for e in mutual["evidence"]]
    assert "vLLM 用分页方式管理 KV cache 显存。" in texts
    assert any(text.startswith("推理引擎，核心是 KV cache") for text in texts)
    shared = pairs[("kv-cache", first)]
    assert shared["kind"] == "shared_source" and shared["strength"] == 1.0
    assert shared["evidence"] == [{"type": "shared_source",
                                   "text": f"资料{int(first.split('-')[1])}"}]
    # 个人笔记里的提及、ASCII 名称嵌在单词中（rag ⊂ storage）、不足 3 字符的名称都不算证据。
    assert ("batching", "kv-cache") not in pairs and ("rag", "vllm") not in pairs
    assert ("lease", "vllm") not in pairs  # 全小写单词别名太通用
    # 别名括号内的限定词 GFS 不算 chunk 的名称；标题括号内的“存储块单元”照旧算。
    assert ("chunk", "gfs-paper") not in pairs
    assert [e["text"] for e in pairs[("block-notes", "chunk")]["evidence"]] == [
        "文件被切成存储块单元。"]
    assert organize._mention_names(wiki.pages["chunk"]) == {
        "storage chunk（存储块单元）", "storage chunk", "存储块单元", "chunk（gfs）"}
    assert all("PRIVATE-NOTE" not in e["text"] for c in candidates for e in c["evidence"])
    assert [c["id"] for c in candidates] == [f"e{i}" for i in range(len(candidates))]
    assert counts[("inference", "serving")] == 1 and counts[("papers", "serving")] == 0
    assert overflow == []
    # 已有链接与人工禁止关联的页面对不进入候选；超过每对上限的进入 overflow。
    assert organize.bridge_candidates(
        wiki, members, {frozenset(("kv-cache", "vllm"))})[2][("inference", "serving")] == 0
    set_relation(wiki, "kv-cache", first, "block", "不要连接", today=TODAY)
    wiki.reload_pages()
    kept, overflow, _ = organize.bridge_candidates(wiki, members, per_pair=0)
    assert kept == [] and {c["reason"] for c in overflow} == {"超过每对主题候选上限 0"}
    assert len(overflow) == 2


def test_evidence_judgement_links_and_sends_no_private_text(env, monkeypatch):
    wiki = env["wiki"]
    first, _ = evidence_vault(wiki)
    use_plan(monkeypatch, {"topics": []})
    calls = spy(monkeypatch)
    proposal = organize.preview()
    judged = [call for call in calls if call[1] == "OrganizeEvidenceVerdicts"]
    assert len(judged) == 2  # 只有有候选的主题对调用
    sent = "\n".join(m["content"] for call in calls for m in call[0])
    assert "PRIVATE-NOTE" not in sent and "SECRET-BODY" not in sent
    payload = json.loads(judged[0][0][1]["content"].split("\n", 1)[1])
    assert set(payload) == {"topic_a", "topic_b", "candidates"}
    assert set(payload["candidates"][0]["a"]) == {"slug", "kind", "title", "summary"}
    links = {(link["source"], link["target"]): link for link in proposal["links"]}
    link = links[("kv-cache", "vllm")]
    assert link["stage"] == "bridge_evidence" and link["origins"] == ["bridge_evidence"]
    assert link["reason"] == "（fake）正文提及对方" and link["support"] == 1
    assert ("kv-cache", first) not in links
    verdicts = {(c["a"], c["b"]): (c["verdict"], c["reason"])
                for c in proposal["bridge_candidates"]}
    assert verdicts[("kv-cache", first)] == (False, "（fake）只有共同来源")
    assert "bridge_catalog" not in {s["stage"] for s in proposal["stages"]}
    with db.connect() as conn:
        stages = {row[0] for row in conn.execute("SELECT stage FROM llm_calls")}
    assert "WIKI_ORGANIZE_BRIDGE_EVIDENCE" in stages and "WIKI_ORGANIZE_BRIDGE" not in stages
    assert {tuple(p["pair"]): p["candidates"] for p in proposal["evidence_pairs"]}[
        ("papers", "serving")] == 0
    result = organize.apply(proposal["id"], today=TODAY)
    assert {"source": "kv-cache", "target": "vllm"} in result["links"]


def test_membership_candidates_need_two_distinct_members():
    members = {"a": {"p", "q"}, "b": {"x", "y", "z"}}
    approved = [
        {"a": "p", "b": "x", "reason": "r1", "evidence": [{"text": "t1"}]},
        {"a": "y", "b": "p", "reason": "r2", "evidence": [{"text": "t2"}]},
        {"a": "q", "b": "x", "reason": "r3", "evidence": [{"text": "t3"}]},
    ]
    found = organize.membership_candidates(members, approved)
    # x 与主题 a 的两个成员 p、q 都相连，同样成为候选；z 没有关联。
    assert [(c["page"], c["topic"]) for c in found] == [("p", "b"), ("x", "a")]
    assert found[0]["from_topics"] == ["a"]
    assert [e["member"] for e in found[0]["evidence"]] == ["x", "y"]


def test_evidence_driven_membership_is_judged_and_appended(env, monkeypatch):
    wiki = env["wiki"]
    first, second = three_topics(wiki)  # serving{vllm, batching} / papers{两篇} / inference
    rewrite(wiki, "kv-cache", body="# KV cache\n\nvLLM 管理显存。Continuous batching 依赖它。\n")
    use_plan(monkeypatch, {"topics": []})
    calls = spy(monkeypatch)
    proposal = organize.preview()
    asked = [call for call in calls if call[1] == "OrganizeMembershipVerdicts"]
    assert len(asked) == 1
    payload = json.loads(asked[0][0][1]["content"].split("\n", 1)[1])
    assert [c["page"]["slug"] for c in payload["candidates"]] == ["kv-cache"]
    assert payload["candidates"][0]["topic"]["slug"] == "serving"
    assert len(payload["candidates"][0]["links"]) == 2
    entry = proposal["membership_candidates"][0]
    assert (entry["page"], entry["topic"], entry["verdict"], entry["support"]) == (
        "kv-cache", "serving", True, 1)
    serving = next(t for t in proposal["topics"] if t["slug"] == "serving")
    assert serving["members"] == ["kv-cache"] and serving["bridged"] == ["kv-cache"]
    organize.apply(proposal["id"], today=TODAY)
    assert topics_of(wiki, "kv-cache") == ["[[inference]]", "[[serving]]"]


def test_blocked_membership_is_rejected_even_if_judged(env, monkeypatch):
    wiki = env["wiki"]
    three_topics(wiki)
    rewrite(wiki, "kv-cache", body="# KV cache\n\nvLLM 管理显存。Continuous batching 依赖它。\n")
    set_relation(wiki, "kv-cache", "serving", "block", "不属于该主题", today=TODAY)
    use_plan(monkeypatch, {"topics": []})
    proposal = organize.preview()
    assert proposal["membership_candidates"][0]["verdict"] is True
    assert all("bridged" not in topic for topic in proposal["topics"])
    assert [(e["stage"], e["reason"]) for e in proposal["rejected"]] == [
        ("memberships", "人工禁止关联")]


def test_duplicate_candidates_and_verdicts(env, monkeypatch):
    wiki = env["wiki"]
    add(wiki, "key-value-cache", "Key-value cache", aliases=["KV cache"],
        body="# Key-value cache\n\n注意力键值缓存。\n\n## 个人笔记\n\nOTHER-NOTE\n")
    add(wiki, "batching-v2", "Continuous batching v2")
    add(wiki, "paged-attention-material", "PagedAttention", kind="material",
        material_kind="article")
    wiki.reload_pages()
    candidates = organize.duplicate_candidates(wiki)
    pairs = {frozenset((c["a"], c["b"])): c for c in candidates}
    assert "同名或互为别名" in pairs[frozenset(("key-value-cache", "kv-cache"))]["signals"]
    assert "名称前缀" in pairs[frozenset(("batching", "batching-v2"))]["signals"]
    # 资料与概念不配对。
    assert frozenset(("paged-attention", "paged-attention-material")) not in pairs
    assert [c["id"] for c in candidates] == [f"c{i}" for i in range(len(candidates))]
    assert len(organize.duplicate_candidates(wiki, limit=1)) == 1

    use_plan(monkeypatch, {"topics": []})
    calls = spy(monkeypatch)
    proposal = organize.preview()
    dup_call = next(call for call in calls if call[1] == "OrganizeDuplicates")
    content = dup_call[0][1]["content"]
    assert "SECRET-BODY" in content  # 正文节选
    assert "PRIVATE-NOTE" not in content and "OTHER-NOTE" not in content
    assert proposal["merges"] == [{"keep": "key-value-cache", "duplicates": ["kv-cache"],
                                   "reason": "（fake）名称相同", "support": 1, "id": "m0"}]
    verdicts = {c["id"]: c["verdict"] for c in proposal["merge_candidates"]}
    assert set(verdicts.values()) == {True, False}


def test_duplicate_verdict_with_unknown_keep_defaults_to_a(env, monkeypatch):
    wiki = env["wiki"]
    add(wiki, "key-value-cache", "Key-value cache", aliases=["KV cache"])
    wiki.reload_pages()
    use_plan(monkeypatch, {"topics": []})
    monkeypatch.setattr(fake, "_organize_duplicates", lambda payload: {"verdicts": [
        {"id": c["id"], "duplicate": True, "keep": "nowhere", "reason": "同一概念"}
        for c in payload["candidates"]
    ] + [{"id": "c99", "duplicate": True}]})
    proposal = organize.preview()
    candidate = proposal["merge_candidates"][0]
    assert proposal["merges"][0]["keep"] == candidate["a"]
    assert len(proposal["merges"]) == len(proposal["merge_candidates"])


def test_metrics_current_and_expected(env, monkeypatch):
    from secondbrain.wiki.organize_metrics import metrics, proposal_state, vault_state

    wiki = env["wiki"]
    current = metrics(vault_state(wiki))
    # 页面链接只有 paged-attention → kv-cache；kv-cache 属于 inference。
    assert current["pages"] == 6 and current["topics"] == 1 and current["links"] == 1
    assert current["components"] == {"count": 5, "sizes": [3], "singletons": 4}
    assert current["link_components"] == {"count": 5, "sizes": [2], "singletons": 4}
    assert current["unassigned"] == 5 and current["multi_topic_pages"] == 0
    assert current["cross_topic_links"] == 0 and current["reasoned_edges"] == 0
    proposal = {
        "topics": [
            {"slug": "inference", "members": ["batching", "vLLM"]},
            {"slug": "serving", "title": "服务", "members": ["vllm", "batching"]},
            {"slug": "kv-cache", "members": ["vllm"]},  # 被非主题页占用：忽略
        ],
        "links": [
            {"source": "vllm", "target": "paged-attention", "reason": "实现"},
            {"source": "kv-cache", "target": "paged-attention", "reason": "已有"},
            {"source": "batching", "target": "batching", "reason": "自身"},
        ],
    }
    state = vault_state(wiki)
    expected = metrics(proposal_state(state, proposal))
    assert metrics(state) == current  # 不修改传入状态
    assert expected["topics"] == 2 and expected["links"] == 2
    assert expected["multi_topic_pages"] == 2 and expected["unassigned"] == 3
    assert expected["topic_sizes"]["distribution"] == [3, 2]
    assert expected["reasoned_edges"] == 1 and expected["cross_topic_links"] == 0
    assert expected["components"]["sizes"] == [6]


def test_cli_metrics_and_show_comparison(env, monkeypatch):
    use_plan(monkeypatch, PLAN)
    result = runner.invoke(app, ["wiki", "organize", "--metrics"])
    assert result.exit_code == 0 and "含主题边连通团" in result.output
    proposal = organize.preview()
    shown = runner.invoke(app, ["wiki", "organize", "--show", proposal["id"]])
    assert shown.exit_code == 0, shown.output
    assert "当前 → 全部写入后预期" in shown.output and "跨主题链接：" in shown.output
    assert "## 调用" in shown.output and "主题内链接" in shown.output
    assert "## 待看" in shown.output and "目录桥接" not in shown.output
    estimate = runner.invoke(app, ["wiki", "organize", "--samples", "2"], input="n\n")
    assert "2 份样本" in estimate.output and "n(n-1)/2" not in estimate.output


def test_new_topic_slug_colliding_with_page_is_renamed(env, monkeypatch):
    use_plan(monkeypatch, {"topics": [
        {"slug": "vllm", "title": "推理系统", "members": ["batching", "paged-attention"]},
    ]})
    proposal = organize.preview()
    assert proposal["topics"][0]["slug"] == "vllm-topic"
    assert proposal["adjusted"][0]["item"] == "vllm"
    organize.apply(proposal["id"], today=TODAY)
    assert topics_of(env["wiki"], "batching") == ["[[vllm-topic]]"]


def test_compare_links_and_origin_counts():
    from secondbrain.wiki.organize_metrics import compare_links, link_origins

    one = {"links": [
        {"source": "a", "target": "b", "stage": "bridge_evidence",
         "origins": ["bridge_evidence", "topic_links"]},
        {"source": "c", "target": "d", "stage": "topic_links", "origins": ["topic_links"]},
        {"source": "e", "target": "f"},
    ]}
    two = {"links": [
        {"source": "b", "target": "a", "stage": "bridge_evidence", "origins": ["bridge_evidence"]},
        {"source": "g", "target": "h", "stage": "bridge_evidence", "origins": ["bridge_evidence"]},
    ]}
    assert link_origins(one) == {"topic_links": 2, "bridge_evidence": 1, "topics": 1}
    result = compare_links([one, two], origin="bridge_evidence")
    assert result["counts"] == [1, 2]
    assert result["union"] == [("a", "b"), ("g", "h")]
    assert result["intersection"] == [("a", "b")]
    assert result["pairwise"] == [{"a": 0, "b": 1, "shared": 1, "jaccard": 0.5}]
    assert compare_links([one, two])["counts"] == [3, 2]


def test_organize_calls_start_at_max_tokens_cap_without_changing_other_settings(env):
    fs, _ = organize._context()
    general = config.pipeline_settings(config.load_settings())
    assert fs.llm.max_tokens["strong"] == fs.llm.max_tokens_cap == general.llm.max_tokens_cap
    assert general.llm.max_tokens["strong"] < general.llm.max_tokens_cap  # 其他功能不受影响
    assert fs.llm.max_tokens["cheap"] == general.llm.max_tokens["cheap"]


def test_stage_one_failure_reports_stage_and_usage(env, monkeypatch):
    from secondbrain.llm.base import Usage

    def boom(payload):
        raise fake.LLMError("输出被截断", Usage("fake", 100, 0, 100, 16384))

    monkeypatch.setattr(fake, "_organize_plan", boom)
    with pytest.raises(organize.OrganizeError) as caught:
        organize.preview()
    message = str(caught.value)
    assert "主题划分失败" in message and "输出被截断" in message
    assert "completion 16384 tokens" in message and "max_tokens=16384" in message
    assert organize.list_proposals() == []


def test_topic_links_skip_small_topics_and_validate_members(env, monkeypatch):
    wiki = env["wiki"]
    first, _ = three_topics(wiki)  # serving{vllm, batching} / papers / inference{kv-cache}
    use_plan(monkeypatch, {
        "topics": [{"slug": "serving", "members": ["paged-attention"]}],
        "links": [
            {"source": "vllm", "target": "paged-attention", "reason": "vLLM 基于 PagedAttention"},
            {"source": "paged-attention", "target": "vllm", "reason": "反向重复"},
            {"source": "vllm", "target": first, "reason": "跨主题"},
            {"source": "vllm", "target": "nope", "reason": "不存在"},
        ],
    })
    calls = spy(monkeypatch)
    proposal = organize.preview()
    topic_calls = [call for call in calls if call[1] == "OrganizeTopicLinks"]
    assert len(topic_calls) == 2  # papers 与 serving 有页面对；inference 只有 1 个成员
    links = [link for link in proposal["links"] if link["stage"] == "topic_links"]
    assert [(link["source"], link["target"]) for link in links] == [("vllm", "paged-attention")]
    reasons = sorted(e["reason"] for e in proposal["rejected"]
                     if e["stage"] == "topic_links" and e["pair"] == ["serving"])
    assert reasons == ["两端不都是该主题成员", "已有链接或与本提案其他链接重复",
                       "页面不存在、有歧义或不可见"]


# ---------- 稳定性标记（多份样本）与离群提示 ----------


def test_topic_support_counts_majority_co_membership():
    base = {"t": {"a", "b", "c"}, "solo": {"d"}}
    sample = {"x": {"a", "b"}, "y": {"c", "d"}}
    # 单成员主题须与恰好只含该页的样本主题对齐（ADR 0037 修订：只“有归属”不算）
    assert organize.topic_support(base, sample) == {
        "t": {"a": False, "b": False, "c": False}, "solo": {"d": False}}
    assert organize.topic_support(base, {"x": {"a", "b", "c"}, "z": {"d"}}) == {
        "t": {"a": True, "b": True, "c": True}, "solo": {"d": True}}


def test_topic_support_requires_an_aligned_sample_topic():
    base = {"t": {"a", "b", "c", "d"}}
    # 样本并入更大的主题（粒度不同）：样本主题过半数成员不属于基准主题，不对齐
    assert organize.topic_support(base, {"big": {"a", "b", "c", "d", "e", "f", "g", "h", "i"}})[
        "t"] == dict.fromkeys("abcd", False)
    # 样本把它对半拆开：没有样本主题包含过半数成员，不对齐
    assert organize.topic_support(base, {"x": {"a", "b"}, "y": {"c", "d"}})["t"] == dict.fromkeys(
        "abcd", False)
    # 对齐的样本主题少了一个成员：其余成员仍算支持，被移走的成员不算
    assert organize.topic_support(base, {"x": {"a", "b", "c"}, "y": {"d"}})["t"] == {
        "a": True, "b": True, "c": True, "d": False}


def test_samples_merge_items_with_support(env, monkeypatch):
    plans = iter([
        {"topics": [{"slug": "serving", "title": "服务", "members": ["vllm", "batching"]}]},
        {"topics": [{"slug": "other", "title": "其他", "members": ["vllm", "batching"]}]},
        {"topics": [{"slug": "x", "title": "X", "members": ["vllm"]},
                    {"slug": "y", "title": "Y", "members": ["batching"]}]},
    ])
    monkeypatch.setattr(organize, "BRIDGE_WORKERS", 1)  # 顺序调用，样本序号与回复一一对应
    monkeypatch.setattr(fake, "_organize_plan", lambda payload: next(plans))
    replies = iter([[{"source": "vllm", "target": "batching", "reason": "第一份"}],
                    [{"source": "batching", "target": "vllm", "reason": "第二份"}], []])
    monkeypatch.setattr(fake, "_organize_topic_links",
                        lambda payload: {"links": next(replies)})
    calls = spy(monkeypatch)
    proposal = organize.preview(samples=3)
    assert [call[1] for call in calls].count("OrganizePlan") == 3
    assert [call[1] for call in calls].count("OrganizeTopicLinks") == 3
    assert proposal["samples"] == 3 and proposal["base_sample"] == 0
    topic = proposal["topics"][0]
    assert topic["slug"] == "serving" and topic["support"] == {"vllm": 2, "batching": 2}
    assert len(proposal["links"]) == 1
    assert proposal["links"][0]["support"] == 2 and proposal["links"][0]["reason"] == "第一份"
    shown = runner.invoke(app, ["wiki", "organize", "--show", proposal["id"]])
    assert "（2/3，不稳定）" in shown.output and "支持度分布" in shown.output


def test_resource_limits_are_recorded_not_silent(env, monkeypatch):
    wiki = env["wiki"]
    long_body = "# Key-value cache\n\n" + "很长的正文。" * 200
    add(wiki, "key-value-cache", "Key-value cache", aliases=["KV cache"], body=long_body)
    add(wiki, "batching-v2", "Continuous batching v2")
    wiki.reload_pages()
    set_relation(wiki, "vllm", "batching", "pin", "理由" * 400, today=TODAY)
    wiki.reload_pages()
    monkeypatch.setattr(organize, "MAX_MERGE_CANDIDATES", 1)
    use_plan(monkeypatch, {"topics": []})
    proposal = organize.preview()
    stages = [(entry["stage"], entry["key"]) for entry in proposal["skipped"]]
    assert ("topics", "human_relations_reason") in stages
    assert any(stage == "duplicates" and isinstance(key, list) for stage, key in stages)
    assert ("duplicates", "excerpt") in stages
    assert any("超过重复候选上限 1" in entry["reason"] for entry in proposal["skipped"])
    text = "前文。" + "很" * 300 + "KV cache" + "长" * 300 + "。"
    snippet, cut = organize._snippet(text, text.index("KV"), text.index("KV") + 8)
    assert cut and snippet.startswith("…") and snippet.endswith("…")


def test_outliers_use_relative_distribution_and_structure():
    from secondbrain.wiki.organize_metrics import outlier_lines, outliers

    def node(*topics, kind="concept"):
        return {"type": kind, "title": "", "topics": set(topics)}

    nodes = {f"t{i}": node(kind="topic") for i in range(5)}
    big = {f"b{i}": node("t0") for i in range(12)}
    nodes |= big
    for i in range(1, 5):
        nodes |= {f"p{i}{j}": node(f"t{i}") for j in range(2)}
    nodes |= {"lonely": node(), "free": node(), "apart": node("t1")}
    links = {frozenset((f"b{i}", f"b{i + 1}")): True for i in range(11)}
    links |= {frozenset((f"p{i}0", f"p{i}1")): True for i in range(1, 5)}
    links[frozenset(("b0", "p10"))] = True
    links[frozenset(("free", "p20"))] = True
    links[frozenset(("apart", "p30"))] = True
    report = outliers({"nodes": nodes, "links": links})
    kinds = {(entry["kind"], entry["item"]) for entry in report}
    assert ("topic_size", "t0") in kinds
    assert ("isolated", "lonely") in kinds and ("unassigned", "free") in kinds
    assert ("apart_in_topic", "apart") in kinds
    assert ("topic_isolated", "t4") in kinds and ("topic_isolated", "t0") not in kinds
    lines = "\n".join(outlier_lines(report))
    assert "目标" not in lines and "应当" not in lines
    # 主题少于 4 个时不判断大小离群。
    small = {k: v for k, v in nodes.items() if k in {"t0", "t1"} or k.startswith(("b", "p1"))}
    assert not any(e["kind"] == "topic_size" for e in outliers({"nodes": small, "links": {}}))
