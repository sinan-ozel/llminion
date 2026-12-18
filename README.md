![CI/CD](https://github.com/sinan-ozel/llminion/actions/workflows/ci.yaml/badge.svg?branch=main)
![Docker Hub](https://img.shields.io/docker/v/sinanozel/llminion?label=Docker%20Hub)
![License](https://img.shields.io/github/license/sinan-ozel/llminion.svg)

# llminion

**Prompt workflows defined in YAML, served as MCP tools and asynchronous REST endpoints.**

Write a prompt and an output schema in one config file. llminion serves that workflow two ways:

- an **MCP tool** at `/mcp`, which agents call synchronously, and
- an **asynchronous REST endpoint**: you POST a request and get a job id, and the result is POSTed to your callback URL (or you poll for it).

The config file is the whole server. In Kubernetes, the Helm chart's `values.yaml` is that config, so a values file fully defines a deployment. There is no code to write.

```yaml
llm:
  base_url: http://llama-server:8080/v1   # any OpenAI-compatible endpoint
  model: gemma4:e2b

workflows:
  - name: extract_person
    path: /v1/extract-person
    description: Extracts the name and age of the person described in the text as JSON.
    output_schema:
      type: object
      properties:
        name: {type: string, description: The person's full name.}
        age:  {type: integer, description: The person's age in years.}
      required: [name, age]
    prompt: |
      The user message describes one person.
      Extract their full name and their age in years.
```

This gives you the MCP tool `extract_person` and the endpoint `POST /v1/extract-person`. Both always return `{"name": ..., "age": ...}`, validated against the schema.

---

## Quickstart

```bash
docker run -p 8000:8000 \
  -v $PWD/llminion.yaml:/config/llminion.yaml:ro \
  sinanozel/llminion
```

- MCP endpoint: `http://localhost:8000/mcp` (streamable HTTP)
- REST docs: `http://localhost:8000/docs`, and the spec at `/openapi.json`
- Health: `http://localhost:8000/health`

To keep the configuration inside a Docker Compose file instead of a separate file, see [examples/docker-compose.yaml](examples/docker-compose.yaml). The full documentation is in [docs/](docs/index.md).

To check a config without starting the server:

```bash
docker run --rm -v $PWD/llminion.yaml:/config/llminion.yaml:ro \
  sinanozel/llminion python -m server.main --check
```

---

## Output guardrails

Every LLM answer goes through the same guardrails before anyone sees it, whether it came through MCP, REST or an evaluation:

| Output type | What happens |
|---|---|
| any | Empty output is an error (`empty_response`). That usually means a thinking model used up `max_tokens`. |
| `string` | If the whole answer is wrapped in a ```` ``` ```` code fence, the fence is removed. The result is trimmed of surrounding whitespace. |
| `object` | JSON mode is requested from the LLM. Exactly one fenced block (```` ```json ```` preferred) is unwrapped; more than one is an error (`multiple_blocks`). The text must parse as JSON (`invalid_json`) and be an object (`not_an_object`). Every string value inside is trimmed. The object must validate against `output_schema` (`schema_mismatch`). |

The prompt is sent as the system message, with format instructions appended automatically. For objects, the instructions include an example JSON built from the schema. You don't need to describe the output format in your prompt.

---

## Configuration reference

The server reads `$LLMINION_CONFIG` (default `/config/llminion.yaml`). Any string value can reference environment variables as `${VAR}` or `${VAR:-default}`. If a referenced variable is unset and has no default, startup fails. Unknown keys are rejected.

### `llm` (required) and `providers` (optional)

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

### `jobs` (optional)

| Field | Default | Meaning |
|---|---|---|
| `max_concurrency` | `2` | REST jobs that may call the LLM at the same time |
| `retention` | `1000` | Finished jobs kept for polling (without `state.redis`; otherwise see `state.job_ttl`) |
| `callback_timeout` | `10` | Seconds per callback POST |
| `callback_retries` | `3` | Attempts per callback, with exponential backoff |
| `callback_allowed_hosts` | `[]` | If set, a `callback_url` whose host is not listed is rejected with 422 (SSRF protection) |

### `state` (optional)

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

### `workflows` (required, at least one)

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
| `evaluation` | no | Test cases you can run on the server (see [Evaluation](#evaluation)) |

---

## MCP tools

Each workflow is one tool, named after the workflow. Its input is a single `input` object:

| Workflow takes | `input` fields |
|---|---|
| text | `text` (string, required) |
| image | `images` (list of http(s) or `data:` URLs, at least one), `text` (optional) |
| text + image | `text` (required) and `images` (required) |

Null values are rejected. The tool returns structured content: the object itself for `object` workflows, or `{"result": "..."}` for `string` workflows. Failures are tool errors such as `invalid_json: LLM returned invalid JSON: ...`.

---

## REST API

### Submit: `POST {workflow.path}` returns `202 Accepted`

```json
{
  "messages": [{"role": "user", "content": "Alice Smith turned 31 last week."}],
  "callback_url": "https://my-service.example/hooks/llminion",
  "temperature": 0,
  "max_tokens": 1024
}
```

`messages` uses the OpenAI chat format. `content` is either a string or a list of `{"type": "text", "text": ...}` and `{"type": "image_url", "image_url": {"url": ...}}` parts. Only `messages` is required. Invalid input, including `null` values, returns 422.

```json
{"job_id": "3f2b...", "workflow": "extract_person", "status": "queued", "status_url": "/v1/jobs/3f2b..."}
```

### Receive: callback or polling

When the job finishes, the **job object** is POSTed to `callback_url`. A non-2xx answer is retried. `GET /v1/jobs/{job_id}` returns the same object at any time:

```json
{
  "job_id": "3f2b...",
  "workflow": "extract_person",
  "status": "succeeded",
  "created_at": "2026-01-01T12:00:00+00:00",
  "finished_at": "2026-01-01T12:00:02+00:00",
  "result": {"name": "Alice Smith", "age": 31},
  "error": null,
  "usage": {"prompt_tokens": 56, "completion_tokens": 12, "total_tokens": 68}
}
```

`status` is `queued`, `running`, `succeeded` or `failed`. On failure, `error` is `{type, message, llm_response}`, with the raw LLM output included for debugging. Each workflow's callback payload is documented under `callbacks` in `/openapi.json`.

Without `state.redis`, jobs live in the process: they are lost on restart, so run a single replica. With it, jobs are shared by all replicas (see [`state`](#state-optional)).

---

## Evaluation

A workflow can declare test cases, which you run on the server against the live LLM. They go through the same prompt and guardrails as real calls.

```yaml
evaluation:
  repeat: 2          # runs per case
  threshold: 2       # runs that must pass for the case to pass
  cases:
    - id: calories-label-180
      steps:
        - input:
            image_path: images/nutrition_label.jpeg   # relative to the config file; or image_url
            # prompt: "text input"  /  prompt_path: file.md
            max_tokens: 2048
          expectations:
            - type: oneOf
              values:
                - {calories: 180, serving_size: 40.0, unit: g}
                - {calories: 180, serving_size: 2.0, unit: pieces}
```

Expectation types:

- `equals`: dict keys with a `null` value are ignored, and extra keys fail.
- `oneOf`: a list of `values`; passes if any one matches.
- `contains` and `regex`: checked against the text form of the result.
- `in_range`: `min` and `max`.
- `approx_pct`: `value` and `tolerance_pct`.

A guardrail failure counts as a failed run. If the LLM can't be reached, the evaluation stops with status `error`.

| Endpoint | |
|---|---|
| `POST /private/evaluate{path}` | Start (201). Returns 404 for an unknown workflow, 409 if already running, 422 if there are no cases. |
| `GET /private/evaluate{path}/results` | `idle` / `running` / `completed` / `cancelled` / `error`, with `results` |
| `POST /private/cancel-evaluation` | `{"workflow_path": "/v1/..."}`. Returns 404 if nothing is running. |
| `GET /private/v1/workflows` | Lists the workflows and whether each has an evaluation |

---

## Helm

```bash
helm install llminion oci://ghcr.io/sinan-ozel/charts/llminion --version <version> -f my-values.yaml
```

The chart is published to the GitHub Container Registry on every stable release, at the same version as the image. [helm/llminion/examples/values-full.yaml](helm/llminion/examples/values-full.yaml) is a complete values file with every setting.

Everything under `config:` in [helm/llminion/values.yaml](helm/llminion/values.yaml) is rendered verbatim into the server's `llminion.yaml`. That includes the LLM endpoint, providers, jobs settings and workflows. Changing it rolls the pod.

```yaml
config:
  llm:
    base_url: http://llama-server:8080/v1
    model: gemma4:e2b
    api_key: ${LLM_API_KEY:-}
  workflows:
    - name: summarize_text
      path: /v1/summarize-text
      description: Summarizes the given text.
      output_schema: {type: string}
      prompt: Summarize the user message in less than 50 words.

llmApiKey:            # becomes $LLM_API_KEY
  existingSecret: my-llm-secret
  key: api-key
```

Use `env` for other `${VAR}` references. Use `extraVolumes` / `extraVolumeMounts` for files such as evaluation images under `/config`.

### Shared state

The chart runs a small Redis (`redis.enabled: true`, no persistence, no password) and points `config.state.redis` at it, so the default `replicaCount: 2` works: jobs and evaluations are shared by both pods. Only llminion pods may reach Redis (a NetworkPolicy; your cluster's network plugin must enforce it, k3s does). Restarting Redis loses the state in flight: running jobs are reported as failed. To use your own Redis, set `redis.enabled: false` and `redis.external.host`. Without any Redis, set `replicaCount: 1`.

### Running the model on a GPU in the same release

`llamacpp.enabled: true` adds a llama.cpp model server (the `sinanozel/llama.cuda.6gb` image, one tag per baked-in model) next to llminion and points `config.llm.base_url` and `config.llm.model` at it. Everything else under `config.llm` still applies.

```bash
helm upgrade --install llminion helm/llminion \
  --kube-context <context> -n llminion --create-namespace \
  -f helm/llminion/examples/values-gpu.yaml
```

The cluster needs the NVIDIA device plugin (or GPU operator). The model pod requests `nvidia.com/gpu: 1`, which is what schedules it onto a GPU node, and uses the `Recreate` update strategy, because a rolling update would wait forever for the GPU the old pod still holds. Set `llamacpp.runtimeClassName: nvidia` if your cluster needs a RuntimeClass, and `llamacpp.nodeSelector` / `llamacpp.tolerations` to pick the GPU node. The pod gets 10 minutes to load the model before it is restarted.

---

## Development

The only requirement is **Docker**. Every task runs in a container and has a matching VS Code task.

| Task | Command |
|---|---|
| test | `docker compose -f tests/docker-compose.yaml up --build --abort-on-container-exit --exit-code-from test` |
| integration | `docker compose -f tests/integration/docker-compose.yaml up --build --abort-on-container-exit --exit-code-from test` (real LLM from `tests/.env`) |
| lint | `docker compose -f lint/docker-compose.yaml up --build --abort-on-container-exit --exit-code-from linter` |
| reformat | `docker compose -f reformat/docker-compose.yaml up --build --abort-on-container-exit --exit-code-from reformat` |
| helm-lint | `docker compose -f helm-lint/docker-compose.yaml run --rm --build check-config` |
| inspector | `docker compose -f inspector/docker-compose.yaml up --build`, then open http://localhost:6274 |

### Tests

The tests are black-box. A single environment, [tests/docker-compose.yaml](tests/docker-compose.yaml), starts the server configured by [tests/llminion.yaml](tests/llminion.yaml). That server calls [tests/stub-llm](tests/stub-llm/src/stub_llm.py), a fake OpenAI-compatible LLM that recognizes each test workflow by its prompt and answers with untidy output (whitespace, code fences) for the guardrails to clean up. The suite needs no model, no key and no network.

The environment also runs Redis and **two replicas** of the server that share it, exactly like the chart.

The test runner only talks HTTP to the server:

- Hand-written tests (`tests/test_*.py`) submit jobs and wait for the callback. The callback goes to a receiver in the test container at `http://test:9000`. The tests also poll jobs, call MCP tools, and run, conflict-check and cancel evaluations, including a job or evaluation started on one replica and read or cancelled on the other.
- [pytest-mcp-tools](https://github.com/sinan-ozel/pytest-mcp-tools) generates contract tests for every MCP tool from its schema and examples.
- [pytest-openapi](https://github.com/sinan-ozel/pytest-openapi) generates contract tests for every REST endpoint from `/openapi.json`.

Adding a workflow to `tests/llminion.yaml` automatically adds its contract tests. Teach the stub its answer in `answer()` in [tests/stub-llm/src/stub_llm.py](tests/stub-llm/src/stub_llm.py); otherwise the stub returns the example JSON from the format instructions, or `ok`.

The **integration test** ([tests/integration](tests/integration/test_real_llm.py)) is the one test against a real LLM: a single `extract_person` call, with retries off. Its endpoint comes from `tests/.env`:

```bash
cp tests/.env.example tests/.env   # LLM_BASE_URL, LLM_MODEL, optional LLM_API_KEY
docker compose -f tests/integration/docker-compose.yaml up --build --abort-on-container-exit --exit-code-from test
```

### CI/CD

[.github/workflows/ci.yaml](.github/workflows/ci.yaml): reformat, then lint and test; helm-lint; validate docs; then publish on `main`: the image to Docker Hub and, on a stable release, the Helm chart to `oci://ghcr.io/sinan-ozel/charts/llminion`. The CI jobs run the same compose files as the VS Code tasks. A stable release happens when `__version__` in [server/__init__.py](server/__init__.py) is above the last tag. The test job runs the suite against the stub LLM. After it passes, the integration job writes `tests/.env` for Mistral's API (`ministral-8b-latest`, key from the secret `MISTRAL_API_KEY`) and runs the integration test: one LLM call per pipeline. Publishing waits for both. See [.github/SECRETS.md](.github/SECRETS.md).

### Layout

```
server/
  main.py         app factory (REST + MCP on :8000), --check
  config.py       YAML loading, ${VAR} substitution, validation
  workflows.py    prompt building, LLM call, output guardrails
  state.py        jobs and evaluation state: in process, or shared in Redis
  jobs.py         async jobs + callbacks
  api.py          REST routes and OpenAPI docs
  mcp_tools.py    one MCP tool per workflow
  evaluation.py   evaluation parsing, expectations, runner
helm/llminion/    Helm chart (values.yaml = server config)
tests/            black-box suite + llminion.yaml + images
```

## License

MIT
