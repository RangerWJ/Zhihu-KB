"""Async DeepSeek OpenAI-compatible HTTP client supporting structured JSON & streaming chat."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx


class DeepSeekError(Exception):
    """Base error for DeepSeek API calls."""


class DeepSeekConfigError(DeepSeekError):
    """Raised when `DEEPSEEK_API_KEY` is missing or invalid."""


class DeepSeekApiError(DeepSeekError):
    """Raised when the DeepSeek API returns an error status or invalid payload."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass
class CompletionResult:
    content: str
    parsed_json: dict[str, Any] | None = None
    reasoning_content: str = ""
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass
class StreamChunk:
    delta_content: str = ""
    delta_reasoning: str = ""
    done: bool = False
    finish_reason: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0


_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*([\s\S]*?)\s*```\s*$", re.IGNORECASE)


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse JSON defensively even if the model wraps it in code fences or prose."""
    cleaned = (raw_text or "").strip()
    fence_match = _JSON_FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # Fallback: extract first outermost `{ ... }` block
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(cleaned[start : end + 1])
        if isinstance(parsed, dict):
            return parsed

    raise ValueError(f"模型未返回合法 JSON 对象：{cleaned[:200]}")


class DeepSeekClient:
    """Thin, testable async client for DeepSeek's `/chat/completions` API."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.deepseek.com",
        default_model: str = "deepseek-chat",
        timeout_seconds: float = 120.0,
        max_retries: int = 3,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or "https://api.deepseek.com").rstrip("/")
        self.default_model = default_model or "deepseek-chat"
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(0, max_retries)
        self._external_client = http_client

    def _require_key(self) -> str:
        if not self.api_key:
            raise DeepSeekConfigError(
                "尚未配置 DEEPSEEK_API_KEY。请在 `zhihu/.env` 中填写 `DEEPSEEK_API_KEY=sk-...`（或在阅读器设置页填入）后重试。"
            )
        return self.api_key

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._require_key()}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _endpoint(self) -> str:
        if self.base_url.endswith("/v1"):
            return f"{self.base_url}/chat/completions"
        return f"{self.base_url}/chat/completions"

    async def complete_json(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 2048,
    ) -> CompletionResult:
        """Call DeepSeek expecting a structured JSON object response, with retry backoff."""
        target_model = model or self.default_model
        payload: dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "response_format": {"type": "json_object"},
            "max_tokens": max_tokens,
            "stream": False,
        }
        # DeepSeek reasoner ignores/rejects temperature in some API revisions
        if "reasoner" not in target_model:
            payload["temperature"] = temperature

        async def _call(client: httpx.AsyncClient) -> CompletionResult:
            last_exc: Exception | None = None
            for attempt in range(self.max_retries + 1):
                try:
                    resp = await client.post(
                        self._endpoint(),
                        headers=self._headers(),
                        json=payload,
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        choice = (data.get("choices") or [{}])[0]
                        msg = choice.get("message") or {}
                        content = str(msg.get("content") or "")
                        reasoning = str(msg.get("reasoning_content") or "")
                        usage = data.get("usage") or {}
                        parsed = _extract_json_object(content)
                        return CompletionResult(
                            content=content,
                            parsed_json=parsed,
                            reasoning_content=reasoning,
                            model=str(data.get("model") or target_model),
                            prompt_tokens=int(usage.get("prompt_tokens") or 0),
                            completion_tokens=int(usage.get("completion_tokens") or 0),
                        )

                    if resp.status_code == 401:
                        raise DeepSeekConfigError("DeepSeek API Key 无效或已过期（HTTP 401），请检查 `DEEPSEEK_API_KEY`。")
                    if resp.status_code == 402:
                        raise DeepSeekApiError("DeepSeek 账户余额不足（HTTP 402），请先充值后再继续。", status_code=402)
                    if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                        await asyncio.sleep(min(2.0 * (2**attempt), 15.0))
                        continue

                    err_detail = resp.text[:400]
                    raise DeepSeekApiError(
                        f"DeepSeek 接口请求失败（HTTP {resp.status_code}）：{err_detail}",
                        status_code=resp.status_code,
                    )
                except (DeepSeekConfigError, DeepSeekApiError):
                    raise
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    if attempt < self.max_retries:
                        await asyncio.sleep(min(1.5 * (2**attempt), 12.0))
                        continue
                    raise DeepSeekApiError(f"调用 DeepSeek 失败：{exc}") from exc
            raise DeepSeekApiError(f"调用 DeepSeek 多次重试仍失败：{last_exc}")

        if self._external_client is not None:
            return await _call(self._external_client)
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            return await _call(client)

    async def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.6,
        max_tokens: int = 4096,
    ) -> AsyncIterator[StreamChunk]:
        """Stream chat completion chunks (`delta_content` and `delta_reasoning`) from DeepSeek."""
        target_model = model or self.default_model
        payload: dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if "reasoner" not in target_model:
            payload["temperature"] = temperature

        headers = self._headers()
        headers["Accept"] = "text/event-stream"

        async def _stream_with_client(client: httpx.AsyncClient) -> AsyncIterator[StreamChunk]:
            async with client.stream("POST", self._endpoint(), headers=headers, json=payload) as resp:
                if resp.status_code == 401:
                    raise DeepSeekConfigError("DeepSeek API Key 无效或已过期（HTTP 401）。")
                if resp.status_code == 402:
                    raise DeepSeekApiError("DeepSeek 账户余额不足（HTTP 402）。", status_code=402)
                if resp.status_code != 200:
                    body = (await resp.aread()).decode("utf-8", errors="replace")[:400]
                    raise DeepSeekApiError(
                        f"DeepSeek 流式对话失败（HTTP {resp.status_code}）：{body}",
                        status_code=resp.status_code,
                    )

                prompt_tokens = 0
                completion_tokens = 0
                finish_reason: str | None = None

                async for raw_line in resp.aiter_lines():
                    line = raw_line.strip()
                    if not line or line.startswith(":"):
                        continue
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        event = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue

                    usage = event.get("usage")
                    if isinstance(usage, dict):
                        prompt_tokens = int(usage.get("prompt_tokens") or prompt_tokens)
                        completion_tokens = int(usage.get("completion_tokens") or completion_tokens)

                    choices = event.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0]
                    delta = choice.get("delta") or {}
                    if choice.get("finish_reason"):
                        finish_reason = str(choice["finish_reason"])
                    d_content = str(delta.get("content") or "")
                    d_reasoning = str(delta.get("reasoning_content") or "")
                    if d_content or d_reasoning:
                        yield StreamChunk(
                            delta_content=d_content,
                            delta_reasoning=d_reasoning,
                        )

                yield StreamChunk(
                    done=True,
                    finish_reason=finish_reason,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                )

        if self._external_client is not None:
            async for chunk in _stream_with_client(self._external_client):
                yield chunk
        else:
            async with httpx.AsyncClient(timeout=httpx.Timeout(self.timeout_seconds, connect=20.0)) as client:
                async for chunk in _stream_with_client(client):
                    yield chunk
