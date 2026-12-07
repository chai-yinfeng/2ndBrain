"""第十一块：ChatGPT 套餐接入关联整理、CLI 材料整理与知识同步（ADR 0036）。

全部离线：账号目录与模型调用都被替换，不发起任何真实请求，不读写凭据文件。
"""

import json

import pytest
from fastapi.testclient import TestClient
from test_organize import env as env  # noqa: F401
from test_organize import material, runner

from secondbrain import config, db, ops
from secondbrain.cli import app
from secondbrain.llm import chatgpt, chatgpt_auth
from secondbrain.llm.base import LLMError, Usage
from secondbrain.llm.fake import FakeBackend
from secondbrain.web.app import create_app
from secondbrain.wiki import organize

PROFILE = {"id": "acct", "email": "sample@example.invalid", "active": True,
           "connected": True, "model": "model-a",
           "models": [{"id": "model-a", "label": "A"}, {"id": "model-b", "label": "B"}]}


def write_settings(text: str) -> None:
    (config.config_dir() / "settings.yaml").write_text(text, encoding="utf-8")


@pytest.fixture
def plan(monkeypatch):
    """设置选了 ChatGPT 套餐（旧键 wiki_backend，作为 llm.backend 的兼容别名读取，ADR 0038）；
    账号目录与调用由测试替身提供。环境变量 SB_LLM_BACKEND 会覆盖设置，这里去掉。
    返回 ChatGPT 调用记录。"""
    monkeypatch.delenv("SB_LLM_BACKEND", raising=False)
    write_settings("wiki_backend: chatgpt\n")
    profile = dict(PROFILE)
    monkeypatch.setattr(chatgpt_auth.Accounts, "selection",
                        lambda self: ("acct", profile["model"]))
    monkeypatch.setattr(chatgpt_auth.Accounts, "profiles", lambda self: [profile])
    calls = []

    def complete_json(self, messages, schema, tier):
        calls.append((self.model, schema.__name__, tier))
        result, _ = FakeBackend().complete_json(messages, schema, tier)
        return result, Usage(self.model, 100, 0, 100, 20)

    monkeypatch.setattr(chatgpt.ChatGPTBackend, "complete_json", complete_json)
    return {"calls": calls, "profile": profile}


def direct_fake(monkeypatch):
    """记录绕过 ChatGPT、直接走 fake（即 DeepSeek 位置）的调用。"""
    direct = []
    original = FakeBackend.complete_json

    def recording(self, messages, schema, tier):
        direct.append(schema.__name__)
        return original(self, messages, schema, tier)

    monkeypatch.setattr(FakeBackend, "complete_json", recording)
    return direct


# ---------- 关联整理 ----------


def test_organize_uses_plan_backend_for_every_stage_and_records_it(env, plan, monkeypatch):
    direct = direct_fake(monkeypatch)
    proposal = organize.preview()
    assert proposal["backend"] == "chatgpt" and proposal["model"] == "model-a"
    assert proposal["billing"] == "plan" and proposal["cost"] == 0
    assert plan["calls"] and {model for model, _, _ in plan["calls"]} == {"model-a"}
    assert len(direct) == len(plan["calls"])  # 每次调用都经由 ChatGPT 后端
    assert proposal["calls"] == len(plan["calls"])
    assert proposal["prompt_tokens"] == 100 * proposal["calls"]
    assert all("prompt_tokens" in stage for stage in proposal["stages"])
    conn = db.connect()
    try:
        rows = conn.execute("SELECT backend, model, cost_usd FROM llm_calls").fetchall()
    finally:
        conn.close()
    assert {(row[0], row[1]) for row in rows} == {("chatgpt", "model-a")}
    assert all(row[2] == 0 for row in rows)
    info = organize.estimate()
    assert info["billing"] == "plan" and info["backend"] == "chatgpt"


def test_model_override_from_catalog_only(env, plan):
    proposal = organize.preview(model="model-b")
    assert proposal["model"] == "model-b"
    assert {model for model, _, _ in plan["calls"]} == {"model-b"}
    with pytest.raises(organize.OrganizeError, match="不在当前 ChatGPT 账号的模型目录中"):
        organize.preview(model="model-x")


def test_model_override_rejected_without_plan_backend(env):
    with pytest.raises(organize.OrganizeError, match="只用于 ChatGPT"):
        organize.preview(model="model-a")


def test_plan_failure_is_reported_without_fallback(env, plan, monkeypatch):
    direct = direct_fake(monkeypatch)

    def quota(self, messages, schema, tier):
        raise LLMError("ChatGPT 套餐额度暂不可用，请查看 ChatGPT 用量")

    monkeypatch.setattr(chatgpt.ChatGPTBackend, "complete_json", quota)
    with pytest.raises(organize.OrganizeError, match="ChatGPT 套餐额度暂不可用"):
        organize.preview()
    assert direct == []  # 没有切换到其他后端
    assert organize.list_proposals() == []


def test_missing_credentials_are_reported(env, plan):
    plan["profile"]["connected"] = False
    with pytest.raises(organize.OrganizeError, match="未连接或凭据缺失"):
        organize.preview()
    result = runner.invoke(app, ["wiki", "organize", "--yes"])
    assert result.exit_code != 0 and "未连接或凭据缺失" in result.output


def test_plan_call_cap_replaces_cost_cap(env, plan):
    write_settings("wiki_backend: chatgpt\nwiki:\n  plan_max_calls: 1\n")
    proposal = organize.preview()
    assert proposal["calls"] == 1
    assert any("plan_max_calls=1" in entry["reason"] for entry in proposal["skipped"])


def test_backend_guard_allows_catalog_override_only(plan, monkeypatch):
    monkeypatch.setattr(chatgpt_auth.Accounts, "access",
                        lambda self, account: (_ for _ in ()).throw(RuntimeError("no network")))
    plain = chatgpt.ChatGPTBackend(config.pipeline_settings({}).llm, "acct", "model-b")
    with pytest.raises(LLMError, match="已变更"):
        plain._respond([])
    pinned = chatgpt.ChatGPTBackend(config.pipeline_settings({}).llm, "acct", "model-b",
                                    override=True)
    with pytest.raises(RuntimeError, match="no network"):  # 通过核对，到取凭据为止
        pinned._respond([])
    other = chatgpt.ChatGPTBackend(config.pipeline_settings({}).llm, "acct", "model-x",
                                   override=True)
    with pytest.raises(LLMError, match="已变更"):
        other._respond([])
    stranger = chatgpt.ChatGPTBackend(config.pipeline_settings({}).llm, "other", "model-a",
                                      override=True)
    with pytest.raises(LLMError, match="已变更"):
        stranger._respond([])


# ---------- CLI 材料整理、知识同步、sb run ----------


def test_cli_ingest_uses_plan_backend_for_all_wiki_calls(env, plan, monkeypatch):
    direct = direct_fake(monkeypatch)
    conn = db.connect()
    item_id = material(conn, "Plan material", "KV cache and batching notes " * 20)
    conn.close()
    result = runner.invoke(app, ["wiki", "ingest", str(item_id), "--model", "model-b"])
    assert result.exit_code == 0, result.output
    assert "套餐内" in result.output and "$" not in result.output.split("合计")[-1]
    assert plan["calls"] and {model for model, _, _ in plan["calls"]} == {"model-b"}
    # 检索词等 cheap 调用也走同一后端
    assert {tier for _, _, tier in plan["calls"]} >= {"cheap", "strong"}
    assert len(direct) == len(plan["calls"])
    bad = runner.invoke(app, ["wiki", "ingest", str(item_id), "--force", "--model", "nope"])
    assert bad.exit_code != 0 and "模型目录" in bad.output


def test_sync_ingestion_follows_wiki_backend(env, plan, monkeypatch):
    from secondbrain.wiki import sync

    direct = direct_fake(monkeypatch)
    conn = db.connect()
    item_id = material(conn, "Sync plan material", "Speculative decoding notes " * 20)
    conn.execute("UPDATE items SET reading_state = 'read' WHERE id = ?", (item_id,))
    conn.commit()
    conn.close()
    result = sync.apply_sync(sync.preview_sync()["token"], lambda _: None, model="model-b")
    assert result["failures"] == 0, result["errors"]
    assert f"material-{item_id}" in result["created"]
    assert result["cost_text"].startswith("套餐内")
    assert plan["calls"] and {model for model, _, _ in plan["calls"]} == {"model-b"}
    assert len(direct) == len(plan["calls"])


def test_sync_plan_failure_does_not_fall_back(env, plan, monkeypatch):
    from secondbrain.wiki import sync

    direct = direct_fake(monkeypatch)
    plan["profile"]["connected"] = False
    conn = db.connect()
    item_id = material(conn, "Sync offline material", "Quantization notes " * 20)
    conn.execute("UPDATE items SET reading_state = 'read' WHERE id = ?", (item_id,))
    conn.commit()
    conn.close()
    try:
        result = sync.apply_sync(sync.preview_sync()["token"], lambda _: None)
    except ops.OpsError as error:
        assert "未连接或凭据缺失" in str(error)
    else:
        assert result["failures"] >= 1
        assert any("未连接或凭据缺失" in str(error) for error in result["errors"])
    assert direct == []


def test_daily_run_uses_the_same_plan_backend(env, plan, monkeypatch):
    """ADR 0038 取代 ADR 0036 中“sb run 留在 DeepSeek”：选了套餐时每日运行也走套餐。"""
    settings, fs, _ = ops._settings()
    name, backend, adjusted = ops.select_backend(settings, fs)
    assert name == "chatgpt" and backend.name == "chatgpt" and backend.model == "model-a"
    assert adjusted.llm.models == {"cheap": "model-a", "strong": "model-a"}


# ---------- 导出与对照 ----------


def test_export_and_compare_proposals(env, plan, tmp_path):
    first = organize.preview(model="model-a")
    second = organize.preview(model="model-b")
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    for proposal, path in ((first, a), (second, b)):
        result = runner.invoke(app, ["wiki", "organize", "--show", proposal["id"],
                                     "--json", str(path)])
        assert result.exit_code == 0, result.output
    data = json.loads(a.read_text(encoding="utf-8"))
    assert data["summary"]["backend"] == "chatgpt" and data["summary"]["model"] == "model-a"
    assert data["summary"]["billing"] == "plan" and data["summary"]["calls"] >= 1
    assert data["metrics"]["expected"]["topics"] >= data["metrics"]["current"]["topics"]
    assert "support" in data and data["stages"] and data["proposal"]["id"] == first["id"]
    out = tmp_path / "compare.json"
    compared = runner.invoke(app, ["wiki", "organize", "--compare", str(a), "--compare", str(b),
                                   "--json", str(out)])
    assert compared.exit_code == 0, compared.output
    assert "model-a" in compared.output and "model-b" in compared.output
    assert "Jaccard" in compared.output and "套餐内" in compared.output
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["co_members"]["pairwise"][0]["jaccard"] == 1.0  # fake 输出确定
    preview_export = tmp_path / "new.json"
    created = runner.invoke(app, ["wiki", "organize", "--yes", "--model", "model-b",
                                  "--json", str(preview_export)])
    assert created.exit_code == 0, created.output
    assert json.loads(preview_export.read_text(encoding="utf-8"))["summary"]["model"] == "model-b"


def test_web_plan_organize_is_local_only(env, plan):
    remote = TestClient(create_app())
    assert remote.post("/wiki/organize/preview").status_code == 403
    assert organize.list_proposals() == []
    assert remote.post("/wiki/sync", data={"token": "t"}).status_code == 403
    page = remote.get("/wiki/organize").text
    assert "ChatGPT 套餐内" in page
