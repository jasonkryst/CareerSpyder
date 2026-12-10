← [Back to README](../README.md)

# Architecture

```
                    ┌──────────────────┐
                    │  Web UI (FastAPI) │◄──── you, via browser
                    │  dashboard/config │
                    │  /settings        │
                    └─────────┬────────┘
                              │ triggers / reads
                              v
Scheduler (daily) -> Orchestrator -> Adapters (per source type)
                            |
                            v
                     Dedup Store (PostgreSQL: jobs, runs, settings, sources, users)
                            |
                            v (new jobs + failed sources)
                     Digest Builder -> Emailer (SMTP)
```

The web UI and the scheduler run inside the same FastAPI process — the
scheduler is an in-process APScheduler background job, not a separate
service. There is one container, one process.

| Layer | Module(s) | Responsibility |
|---|---|---|
| Adapters | `app/adapters/*.py` | Fetch + normalize one source type into `Job` objects. Every adapter has the shape `fetch(source, **injectable_io) -> list[Job]`, so tests can inject fakes instead of hitting the network or a real browser. |
| Orchestrator | `app/orchestrator.py` | Runs every configured source, applies keyword filters, dedupes across sources within a run, dedupes against PostgreSQL, and records run history. After the scrape it geocodes new locations and runs the URL checker. Serializes concurrent runs with a lock so an overlapping "Run now" and daily cron can't double-report jobs. |
| URL checker | `app/checker.py` | HEADs each active job's URL (8 workers, 60 s overall budget, through the SSRF guard) and marks jobs whose posting returns 404/410 as removed. |
| Geocoding | `app/geocoding/` | Resolves job locations to coordinates for the map and the zip/radius filter. Provider chosen by `GEOCODER_PROVIDER` (default Nominatim). |
| Dedup store | `app/db.py` | PostgreSQL: `jobs` (seen-before keys, status), `runs` (history), `settings` (SMTP host/port/from, recipient list, check days, resend flag, hide-Not-Interested-on-map flag — **not** the password, see [Secrets](configuration.md#secrets)), `sources` (per-user source list, stored as JSONB), `users` (login credentials, roles), `invite_tokens` (registration links). |
| Digest | `app/digest.py` | Builds an HTML email body from "new jobs this run" (grouped by company, showing each job's status/source when set) and "sources that failed this run," plus the run's search timestamp and an optional "View all jobs" link. Returns `None` (no email sent) when there are no new jobs and no failures. All scraped text is HTML-escaped before landing in the email. |
| Emailer | `app/emailer.py` | Sends the digest via SMTP — STARTTLS, or implicit TLS on port 465 — with certificate verification and a 30 s timeout. |
| Scheduler | `app/scheduler.py` | APScheduler cron job on the `RUN_CRON` schedule in `TZ`, with a one-hour misfire grace window plus a startup check that triggers a catch-up run if today's scheduled run was missed (e.g. the container was down). Skips the scan and email entirely on days not selected in Preferences. Swallows and logs any email-send failure so a bad SMTP config can never crash the process or block future runs. |
| Web UI | `app/web/*.py` + `app/web/templates/*.html` | FastAPI routes + Jinja2 templates for `/`, `/jobs`, `/jobs/map`, `/sources`, `/settings`, `/users`, `/guide`, and the auth pages. Middleware adds security headers, CSRF origin checks, and a host allowlist; login and other sensitive endpoints are rate-limited. |

## Project structure

```
app/
  models.py            Job dataclass
  db.py                PostgreSQL: jobs / runs / settings / sources / users / invite_tokens
  config.py            Source pydantic models (SourceConfig union type)
  filters.py           include/exclude keyword filtering
  textutils.py         HTML-to-plain-text summaries + safe-URL-scheme helper
  adapters/
    greenhouse.py, lever.py, infor.py, healthcaresource.py,
    talentbrew.py, workday.py, phenompeople.py, findly.py   ATS/career-site adapters
    generic_html.py                CSS-selector HTML adapter
    linkedin.py, indeed.py         best-effort Playwright adapters
    browser.py                     shared Playwright render helper
  orchestrator.py      runs all sources, dedupes, records run history
  checker.py           marks jobs removed when their URL returns 404/410
  geocoding/           location -> coordinates (pluggable provider)
  platform_detector.py recognizes an ATS platform from a careers-page URL
  security/            SSRF guard for outbound HTTP and the headless browser
  digest.py            builds the HTML email body
  emailer.py           sends the digest via SMTP
  scheduler.py         APScheduler cron job, catch-up run, run-and-notify wiring
  web/
    main.py            FastAPI app + startup wiring
    auth.py            session middleware, login guard (require_user/require_admin), password hashing
    csrf_protection.py, security_headers.py, ratelimit.py   request hardening
    routes_auth.py     /login, /logout, /register, password reset
    routes_users.py    /users (admin: invite, deactivate)
    routes_*.py        one router per other UI section
    source_form.py     form <-> pydantic model translation
    templating.py      shared Jinja2Templates instance
    templates/*.html   server-rendered pages
alembic/               schema migrations (applied at container start)
tests/                 mirrors app/ layout; adapters/, web/ (+ web/e2e/), security/, integration/
docs/
  USAGE.md             usage guide (also in-app at /guide)
  configuration.md, deployment.md, web-ui.md, architecture.md, development.md
                       reference docs split out of README.md
  issue-tiers.md       open GitHub issues ranked by impact and effort
  audits/              dated audit reports
  superpowers/specs/   design specs features were built from
  superpowers/plans/   task-by-task implementation plans
```
