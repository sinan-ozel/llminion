# MCP Inspector

Runs llminion with the test configuration ([tests/llminion.yaml](../tests/llminion.yaml)) next to the [MCP Inspector](https://github.com/modelcontextprotocol/inspector), so you can call every workflow tool from a browser.

The LLM endpoint is read from `tests/.env` (copy [tests/.env.example](../tests/.env.example) if you don't have one).

## Usage

```bash
docker compose -f inspector/docker-compose.yaml up --build
```

Or use the VS Code task **inspector**.

- **Inspector UI**: http://localhost:6274
- **REST API docs (Swagger)**: http://localhost:8000/docs
- **MCP endpoint**: http://localhost:8000/mcp

Stop with:

```bash
docker compose -f inspector/docker-compose.yaml down
```
