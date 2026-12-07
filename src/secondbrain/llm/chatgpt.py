"""Use an explicitly authorized ChatGPT plan for local wiki compilation."""

from __future__ import annotations

import json

import httpx
import openai
from pydantic import ValidationError

from secondbrain.llm.base import LLMError, Usage
from secondbrain.llm.chatgpt_auth import RESOURCE, Accounts

MAX_RESPONSE_CHARS = 256_000
_QUOTA = {
    "subscription_sharing_usage_limit_exceeded",
    "subscription_sharing_usage_unavailable",
}


class ChatGPTBackend:
    name = "chatgpt"

    def __init__(self, settings, account, model, *, override=False):
        if not account or not model:
            raise LLMError("请在设置中选择 ChatGPT 账号并配置知识整理模型")
        self.settings = settings
        self.account = account
        self.model = model
        # override：本次运行显式指定的模型（ADR 0036），不必等于设置中选定的模型，
        # 但仍须在当前账号的模型目录中；账号核对不变。
        self.override = override

    def model_name(self, _tier):
        return self.model

    def _respond(self, messages, *, json_output=False):
        accounts = Accounts()
        active, selected = accounts.selection()
        if active != self.account:
            raise LLMError("ChatGPT 账号或模型已变更，请重新确认")
        if self.model != selected and not (self.override and self.model in {
            choice["id"] for profile in accounts.profiles() if profile["id"] == active
            for choice in profile["models"]
        }):
            raise LLMError("ChatGPT 账号或模型已变更，请重新确认")
        token = accounts.access(self.account)
        # SIWC preview requires a stateless stream and disallows max_output_tokens.
        with httpx.Client(trust_env=False, follow_redirects=False) as transport:
            with openai.OpenAI(
                api_key=token, base_url=RESOURCE, max_retries=0,
                timeout=self.settings.timeout_seconds, http_client=transport,
            ) as client:
                try:
                    options = {"text": {"format": {"type": "json_object"}}} if json_output else {}
                    with client.responses.create(
                        model=self.model, input=messages, store=False, stream=True, **options,
                    ) as events:
                        size = 0
                        for event in events:
                            if event.type == "response.output_text.delta":
                                size += len(event.delta)
                                if size > MAX_RESPONSE_CHARS:
                                    raise LLMError("ChatGPT 返回内容超过本地处理上限")
                            elif event.type == "response.completed":
                                response = event.response
                                raw = response.usage
                                details = raw.input_tokens_details if raw else None
                                cached = details.cached_tokens or 0 if details else 0
                                usage = Usage(self.model)
                                if raw:
                                    usage = Usage(
                                        self.model, raw.input_tokens, cached,
                                        max(raw.input_tokens - cached, 0), raw.output_tokens,
                                    )
                                return response.output_text, usage
                            elif event.type in {"response.failed", "response.incomplete", "error"}:
                                failure = getattr(getattr(event, "response", None), "error", None)
                                if getattr(failure or event, "code", None) in _QUOTA:
                                    raise LLMError("ChatGPT 套餐额度暂不可用，请查看 ChatGPT 用量")
                                raise LLMError("ChatGPT 整理未完成，请查看连接状态后重试")
                except openai.APIStatusError as exc:
                    if exc.status_code == 429 or exc.code in _QUOTA:
                        raise LLMError("ChatGPT 套餐额度暂不可用，请查看 ChatGPT 用量") from None
                    raise LLMError(f"ChatGPT 请求失败（HTTP {exc.status_code}）") from None
                except openai.APIError:
                    raise LLMError("ChatGPT 连接中断，请稍后重试") from None
        raise LLMError("ChatGPT 响应中断，尚未完成整理")

    def ping(self):
        text, usage = self._respond([{"role": "user", "content": "Reply with OK."}])
        if not text.strip():
            raise LLMError("ChatGPT 未返回可用文本", usage)
        return usage

    def complete_json(self, messages, schema, _tier):
        instructions = (
            "Return only a JSON object matching this schema: "
            + json.dumps(schema.model_json_schema(), ensure_ascii=False)
        )
        inputs = [
            *[{**message, "role": "developer"} if message["role"] == "system" else message
              for message in messages],
            {"role": "developer", "content": instructions},
        ]
        text, usage = self._respond(inputs, json_output=True)
        try:
            return schema.model_validate_json(text), usage
        except ValidationError:
            raise LLMError("ChatGPT 返回的 JSON 不符合知识整理结构，材料已保留", usage) from None
