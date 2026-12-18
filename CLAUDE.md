# CLAUDE.md — llminion

llminion serves prompt workflows defined in one YAML file as MCP tools (`/mcp`, FastMCP streamable-http) and asynchronous REST endpoints (FastAPI), both on port 8000. The config file is the whole server; the Helm chart's `values.yaml` `config:` block is rendered into it.

## Architecture

```
server/main.py         create_app(): FastAPI routes + FastMCP http_app mounted at /; --check
server/config.py       YAML load, ${VAR}/${VAR:-default} substitution, Pydantic validation (extra=forbid)
server/workflows.py    system prompt + schema instructions, OpenAI-SDK call, output guardrails
server/state.py        jobs and evaluation state: in process, or shared in Redis (synced-memory) with leases
server/jobs.py         job store, bounded concurrency, callback delivery with retries
server/api.py          REST routes, request/response models, OpenAPI examples + callbacks
server/mcp_tools.py    one tool per workflow; input model built from input_requirements
server/evaluation.py   evaluation parsing, expectation checks, background runner
server/__init__.py     __version__ (CI reads it by regex)
helm/llminion/         chart; keep Chart.yaml version/appVersion equal to __version__
```

Every dev operation runs through Docker Compose. Never install anything locally.

## Guardrails (must be kept)

All LLM output, whether it comes through MCP, REST or evaluation, goes through `apply_guardrails` in `server/workflows.py`:
- code fences removed: a wrapping fence for strings; exactly one block for objects
- strings trimmed: the result, or every string value inside an object
- objects must be JSON objects that validate against `output_schema`; JSON mode is requested

## Conventions

- Pydantic models with a `Field(description=...)` on every field, for both MCP inputs and REST models. pytest-openapi and pytest-mcp-tools fail on missing descriptions.
- Reject nulls. Optional fields default to a value and carry `not: {type: null}` (see `_no_null` in api.py and `_NOT_NULL` in mcp_tools.py). They are never `Optional[...]`.
- A REST validation error must keep FastAPI's 422 shape (`detail` is a list). Raise `RequestValidationError`, not `HTTPException(422, "string")`, on workflow routes. Lenient pytest-openapi validates 422 bodies against that schema.
- `/private/*` and `/mcp` are excluded from pytest-openapi (`--openapi-ignore`).

## Testing

All tests are black-box: call an endpoint, check the response. `tests/docker-compose.yaml` is the single environment:
- `redis` and two replicas, `llminion` and `llminion-2` (the root Dockerfile, sharing state through Redis), configured by `tests/llminion.yaml`
- `stub-llm` (`tests/stub-llm`): a fake OpenAI-compatible LLM, standard library only. It picks its answer by the workflow's system prompt and returns untidy output (padding, fences) so the guardrails run. Image requests take `STUB_IMAGE_LATENCY` (2 s) so evaluations stay "running" long enough to be watched and cancelled.
- `test`: pytest with `--mcp-tools` and `--openapi`; receives callbacks on `http://test:9000` (the test config allows only that host)

Add a workflow to `tests/llminion.yaml` to get its generated contract tests, and add its answer to `answer()` in the stub. pytest-mcp-tools calls tools with a 10 s timeout, so MCP examples must answer quickly.

The only real LLM call is `tests/integration` (its own compose, one server, `LLM_MAX_RETRIES=0`, endpoint from the gitignored `tests/.env`). CI runs it once after the stub suite passes, against Mistral; keep it to one call, since the free tier allows about 2 requests per minute.

Tasks: `test`, `integration`, `lint`, `reformat`, `helm-lint`, `inspector`, `validate-docs` (see `.vscode/tasks.json`).
