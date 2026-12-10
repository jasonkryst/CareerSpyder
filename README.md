# CareerSpyder

CareerSpyder is a self-hosted job search assistant. It periodically checks a
list of company career pages, ATS platforms, and job boards for new postings
matching your interests, dedupes them against everything it's already seen,
and emails you a digest of what's new. You maintain the list of sources
through a small web UI — no code changes are needed to add a new source of a
type CareerSpyder already supports.

It runs as a single long-lived Docker container: one process serves both
the web UI and the daily background scrape, with no external cron
dependency and no separate frontend build.

## Features

- **Eleven source types**, one adapter each:
  - `greenhouse` / `lever` / `infor` / `healthcaresource` / `talentbrew` /
    `workday` / `phenompeople` / `findly` — call each ATS/career-site
    platform's own JSON API directly. No HTML parsing, no browser; stable
    and low-maintenance.
  - `generic_html` — fetch any careers page via plain HTTP (or a headless
    Chromium render when the page needs JavaScript) and extract listings
    with CSS selectors you define.
  - `linkedin` / `indeed` — best-effort, Playwright-based scraping of public
    job search result pages. Explicitly fragile (blocking, layout changes,
    CAPTCHAs); isolated so their breakage never affects the other sources.
  - See [Sources field reference](docs/configuration.md#sources) for per-type required fields.
- **Per-source keyword filters** — optional `include_keywords` /
  `exclude_keywords` on every source, matched case-insensitively against the
  job's title, company, and location.
- **Platform auto-detect** — paste a careers-page URL into the source form
  and CareerSpyder recognizes the ATS platform and pre-fills the type and
  fields; unrecognized platforms can be reported as a GitHub issue in one
  click (see `GITHUB_TOKEN`).
- **Per-source failure isolation** — one source erroring out (site down,
  selector no longer matches, platform blocked the request) never blocks
  the others; failures are logged and surfaced in the run history and in
  the digest email.
- **Dedup that persists** — every job is keyed by the platform's own job ID
  where one exists (Greenhouse, Lever, HealthcareSource, TalentBrew,
  Workday, PhenomPeople, Findly), the job's own URL (LinkedIn, Indeed), or
  a composite of company + title + link/location for platforms with
  neither (`generic_html`, Infor) — so a job is only ever reported "new"
  once, even across container restarts.
- **Job lifecycle tracking** — the `/jobs` page shows every job ever
  found, when it was first seen, when it was marked removed (its source
  scraped successfully without it, the source was deleted, or its posting
  URL now returns 404/410), and whether it was included in a digest email.
  Jobs can be given a status, flagged as duplicates, and given a manual
  location override.
- **Email digest** — sent only when a run finds at least one new job or at
  least one source failure; a clean run with nothing to report stays
  silent. Each job line shows its status when one is set and its source;
  the email also includes the run's search timestamp and, if
  `PUBLIC_BASE_URL` is configured, a link back to the `/jobs` page.
- **Server-rendered web UI** — dashboard, run history, source management
  (add/edit/delete with a live "test this source" preview before saving),
  and settings — no SPA and no JS build step. Small amounts of inline
  JavaScript handle progressive enhancements (status saves without a page
  reload, dashboard auto-refresh, confirm dialogs).
- **Multi-user, invite-only** — an admin invites users by link; each user
  has their own sources, jobs, run history, and settings. Self-service
  password change and email-based password reset.
- **Settings: Email, Data, and Preferences tabs** — `/settings/email` holds
  the SMTP transport config; `/settings/data` adds a job-cache clear
  (clearing it makes the next run re-report every currently known job as
  new, which can trigger a large digest email) and `settings.json`
  import/export of your sources and preferences (import adds or updates
  sources by id and never deletes existing ones; export downloads the
  current set); `/settings/preferences` holds the Light/Dark/System
  theme choice plus which days to check for jobs, whether a still-listed
  job is resent in every digest or only ever emailed once, one or
  more digest recipient addresses, and whether Not Interested jobs are
  hidden from the jobs map (on by default).
- **PostgreSQL backend with Alembic migrations** — all state (jobs, runs,
  settings, sources, users) lives in a PostgreSQL 17 database on a named
  Docker volume. Schema changes are applied automatically at startup via
  Alembic.

## Quick start (Docker)

```bash
git clone <this repo>
cd CareerSpyder
docker build -t careerspyder:latest .
```

Copy `.env.example` to `.env` (gitignored — never commit real credentials)
and fill in at least your SMTP password:

```bash
cp .env.example .env
```

Then:

```bash
docker compose up -d
```

Open `http://localhost:32600/`, add a source or two under **Sources**, and
click **Run now** on the dashboard to trigger an immediate scrape. The
scheduler will otherwise run once a day on the `RUN_CRON` schedule in `TZ`.

For the full list of environment variables see
[docs/configuration.md](docs/configuration.md); for running the published
image in production, backups, and reverse-proxy setup see
[docs/deployment.md](docs/deployment.md).

## Documentation

| Doc | What's in it |
|---|---|
| [Usage guide](docs/USAGE.md) | Walkthrough of the web UI and example values for every source type (also in-app at `/guide`). |
| [Configuration](docs/configuration.md) | Environment variables, the per-type source field reference, and how secrets are handled. |
| [Deployment](docs/deployment.md) | Published Docker images, the two compose files, backups, running behind a reverse proxy, resetting a password without email. |
| [Web UI reference](docs/web-ui.md) | What each page does. |
| [Architecture](docs/architecture.md) | Component diagram, what each layer is responsible for, and the project layout. |
| [Development](docs/development.md) | Local setup, running the tests, and the CI and security checks every PR goes through. |

## Further reading

- [CHANGELOG.md](CHANGELOG.md) — what's shipped so far.
- [ROADMAP.md](ROADMAP.md) — known limitations not yet filed as issues.
- [docs/issue-tiers.md](docs/issue-tiers.md) — open GitHub issues ranked
  by impact and effort.
- [SECURITY.md](SECURITY.md) — security model, vulnerability reporting,
  and accepted residual risks.
- [docs/third-party-notices.md](docs/third-party-notices.md) — licences
  for bundled data (the common-password list) and external services.
- [docs/audits/](docs/audits/) — dated security, accessibility,
  performance, and feature audits; still-open findings are tracked in
  ROADMAP.md or as GitHub issues.
- [AGENTS.md](AGENTS.md) — conventions and commands for AI coding agents
  working in this repo.
- `docs/superpowers/specs/2026-08-09-careerspyder-design.md` — the original
  design spec.
- `docs/superpowers/plans/2026-08-09-careerspyder-v1.md` — the task-by-task
  implementation plan this codebase was built from (includes documented
  deviations discovered during implementation).
