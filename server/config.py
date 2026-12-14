"""Load and validate the llminion configuration file.

The whole server is defined by one YAML file: the LLM endpoint(s) and the
list of workflows. ``${VAR}`` and ``${VAR:-default}`` references in string
values are substituted from the environment.
"""

import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

DEFAULT_CONFIG_PATH = "/config/llminion.yaml"

_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
_TOOL_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class ConfigError(ValueError):
    """Raised when the configuration file is missing or invalid."""


def substitute_env(value: Any) -> Any:
    """Recursively replace ``${VAR}`` / ``${VAR:-default}`` in strings."""
    if isinstance(value, str):

        def _replace(match: re.Match) -> str:
            name, default = match.group(1), match.group(2)
            if name in os.environ:
                return os.environ[name]
            if default is not None:
                return default
            raise ConfigError(
                f"Environment variable '{name}' is referenced in the "
                "configuration but is not set (use ${VAR:-default} to give "
                "a default)."
            )

        return _ENV_REF.sub(_replace, value)
    if isinstance(value, dict):
        return {k: substitute_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute_env(v) for v in value]
    return value


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LLMConfig(_Strict):
    """An OpenAI-compatible chat-completions endpoint."""

    base_url: str = Field(description="Base URL, e.g. http://host:8080/v1")
    model: str = Field(description="Model name sent to the endpoint")
    api_key: str = Field(default="", description="API key, if required")
    timeout: float = Field(default=150, gt=0, description="Seconds per call")
    max_retries: int = Field(
        default=2,
        ge=0,
        description=(
            "Times a call is repeated after a rate limit (429), a server "
            "error (5xx), a timeout or a connection error; waits grow "
            "between tries and honor Retry-After"
        ),
    )
    min_interval: float = Field(
        default=0,
        ge=0,
        description=(
            "Least seconds between the starts of two calls to this endpoint, "
            "in this process; spaces calls out for providers with a "
            "requests-per-second limit"
        ),
    )
    extra_body: dict[str, Any] = Field(
        default_factory=dict,
        description="Extra fields merged into every completion request",
    )


class JobsConfig(_Strict):
    """Settings for asynchronous REST jobs."""

    max_concurrency: int = Field(default=2, ge=1)
    retention: int = Field(default=1000, ge=1)
    callback_timeout: float = Field(default=10, gt=0)
    callback_retries: int = Field(default=3, ge=1)
    callback_allowed_hosts: list[str] = Field(
        default_factory=list,
        description="If set, callback_url hosts must be in this list",
    )


class RedisConfig(_Strict):
    """Where shared state lives (a Redis or DragonflyDB server)."""

    host: str = Field(description="Server hostname")
    port: int = Field(default=6379, ge=1, le=65535, description="Server port")
    password: str = Field(default="", description="Password, if required")
    db: int = Field(default=0, ge=0, description="Database number")
    ssl: bool = Field(default=False, description="Connect over TLS")


class StateConfig(_Strict):
    """Where jobs and evaluation state are kept.

    Without ``redis`` they live in this process only, so run one replica. With
    ``redis`` every replica sees every job and evaluation, and you can run as
    many replicas as you like.
    """

    redis: RedisConfig | None = Field(
        default=None, description="Share state through this server"
    )
    job_ttl: float = Field(
        default=86400,
        gt=0,
        description="Seconds a finished job is kept (with redis)",
    )
    lease_ttl: float = Field(
        default=30,
        gt=0,
        description=(
            "Seconds without a heartbeat after which a running job or "
            "evaluation counts as lost, because its replica died (with redis)"
        ),
    )

    @field_validator("redis", mode="before")
    @classmethod
    def _blank_host_means_memory(cls, value: Any) -> Any:
        """``host: ${REDIS_HOST:-}`` with no host selects in-memory state."""
        if isinstance(value, dict) and not value.get("host"):
            return None
        return value


class InputRequirements(_Strict):
    """Which content types a workflow takes."""

    content_types: list[Literal["text", "image"]] = Field(
        default_factory=lambda: ["text"], min_length=1
    )
    description: str = ""


class Execution(_Strict):
    """How a workflow is executed.

    Only ``prompt`` is supported.
    """

    type: Literal["prompt"] = "prompt"
    prompt: str


class WorkflowExample(_Strict):
    """An example input, used for MCP/OpenAPI docs."""

    text: str = ""
    image_path: str = ""
    image_url: str = ""


class WorkflowConfig(_Strict):
    """One workflow: a prompt turned into a typed endpoint and MCP tool."""

    name: str
    path: str
    description: str
    output_schema: dict[str, Any]
    execution: Execution
    provider: str | None = None
    timeout: float | None = Field(default=None, gt=0)
    temperature: float = Field(default=0.7, ge=0, le=2)
    max_tokens: int = Field(default=4096, ge=1)
    input_requirements: InputRequirements = Field(
        default_factory=InputRequirements
    )
    examples: list[WorkflowExample] = Field(default_factory=list)
    evaluation: dict[str, Any] | None = None

    @model_validator(mode="before")
    @classmethod
    def _prompt_shortcut(cls, data: Any) -> Any:
        """Allow ``prompt:`` at the top level as shorthand for execution."""
        if isinstance(data, dict) and "prompt" in data:
            if "execution" in data:
                raise ValueError("Use either 'prompt' or 'execution', not both")
            data = {**data}
            data["execution"] = {"type": "prompt", "prompt": data.pop("prompt")}
        return data

    @field_validator("name")
    @classmethod
    def _valid_name(cls, v: str) -> str:
        if not _TOOL_NAME.match(v):
            raise ValueError(
                "name must be 1-64 characters of letters, digits, '_' or '-'"
            )
        return v

    @field_validator("path")
    @classmethod
    def _valid_path(cls, v: str) -> str:
        if not v.startswith("/") or v.rstrip("/") != v or "{" in v:
            raise ValueError(
                "path must start with '/', not end with '/', and contain no "
                "path parameters"
            )
        reserved = ("/mcp", "/health", "/private", "/v1/jobs", "/docs")
        if any(v == r or v.startswith(r + "/") for r in reserved):
            raise ValueError(f"path '{v}' is reserved")
        return v

    @field_validator("output_schema")
    @classmethod
    def _valid_schema(cls, v: dict[str, Any]) -> dict[str, Any]:
        if v.get("type") not in ("string", "object"):
            raise ValueError("output_schema.type must be 'string' or 'object'")
        try:
            Draft202012Validator.check_schema(v)
        except SchemaError as e:
            raise ValueError(f"output_schema is not valid JSON Schema: {e}")
        return v

    @property
    def is_object(self) -> bool:
        """True when the workflow returns a JSON object."""
        return self.output_schema.get("type") == "object"

    @property
    def accepts_images(self) -> bool:
        """True when the workflow takes image input."""
        return "image" in self.input_requirements.content_types

    @property
    def accepts_text(self) -> bool:
        """True when the workflow takes text input."""
        return "text" in self.input_requirements.content_types


class Config(_Strict):
    """The complete server configuration."""

    llm: LLMConfig
    providers: dict[str, LLMConfig] = Field(default_factory=dict)
    jobs: JobsConfig = Field(default_factory=JobsConfig)
    state: StateConfig = Field(default_factory=StateConfig)
    workflows: list[WorkflowConfig] = Field(min_length=1)
    base_dir: Path = Field(default=Path("."), exclude=True)

    @model_validator(mode="after")
    def _cross_checks(self) -> "Config":
        names, paths = set(), set()
        for wf in self.workflows:
            if wf.name in names:
                raise ValueError(f"Duplicate workflow name: {wf.name}")
            if wf.path in paths:
                raise ValueError(f"Duplicate workflow path: {wf.path}")
            names.add(wf.name)
            paths.add(wf.path)
            if wf.provider and wf.provider not in self.providers:
                raise ValueError(
                    f"Workflow '{wf.name}' uses unknown provider "
                    f"'{wf.provider}'"
                )
        return self

    def llm_for(self, workflow: WorkflowConfig) -> LLMConfig:
        """Return the LLM endpoint a workflow should use."""
        if workflow.provider:
            return self.providers[workflow.provider]
        return self.llm


def load_config(path: str | os.PathLike | None = None) -> Config:
    """Load, substitute and validate the configuration file."""
    path = Path(path or os.environ.get("LLMINION_CONFIG", DEFAULT_CONFIG_PATH))
    if not path.exists():
        raise ConfigError(f"Configuration file not found: {path}")
    try:
        raw = yaml.safe_load(path.read_text())
    except yaml.YAMLError as e:
        raise ConfigError(f"Invalid YAML in {path}: {e}")
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must contain a mapping at the top level")
    data = substitute_env(raw)
    try:
        config = Config.model_validate(data)
    except ValueError as e:
        raise ConfigError(f"Invalid configuration in {path}:\n{e}")
    config.base_dir = path.parent.resolve()
    return config
