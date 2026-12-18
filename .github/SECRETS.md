# Required GitHub Secrets

Set these at **Settings → Secrets and variables → Actions → New repository secret**.

---

## `DOCKERHUB_USERNAME`

Your Docker Hub username. Used to tag and push the image:
```
<DOCKERHUB_USERNAME>/llminion:<version>
```

## `DOCKERHUB_TOKEN`

A Docker Hub **access token** (not your account password).

To create one:
1. Log in to [hub.docker.com](https://hub.docker.com)
2. Go to **Account Settings → Personal access tokens → Generate new token**
3. Give it **Read & Write** scope
4. Copy the token — it is only shown once

---

## `GITHUB_TOKEN`

Automatically provided by GitHub Actions. No setup required.

Used for:
- Committing reformatted code back to branches
- Pushing git tags on stable releases
- Creating GitHub Releases
- Deploying docs to GitHub Pages
- Pushing the Helm chart to the GitHub Container Registry (`ghcr.io`); no account or secret of its own. The first push creates the package as private: make it public once under your profile → Packages → `charts/llminion` → Package settings → Change visibility

---

## Notes

- The publish job only runs on pushes to `main` when code in `server/`, `helm/`, the `Dockerfile` or `README` has changed since the last tag.
- To trigger a **stable** release: bump `__version__` in `server/__init__.py` above the last git tag, then merge to `main`.
- Without `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` the publish job will fail. The reformat, lint, test, and validate-docs jobs are unaffected.

---

## LLM for the integration test

The test job needs no LLM: it runs against `tests/stub-llm`. After it passes,
the integration job makes **one** call to Mistral's API through the
`extract_person` workflow (retries off), so the free tier's rate limits do
not matter.

| Name | Kind | Value |
|---|---|---|
| `MISTRAL_API_KEY` | repository **secret** | required; create it in the Mistral console |
| `LLM_MODEL` | repository **variable** | optional; default `ministral-8b-latest` (must accept JSON mode) |

Check a model's limit before choosing it: Mistral reports it in the
`x-ratelimit-limit-req-minute` response header, and some free-tier models
(for example `mistral-small-latest`) have a limit of 0.

Secrets are not available to pull requests from forks, so the integration job
fails there with a clear message; the test job still runs.

---

## `PAGES_TOKEN` (optional)

The first stable release creates the `gh-pages` branch (with `mike`) and then asks GitHub to serve it. The built-in `GITHUB_TOKEN` may not be allowed to switch GitHub Pages on. If the "Enable GitHub Pages" step warns, either enable Pages once by hand (**Settings → Pages → Deploy from a branch → `gh-pages`, `/ (root)`**), or add this secret:

1. **Settings → Developer settings → Fine-grained tokens → Generate new token**
2. Repository access: only this repository
3. Repository permissions: **Pages: Read and write**, **Administration: Read and write**
4. Save it as the repository secret `PAGES_TOKEN`
