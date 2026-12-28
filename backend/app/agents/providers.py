from __future__ import annotations

import json
from typing import Any

import httpx

from app.config import get_settings
from app.security import assert_safe_url


class ProviderError(RuntimeError):
    pass


class ModelProvider:
    name = "base"

    def complete(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 800,
    ) -> dict[str, Any]:
        raise NotImplementedError


class OpenAICompatibleProvider(ModelProvider):
    def __init__(self, name: str, base_url: str, api_key: str):
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    def complete(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 800,
    ) -> dict[str, Any]:
        if not self.api_key:
            raise ProviderError(f"{self.name} API key is not configured")
        url = f"{self.base_url}/chat/completions"
        assert_safe_url(url, allow_mock=get_settings().nexus_allow_mock_integrations)
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = tools
        if response_format:
            payload["response_format"] = response_format
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        with httpx.Client(timeout=45) as client:
            response = client.post(url, headers=headers, json=payload)
        if response.status_code >= 400:
            raise ProviderError(f"{self.name} request failed with HTTP {response.status_code}")
        body = response.json()
        choice = (body.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        usage = body.get("usage") or {}
        return {
            "text": message.get("content") or "",
            "tool_calls": message.get("tool_calls") or [],
            "usage": {
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
                "total_tokens": usage.get("total_tokens", 0),
            },
            "raw": {"id": body.get("id"), "model": body.get("model")},
        }


class LocalTestProvider(ModelProvider):
    name = "local"

    def complete(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 800,
    ) -> dict[str, Any]:
        user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        if tools and "tool" in user.lower() and messages[-1]["role"] != "tool":
            tool_name = tools[0]["function"]["name"]
            return {
                "text": "",
                "tool_calls": [
                    {
                        "id": "call_local_1",
                        "type": "function",
                        "function": {"name": tool_name, "arguments": json.dumps({"query": user[:200]})},
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
            }
        if response_format:
            extracted = {
                "vendor": "Example Vendor",
                "invoice_number": "INV-1001",
                "amount": 42.5,
                "due_date": "2026-12-31",
                "summary": user[:240],
            }
            text = json.dumps(extracted)
        else:
            text = f"Local provider response: {user[:400]}"
        return {
            "text": text,
            "tool_calls": [],
            "usage": {"prompt_tokens": 10, "completion_tokens": 16, "total_tokens": 26},
        }


def get_provider(name: str, api_key: str | None = None, base_url: str | None = None) -> ModelProvider:
    settings = get_settings()
    key = (name or "grok").lower()
    if key in {"local", "test"}:
        return LocalTestProvider()
    if key in {"grok", "xai"}:
        return OpenAICompatibleProvider("grok", base_url or settings.xai_base_url, api_key or settings.xai_api_key)
    if key in {"openai", "openai_compatible"}:
        return OpenAICompatibleProvider("openai", base_url or settings.openai_base_url, api_key or settings.openai_api_key)
    raise ProviderError(f"Unknown provider: {name}")
