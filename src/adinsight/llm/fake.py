"""Deterministic stand-in for an LLM, used in tests and offline dry runs."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from adinsight.llm.base import Completion, Message


@dataclass(frozen=True)
class FakeCall:
    messages: list[Message]
    model: str
    temperature: float
    json_schema: dict[str, Any] | None


class FakeLLMClient:
    """Returns scripted replies in order (the last one repeats) and records every call."""

    def __init__(self, replies: Sequence[str] | Callable[[list[Message]], str] = ("{}",)) -> None:
        if not callable(replies) and not replies:
            raise ValueError("replies must not be empty")
        self._replies = replies
        self.calls: list[FakeCall] = []

    def complete(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.0,
        json_schema: dict[str, Any] | None = None,
    ) -> Completion:
        self.calls.append(FakeCall(list(messages), model, temperature, json_schema))
        if callable(self._replies):
            text = self._replies(list(messages))
        else:
            text = self._replies[min(len(self.calls), len(self._replies)) - 1]
        return Completion(text=text, model=model or "fake")
