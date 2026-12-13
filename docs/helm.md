# Helm

The chart is published as an OCI artifact on the GitHub Container Registry, next to the image on Docker Hub:

```bash
helm install llminion oci://ghcr.io/sinan-ozel/charts/llminion \
  --version <version> \
  --kube-context <context> -n llminion --create-namespace \
  -f my-values.yaml
```

The chart version equals the image version. Everything under `config:` is rendered verbatim into the server's `llminion.yaml`; changing it rolls the pods.

## A complete values file

This one shows every setting of the chart. Delete what you do not need.

```yaml
--8<-- "helm/llminion/examples/values-full.yaml"
```

## Shared state

The chart runs a small Redis (`redis.enabled: true`, no persistence, no password) and points `config.state.redis` at it, so the default `replicaCount: 2` works: jobs and evaluations are shared by all pods. Only llminion pods may reach Redis (a NetworkPolicy; your cluster's network plugin must enforce it, k3s does). Restarting Redis loses the state in flight: running jobs are reported as failed.

To use your own Redis, set `redis.enabled: false` and `redis.external.host`. With no Redis at all, set `replicaCount: 1`. See [`state`](configuration.md#state-optional).

## A model on a GPU in the same release

```yaml
--8<-- "helm/llminion/examples/values-gpu.yaml"
```

The `nvidia.com/gpu` limit is what schedules the pod onto a GPU node, so the cluster needs the NVIDIA device plugin or GPU operator. The model server uses the `Recreate` strategy so that an upgrade does not wait for a GPU that the old pod still holds.
