"""Schema-validated JSON output from any LLM client, with one corrective retry."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence

from pydantic import BaseModel, ValidationError

from adinsight.llm.base import LLMClient, Message

_FENCED = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


class StructuredOutputError(RuntimeError):
    """The model never returned JSON matching the schema."""

    def __init__(self, message: str, raw_outputs: list[str]) -> None:
        super().__init__(message)
        self.raw_outputs = raw_outputs


def extract_json(text: str) -> str:
    """Return the JSON object in a reply, tolerating code fences and prose around it."""
    stripped = text.strip()
    fenced = _FENCED.match(stripped)
    if fenced:
        stripped = fenced.group(1).strip()
    if stripped.startswith("{"):
        return stripped
    start, end = stripped.find("{"), stripped.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object found in the model output")
    return stripped[start : end + 1]


def schema_instruction(schema: type[BaseModel]) -> str:
    return (
        "Reply with one JSON object that matches this JSON Schema, "
        "with no prose and no code fences:\n"
        + json.dumps(schema.model_json_schema(), ensure_ascii=False)
    )


def _with_instruction(messages: Sequence[Message], instruction: str) -> list[Message]:
    """Merge the schema instruction into the caller's system message, or add one."""
    if messages and messages[0].role == "system":
        first = Message("system", f"{messages[0].content}\n\n{instruction}")
        return [first, *messages[1:]]
    return [Message("system", instruction), *messages]


def complete_structured[T: BaseModel](
    client: LLMClient,
    messages: Sequence[Message],
    schema: type[T],
    *,
    model: str,
    temperature: float = 0.0,
    native_schema: bool = True,
    max_retries: int = 1,
) -> T:
    """Ask for JSON matching `schema`; on invalid output, retry with the validation error.

    `native_schema` also passes the schema to the provider (response_format); the schema is
    always in the prompt as well, so providers without native support still work.
    """
    base = _with_instruction(messages, schema_instruction(schema))
    json_schema = (
        {"name": schema.__name__, "schema": schema.model_json_schema()} if native_schema else None
    )
    attempt = list(base)
    raw_outputs: list[str] = []
    for _ in range(max_retries + 1):
        completion = client.complete(
            attempt, model=model, temperature=temperature, json_schema=json_schema
        )
        raw_outputs.append(completion.text)
        try:
            return schema.model_validate_json(extract_json(completion.text))
        except (ValidationError, ValueError) as err:
            attempt = [
                *base,
                Message("assistant", completion.text),
                Message(
                    "user",
                    f"That output was invalid: {err}\n"
                    "Reply again with only the corrected JSON object.",
                ),
            ]
    raise StructuredOutputError(
        f"{schema.__name__}: no valid output after {max_retries + 1} attempts", raw_outputs
    )
