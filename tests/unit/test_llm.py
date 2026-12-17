from __future__ import annotations

import json
from typing import Literal

import httpx
import pytest
from pydantic import BaseModel

from adinsight.config import Settings
from adinsight.llm import (
    FakeLLMClient,
    Message,
    OpenAICompatClient,
    StructuredOutputError,
    build_llm,
    complete_structured,
)
from adinsight.llm.structured import extract_json


class Route(BaseModel):
    intent: Literal["metric", "knowledge", "diagnosis"]
    confidence: float


VALID = '{"intent": "metric", "confidence": 0.9}'


# --- extract_json ------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        '{"a": 1}',
        '  {"a": 1}\n',
        '```json\n{"a": 1}\n```',
        '```\n{"a": 1}\n```',
        'Sure, here it is: {"a": 1} Hope this helps.',
    ],
)
def test_extract_json_variants(text: str) -> None:
    assert json.loads(extract_json(text)) == {"a": 1}


def test_extract_json_without_object() -> None:
    with pytest.raises(ValueError, match="no JSON object"):
        extract_json("I cannot answer that.")


# --- complete_structured --------------------------------------------------------------


def test_valid_on_first_try_sends_native_schema() -> None:
    client = FakeLLMClient([VALID])
    out = complete_structured(client, [Message("user", "eCPM US hôm qua?")], Route, model="m")
    assert out == Route(intent="metric", confidence=0.9)
    assert len(client.calls) == 1
    call = client.calls[0]
    assert call.json_schema is not None and call.json_schema["name"] == "Route"
    assert call.messages[0].role == "system" and "JSON Schema" in call.messages[0].content


def test_retries_with_validation_error() -> None:
    client = FakeLLMClient(['{"intent": "weather", "confidence": 1}', VALID])
    out = complete_structured(client, [Message("user", "q")], Route, model="m")
    assert out.intent == "metric"
    retry = client.calls[1].messages
    assert retry[-2] == Message("assistant", '{"intent": "weather", "confidence": 1}')
    assert retry[-1].role == "user" and "invalid" in retry[-1].content


def test_gives_up_and_keeps_raw_outputs() -> None:
    client = FakeLLMClient(["not json"])
    with pytest.raises(StructuredOutputError) as exc:
        complete_structured(client, [Message("user", "q")], Route, model="m", max_retries=2)
    assert exc.value.raw_outputs == ["not json"] * 3


def test_merges_schema_into_existing_system_message() -> None:
    client = FakeLLMClient([VALID])
    messages = [Message("system", "You route questions."), Message("user", "q")]
    complete_structured(client, messages, Route, model="m")
    sent = client.calls[0].messages
    assert [m.role for m in sent] == ["system", "user"]
    assert sent[0].content.startswith("You route questions.")


def test_prompt_mode_does_not_send_native_schema() -> None:
    client = FakeLLMClient([VALID])
    complete_structured(client, [Message("user", "q")], Route, model="m", native_schema=False)
    assert client.calls[0].json_schema is None


# --- FakeLLMClient ------------------------------------------------------------------


def test_fake_client_repeats_last_reply_and_supports_callables() -> None:
    scripted = FakeLLMClient(["a", "b"])
    texts = [scripted.complete([Message("user", "x")], model="m").text for _ in range(3)]
    assert texts == ["a", "b", "b"]

    echo = FakeLLMClient(lambda messages: messages[-1].content.upper())
    assert echo.complete([Message("user", "hi")], model="m").text == "HI"


def test_fake_client_rejects_empty_script() -> None:
    with pytest.raises(ValueError):
        FakeLLMClient([])


# --- OpenAICompatClient (HTTP mocked, no network) -----------------------------------------


def _chat_response(content: str) -> dict:
    return {
        "id": "c1",
        "object": "chat.completion",
        "created": 0,
        "model": "served-model",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 11, "completion_tokens": 4, "total_tokens": 15},
    }


def _client(handler, **kwargs) -> OpenAICompatClient:
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return OpenAICompatClient(
        base_url="http://llm.test/v1", api_key=None, http_client=http, **kwargs
    )


def test_openai_compat_request_and_response() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_chat_response(VALID))

    schema = {"name": "Route", "schema": Route.model_json_schema()}
    out = _client(handler).complete([Message("user", "q")], model="m-large", json_schema=schema)

    assert seen["url"] == "http://llm.test/v1/chat/completions"
    assert seen["auth"] == "Bearer not-needed"
    assert seen["body"]["model"] == "m-large"
    assert seen["body"]["temperature"] == 0.0
    assert seen["body"]["response_format"] == {"type": "json_schema", "json_schema": schema}
    assert (out.text, out.model, out.input_tokens, out.output_tokens) == (
        VALID,
        "served-model",
        11,
        4,
    )


def test_openai_compat_omits_response_format_without_schema() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_chat_response("OK"))

    _client(handler).complete([Message("user", "q")], model="m")
    assert "response_format" not in seen["body"]
    assert "reasoning_effort" not in seen["body"]


def test_openai_compat_sends_reasoning_effort_when_set() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_chat_response("OK"))

    _client(handler, reasoning_effort="none").complete([Message("user", "q")], model="m")
    assert seen["body"]["reasoning_effort"] == "none"


def test_openai_compat_requires_model() -> None:
    client = _client(lambda request: httpx.Response(500))
    with pytest.raises(ValueError, match="LLM_LARGE"):
        client.complete([Message("user", "q")], model="")


# --- build_llm ------------------------------------------------------------------------


def test_build_llm_selects_provider() -> None:
    assert isinstance(build_llm(Settings(_env_file=None, llm_provider="fake")), FakeLLMClient)
    real = build_llm(Settings(_env_file=None, llm_provider="openai_compat"))
    assert isinstance(real, OpenAICompatClient)
