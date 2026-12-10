← [Back to README](../README.md)

# Development

Requirements: Python 3.14 (matches the Docker base image and CI — a
`.python-version` file is included for pyenv users). Python 3.12+ works but
is not tested.

```bash
pip install -e ".[dev]"
pytest
```

The unit and route tests make no live network calls and never launch a
real browser — every adapter's `fetch()` takes injectable `http_get` /
`html_renderer` parameters, and tests pass in fakes/fixtures. Two
deliberate exceptions: `tests/web/e2e/` drives a real Chromium against a
local server (run `playwright install --with-deps chromium` first), and
`tests/integration/` hits live sites but is skipped unless its env vars are
set. Tests need PostgreSQL: `pytest-postgresql` starts a throwaway server
from locally installed PostgreSQL binaries, or point it at an existing one
with `PGTEST_HOST` / `PGTEST_PORT` / `PGTEST_USER` / `PGTEST_PASSWORD`.

Run the app locally without Docker (requires a running PostgreSQL instance):

```bash
export DATABASE_URL=postgresql://careerspyder:dev@localhost:5432/careerspyder
export ADMIN_USERNAME=admin
export ADMIN_PASSWORD=changeme
export SECRET_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")
export PUBLIC_BASE_URL=http://localhost:8080
export SMTP_PASSWORD=dummy   # only needed if a run finds something to email
uvicorn app.web.main:app --reload --port 8080
```

`playwright install --with-deps chromium` is required locally if you want
to exercise `linkedin`, `indeed`, or a `generic_html` source with
`render_js: true` outside the Docker image (which installs it during
build).

## CI & security

Every pull request runs `ci.yml`'s jobs: `lint` (Ruff), `typecheck` (mypy), `test` (pytest, against a PostgreSQL 17 service, including the Playwright e2e suite), `integration-test` (`pytest -m integration`), `dependency-audit` (pip-audit), and `trivy-fs` (Trivy filesystem/dependency scan). `docker.yml`'s `build-scan-smoketest` job builds the image, lints the Dockerfile (hadolint), runs a Trivy CRITICAL/HIGH container scan, and smoke-tests all public routes. Both Playwright jobs install Chromium through the shared `.github/actions/install-playwright` composite action, which restores the browser from the Actions cache and only falls back to apt (`playwright install-deps`) if Chromium can't launch with the runner's preinstalled libraries, so an Ubuntu mirror outage doesn't fail CI ([#286](https://github.com/jasonkryst/CareerSpyder/issues/286)). `codeql.yml` runs CodeQL SAST on push/PR and weekly on a schedule. All Trivy and CodeQL findings are uploaded as SARIF to the repository's **Security → Code scanning** dashboard.

`master` is protected by a repository ruleset: merges require `lint`, `typecheck`, `test`, `dependency-audit`, `build-scan-smoketest`, and CodeQL to pass, high-or-higher CodeQL/Trivy alerts block the merge, and force-pushes and branch deletion are rejected.

[Dependabot](https://docs.github.com/en/code-security/dependabot) automatically opens weekly PRs for pip, GitHub Actions, and Docker base-image updates. All Dependabot PRs go through the same CI gates before merging.
