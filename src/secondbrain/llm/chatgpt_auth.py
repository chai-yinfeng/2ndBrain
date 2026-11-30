"""Local Sign in with ChatGPT registration and protected account storage."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import time
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Lock, Thread
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt

from secondbrain import config
from secondbrain.llm.base import LLMError

ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
AUTHORIZE = f"{ISSUER}/api/accounts/authorize"
TOKEN = f"{ISSUER}/api/accounts/oauth/token"
SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
DYNAMIC_CLIENT = "dynamic_agent_client"


def _request(method, url, **kwargs):
    try:
        with httpx.Client(timeout=12, follow_redirects=False, trust_env=False) as client:
            response = client.request(method, url, **kwargs)
            response.raise_for_status()
            data = response.json() if response.content else {}
            if not isinstance(data, dict):
                raise ValueError
            return data
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status == 429:
            raise LLMError("ChatGPT 套餐暂不可用或已达到用量限制") from None
        raise LLMError(f"ChatGPT 请求失败（HTTP {status}），可在设置中重新连接") from None
    except (httpx.HTTPError, ValueError):
        raise LLMError("无法连接 OpenAI，请稍后重试") from None


def _issuer_endpoint(name):
    endpoint = _request("GET", f"{ISSUER}/.well-known/openid-configuration").get(name, "")
    parsed = urlsplit(endpoint)
    if parsed.scheme != "https" or parsed.netloc != "auth.openai.com":
        raise LLMError("OpenAI 返回了无效的认证端点")
    return endpoint


def _identity(token, client_id, nonce):
    try:
        kid = jwt.get_unverified_header(token)["kid"]
        keys = _request("GET", _issuer_endpoint("jwks_uri"))["keys"]
        jwk = next(key for key in keys if key.get("kid") == kid and key.get("kty") == "RSA")
        claims = jwt.decode(
            token, jwt.PyJWK.from_dict(jwk, algorithm="RS256").key, algorithms=["RS256"],
            issuer=ISSUER, audience=client_id, options={"require": ["exp", "sub", "nonce"]},
        )
        audiences = claims["aud"]
        multiple = isinstance(audiences, list) and len(audiences) > 1
        if claims["nonce"] != nonce or ((multiple or "azp" in claims)
                                       and claims.get("azp") != client_id):
            raise ValueError("nonce mismatch")
        return claims["sub"], claims.get("email", "")
    except (jwt.PyJWTError, KeyError, StopIteration, ValueError, TypeError):
        raise LLMError("ChatGPT 登录身份验证失败，请重新连接") from None


def _credentials(response, previous=None):
    previous = previous or {}
    try:
        scopes = response.get("scope", previous.get("scope", "")).split()
        access = response["access_token"]
        refresh = response.get("refresh_token") or previous.get("refresh_token")
        ttl = int(response["expires_in"])
        if (PLAN_SCOPE not in scopes or response.get("token_type", "Bearer").lower() != "bearer"
                or not access or not refresh or ttl <= 0):
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        raise LLMError("未取得 ChatGPT 套餐授权，请重新连接并允许使用套餐") from None
    return {"access_token": access, "refresh_token": refresh, "scope": " ".join(scopes),
            "expires_at": time.time() + ttl}


class Accounts:
    """One runtime per workspace, with cross-process serialization of token refresh."""

    def __init__(self):
        self.path = config.env_file().resolve().parent / ".secondbrain-chatgpt" / "accounts.json"

    def _read(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"host": f"urn:uuid:{uuid.uuid4()}", "active": "", "profiles": {}}

    def _write(self, data):
        with tempfile.NamedTemporaryFile(dir=self.path.parent, mode="w", delete=False) as handle:
            path = handle.name
            try:
                json.dump(data, handle)
                handle.flush()
                os.fsync(handle.fileno())
                os.replace(path, self.path)
            finally:
                if os.path.exists(path):
                    os.unlink(path)

    @contextmanager
    def _locked(self):
        import fcntl

        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.path.parent / "lock", os.O_RDWR | os.O_CREAT, 0o600)
        with os.fdopen(fd, "rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield self._read()

    def profiles(self):
        data = self._read()
        return [{
            "id": client_id, "email": profile["email"], "active": data["active"] == client_id,
            "connected": bool(profile.get("refresh_token")),
            "model": profile.get("model", ""), "models": profile.get("models", []),
        } for client_id, profile in data["profiles"].items()]

    def active(self):
        return self._read()["active"]

    def selection(self):
        data = self._read()
        active = data["active"]
        return active, data["profiles"].get(active, {}).get("model", "")

    def select(self, client_id):
        with self._locked() as data:
            profile = data["profiles"].get(client_id)
            if not profile or not profile.get("refresh_token"):
                raise LLMError("请先连接 ChatGPT 账号")
            data["active"] = client_id
            self._write(data)

    def refresh_models(self):
        active = self.active()
        models = _request(
            "GET", f"{RESOURCE}/models",
            headers={"Authorization": f"Bearer {self.access(active)}"},
        ).get("models", [])
        visible = [
            {"id": model["slug"], "label": model.get("display_name") or model["slug"]}
            for model in models if model.get("visibility") == "list" and model.get("slug")
        ]
        with self._locked() as data:
            if active != data["active"]:
                raise LLMError("账号已切换，请刷新模型列表")
            profile = data["profiles"][active]
            profile["models"] = visible
            if profile.get("model") not in {choice["id"] for choice in visible}:
                profile.pop("model", None)
            self._write(data)

    def select_model(self, model):
        with self._locked() as data:
            profile = data["profiles"].get(data["active"])
            if not profile or model not in {choice["id"] for choice in profile.get("models", [])}:
                raise LLMError("请选择当前 ChatGPT 账号可用的模型")
            profile["model"] = model
            self._write(data)

    def registration(self, client_id):
        with self._locked() as data:
            self._write(data)
            profile = data["profiles"].get(client_id)
            if client_id and profile is None:
                raise LLMError("未找到这条 ChatGPT 连接")
            return data["host"], (profile or {}).get("email", "")

    def finish(self, pending, query):
        issued = query.get("client_id", [pending["client_id"]])[0]
        if (not issued or issued == DYNAMIC_CLIENT or
                (pending["client_id"] and issued != pending["client_id"])):
            raise LLMError("ChatGPT 返回的客户端注册无效")
        payload = _request("POST", TOKEN, data={
            "grant_type": "authorization_code", "client_id": issued,
            "code": query["code"][0], "code_verifier": pending["verifier"],
            "redirect_uri": pending["redirect_uri"], "resource": RESOURCE,
        })
        subject, email = _identity(payload.get("id_token", ""), issued, pending["nonce"])
        credentials = _credentials(payload)
        with self._locked() as data:
            previous = data["profiles"].get(issued)
            if previous is not None and previous["subject"] != subject:
                raise LLMError("登录账号与所选连接不一致")
            data["profiles"][issued] = {
                **(previous or {}), **credentials, "subject": subject, "email": email,
            }
            self._write(data)

    def access(self, client_id):
        with self._locked() as data:
            profile = data["profiles"].get(client_id)
            if data["active"] != client_id or not profile or not profile.get("refresh_token"):
                raise LLMError("请在设置中连接或重新选择 ChatGPT 账号")
            if profile["expires_at"] < time.time() + 90:
                payload = _request("POST", TOKEN, data={
                    "grant_type": "refresh_token", "client_id": client_id,
                    "refresh_token": profile["refresh_token"], "resource": RESOURCE,
                })
                profile.update(_credentials(payload, profile))
                self._write(data)
            return profile["access_token"]

    def disconnect(self, client_id):
        with self._locked() as data:
            profile = data["profiles"].get(client_id)
            if profile is None:
                raise LLMError("未找到这条 ChatGPT 连接")
            revoked = True
            if profile.get("refresh_token"):
                try:
                    _request("POST", _issuer_endpoint("revocation_endpoint"), data={
                        "token": profile["refresh_token"], "token_type_hint": "refresh_token",
                        "client_id": client_id,
                    })
                except LLMError:
                    revoked = False
            data["profiles"][client_id] = {key: profile[key] for key in ("email", "subject")}
            if data["active"] == client_id:
                data["active"] = ""
            self._write(data)
            return revoked


class Login:
    """A one-shot loopback listener keeps OAuth codes out of application access logs."""

    def __init__(self):
        self._lock = Lock()
        self._pending = False

    def begin(self, accounts, client_id, return_port):
        with self._lock:
            if self._pending:
                raise LLMError("已有 ChatGPT 登录正在进行，请完成登录或稍后重试")
            url = self._start(accounts, client_id, return_port)
            self._pending = True
            return url

    def _start(self, accounts, client_id, return_port):
        host, email = accounts.registration(client_id)
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        finished = False

        class Callback(BaseHTTPRequestHandler):
            timeout = 5

            def log_message(self, *_args):
                pass

            def do_GET(self):
                nonlocal finished
                path = urlsplit(self.path)
                query = parse_qs(path.query)
                returned = query.get("state", [""])[0]
                if path.path != "/auth/callback" or not hmac.compare_digest(
                    returned.encode(), state.encode()
                ):
                    self.send_response(400)
                    self.end_headers()
                    return
                finished = True
                status = "cancelled"
                if query.get("code") and "error" not in query:
                    try:
                        accounts.finish(pending, query)
                        status = "connected"
                    except (LLMError, OSError):
                        status = "failed"
                self.send_response(303)
                target = f"http://127.0.0.1:{return_port}/ops?chatgpt={status}#chatgpt"
                self.send_header("Location", target)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()

        server = HTTPServer(("127.0.0.1", 0), Callback)
        server.timeout = 1

        def listen():
            try:
                deadline = time.monotonic() + 180
                with server:
                    while not finished and time.monotonic() < deadline:
                        server.handle_request()
            finally:
                with self._lock:
                    self._pending = False

        uri = f"http://127.0.0.1:{server.server_port}/auth/callback"
        pending = {
            "client_id": client_id, "verifier": verifier, "nonce": nonce, "redirect_uri": uri,
        }
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        params = {
            "client_id": client_id or DYNAMIC_CLIENT, "ext_agent_host_id": host,
            "response_type": "code", "redirect_uri": uri, "scope": SCOPE, "resource": RESOURCE,
            "state": state, "nonce": nonce, "code_challenge_method": "S256",
            "code_challenge": challenge.decode().rstrip("="),
        }
        if not client_id:
            params["agent_name_hint"] = "Second Brain"
        elif email:
            params["login_hint"] = email
        Thread(target=listen, daemon=True).start()
        return f"{AUTHORIZE}?{urlencode(params)}"
