# llminion

llminion turns a prompt and an output schema, written in YAML, into an MCP tool and an asynchronous REST endpoint, with no code to write. Every answer is cleaned up and validated against your schema before anyone sees it.

In Kubernetes the chart's `values.yaml` *is* the server, so this file is a complete deployment:

```yaml
--8<-- "helm/llminion/examples/values-simple.yaml"
```

```bash
helm install llminion oci://ghcr.io/sinan-ozel/charts/llminion \
  --kube-context <context> -n llminion --create-namespace \
  -f values-simple.yaml
```

That gives you the MCP tool `extract_person` at `/mcp` and the endpoint `POST /v1/extract-person`. Both return `{"name": ..., "age": ...}`, validated against the schema.

```bash
curl -X POST http://llminion:8000/v1/extract-person \
  -H 'content-type: application/json' \
  -d '{"messages": [{"role": "user", "content": "Bob Lee is 44."}]}'
# {"job_id": "3f2b...", "status": "queued", "status_url": "/v1/jobs/3f2b..."}
```

The result is POSTed to your `callback_url`, or you poll `GET /v1/jobs/{job_id}`.

## Where next

- [Helm](helm.md): every chart setting in one values file, shared state, a GPU model server.
- [Docker Compose](docker-compose.md): the same server with its configuration inside the compose file.
- [Configuration reference](configuration.md), [REST API](rest-api.md), [MCP tools](mcp.md), [Output guardrails](guardrails.md), [Evaluation](evaluation.md).
