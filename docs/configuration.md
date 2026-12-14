# Configuration reference

The server reads `$LLMINION_CONFIG` (default `/config/llminion.yaml`). Any string value can reference environment variables as `${VAR}` or `${VAR:-default}`. If a referenced variable is unset and has no default, startup fails. Unknown keys are rejected.

## `llm` (required) and `providers` (optional)

```yaml
llm:
  base_url: ${LLM_BASE_URL}   # OpenAI-compatible /v1 base URL
  model: ${LLM_MODEL}
  api_key: ${LLM_API_KEY:-}   # optional
  timeout: 150                # seconds per LLM call
  max_retries: 2              # repeats after a 429, 5xx, timeout or connection error
  min_interval: 0             # least seconds between two LLM calls (rate-limited providers)
  extra_body: {}              # merged into every completion request

providers:                    # optional named endpoints, same fields as llm
  vision:
    base_url: http://vision:8080/v1
    model: gemma4:e4b
```

A workflow uses `llm` unless it sets `provider: <name>`.

## `jobs` (optional)

| Field | Default | Meaning |
|---|---|---|
| `max_concurrency` | `2` | REST jobs that may call the LLM at the same time |
| `retention` | `1000` | Finished jobs kept for polling (without `state.redis`; otherwise see `state.job_ttl`) |
| `callback_timeout` | `10` | Seconds per callback POST |
| `callback_retries` | `3` | Attempts per callback, with exponential backoff |
| `callback_allowed_hosts` | `[]` | If set, a `callback_url` whose host is not listed is rejected with 422 (SSRF protection) |

## `state` (optional)

Where jobs and evaluation status are kept. Without `redis`, they live in the process: they are lost on restart and you must run one replica. With `redis`, every replica sees every job and evaluation (through [synced-memory](https://pypi.org/project/synced-memory/)), so you can scale out and restart freely.

| Field | Default | Meaning |
|---|---|---|
| `redis.host` | none | Redis or DragonflyDB host. Empty or unset keeps state in the process (so `host: ${REDIS_HOST:-}` works) |
| `redis.port` | `6379` | |
| `redis.password` | none | |
| `redis.db` | `0` | Database number |
| `redis.ssl` | `false` | Connect over TLS |
| `job_ttl` | `86400` | Seconds a finished job stays pollable (instead of `jobs.retention`) |
| `lease_ttl` | `30` | A running job or evaluation is kept alive by its replica every `lease_ttl / 3` seconds. If its replica dies, it is reported as failed (jobs: error type `interrupted`) after this many seconds |

A job runs on the replica that accepted it; any replica answers `GET /v1/jobs/{id}`. An evaluation runs on the replica that started it; any replica can report it, refuse a second start with 409, or cancel it.

## `workflows` (required, at least one)

| Field | Required | Description |
|---|---|---|
| `name` | yes | Identifier and MCP tool name: letters, digits, `_`, `-`; 64 characters at most |
| `path` | yes | REST path, e.g. `/v1/extract-person`. `/mcp`, `/health`, `/private`, `/v1/jobs` and `/docs` are reserved. |
| `description` | yes | Shown in the MCP tool list and the OpenAPI docs |
| `output_schema` | yes | JSON Schema; `type` must be `string` or `object` |
| `prompt` or `execution` | yes | `prompt: ...` is shorthand for `execution: {type: prompt, prompt: ...}` |
| `provider` | no | Name of an entry under `providers` |
| `temperature` | no | Default `0.7`; a REST request can override it |
| `max_tokens` | no | Default `4096`; a REST request can override it |
| `timeout` | no | Overrides the provider's timeout |
| `input_requirements` | no | `content_types: [text]` (default), `[image]` or `[text, image]`, plus a `description`. This sets the MCP tool's input fields. |
| `examples` | no | List of `{text, image_path, image_url}`. These become the MCP tool's `inputSchema.examples` and the OpenAPI request example. `image_path` is relative to the config file. |
| `evaluation` | no | Test cases you can run on the server (see [Evaluation](evaluation.md)) |

