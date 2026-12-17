"""LLM access: one interface, an OpenAI-compatible client and a fake for tests."""

from __future__ import annotations

from adinsight.config import Settings, get_settings
from adinsight.llm.base import Completion, LLMClient, Message
from adinsight.llm.fake import FakeLLMClient
from adinsight.llm.openai_compat import OpenAICompatClient
from adinsight.llm.structured import StructuredOutputError, complete_structured


def build_llm(settings: Settings | None = None) -> LLMClient:
    s = settings or get_settings()
    if s.llm_provider == "fake":
        return FakeLLMClient()
    return OpenAICompatClient(
        base_url=s.llm_base_url,
        api_key=s.llm_api_key.get_secret_value() if s.llm_api_key else None,
        timeout_s=s.llm_timeout_s,
        reasoning_effort=s.llm_reasoning_effort,
    )


__all__ = [
    "Completion",
    "FakeLLMClient",
    "LLMClient",
    "Message",
    "OpenAICompatClient",
    "StructuredOutputError",
    "build_llm",
    "complete_structured",
]
