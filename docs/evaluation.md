# Evaluation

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

