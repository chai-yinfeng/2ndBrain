"""第十三块：自动关联整理（ADR 0037）——三道核对、来源记录、事后复核与撤除、撤销与屏蔽；
仅临时目录与 fake 后端。"""

import sqlite3
from datetime import date

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from secondbrain import config, ops
from secondbrain.cli import app
from secondbrain.llm import fake
from secondbrain.web.app import create_app
from secondbrain.wiki import auto_organize as auto
from secondbrain.wiki import ledger, maintenance, organize
from secondbrain.wiki.relations import relation_blocked
from secondbrain.wiki.store import Page, new_meta, open_wiki
from secondbrain.wiki.topics import create_topic, rebuild_derived

TODAY = date(2026, 12, 6)
runner = CliRunner()

PLAN = {
    "summary": "推理",
    "topics": [
        {"slug": "inference", "members": ["batching", "kv-cache"]},
        {"slug": "serving", "title": "推理系统", "summary": "推理服务框架",
         "members": ["vllm", "paged-attention"]},
    ],
}
LINKS = [{"source": "batching", "target": "vllm", "reason": "生成阶段的理由"}]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SB_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SB_LLM_BACKEND", "fake")
    wiki = open_wiki(config.wiki_dir(), config.raw_dir())
    create_topic(wiki, "inference", "大模型推理", "推理服务与缓存", today=TODAY)

    def add(slug, title, body, kind="concept", **meta):
        data = new_meta(title, kind, TODAY)
        data.update(meta)
        wiki.save_page(Page(slug, data, f"# {title}\n\n{body}\n"))

    add("kv-cache", "KV cache", "KV cache 保存注意力的键值，PagedAttention 按页管理它。",
        topics=["[[inference]]"])
    add("batching", "Continuous batching", "连续批处理在每次迭代时调度请求，vLLM 实现了它。\n\n"
        "## 个人笔记\n\n我的私人想法。")
    add("vllm", "vLLM", "vLLM 是推理服务框架，使用 PagedAttention 与连续批处理。", kind="entity")
    add("paged-attention", "PagedAttention", "PagedAttention 把 KV cache 分页存放。")
    wiki.reload_pages()
    rebuild_derived(wiki)
    wiki.reload_pages()
    monkeypatch.setattr(fake, "_organize_plan", lambda payload: PLAN)
    monkeypatch.setattr(fake, "_organize_topic_links", lambda payload: {"links": LINKS})
    monkeypatch.setattr(fake, "_organize_assign", plan_assign)
    return wiki


DEFAULT_ASSIGN = fake._organize_assign


def plan_assign(payload):
    """逐页归属的替身：页面在（当前替换的）主题划分里出现在清单中的某主题下，就归入该主题；
    划分里没提到的页面沿用 fake 的默认归属。主题划分的成员只在这里用来构造替身输出。"""
    plan = fake._organize_plan({"pages": [], "topics": []})
    listed = {topic["slug"] for topic in payload["topics"]}
    default = {row["page"]: row for row in DEFAULT_ASSIGN(payload)["assignments"]}
    rows = []
    for page in payload["pages"]:
        topics = [topic["slug"] for topic in plan["topics"]
                  if page["slug"] in topic["members"] and topic["slug"] in listed]
        rows.append({"page": page["slug"], "topics": topics, "reason": "（替身）按划分归入"}
                    if topics else default[page["slug"]])
    return {"assignments": rows}


def text(wiki, slug):
    return wiki.pages[slug].path.read_text(encoding="utf-8") if slug in wiki.pages else None


def entries():
    conn = ledger.connect()
    try:
        return {(e["kind"], e["page"], e["target"]): e
                for e in (dict(r) for r in conn.execute("SELECT * FROM entries"))}
    finally:
        conn.close()


def edit(wiki, slug, old, new):
    page = wiki.pages[slug]
    page.path.write_text(page.path.read_text(encoding="utf-8").replace(old, new),
                         encoding="utf-8")
    wiki.reload_pages()


def snapshot(wiki):
    return {p.relative_to(wiki.root).as_posix(): p.read_bytes() for p in wiki.root.rglob("*.md")
            if p.name not in {"index.md", "log.md"}}


# ---------- 依据原文核对 ----------


def test_quote_check_exact_missing_and_whitespace(env):
    page = env.pages["batching"]
    assert auto.quote_location("连续批处理在每次迭代时调度请求", [page]) == "batching"
    assert auto.quote_location("连续批处理在每次迭代时\n  调度请求", [page]) == "batching"
    assert auto.quote_location("…vLLM 实现了它。", [page]) == "batching"
    assert auto.quote_location("连续批处理会丢弃请求", [page]) is None
    assert auto.quote_location("", [page]) is None
    assert auto.quote_location("我的私人想法", [page]) is None  # 个人笔记不算正文
    page.body += "\n## 机器关联\n\n- [[vllm|vLLM]]：机器写的理由\n"
    assert auto.quote_location("机器写的理由", [page]) is None  # 机器写入不能作为依据


# ---------- 写入前的核对 ----------


def test_full_auto_writes_only_items_passing_all_checks_and_records_ledger(env):
    record = auto.run_auto(samples=None, today=TODAY)
    env.reload_pages()
    assert record["samples"] == 3 and record["kind"] == "auto_full"
    assert record["created_topics"] == ["serving"]
    assert env.pages["vllm"].meta["topics"] == ["[[serving]]"]
    assert "[[inference]]" in env.pages["batching"].meta["topics"]
    assert "- [[vllm|vLLM]]：" in text(env, "batching")
    data = entries()
    link = data[("link", "batching", "vllm")]
    assert link["quote_page"] in {"batching", "vllm"} and link["quote"]
    assert link["text"].startswith("[[vllm|vLLM]]：") and link["support"] == link["samples"] == 3
    assert link["backend"] == "fake" and link["status"] == "active"
    assert link["quote_hash"] == maintenance.page_hash(env.pages[link["quote_page"]])
    member = data[("membership", "vllm", "serving")]
    assert member["text"] == "[[serving]]" and member["topic_created"] == 1
    assert member["quote_page"] == "vllm"
    assert "我的私人想法" not in str(record)  # 个人笔记不进入复核
    run = auto.get_run(record["id"])
    assert run["status"] == "done" and len(run["entries"]) == len(record["added"])
    assert organize.get_proposal(record["proposal_id"])["status"] == "auto"


def test_items_not_in_every_sample_are_pending(env, monkeypatch):
    calls = []

    inside = [{"source": "batching", "target": "kv-cache", "reason": "同主题"}]

    def flaky(payload):  # 只有第一次调用（某一份样本）提出这条主题内链接
        calls.append(1)
        return {"links": inside if len(calls) == 1 else []}

    monkeypatch.setattr(fake, "_organize_topic_links", flaky)
    record = auto.run_auto(today=TODAY)
    assert ("link", "batching", "kv-cache") not in entries()
    assert [(e["page"], e["target"], e["reason"]) for e in record["pending"]
            if e["check"] == auto.NOT_UNANIMOUS] == [("batching", "kv-cache", "1/3 份样本支持")]
    assert "[[kv-cache" not in text(env, "batching")
    assert ("link", "batching", "vllm") in entries()  # 全部样本都有的照常写入


def test_review_failure_and_bad_quote_are_not_written(env, monkeypatch):
    def review(payload):
        verdicts = []
        for claim in payload["claims"]:
            if claim["kind"] == "link":
                verdicts.append({"id": claim["id"], "supported": False, "reason": "不支持"})
            elif claim["pages"] == ["vllm"]:
                verdicts.append({"id": claim["id"], "supported": True, "quote": "编造的句子"})
            else:
                first = payload["pages"][claim["pages"][0]]["text"].splitlines()[0]
                verdicts.append({"id": claim["id"], "supported": True, "quote": first})
        return {"verdicts": verdicts}

    monkeypatch.setattr(fake, "_organize_review", review)
    record = auto.run_auto(today=TODAY)
    checks = {(e["kind"], e["page"]): e["check"] for e in record["rejected"]}
    assert checks[("link", "batching")] == auto.REVIEW_FAILED
    assert checks[("membership", "vllm")] == auto.QUOTE_FAILED
    assert record["counts"][auto.REVIEW_FAILED] >= 1
    env.reload_pages()
    assert "topics" not in env.pages["vllm"].meta
    assert "serving" in record["created_topics"]  # paged-attention 通过，主题照常新建
    assert ("membership", "paged-attention", "serving") in entries()


def test_review_prompt_gets_bodies_not_generation_reasons(env, monkeypatch):
    seen = []
    original = fake._organize_review
    monkeypatch.setattr(fake, "_organize_review",
                        lambda payload: seen.append(payload) or original(payload))
    auto.run_auto(today=TODAY)
    dumped = str(seen)
    assert "生成阶段的理由" not in dumped and "连续批处理在每次迭代时调度请求" in dumped


def test_new_topic_conditions_and_rename_is_not_automatic(env, monkeypatch):
    rename = {"summary": "", "topics": [{"slug": "kv-topic", "title": "缓存", "summary": "缓存",
                                         "members": ["kv-cache"]}]}
    monkeypatch.setattr(fake, "_organize_plan", lambda payload: rename)
    monkeypatch.setattr(fake, "_organize_topic_links", lambda payload: {"links": []})
    record = auto.run_auto(today=TODAY)
    assert record["created_topics"] == [] and "kv-topic" not in env.pages
    assert [e["check"] for e in record["pending"]] == [auto.RENAME_OR_SPLIT]


def test_single_sample_is_refused(env):
    with pytest.raises(organize.OrganizeError, match="单样本无法做一致性核对"):
        auto.run_auto(samples=1)
    result = runner.invoke(app, ["wiki", "organize", "--auto", "--samples", "1", "--yes"])
    assert result.exit_code != 0 and "单样本" in result.output


def test_batch_auto_without_topics_asks_for_full_auto(tmp_path, monkeypatch):
    monkeypatch.setenv("SB_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SB_LLM_BACKEND", "fake")
    wiki = open_wiki(config.wiki_dir(), config.raw_dir())
    wiki.save_page(Page("a", new_meta("A", "concept", TODAY), "# A\n\n正文\n"))
    with pytest.raises(organize.OrganizeError, match="全库自动重整 sb wiki organize --auto"):
        auto.run_auto(batch=True)


def test_lock_held_reports_and_writes_nothing(env):
    before = snapshot(env)
    with ops.run_lock():
        with pytest.raises(organize.OrganizeError, match="持有运行锁"):
            auto.run_auto(today=TODAY)
    assert snapshot(env) == before


# ---------- 事后复核与撤除 ----------


def test_page_changes_trigger_recheck_keep_update_or_remove(env, monkeypatch):
    auto.run_auto(today=TODAY)
    env.reload_pages()
    link = entries()[("link", "batching", "vllm")]
    # 1. 依据原文仍在：保留并更新哈希，不调用复核
    assert link["quote_page"] == "batching"
    edit(env, "batching", "连续批处理在每次迭代时调度请求",
         "补充一句。\n\n连续批处理在每次迭代时调度请求")
    reviews = []
    original = fake._organize_review
    monkeypatch.setattr(fake, "_organize_review",
                        lambda payload: reviews.append(payload) or original(payload))
    record = auto.run_auto(batch=True, today=TODAY)
    assert any(e["entry"] == link["id"] and "依据原文仍在" in e["reason"] for e in record["kept"])
    assert all(c["pages"] != ["batching", "vllm"] for p in reviews for c in p["claims"]
               if c["id"].startswith("k"))
    refreshed = entries()[("link", "batching", "vllm")]
    assert refreshed["status"] == "active"
    assert refreshed["quote_hash"] == maintenance.page_hash(env.pages["batching"])
    # 2. 依据消失、复核通过：保留并换成新依据
    edit(env, "batching", "连续批处理在每次迭代时调度请求，vLLM 实现了它。",
         "按迭代调度请求的批处理。")
    record = auto.run_auto(batch=True, today=TODAY)
    assert any(e["entry"] == link["id"] and "复核通过" in e["reason"] for e in record["kept"])
    assert entries()[("link", "batching", "vllm")]["quote"] in {
        "补充一句。", "按迭代调度请求的批处理。"}
    # 3. 依据消失、复核不通过：撤除
    edit(env, "batching", "补充一句。", "改写的开头。")
    monkeypatch.setattr(fake, "_organize_review", lambda payload: {"verdicts": [
        {"id": c["id"], "supported": False, "reason": "不再支持"} for c in payload["claims"]]})
    record = auto.run_auto(batch=True, today=TODAY)
    env.reload_pages()
    assert entries()[("link", "batching", "vllm")]["status"] == "removed"
    assert "[[vllm|vLLM]]" not in text(env, "batching")
    assert "## 机器关联" not in text(env, "batching")
    assert "[[inference]]" not in (env.pages["batching"].meta.get("topics") or [])
    assert any(e["entry"] == link["id"] for e in record["removed"])
    # 本轮撤除的条目即使再次被提出也不写回
    assert all(e["check"] != auto.JUST_REMOVED or e["page"] == "batching"
               for e in record["pending"])


def test_human_edited_line_is_not_removed(env, monkeypatch):
    auto.run_auto(today=TODAY)
    env.reload_pages()
    edit(env, "batching", "：（fake）正文提及对方", "：我自己改过的理由")
    edit(env, "batching", "连续批处理在每次迭代时调度请求，vLLM 实现了它。", "完全不同的正文。")
    monkeypatch.setattr(fake, "_organize_review", lambda payload: {"verdicts": [
        {"id": c["id"], "supported": False, "reason": "否"} for c in payload["claims"]]})
    record = auto.run_auto(batch=True, today=TODAY)
    assert "我自己改过的理由" in text(env, "batching")
    assert entries()[("link", "batching", "vllm")]["status"] == "human"
    assert any("按人写的对待" in e["reason"] for e in record["human"])


def test_ledger_loss_degrades_to_human_written(env, monkeypatch):
    auto.run_auto(today=TODAY)
    ledger.ledger_path().unlink()
    edit(env, "batching", "连续批处理在每次迭代时调度请求，vLLM 实现了它。", "完全不同的正文。")
    monkeypatch.setattr(fake, "_organize_review", lambda payload: {"verdicts": [
        {"id": c["id"], "supported": False, "reason": "否"} for c in payload["claims"]]})
    record = auto.run_auto(batch=True, today=TODAY)
    assert record["removed"] == []
    assert "- [[vllm|vLLM]]：（fake）正文提及对方" in text(env, "batching")
    assert "[[inference]]" in env.pages["batching"].meta["topics"]


def test_corrupt_ledger_refuses_without_overwriting(env):
    ledger.ledger_path().write_bytes(b"not a database")
    with pytest.raises(organize.OrganizeError, match="来源记录"):
        auto.run_auto(today=TODAY)
    assert ledger.ledger_path().read_bytes() == b"not a database"


def test_full_auto_reviews_every_ledger_entry(env, monkeypatch):
    auto.run_auto(today=TODAY)
    monkeypatch.setattr(fake, "_organize_review", lambda payload: {"verdicts": [
        {"id": c["id"], "supported": not c["id"].startswith("k"), "reason": "复核"}
        for c in payload["claims"]]})
    record = auto.run_auto(today=TODAY)
    assert {e["entry"] for e in record["removed"]} == {
        e["id"] for e in entries().values() if e["run_id"] != record["id"]}


# ---------- 屏蔽与撤销 ----------


def test_block_removes_and_is_not_written_again(env):
    auto.run_auto(today=TODAY)
    link = entries()[("link", "batching", "vllm")]
    auto.block(link["id"], today=TODAY)
    env.reload_pages()
    assert "[[vllm|vLLM]]：" not in text(env, "batching")
    assert relation_blocked(env, env.pages["batching"], env.pages["vllm"])
    assert entries()[("link", "batching", "vllm")]["status"] == "blocked"
    auto.run_auto(today=TODAY)
    assert "[[vllm|vLLM]]：" not in text(env, "batching")
    assert [e for e in entries().values()
            if e["kind"] == "link" and {e["page"], e["target"]} == {"batching", "vllm"}
            and e["status"] == "active"] == []


def test_undo_restores_files_and_reports_conflicts(env):
    before = snapshot(env)
    record = auto.run_auto(today=TODAY)
    result = auto.undo(record["id"], today=TODAY)
    env.reload_pages()
    after = snapshot(env)
    assert {path for path in after if after[path] != before.get(path)} == {
        "pages/topics/serving.md"}  # 新建的主题页保留
    assert result["empty_topics"] == ["serving"]
    assert all(e["status"] == "undone" for e in auto.get_run(record["id"])["entries"])
    with pytest.raises(organize.OrganizeError, match="已由"):
        auto.undo(record["id"])
    # 冲突：撤销前人改过的行不动，逐条报告
    record = auto.run_auto(today=TODAY)
    edit(env, "batching", "：（fake）正文提及对方", "：人改过")
    result = auto.undo(record["id"], today=TODAY)
    assert "人改过" in text(env, "batching")
    assert [e["page"] for e in result["conflicts"]] == ["batching"]


# ---------- 批量整理后的自动触发 ----------


def test_after_ingest_runs_batch_auto_and_can_be_disabled(env, monkeypatch):
    auto.run_auto(today=TODAY)
    edit(env, "paged-attention", "分页存放", "分页存放，减少碎片")
    called = []
    monkeypatch.setattr(auto, "run_auto", lambda echo, **kw: called.append(kw) or None)
    auto.after_ingest(lambda _: None)
    assert called == [{"batch": True, "model": None}]
    (config.config_dir() / "settings.yaml").write_text(
        "wiki:\n  auto_organize_after_ingest: false\n", encoding="utf-8")
    called.clear()
    auto.after_ingest(lambda _: None)
    assert called == []


def test_after_ingest_locked_reports_failures_without_raising(env, monkeypatch):
    messages = []
    assert auto.after_ingest(messages.append) is None  # 尚无维护记录：不运行，提示先全库重整
    assert messages == ["自动关联维护未运行：尚无关联维护记录，请先运行一次全库自动重整 "
                        "sb wiki organize --auto"]
    auto.run_auto(today=TODAY)
    edit(env, "vllm", "推理服务框架", "高吞吐推理服务框架")
    with ops.run_lock():
        record = auto.after_ingest(messages.append, locked=True)  # 同一把锁内接着运行
    assert record is not None and record["kind"] == "auto_batch"
    assert maintenance.pending(organize.load_wiki()) == []
    edit(env, "vllm", "高吞吐", "低延迟")
    with ops.run_lock():
        assert auto.after_ingest(messages.append) is None  # 未持锁的调用拿不到锁：只报告
    assert any("持有运行锁" in line for line in messages)


def test_cli_ingest_triggers_after_ingest(env, monkeypatch):
    from secondbrain import db
    from secondbrain.urls import content_hash

    conn = db.connect()
    item_id, _, _ = db.persist_material(conn, db.NewItem(
        source_id=None, url="", url_canonical="text:auto", content_hash=content_hash("a", "b"),
        title="Auto material", author=None, summary=None, content="Speculative decoding " * 30,
        original_text="Speculative decoding " * 30, extract_method="manual_text",
        published_at=None, completeness="full", origin_kind="text", origin_locator="auto",
    ), __import__("datetime").datetime(2026, 12, 6))
    conn.commit()
    conn.close()
    called = []
    monkeypatch.setattr(auto, "after_ingest", lambda echo, **kw: called.append(kw))
    result = runner.invoke(app, ["wiki", "ingest", str(item_id)])
    assert result.exit_code == 0, result.output
    assert called == [{"model": None}]
    # 手动提示交给自动维护给出，整理本身不再打印“可运行 … 生成关联提案”
    assert "生成关联提案" not in result.output and "尚无关联维护记录" not in result.output


# ---------- 入口 ----------


def test_cli_auto_log_run_undo_block(env):
    result = runner.invoke(app, ["wiki", "organize", "--auto", "--yes"])
    assert result.exit_code == 0, result.output
    assert "新增" in result.output and "依据" in result.output
    run_id = auto.list_runs()[0]["id"]
    assert run_id in runner.invoke(app, ["wiki", "organize", "--log"]).output
    shown = runner.invoke(app, ["wiki", "organize", "--run", run_id])
    assert shown.exit_code == 0 and "## 新增" in shown.output
    link = entries()[("link", "batching", "vllm")]
    blocked = runner.invoke(app, ["wiki", "organize", "--block", str(link["id"])])
    assert blocked.exit_code == 0 and "已屏蔽" in blocked.output
    undone = runner.invoke(app, ["wiki", "organize", "--undo", run_id])
    assert undone.exit_code == 0 and "撤销批次" in undone.output
    both = runner.invoke(app, ["wiki", "organize", "--auto", "--log"])
    assert both.exit_code != 0


def test_web_auto_log_undo_block(env):
    from test_organize import _finish

    client = TestClient(create_app())
    page = client.get("/wiki/organize").text
    assert "全库自动重整" in page and "还没有自动整理的变更记录" in page
    response = client.post("/wiki/organize/auto", follow_redirects=False)
    assert response.status_code == 303
    task = _finish(client.app.state.tasks.get("wiki-organize"))
    assert task.status == "done", task.error
    run_id = task.result["run_id"]
    detail = client.get(f"/wiki/organize?run={run_id}").text
    assert "整批撤销" in detail and "屏蔽" in detail and "依据" in detail
    link = entries()[("link", "batching", "vllm")]
    assert client.post("/wiki/organize/block", data={"entry": link["id"], "run": run_id},
                       follow_redirects=False).status_code == 303
    assert client.post("/wiki/organize/undo", data={"run": run_id},
                       follow_redirects=False).status_code == 303
    assert client.post("/wiki/organize/undo", data={"run": run_id}).status_code == 409


def test_manual_proposal_flow_still_works(env):
    proposal = organize.preview()
    assert proposal["status"] == "proposed" and proposal["samples"] == 1
    result = organize.apply(proposal["id"], today=TODAY)
    assert "serving" in result["created_topics"] and result["links"]
    assert not ledger.ledger_path().exists()  # 手动写入不进入来源记录


def test_ledger_schema_is_versioned(env):
    conn = ledger.connect()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == ledger.VERSION
    conn.close()
    raw = sqlite3.connect(ledger.ledger_path())
    raw.execute("PRAGMA user_version = 99")
    raw.commit()
    raw.close()
    with pytest.raises(ledger.LedgerError, match="版本"):
        ledger.connect()


def test_v1_ledger_is_upgraded_in_place(env):
    auto.run_auto(today=TODAY)
    before = len(entries())
    raw = sqlite3.connect(ledger.ledger_path())
    raw.execute("DROP TABLE pending")
    raw.execute("PRAGMA user_version = 1")
    raw.commit()
    raw.close()
    conn = ledger.connect()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == ledger.VERSION == 2
    assert ledger.open_pending(conn) == []
    conn.close()
    assert len(entries()) == before


# ---------- 第十三块修订：关系陈述小节不作依据 ----------


def test_relation_sections_are_not_evidence(env):
    page = env.pages["batching"]
    page.body += ("\n### 关联依据\n\n- [[kv-cache]]：连续批处理依赖分页缓存。\n"
                  "\n## 相关页面\n\n- [[vllm]]：vLLM 的调度器实现了这一点。\n"
                  "\n## 人工关系\n\n- 用户认为两者紧密相关。\n"
                  "\n## 后记\n\n正文后面的段落仍是依据。\n")
    for sentence in ("连续批处理依赖分页缓存", "vLLM 的调度器实现了这一点",
                     "用户认为两者紧密相关"):
        assert auto.quote_location(sentence, [page]) is None
    assert auto.quote_location("正文后面的段落仍是依据", [page]) == "batching"
    assert "分页缓存" not in organize._mention_text(page)


def test_bridge_mentions_ignore_relation_sections(env):
    env.pages["kv-cache"].body = ("# KV cache\n\nKV cache 保存注意力的键值。\n\n"
                                  "### 相关页面\n\n- vLLM 使用它。\n")
    env.pages["kv-cache"].meta["topics"] = ["[[inference]]"]
    candidates, _, _ = organize.bridge_candidates(
        env, {"inference": {"kv-cache"}, "serving": {"vllm"}})
    assert not any({c["a"], c["b"]} == {"kv-cache", "vllm"} for c in candidates)


# ---------- 第十三块修订：待定条目记入来源记录，待关联可清零 ----------


def _flaky_inside_link(monkeypatch, every=False):
    inside = [{"source": "batching", "target": "kv-cache", "reason": "同主题"}]
    calls = []

    def links(payload):
        calls.append(1)
        return {"links": inside if every or len(calls) == 1 else []}

    monkeypatch.setattr(fake, "_organize_topic_links", links)


def _pending_rows():
    conn = ledger.connect()
    try:
        return [dict(row) for row in conn.execute("SELECT * FROM pending ORDER BY id")]
    finally:
        conn.close()


def test_pending_items_do_not_keep_pages_pending_and_next_batch_makes_no_calls(env, monkeypatch):
    _flaky_inside_link(monkeypatch)
    record = auto.run_auto(today=TODAY)
    assert [e["check"] for e in record["pending"]] == [auto.NOT_UNANIMOUS]
    rows = _pending_rows()
    assert [(r["kind"], r["page"], r["target"], r["status"]) for r in rows] == [
        ("link", "batching", "kv-cache", "open")]
    wiki = organize.load_wiki()
    assert set(rows[0]["hashes"] and __import__("json").loads(rows[0]["hashes"])) == {
        "batching", "kv-cache"}
    assert maintenance.pending(wiki) == []  # 有待定条目的页面也记为已维护
    second = auto.run_auto(batch=True, today=TODAY)
    assert second["calls"] == 0 and second.get("proposal_id") is None
    assert "没有待关联页面，未生成新条目" in second["notes"]


def test_unchanged_pending_is_carried_without_review(env, monkeypatch):
    _flaky_inside_link(monkeypatch)
    auto.run_auto(today=TODAY)
    # batching 记为待关联但内容未变（例如上次因未完成判定而保留）：再次提出时沿用待定
    state = maintenance.load_state()
    state.pop("batching")
    maintenance._save(state)
    _flaky_inside_link(monkeypatch, every=True)
    reviewed = []
    original = fake._organize_review
    monkeypatch.setattr(fake, "_organize_review",
                        lambda payload: reviewed.append(payload) or original(payload))
    record = auto.run_auto(batch=True, today=TODAY)
    carried = [e for e in record["pending"] if e.get("carried")]
    assert [(e["page"], e["target"], e["check"]) for e in carried] == [
        ("batching", "kv-cache", auto.NOT_UNANIMOUS)]
    assert "沿用" in carried[0]["reason"]
    assert all(c["pages"] != ["batching", "kv-cache"] for p in reviewed for c in p["claims"])
    assert "[[kv-cache" not in text(env, "batching")
    assert len([r for r in _pending_rows() if r["status"] == "open"]) == 1
    assert maintenance.pending(organize.load_wiki()) == []


def test_pending_is_rejudged_when_related_page_changes_or_full_auto(env, monkeypatch):
    _flaky_inside_link(monkeypatch)
    auto.run_auto(today=TODAY)
    edit(env, "kv-cache", "按页管理它", "按页管理它，降低碎片")
    _flaky_inside_link(monkeypatch, every=True)
    record = auto.run_auto(batch=True, today=TODAY)
    rows = _pending_rows()
    assert rows[0]["status"] == "closed" and "相关页面内容已变化" in rows[0]["ended_reason"]
    assert any(e["page"] == "batching" and e["target"] == "kv-cache" for e in record["added"])
    # 全库自动重整：仍有效的待定全部关闭、重新判定
    _flaky_inside_link(monkeypatch)
    monkeypatch.setattr(fake, "_organize_plan", lambda payload: {"summary": "", "topics": [
        {"slug": "inference", "members": ["batching", "kv-cache", "paged-attention"]}]})
    auto.run_auto(today=TODAY)
    opened = [r for r in _pending_rows() if r["status"] == "open"]
    auto.run_auto(today=TODAY)
    closed = {r["id"]: r for r in _pending_rows()}
    assert all(closed[r["id"]]["status"] == "closed"
               and "全库自动重整" in closed[r["id"]]["ended_reason"] for r in opened)


def test_after_ingest_prints_auto_message_instead_of_manual_hint(env, monkeypatch):
    auto.run_auto(today=TODAY)
    edit(env, "vllm", "推理服务框架", "高吞吐推理服务框架")
    messages = []
    auto.after_ingest(messages.append)
    assert any("自动运行批次关联维护" in line for line in messages)
    assert not any("生成关联提案" in line or "只生成提案" in line for line in messages)
    edit(env, "vllm", "高吞吐", "低延迟")
    (config.config_dir() / "settings.yaml").write_text(
        "wiki:\n  auto_organize_after_ingest: false\n", encoding="utf-8")
    messages.clear()
    assert auto.after_ingest(messages.append) is None
    assert messages == ["有 1 页待关联，可运行 sb wiki organize --batch 生成关联提案"]


def test_pending_membership_is_carried_per_page_whatever_topic_is_proposed(env, monkeypatch):
    calls = []

    def flaky(payload):  # 只有第一份归属样本把 paged-attention 归入 serving
        calls.append(1)
        result = plan_assign(payload)
        for row in result["assignments"]:
            if len(calls) > 1 and row["page"] == "paged-attention":
                row["topics"] = []
        return result

    monkeypatch.setattr(fake, "_organize_assign", flaky)
    record = auto.run_auto(today=TODAY)
    assert ("membership", "paged-attention", "serving", auto.NOT_UNANIMOUS) in {
        (e["kind"], e["page"], e["target"], e["check"]) for e in record["pending"]}
    # 页面未变（只是记为待关联）时，批次维护提议它归入另一个主题：仍沿用待定，不复核、不写入
    state = maintenance.load_state()
    state.pop("paged-attention")
    maintenance._save(state)
    monkeypatch.setattr(fake, "_organize_assign", lambda payload: {"assignments": [
        {"page": p["slug"], "topics": ["inference"], "reason": "换个主题"}
        for p in payload["pages"]]})
    record = auto.run_auto(batch=True, today=TODAY)
    carried = {(e["page"], e["target"]): e for e in record["pending"] if e.get("carried")}
    assert "当时为归入 serving" in carried[("paged-attention", "inference")]["reason"]
    assert not [e for e in record["added"] if e["kind"] == "membership"
                and e["page"] in {"paged-attention", "vllm"}]
    env.reload_pages()
    assert "topics" not in env.pages["paged-attention"].meta


def test_cli_batch_auto_with_nothing_pending_makes_no_calls(env):
    auto.run_auto(today=TODAY)
    runs = len(auto.list_runs())
    result = runner.invoke(app, ["wiki", "organize", "--batch", "--auto", "--yes"])
    assert result.exit_code == 0, result.output
    assert "没有待关联页面" in result.output and len(auto.list_runs()) == runs


# ---------- 13c：主题清单与逐页归属解耦 ----------


def _spy(monkeypatch, name):
    seen = []
    original = getattr(fake, name)
    monkeypatch.setattr(fake, name, lambda payload: seen.append(payload) or original(payload))
    return seen


def test_full_auto_divides_once_and_judges_consistency_on_a_fixed_list(env, monkeypatch):
    plans = _spy(monkeypatch, "_organize_plan")
    calls = []

    def assign(payload):  # 第二份样本把 vllm 归到另一个清单主题：同页不同主题，各自不一致
        calls.append(payload)
        result = plan_assign(payload)
        for row in result["assignments"]:
            if len(calls) == 2 and row["page"] == "vllm":
                row["topics"] = ["inference"]
        return result

    monkeypatch.setattr(fake, "_organize_assign", assign)
    record = auto.run_auto(today=TODAY)
    assert len([p for p in plans if p.get("pages")]) == 1  # 主题划分只调用 1 次
    assert len(calls) == 3
    listed = {topic["slug"]: topic["members"] for topic in calls[0]["topics"]}
    assert listed["serving"] == [] and listed["inference"] == ["KV cache"]  # 新主题不带成员
    assert all(c["topics"] == calls[0]["topics"] for c in calls)  # 三份样本对着同一份清单
    pending = {(e["page"], e["target"]): e["reason"] for e in record["pending"]
               if e["check"] == auto.NOT_UNANIMOUS}
    assert pending[("vllm", "serving")] == "2/3 份样本支持"
    assert ("membership", "paged-attention", "serving") in entries()  # 三次一致：照常核对写入
    assert ("membership", "vllm", "serving") not in entries()


def test_listed_topic_without_passing_members_is_not_created(env, monkeypatch):
    plan = {"summary": "", "topics": [
        *PLAN["topics"],
        {"slug": "unused", "title": "没人归入", "summary": "空", "members": ["vllm"]},
        {"slug": "rejected-topic", "title": "复核不过", "summary": "x",
         "members": ["batching"]}]}
    monkeypatch.setattr(fake, "_organize_plan", lambda payload: plan)

    def assign(payload):
        result = plan_assign(payload)
        for row in result["assignments"]:
            row["topics"] = [t for t in row["topics"] if t != "unused"]
        return result

    def review(payload):
        return {"verdicts": [
            {"id": c["id"], "supported": False, "reason": "不支持"}
            if c.get("topic") == "rejected-topic" else
            {"id": c["id"], "supported": True,
             "quote": payload["pages"][c["pages"][0]]["text"].splitlines()[0]}
            for c in payload["claims"]]}

    monkeypatch.setattr(fake, "_organize_assign", assign)
    monkeypatch.setattr(fake, "_organize_review", review)
    record = auto.run_auto(today=TODAY)
    env.reload_pages()
    assert "unused" not in env.pages and "rejected-topic" not in env.pages
    assert record["created_topics"] == ["serving"]  # 单成员也可以创建（不设成员数下限）
    assert {e["slug"]: e["reason"] for e in record["uncreated_topics"]} == {
        "unused": "没有页面被归入", "rejected-topic": "没有成员通过全部核对"}
    shown = runner.invoke(app, ["wiki", "organize", "--run", record["id"]])
    assert "未创建的候选主题" in shown.output and "没有页面被归入" in shown.output


def test_full_auto_keeps_existing_topics(env, monkeypatch):
    plan = {"summary": "", "topics": [
        {"slug": "inference", "title": "改掉的标题", "summary": "改掉的摘要",
         "members": ["vllm"]},
        {"slug": "serving", "title": "推理系统", "summary": "推理服务框架",
         "members": ["vllm", "paged-attention"]}]}
    monkeypatch.setattr(fake, "_organize_plan", lambda payload: plan)
    seen = _spy(monkeypatch, "_organize_assign")
    auto.run_auto(today=TODAY)
    env.reload_pages()
    inference = next(t for t in seen[0]["topics"] if t["slug"] == "inference")
    assert inference["title"] == "大模型推理"  # 清单用已有主题本身，不被划分改名
    assert [t["slug"] for t in seen[0]["topics"]].count("inference") == 1
    assert env.pages["inference"].title == "大模型推理"
    assert "[[inference]]" in env.pages["kv-cache"].meta["topics"]  # 已有归属不动


def test_plan_without_existing_topic_still_lists_it(env, monkeypatch):
    monkeypatch.setattr(fake, "_organize_plan", lambda payload: {"summary": "", "topics": [
        PLAN["topics"][1]]})
    seen = _spy(monkeypatch, "_organize_assign")
    auto.run_auto(today=TODAY)
    assert {t["slug"] for t in seen[0]["topics"]} == {"inference", "serving"}


def test_assign_input_is_split_when_over_budget(env):
    wiki = organize.load_wiki()
    conn = __import__("secondbrain.db", fromlist=["connect"]).connect()
    try:
        payload = organize.organize_payload(wiki, conn)
    finally:
        conn.close()
    pages = [entry["slug"] for entry in payload["pages"]]
    whole = organize._assign_stage_messages(wiki, payload, payload["topics"], pages)
    single = max(len(organize._assign_stage_messages(wiki, payload, payload["topics"], [p])[1][
        "content"]) for p in pages)
    fs = config.pipeline_settings(config.load_settings())
    fs.wiki.organize_max_chars = single
    assert len(whole[1]["content"]) > single
    proposal = {"skipped": []}
    chunks = organize._assign_chunks(wiki, payload, payload["topics"], pages, fs, proposal)
    assert [slug for group, _ in chunks for slug in group] == pages and len(chunks) > 1
    assert proposal["assign_batches"] == [len(chunks)] and proposal["skipped"] == []
    fs.wiki.organize_max_chars = 10  # 单页也放不下：记入未完成，不截断
    proposal = {"skipped": []}
    assert organize._assign_chunks(wiki, payload, payload["topics"], pages, fs, proposal) == []
    assert len(proposal["skipped"]) == len(pages)


def test_batch_auto_new_topics_listed_once_then_assigned(env, monkeypatch):
    auto.run_auto(today=TODAY)
    for slug, title in (("raft", "Raft"), ("paxos", "Paxos")):
        env.save_page(Page(slug, new_meta(title, "concept", TODAY),
                           f"# {title}\n\n{title} 是共识算法。\n"))
    env.reload_pages()
    new = {"summary": "", "topics": [{"slug": "consensus", "title": "共识", "summary": "共识算法",
                                      "members": ["raft", "paxos"]}]}
    monkeypatch.setattr(fake, "_organize_plan", lambda payload: new)
    plans = _spy(monkeypatch, "_organize_plan")
    assigned = _spy(monkeypatch, "_organize_assign")
    record = auto.run_auto(batch=True, today=TODAY)
    new_topic_lists = [p for p in assigned if [t["slug"] for t in p["topics"]] == ["consensus"]]
    assert len(new_topic_lists) == 3 and new_topic_lists[0]["topics"][0]["members"] == []
    assert len([p for p in plans if "unassigned" in p]) == 1  # 新主题建议只调用一次
    assert record["created_topics"] == ["consensus"]
