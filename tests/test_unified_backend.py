"""第十四块：所有 LLM 路径统一后端（ADR 0038）、sb run 失败提醒与调用数上限。

全部离线：ChatGPT 账号目录与调用都被替换（不读凭据、不发请求）；按 API key 计费的后端一旦被构造
就让测试失败，以此确认选了套餐时没有任何路径切回 DeepSeek。
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from secondbrain import config, db, ops, run_alert
from secondbrain.cli import app
from secondbrain.llm import chatgpt, chatgpt_auth
from secondbrain.llm.base import LLMError, Usage
from secondbrain.llm.fake import FakeBackend
from secondbrain.llm.schemas import L1Response
from secondbrain.pipeline.run import RunReport
from secondbrain.web.app import create_app
from secondbrain.wiki.store import Page, new_meta, open_wiki

runner = CliRunner()
SRC = Path(__file__).resolve().parents[1] / "src" / "secondbrain"
PROFILE = {
    "id": "acct",
    "email": "sample@example.invalid",
    "active": True,
    "connected": True,
    "model": "model-a",
    "models": [{"id": "model-a", "label": "A"}],
}


def write_settings(text: str) -> None:
    (config.config_dir() / "settings.yaml").write_text(text, encoding="utf-8")


def use_plan(monkeypatch, settings: str = "llm:\n  backend: chatgpt\n") -> dict:
    """设置选了 ChatGPT 套餐；账号目录与调用由替身提供（复用 fake 的确定性输出）。
    按 API key 计费的后端被禁止构造。返回调用记录与账号资料。"""
    monkeypatch.delenv("SB_LLM_BACKEND", raising=False)
    write_settings(settings)
    (config.config_dir() / "sources.yaml").write_text(  # run_once 需要至少一个启用的信源
        "sources:\n  - id: plan-home\n    type: rss\n    url: https://plan.example/feed\n",
        encoding="utf-8",
    )
    profile = dict(PROFILE)
    monkeypatch.setattr(chatgpt_auth.Accounts, "selection", lambda self: ("acct", profile["model"]))
    monkeypatch.setattr(chatgpt_auth.Accounts, "profiles", lambda self: [profile])
    calls: list[tuple[str, str]] = []

    def complete_json(self, messages, schema, tier):
        calls.append((schema.__name__, tier))
        result, _ = FakeBackend().complete_json(messages, schema, tier)
        return result, Usage(self.model, 100, 0, 100, 20)

    monkeypatch.setattr(chatgpt.ChatGPTBackend, "complete_json", complete_json)
    monkeypatch.setattr(
        chatgpt.ChatGPTBackend,
        "ping",
        lambda self: calls.append(("PING", "cheap")) or Usage(self.model),
    )

    def forbidden(*args, **kwargs):
        raise AssertionError("选了 ChatGPT 套餐时不应构造其他后端")

    monkeypatch.setattr(ops, "make_backend", forbidden)
    return {"calls": calls, "profile": profile}


@pytest.fixture
def plan(monkeypatch):
    return use_plan(monkeypatch)


def material(text: str = "KV cache and continuous batching notes. " * 30) -> int:
    return ops.add_manual([], lambda _: None, text=text, title="Plan material")["results"][0][
        "item_id"
    ]


def llm_rows() -> list[tuple]:
    conn = db.connect()
    try:
        return [tuple(row) for row in conn.execute("SELECT backend, stage FROM llm_calls")]
    finally:
        conn.close()


# ---------- 单一来源 ----------


def test_only_ops_constructs_backends():
    """清点：所有 LLM 调用点都经 ops.select_backend / llm_destination 取后端。"""
    offenders = []
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        relative = path.relative_to(SRC).as_posix()
        if re.search(r"\bmake_backend\(", text) and relative not in {"ops.py", "llm/base.py"}:
            offenders.append(relative)
        if "ChatGPTBackend(" in text and relative not in {"ops.py", "web/app.py"}:
            offenders.append(relative)
    assert offenders == []


def test_legacy_wiki_backend_is_an_alias_and_conflicts_are_reported(monkeypatch):
    monkeypatch.delenv("SB_LLM_BACKEND", raising=False)
    write_settings("wiki_backend: chatgpt\n")
    assert config.llm_backend(config.load_settings()) == "chatgpt"
    write_settings("wiki_backend: chatgpt\nllm:\n  backend: chatgpt\n")
    assert config.llm_backend(config.load_settings()) == "chatgpt"
    write_settings("wiki_backend: chatgpt\nllm:\n  backend: deepseek\n")
    with pytest.raises(config.ConfigError, match="只保留其一"):
        config.load_settings()
    write_settings("")
    assert config.llm_backend(config.load_settings()) == "deepseek"


def test_env_override_still_wins(monkeypatch):
    write_settings("llm:\n  backend: chatgpt\n")
    monkeypatch.setenv("SB_LLM_BACKEND", "fake")
    settings = config.load_settings()
    assert config.llm_backend(settings) == "fake"
    assert config.configured_llm_backend(settings) == "chatgpt"
    name, backend, _ = ops.select_backend(settings, config.pipeline_settings(settings))
    assert name == "fake" and isinstance(backend, FakeBackend)


def test_make_backend_refuses_plan_without_account():
    from secondbrain.llm.base import make_backend

    with pytest.raises(LLMError, match="select_backend"):
        make_backend("chatgpt", config.pipeline_settings({}).llm)


# ---------- 每个调用点在套餐设置下都走 ChatGPT ----------


def test_daily_run_uses_plan_backend_with_call_limit(plan, monkeypatch):
    seen = {}

    def pipeline(conn, fs, backend, profile, **kwargs):
        seen.update(backend=backend, models=dict(fs.llm.models), pricing=fs.pricing)
        return RunReport()

    monkeypatch.setattr(ops, "run_pipeline", pipeline)
    ops.run_once(lambda _: None, no_fetch=True)
    backend = seen["backend"]
    assert isinstance(backend, ops.CallLimit) and backend.backend.name == "chatgpt"
    assert backend.limit == 200 and seen["models"] == {"cheap": "model-a", "strong": "model-a"}
    assert seen["pricing"] == {}


def test_material_ingest_without_wiki_flag_uses_plan(plan):
    """sb add --ingest、论文导入、登记已读后的整理都经 ingest_items 的默认路径。"""
    item_id = material()
    summary = ops.ingest_items([item_id], lambda _: None, publish=True)
    assert summary.failures == 0 and summary.billing == "plan"
    assert plan["calls"] and {backend for backend, _ in llm_rows()} == {"chatgpt"}


def test_cli_add_ingest_uses_plan(plan, tmp_path):
    note = tmp_path / "note.md"
    note.write_text("Speculative decoding notes. " * 30, encoding="utf-8")
    result = runner.invoke(
        app, ["add", "--title", "CLI plan", "--text-file", str(note), "--ingest"]
    )
    assert result.exit_code == 0, result.output
    assert plan["calls"] and {backend for backend, _ in llm_rows()} == {"chatgpt"}


def test_summary_prereq_and_ping_use_plan(plan):
    item_id = material()
    outcome = ops.deep_summary(item_id, lambda _: None)
    assert outcome.data and outcome.cost == 0
    ops.prerequisites(item_id, lambda _: None)
    assert ops.ping()["backend"] == "chatgpt" and ops.ping()["ok"]
    assert ("PING", "cheap") in plan["calls"]
    assert {backend for backend, _ in llm_rows()} == {"chatgpt"}


def test_cli_deep_lint_and_profile_update_use_plan(plan):
    item_id = material()
    result = runner.invoke(app, ["deep", str(item_id), "--force"])
    assert result.exit_code == 0, result.output
    wiki = open_wiki(config.wiki_dir(), config.raw_dir())
    wiki.save_page(
        Page(
            "kv",
            new_meta("KV cache", "concept", datetime.now().date()),
            "# KV cache\n\nKV cache 正文。\n",
        )
    )
    linted = runner.invoke(app, ["wiki", "lint", "--llm"])
    assert "LLM 检查失败" not in linted.output, linted.output
    conn = db.connect()
    db.add_feedback(conn, item_id, "gained", None, datetime.now(UTC))
    conn.commit()
    conn.close()
    before = len(plan["calls"])
    profile = runner.invoke(app, ["profile", "update", "--dry-run"])
    assert profile.exit_code == 0, profile.output
    assert "LLM 后端：chatgpt" in profile.output and len(plan["calls"]) > before
    assert {name for name, _ in plan["calls"]} >= {"L2Response", "LintFindings", "ProfileProposal"}


def test_rewrite_uses_plan(plan):
    from secondbrain.wiki import rewrite

    wiki = open_wiki(config.wiki_dir(), config.raw_dir())
    wiki.save_page(
        Page(
            "kv",
            new_meta("KV cache", "concept", datetime.now().date()),
            "# KV cache\n\nKV cache 保存键值。\n",
        )
    )
    session = rewrite.start_session("kv", "补充分页管理")
    assert session["status"] == "draft", session["errors"]
    assert ("RewriteDraft", "strong") in plan["calls"]


# ---------- 失败不降级，记入提醒 ----------


def _pipeline_calling(times: int):
    """替身流水线：像 L1 那样调用 times 次，LLMError 记入 report.errors（与真实流水线一致）。"""

    messages = [{"role": "system", "content": ""}, {"role": "user", "content": '{"items": []}'}]

    def pipeline(conn, fs, backend, profile, **kwargs):
        report = RunReport(l1_selected=times)
        for _ in range(times):
            try:
                backend.complete_json(messages, L1Response, "cheap")
                report.l1_assessed += 1
            except LLMError as exc:
                report.l1_failed += 1
                report.errors.append(f"L1：{exc}")
        return report

    return pipeline


def test_quota_failure_is_recorded_without_fallback(plan, monkeypatch):
    def quota(self, messages, schema, tier):
        raise LLMError("ChatGPT 套餐额度暂不可用，请查看 ChatGPT 用量")

    monkeypatch.setattr(chatgpt.ChatGPTBackend, "complete_json", quota)
    monkeypatch.setattr(ops, "run_pipeline", _pipeline_calling(2))
    report = ops.run_once(lambda _: None, no_fetch=True)
    assert report.l1_failed == 2
    alert = run_alert.load()
    assert alert["category"] == "quota" and alert["stage"] == "L1 粗筛"
    assert alert["unfinished"] == ["L1 粗筛 2/2 条"] and alert["backend"] == "chatgpt"
    assert alert["scheduled"] is False


def test_account_failure_at_start_is_recorded(plan, monkeypatch):
    plan["profile"]["connected"] = False
    with pytest.raises(ops.OpsError, match="未连接或凭据缺失"):
        ops.run_once(lambda _: None, no_fetch=True)
    alert = run_alert.load()
    assert alert["category"] == "account" and alert["stage"] == "启动"
    assert alert["unfinished"] == ops.RUN_STAGES


def test_call_limit_stops_and_is_recorded(plan, monkeypatch):
    write_settings("llm:\n  backend: chatgpt\nrun:\n  plan_max_calls: 1\n")
    monkeypatch.setattr(ops, "run_pipeline", _pipeline_calling(3))
    report = ops.run_once(lambda _: None, no_fetch=True)
    assert len(plan["calls"]) == 1 and report.l1_failed == 2
    assert any("plan_max_calls=1" in error for error in report.errors)
    alert = run_alert.load()
    assert alert["category"] == "limit" and "L1 粗筛 2/3 条" in alert["unfinished"]


def test_other_llm_error_scheduled_and_cleared_on_success(plan, monkeypatch):
    monkeypatch.setenv("SB_SCHEDULED_RUN", "1")

    def broken(self, messages, schema, tier):
        raise LLMError("ChatGPT 连接中断，请稍后重试")

    monkeypatch.setattr(chatgpt.ChatGPTBackend, "complete_json", broken)
    monkeypatch.setattr(ops, "run_pipeline", _pipeline_calling(1))
    ops.run_once(lambda _: None, no_fetch=True)
    alert = run_alert.load()
    assert alert["category"] == "llm" and alert["scheduled"] is True
    monkeypatch.setattr(ops, "run_pipeline", lambda *a, **k: RunReport())
    ops.run_once(lambda _: None, no_fetch=True)
    assert run_alert.load() is None  # 重跑成功后提醒消失


def test_deepseek_failures_are_recorded_the_same_way(monkeypatch):
    monkeypatch.setenv("SB_LLM_BACKEND", "deepseek")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("SB_ENV_FILE", str(config.data_dir() / "missing.env"))
    with pytest.raises(ops.OpsError):
        ops.run_once(lambda _: None, no_fetch=True)
    alert = run_alert.load()
    assert alert["backend"] == "deepseek" and alert["stage"] == "启动"


def test_classify_known_messages():
    assert run_alert.classify("ChatGPT 套餐额度暂不可用，请查看 ChatGPT 用量") == "quota"
    assert run_alert.classify("ChatGPT 账号未连接或凭据缺失：请在本机 Web 设置中连接") == "account"
    assert run_alert.classify("请在设置中连接或重新选择 ChatGPT 账号") == "account"
    assert run_alert.classify("ChatGPT 账号或模型已变更，请重新确认") == "account"
    assert run_alert.classify("调用数达到上限 run.plan_max_calls=1，未发起本次调用") == "limit"
    assert run_alert.classify("L2 预估费用 $1 超过上限 run.max_cost_usd=$0.5") == "limit"
    assert run_alert.classify("ChatGPT 返回的 JSON 不符合知识整理结构") == "llm"


# ---------- Web 提醒条 ----------


def test_web_alert_bar_rerun_and_dismiss(monkeypatch):
    monkeypatch.setenv("SB_LLM_BACKEND", "fake")
    client = TestClient(create_app())
    assert "推荐运行未完成" not in client.get("/later").text
    run_alert.record(
        category="quota",
        reason="ChatGPT 套餐额度暂不可用",
        stage="L1 粗筛",
        unfinished=["L1 粗筛 3/3 条"],
        backend="chatgpt",
        scheduled=True,
    )
    page = client.get("/later").text
    assert "定时任务未完成" in page and "额度刷新后可手动重跑" in page
    assert 'action="/run-alert/rerun"' in page and 'action="/run-alert/dismiss"' in page
    started = []
    monkeypatch.setattr(
        client.app.state.tasks, "start", lambda kind, title, fn: started.append(kind)
    )
    response = client.post("/run-alert/rerun", follow_redirects=False)
    assert response.status_code == 303 and started == ["run"]
    with ops.run_lock():  # 已有运行持有 run_lock：不重复启动
        assert client.post("/run-alert/rerun").status_code == 409
    response = client.post(
        "/run-alert/dismiss", headers={"referer": "http://testserver/wiki"}, follow_redirects=False
    )
    assert response.status_code == 303 and response.headers["location"] == "/wiki"
    assert run_alert.load() is None and "推荐运行未完成" not in client.get("/later").text


def test_web_plan_llm_entry_points_are_local_only(plan):
    remote = TestClient(create_app(extra_hosts=("0.0.0.0",)), base_url="http://127.0.0.1")
    assert remote.post("/tasks/run").status_code == 403
    assert remote.post("/run-alert/rerun").status_code == 403
    assert remote.post("/summary/1").status_code == 403
    local = TestClient(create_app(), base_url="http://127.0.0.1", client=("127.0.0.1", 1))
    assert local.post("/run-alert/dismiss").status_code in (200, 303)


def test_deepseek_selection_is_unchanged(monkeypatch):
    """未选套餐：仍由 make_backend 按 llm.backend 构造（DeepSeek 计价、不包 CallLimit）。"""
    monkeypatch.delenv("SB_LLM_BACKEND", raising=False)
    built = []
    monkeypatch.setattr(
        ops, "make_backend", lambda name, llm, key=None: built.append(name) or FakeBackend()
    )
    settings = config.load_settings()
    name, backend, fs = ops.select_backend(settings, config.pipeline_settings(settings))
    assert name == "deepseek" and built == ["deepseek"] and fs.pricing
    assert not isinstance(backend, ops.CallLimit)
