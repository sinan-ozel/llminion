# Output guardrails

Every LLM answer goes through the same guardrails before anyone sees it, whether it came through MCP, REST or an evaluation:

| Output type | What happens |
|---|---|
| any | Empty output is an error (`empty_response`). That usually means a thinking model used up `max_tokens`. |
| `string` | If the whole answer is wrapped in a ```` ``` ```` code fence, the fence is removed. The result is trimmed of surrounding whitespace. |
| `object` | JSON mode is requested from the LLM. Exactly one fenced block (```` ```json ```` preferred) is unwrapped; more than one is an error (`multiple_blocks`). The text must parse as JSON (`invalid_json`) and be an object (`not_an_object`). Every string value inside is trimmed. The object must validate against `output_schema` (`schema_mismatch`). |

The prompt is sent as the system message, with format instructions appended automatically. For objects, the instructions include an example JSON built from the schema. You don't need to describe the output format in your prompt.

