"""Chat completions against any OpenAI-compatible endpoint: a hosted API or a local Ollama."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import httpx
from openai import OpenAI

from adinsight.llm.base import Completion, Message


class OpenAICompatClient:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        timeout_s: float = 60.0,
        max_retries: int = 2,
        reasoning_effort: str | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._reasoning_effort = reasoning_effort
        # Local servers such as Ollama ignore the key, but the SDK requires a non-empty one.
        self._client = OpenAI(
            base_url=base_url,
            api_key=api_key or "not-needed",
            timeout=timeout_s,
            max_retries=max_retries,
            http_client=http_client,
        )

    def complete(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.0,
        json_schema: dict[str, Any] | None = None,
    ) -> Completion:
        if not model:
            raise ValueError("model id is empty: set LLM_LARGE and LLM_SMALL in .env")
        extra: dict[str, Any] = {}
        if json_schema is not None:
            extra["response_format"] = {"type": "json_schema", "json_schema": json_schema}
        if self._reasoning_effort:
            extra["reasoning_effort"] = self._reasoning_effort
        response = self._client.chat.completions.create(
            model=model,
            messages=[{"role": m.role, "content": m.content} for m in messages],  # type: ignore[misc]
            temperature=temperature,
            **extra,
        )
        usage = response.usage
        return Completion(
            text=response.choices[0].message.content or "",
            model=response.model,
            input_tokens=usage.prompt_tokens if usage else None,
            output_tokens=usage.completion_tokens if usage else None,
        )
