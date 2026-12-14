"""Run a workflow: build the prompt, call the LLM, enforce output guardrails.

Guardrails applied to every LLM response:

* Markdown code fences are removed (more than one fenced block is an error
  for object outputs).
* Strings are trimmed of surrounding whitespace (for object outputs, every
  string value inside the object is trimmed).
* Object outputs must parse as a JSON object and validate against the
  workflow's ``output_schema``.
"""

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from jsonschema import ValidationError, validate
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
)

from .config import Config, LLMConfig, WorkflowConfig

logger = logging.getLogger(__name__)


class WorkflowError(Exception):
    """A workflow run failed.

    ``kind`` is one of ``llm_timeout``, ``llm_error``, ``empty_response``,
    ``invalid_json``, ``not_an_object``, ``multiple_blocks`` or
    ``schema_mismatch``. ``llm_response`` holds the raw model output when there
    was one, for debugging.
    """

    def __init__(
        self, kind: str, message: str, llm_response: str | None = None
    ):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.llm_response = llm_response

    @property
    def is_output_error(self) -> bool:
        """True when the LLM answered but its answer broke a guardrail."""
        return self.kind not in ("llm_timeout", "llm_error")

    def to_dict(self) -> dict[str, Any]:
        """Serialize for API responses."""
        out: dict[str, Any] = {"type": self.kind, "message": self.message}
        if self.llm_response is not None:
            out["llm_response"] = self.llm_response
        return out


@dataclass
class WorkflowResult:
    """The outcome of a successful workflow run."""

    result: Any
    raw: str
    usage: dict[str, int] = field(default_factory=dict)
    duration: float = 0.0


# ---------------------------------------------------------------- prompting


def example_from_schema(schema: dict[str, Any] | None) -> Any:
    """Generate a concrete example value from a JSON schema."""
    if schema is None:
        return None
    if "example" in schema:
        return schema["example"]
    if "examples" in schema and schema["examples"]:
        return schema["examples"][0]
    if "enum" in schema and schema["enum"]:
        return schema["enum"][0]
    t = schema.get("type")
    if t == "string":
        return "example"
    if t == "integer":
        return 0
    if t == "number":
        return 0.0
    if t == "boolean":
        return False
    if t == "array":
        return [example_from_schema(schema.get("items") or {})]
    if t == "object":
        return {
            k: example_from_schema(v)
            for k, v in (schema.get("properties") or {}).items()
        }
    return None


def schema_instructions(schema: dict[str, Any]) -> str:
    """Return the output-format instructions appended to the prompt."""
    if schema.get("type") == "string":
        return (
            "Return your response as a plain string with no additional "
            "formatting."
        )
    example_json = json.dumps(example_from_schema(schema), indent=2)
    return (
        "Use this exact format for your response:\n\n"
        f"```json\n{example_json}\n```\n\n"
        "Return ONLY valid JSON matching this schema, with no additional "
        "text or markdown formatting."
    )


def system_message(workflow: WorkflowConfig) -> str:
    """Build the system message: the workflow prompt + format instructions."""
    return (
        f"{workflow.execution.prompt.strip()}\n\n"
        f"{schema_instructions(workflow.output_schema)}"
    )


# --------------------------------------------------------------- guardrails

_FENCED_JSON = re.compile(r"```json\s*(.*?)\s*```", re.DOTALL)
_FENCED_ANY = re.compile(r"```[^\n`]*\n?(.*?)\s*```", re.DOTALL)
_WRAPPING_FENCE = re.compile(r"^```[^\n`]*\n?(.*?)\n?```$", re.DOTALL)


def extract_json_text(content: str) -> str:
    """Pull the JSON text out of a response that may be fenced.

    Exactly one fenced block (```json preferred, then any ```) is unwrapped; no
    fences means the whole response is taken as JSON. More than one block
    raises ``WorkflowError(kind="multiple_blocks")``.
    """
    for pattern, label in (
        (_FENCED_JSON, "fenced JSON"),
        (_FENCED_ANY, "code"),
    ):
        blocks = pattern.findall(content)
        if len(blocks) == 1:
            return blocks[0].strip()
        if len(blocks) > 1:
            raise WorkflowError(
                "multiple_blocks",
                f"LLM returned {len(blocks)} {label} blocks; expected exactly one",
                content,
            )
    return content.strip()


def clean_string(content: str) -> str:
    """Trim a string result and unwrap it if it is one fenced block."""
    text = content.strip()
    match = _WRAPPING_FENCE.match(text)
    if match:
        text = match.group(1).strip()
    return text


def trim_strings(value: Any) -> Any:
    """Recursively trim whitespace from every string inside a JSON value."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return {k: trim_strings(v) for k, v in value.items()}
    if isinstance(value, list):
        return [trim_strings(v) for v in value]
    return value


def apply_guardrails(workflow: WorkflowConfig, content: str | None) -> Any:
    """Turn raw LLM output into the workflow's typed result, or raise."""
    content = content or ""
    if not content.strip():
        raise WorkflowError(
            "empty_response",
            "The LLM returned empty content. If the model has a thinking "
            "mode, max_tokens may be exhausted before the answer; try a "
            "larger max_tokens.",
            content,
        )
    if not workflow.is_object:
        return clean_string(content)

    json_text = extract_json_text(content)
    try:
        parsed = json.loads(json_text)
    except json.JSONDecodeError as e:
        raise WorkflowError(
            "invalid_json", f"LLM returned invalid JSON: {e}", content
        )
    if not isinstance(parsed, dict):
        raise WorkflowError(
            "not_an_object",
            f"LLM returned JSON {type(parsed).__name__}, expected an object",
            content,
        )
    parsed = trim_strings(parsed)
    try:
        validate(instance=parsed, schema=workflow.output_schema)
    except ValidationError as e:
        raise WorkflowError(
            "schema_mismatch",
            f"LLM response does not match output_schema: {e.message}",
            content,
        )
    return parsed


# --------------------------------------------------------------------- LLM

_clients: dict[tuple[str, str, int], AsyncOpenAI] = {}


def _client(llm: LLMConfig) -> AsyncOpenAI:
    key = (llm.base_url, llm.api_key, llm.max_retries)
    if key not in _clients:
        _clients[key] = AsyncOpenAI(
            base_url=llm.base_url,
            api_key=llm.api_key or "none",
            max_retries=llm.max_retries,
        )
    return _clients[key]


_pace_locks: dict[str, asyncio.Lock] = {}
_next_call_at: dict[str, float] = {}


async def _pace(llm: LLMConfig) -> None:
    """Wait until ``llm.min_interval`` has passed since the last call
    started."""
    if llm.min_interval <= 0:
        return
    lock = _pace_locks.setdefault(llm.base_url, asyncio.Lock())
    async with lock:
        wait = _next_call_at.get(llm.base_url, 0.0) - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        _next_call_at[llm.base_url] = time.monotonic() + llm.min_interval


async def run_workflow(
    config: Config,
    workflow: WorkflowConfig,
    messages: list[dict[str, Any]],
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> WorkflowResult:
    """Run one workflow against the LLM and return the guarded result."""
    llm = config.llm_for(workflow)
    prompt_messages = [{"role": "system", "content": system_message(workflow)}]
    prompt_messages.extend(messages)
    kwargs: dict[str, Any] = {
        "model": llm.model,
        "messages": prompt_messages,
        "temperature": (
            workflow.temperature if temperature is None else temperature
        ),
        "max_tokens": workflow.max_tokens if max_tokens is None else max_tokens,
        "timeout": workflow.timeout or llm.timeout,
    }
    if workflow.is_object:
        kwargs["response_format"] = {"type": "json_object"}
    if llm.extra_body:
        kwargs["extra_body"] = llm.extra_body

    await _pace(llm)
    started = time.monotonic()
    try:
        response = await _client(llm).chat.completions.create(**kwargs)
    except APITimeoutError as e:
        raise WorkflowError("llm_timeout", f"LLM call timed out: {e}")
    except (APIConnectionError, APIStatusError) as e:
        raise WorkflowError("llm_error", f"LLM call failed: {e}")
    duration = time.monotonic() - started

    content = response.choices[0].message.content if response.choices else None
    result = apply_guardrails(workflow, content)
    usage = response.usage
    return WorkflowResult(
        result=result,
        raw=content or "",
        usage={
            "prompt_tokens": usage.prompt_tokens if usage else 0,
            "completion_tokens": usage.completion_tokens if usage else 0,
            "total_tokens": usage.total_tokens if usage else 0,
        },
        duration=duration,
    )
