# REST API

## Submit: `POST {workflow.path}` returns `202 Accepted`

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

## Receive: callback or polling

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

Without `state.redis`, jobs live in the process: they are lost on restart, so run a single replica. With it, jobs are shared by all replicas (see [`state`](configuration.md#state-optional)).

