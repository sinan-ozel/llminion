# Docker Compose

The whole configuration can live inside the compose file, using `configs` with inline `content` (Docker Compose 2.23 or later):

```yaml
--8<-- "examples/docker-compose.yaml"
```

```bash
export LLM_BASE_URL=http://host.docker.internal:8080/v1
export LLM_MODEL=gemma4:e2b
docker compose up
```

The MCP endpoint is `http://localhost:8000/mcp` and the REST docs are at `http://localhost:8000/docs`.

Write `$${VAR}` inside `content`: Compose would otherwise substitute `${VAR}` itself, while llminion expands it when it starts.

To run several replicas, add a Redis service, set `state.redis.host` to it, and put a proxy in front. See [`state`](configuration.md#state-optional).
