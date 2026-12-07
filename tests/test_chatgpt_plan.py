"""Offline checks for registration, account isolation and the wiki provider."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from secondbrain import config, db, ops
from secondbrain.llm import chatgpt, chatgpt_auth
from secondbrain.llm.base import LLMError, Usage
from secondbrain.llm.schemas import SearchTerms, WikiPlan
from secondbrain.web.app import create_app


@pytest.fixture
def authorized(monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True) | {"kid": "test"}
    requests = []

    def send(method, url, **kwargs):
        requests.append((method, url))
        if url.endswith("openid-configuration"):
            return {"jwks_uri": f"{chatgpt_auth.ISSUER}/keys",
                    "revocation_endpoint": f"{chatgpt_auth.ISSUER}/revoke"}
        if url.endswith("/keys"):
            return {"keys": [jwk]}
        if url.endswith("/revoke"):
            assert kwargs["data"]["token"] == "rotated"
            return {}
        if url.endswith("/models"):
            assert kwargs["headers"]["Authorization"] == "Bearer refreshed"
            return {"models": [{"slug": "gpt-test", "display_name": "Test", "visibility": "list"},
                               {"slug": "hidden", "visibility": "hidden"}]}
        form = kwargs["data"]
        assert form["resource"] == chatgpt_auth.RESOURCE
        if form["grant_type"] == "refresh_token":
            return {"access_token": "refreshed", "refresh_token": "rotated", "expires_in": 1000}
        identity = jwt.encode({
            "iss": chatgpt_auth.ISSUER, "aud": "oaiapp_demo", "sub": "test-subject",
            "email": "sample@example.invalid", "exp": int(time.time()) + 120, "nonce": "nonce",
        }, key, algorithm="RS256", headers={"kid": "test"})
        return {
            "id_token": identity, "access_token": "initial", "refresh_token": "original",
            "scope": chatgpt_auth.PLAN_SCOPE, "expires_in": 30,
        }

    monkeypatch.setattr(chatgpt_auth, "_request", send)
    return requests


def test_verified_registration_refresh_and_scope(authorized):
    accounts = chatgpt_auth.Accounts()
    accounts.registration("")
    attempt = {"client_id": "", "nonce": "nonce", "verifier": "example", "redirect_uri": "uri"}
    query = {"client_id": ["oaiapp_demo"], "code": ["one-time-code"]}
    with pytest.raises(LLMError, match="身份验证失败"):
        accounts.finish(attempt | {"nonce": "wrong"}, query)
    assert not accounts.profiles()
    with pytest.raises(LLMError, match="客户端注册无效"):
        accounts.finish(attempt | {"client_id": "oaiapp_different"}, query)
    accounts.finish(attempt, query)
    assert accounts.active() == ""  # Connecting is separate from choosing.
    assert accounts.path.stat().st_mode & 0o777 == 0o600
    accounts.select("oaiapp_demo")
    accounts.refresh_models()
    assert accounts.profiles()[0]["models"] == [{"id": "gpt-test", "label": "Test"}]
    accounts.select_model("gpt-test")
    assert accounts.selection() == ("oaiapp_demo", "gpt-test")
    assert accounts.disconnect("oaiapp_demo")
    assert "refresh_token" not in accounts.path.read_text()
    assert accounts.selection() == ("", "")
    with pytest.raises(LLMError, match="未取得"):
        chatgpt_auth._credentials({"access_token": "test", "scope": "openid", "expires_in": 120})


def test_login_url_starts_local_pkce_attempt(monkeypatch):
    class Server:
        def __init__(self, address, handler):
            assert address == ("127.0.0.1", 0)
            self.server_port = 49152

    monkeypatch.setattr(chatgpt_auth, "HTTPServer", Server)
    monkeypatch.setattr(chatgpt_auth, "Thread", lambda **kw: SimpleNamespace(start=lambda: None))
    login = chatgpt_auth.Login()
    url = urlsplit(login.begin(chatgpt_auth.Accounts(), "", 8765))
    query = parse_qs(url.query)
    assert url.hostname == "auth.openai.com"
    assert query["client_id"] == ["dynamic_agent_client"]
    assert query["redirect_uri"] == ["http://127.0.0.1:49152/auth/callback"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["state"] != query["nonce"] and len(query["code_challenge"][0]) == 43
    with pytest.raises(LLMError, match="已有"):
        login.begin(chatgpt_auth.Accounts(), "", 8765)


def test_local_settings_and_explicit_provider(authorized, monkeypatch):
    monkeypatch.setenv("SB_LLM_BACKEND", "fake")
    accounts = chatgpt_auth.Accounts()
    accounts.finish(
        {"client_id": "", "nonce": "nonce", "verifier": "example", "redirect_uri": "uri"},
        {"client_id": ["oaiapp_demo"], "code": ["one-time-code"]},
    )
    client = TestClient(create_app(), base_url="http://127.0.0.1", client=("127.0.0.1", 12345))
    assert "Continue with ChatGPT" in client.get("/ops").text
    assert client.post("/ops/chatgpt/select", data={"account": "oaiapp_demo"}).status_code == 200
    assert client.post("/ops/chatgpt/models").status_code == 200
    assert client.post("/ops/chatgpt/use", data={"model": "hidden"}).status_code == 409
    assert client.post("/ops/chatgpt/use", data={"model": "gpt-test"}).status_code == 200
    settings, fs, _ = ops._settings()
    # 唯一开关是 llm.backend（ADR 0038）；环境变量 SB_LLM_BACKEND 仍然覆盖它
    assert config.user_settings()["llm"]["backend"] == "chatgpt"
    assert "wiki_backend" not in config.user_settings()
    assert config.llm_backend(settings) == "fake"
    assert ops.llm_destination(settings, fs)[0] == "fake"
    monkeypatch.delenv("SB_LLM_BACKEND")
    backend, wiki, account = ops.llm_destination(settings, fs)
    assert backend == "chatgpt" and account == "oaiapp_demo"
    assert wiki.llm.models["strong"] == "gpt-test" and not wiki.pricing
    assert "使用 ChatGPT 套餐" in client.get("/").text
    with pytest.raises(ops.OpsError, match="账号已变更"):
        ops.ingest_items([], print, expected_backend="chatgpt", expected_account="other")
    monkeypatch.setattr(chatgpt.ChatGPTBackend, "complete_json", lambda _, __, schema, ___: (
        SearchTerms() if schema is SearchTerms else WikiPlan(summary="A compiled summary."),
        Usage("gpt-test", 25, 0, 25, 3),
    ))
    item = ops.add_manual([], print, text="A source for verified plan usage.",
                          title="Test material")["results"][0]["item_id"]
    result = ops.ingest_items([item], print, include_notes=False, publish=True,
                              expected_backend="chatgpt", expected_account=account)
    assert result.failures == 0 and result.created == [f"material-{item}"]
    conn = db.connect()
    try:
        call = conn.execute("SELECT backend, model, cost_usd FROM llm_calls").fetchone()
        assert tuple(call) == ("chatgpt", "gpt-test", 0.0)
        assert db.item_detail(conn, item)["read_at"] is None
    finally:
        conn.close()
    remote = TestClient(create_app(extra_hosts=("0.0.0.0",)), base_url="http://127.0.0.1")
    assert remote.post("/ops/chatgpt/connect").status_code == 403
    assert client.post("/ops/chatgpt/default").status_code == 200
    assert "wiki_backend" not in config.user_settings()
    assert config.configured_llm_backend(config.load_settings()) == "deepseek"


def test_stream_requires_completion_and_preserves_json_validation(monkeypatch):
    class Stream:
        def __init__(self, events):
            self.events = events

        def __enter__(self):
            return iter(self.events)

        def __exit__(self, *_args):
            pass

    requests = []
    events = []

    class Client:
        def __init__(self, **kwargs):
            assert kwargs["base_url"] == chatgpt_auth.RESOURCE
            self.responses = SimpleNamespace(create=self.create)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def create(self, **kwargs):
            requests.append(kwargs)
            return Stream(events)

    monkeypatch.setattr(chatgpt.openai, "OpenAI", Client)
    monkeypatch.setattr(chatgpt.Accounts, "selection", lambda self: ("local", "gpt-test"))
    monkeypatch.setattr(chatgpt.Accounts, "access", lambda *args: "mock")
    backend = chatgpt.ChatGPTBackend(config.pipeline_settings({}).llm, "local", "gpt-test")
    with pytest.raises(LLMError, match="中断"):
        backend.ping()
    response = SimpleNamespace(output_text=json.dumps({"summary": "A result"}), usage=None)
    events.append(SimpleNamespace(type="response.completed", response=response))
    plan, usage = backend.complete_json([{"role": "system", "content": "Instructions"}],
                                        WikiPlan, "strong")
    assert plan.summary == "A result" and usage.model == "gpt-test"
    payload = requests[-1]
    assert payload["stream"] is True and payload["store"] is False
    assert payload["input"][0]["role"] == "developer"
    assert "max_output_tokens" not in payload
    events[:] = [SimpleNamespace(type="response.failed", response=SimpleNamespace(
        error=SimpleNamespace(code="subscription_sharing_usage_limit_exceeded")
    ))]
    with pytest.raises(LLMError, match="套餐额度"):
        backend.ping()
