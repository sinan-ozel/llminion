# MCP tools

Each workflow is one tool, named after the workflow. Its input is a single `input` object:

| Workflow takes | `input` fields |
|---|---|
| text | `text` (string, required) |
| image | `images` (list of http(s) or `data:` URLs, at least one), `text` (optional) |
| text + image | `text` (required) and `images` (required) |

Null values are rejected. The tool returns structured content: the object itself for `object` workflows, or `{"result": "..."}` for `string` workflows. Failures are tool errors such as `invalid_json: LLM returned invalid JSON: ...`.

