# Changelog

All notable changes to CareerSpyder are documented here. Format loosely
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [2.5.1] — 2026-12-24

### Changed

- **Dependency updates.** Minimum versions raised for uvicorn (0.56.0), Playwright (1.66.0) and bcrypt (5.1.0), and for the dev tools httpx (0.29.0) and pytest-postgresql (11.0.0). The CodeQL actions (`init`, `analyze`, `upload-sarif`) move to v4.39.7 together; `init` and `analyze` must match, which is why their separate PRs failed. Combines Dependabot PRs #314–#318 and #322–#324.

## [2.5.0] — 2026-12-24

A security hardening release that fixes every finding of the 2026-12-24 audit (#325–#335). **Everyone is signed out once when you upgrade**, because sessions are now recorded server-side. Before upgrading a compose or Portainer stack, check the deployment notes under Changed.

### Added

- **A security audit report.** `docs/audits/2026-12-24-security-audit.md` reviews the application against the OWASP Top 10. It found five Medium and six Low issues, none Critical or High, and lists the areas verified sound. All eleven are fixed in this release.
- **Server-side sessions (#326).** Signing out now ends the session on the server, so a copied cookie stops working at once. The Account settings page shows how many other browsers are signed in and can sign them all out while keeping this one. The 7-day session lifetime is enforced server-side. An optional idle timeout, `SESSION_IDLE_HOURS`, is off by default. Migration `0009` adds the session table.
- **Digest recipients must confirm (#335).** A member's digest now goes only to their own account email and to addresses that confirmed through an emailed link, which is valid for 7 days and confirms only on a button press. Confirmation emails are limited to one per address per day and ten per member per day. Imports can't skip the step, and admins are exempt. Migration `0010` adds the recipient table.

### Changed

- **Deployment defaults fail closed (#334).** Check these before you upgrade a stack:
  - `POSTGRES_PASSWORD` is now required; compose refuses to start without it.
  - Port 32600 is published on `127.0.0.1` unless you set `BIND_ADDRESS`. Set it when the reverse proxy runs on another host.
  - When `ALLOWED_HOSTS` is unset, it defaults to `PUBLIC_BASE_URL`'s host plus localhost, so opening the app by bare IP needs the IP added to `ALLOWED_HOSTS`.
  - The app container drops all Linux capabilities except the five the entrypoint needs. It runs with `no-new-privileges`, a memory limit (`MEM_LIMIT`, default 2g) and a process limit.
- **Headless Chromium connects through a pinned egress proxy (#327).** Each browser launch gets a loopback proxy that resolves every host once, refuses internal answers, and connects to exactly the vetted address. This closes the DNS-rebinding window for page loads, sub-resources and WebSockets.
- **Chromium gets a scrubbed environment (#330).** The browser process no longer inherits `SECRET_KEY`, `SMTP_PASSWORD`, `DATABASE_URL` or other secrets. `ADMIN_PASSWORD` is removed from the app's environment once the first admin is seeded.
- **More response headers (#332).** Responses now carry HSTS on `https://` installs, `Cache-Control: no-store` on pages, CSP `base-uri` and `form-action` restrictions, a `Permissions-Policy`, and `Cross-Origin-Opener-Policy`.

### Fixed

- **Report as unsupported can't be abused (#325).** It is limited to 3 reports an hour per user, and only admins file issues with the server's GitHub token. The reported URL is sanitized and fenced, so it can't inject markdown or mention people.
- **Per-user limits on endpoints that reach outside (#329).** Source preview, platform detection and uncached location overrides are rate-limited per user. Nominatim lookups are spaced a second apart across the process.
- **Outbound fetches are bounded (#328).** Each response is capped at 10 MB and each request at 60 seconds in total, including browser-rendered pages. The preview explains when a page was too large or too slow.
- **Sign-in limits per account and per IPv6 network (#331).** Failed sign-ins are counted per username as well as per IP, and recovery emails per address. IPv6 clients are grouped by /64, and the limiter's memory is bounded.
- **Stored links and field sizes are validated (#333).** Findly career-site URLs must be http(s), and every external link goes through a scheme filter. Source ids, names, selectors, keyword lists, job notes and the duplicate-of field have length limits. Migration `0008` repairs stored rows that broke these rules.

## [2.4.5] — 2026-12-10

### Changed

- **The README is split into focused docs.** `README.md` now covers what CareerSpyder is, its features, a quick start, and an index of the documentation. The reference material moved, otherwise unchanged, into `docs/configuration.md` (environment variables, source fields, secrets), `docs/deployment.md` (images, compose files, backups, reverse proxy, password reset), `docs/web-ui.md` (per-page reference), `docs/architecture.md` (components and project layout) and `docs/development.md` (local setup, tests, CI). The scripted password-reset example, previously mangled into a comment, is now a runnable command.

## [2.4.4] — 2026-12-10

### Changed

- **Dependency updates.** Minimum versions raised for FastAPI (0.165.0), pydantic (2.14.4) and python-multipart (0.0.34), and for the dev tools ruff (0.17.6) and PyYAML (6.0.4). The Docker base image moves to the latest `python:3.14-slim` digest, and the CodeQL actions (`init`, `analyze`, `upload-sarif`) to v4.39.5 together. Combines Dependabot PRs #300–#304 and #308–#311.

## [2.4.3] — 2026-11-19

### Changed

- **Dependency updates.** Minimum versions raised for FastAPI (0.163.1), psycopg (3.3.9) and Playwright (1.65.2), and for the dev tool ruff (0.17.5). Combines Dependabot PRs #293–#296.

## [2.4.2] — 2026-11-19

### Fixed

- **A Workday source blocked by bot protection now says so, instead of retrying.** Duly and Endeavour's 429s turned out to be Cloudflare HTML block pages, not Workday API rate limits: a desktop browser on the same IP got through at the same moment. Retrying a deliberate block only adds traffic and keeps it in place.
  - A 403 or 429 that comes back as an HTML page now fails the source immediately with `WorkdayBlockedError`, naming the source, the status and the edge (e.g. `cloudflare`), so the log shows the real cause.
  - A JSON 429 or 503 from Workday's own API is still retried with backoff, as in 2.4.1.
- **Workday throttle retries now appear in the container log.** The app configures no logging, so Python drops anything below WARNING; the `throttled … retrying` line was INFO and never showed up. It's now WARNING.

## [2.4.1] — 2026-11-18

### Fixed

- **Workday sources no longer fail when Workday rate-limits the server.** Large Workday boards (Duly, Endeavour) were failing every run with `429 Too Many Requests`. Workday throttles by IP across its whole `wd1` cluster, so one large board crawled at full speed could also block the next Workday source.
  - The adapter now waits 1 second between result pages.
  - A throttled page (HTTP 429 or 503) is retried up to 3 times, honoring the server's `Retry-After` (capped at 60 seconds) or backing off 5 → 10 → 20 seconds.
  - A page still throttled after that fails the source as before, rather than keeping the pages it already got, so jobs on the missing pages aren't wrongly marked removed.
- **The map's geocoding step no longer fails when `GEOCODER_PROVIDER` is blank.** Docker Compose passes an unset `.env` value as an empty string, which was rejected as an unknown provider on every run. Blank now means the default, `nominatim`.

## [2.4.0] — 2026-11-16

### Fixed

Sign-in problems behind Nginx Proxy Manager ([#291](https://github.com/jasonkryst/CareerSpyder/issues/291)).

- **Visitors behind a reverse proxy no longer share one sign-in limit.**
  - `TRUSTED_PROXIES` now accepts CIDR ranges, so `172.16.0.0/12` covers NPM's Docker gateway however it changes.
  - The forwarded-for header is read from the right, skipping trusted proxies, so a chain such as Cloudflare → NPM keys on the real visitor, not the Cloudflare edge.
  - A spoofed header from an untrusted peer is still ignored, and the app now logs a one-time warning naming that peer so you can see what to add.
- **Usernames are no longer case-sensitive at sign-in.** A phone keyboard capitalizing the first letter no longer fails a correct password or counts toward the lockout. Usernames keep the case they were created with. At registration, a name that differs from an existing one only by case counts as taken.
- **Account recovery works for addresses saved with capital letters.** Emails are trimmed and lowercased when saved and compared case-insensitively. A migration normalizes existing addresses, leaving any that would collide with another account's.
- **"Too many attempts" says how long to wait.** Sign-in, registration and password reset now answer with a `Retry-After` header and "Try again in N minutes." on the page.
- **Phones no longer auto-capitalize or autocorrect** the username and recovery-email fields.

### Added

- **Admin password reset without email:** `python -m app.cli reset-password <username>` (or `docker compose exec careerspyder python -m app.cli reset-password <username>`). It applies the sign-up password policy and signs the account out everywhere. See README's "Resetting a password without email".

## [2.3.3] — 2026-11-11

### Security

- **Digest recipient validation can no longer be used to tie up the server.** A specially crafted "email address" on the Preferences page, or in an imported settings file, made the address check take seconds to minutes per request. Validation now runs in linear time and caps addresses at 254 characters. As a side effect, addresses with an empty domain part (`a@b..com`, `a@.b.com`, `a@b.com.`) are now rejected, as they should have been. *(CodeQL alert #15)*
- **Stricter post-login redirect.** After sign-in, the `next` link is followed only if it's a plain path on this site. Links containing backslashes or control characters, and full URLs to any host, now go to the home page. This wasn't exploitable before, because the web framework encoded the backslash, but the check no longer relies on that. *(CodeQL alert #4)*

## [2.3.2] — 2026-11-11

### Changed

- **Dependency updates.** Minimum versions raised for FastAPI (0.162.2), pydantic (2.14.3), and psycopg (3.3.8), and for the dev tools ruff (0.17.4) and pytest-postgresql (10.0.0); CI's CodeQL actions move to 4.39.3 and `docker/login-action` to 4.8.0. The Docker image stays on Python 3.14: Python 3.15 is held back until all dependencies publish 3.15 builds, and a test now makes sure CI always tests the same Python version the image ships.

## [2.3.1] — 2026-11-11

### Fixed

- **CI no longer fails when Ubuntu's package mirror is down** ([#286](https://github.com/jasonkryst/CareerSpyder/issues/286)). The `test` and `integration-test` jobs used to run apt on every run to install Chromium's libraries, so a mirror outage failed every Playwright job before any test ran. Both jobs now share one install step that restores Chromium from a cache and only uses apt if Chromium can't start, with a timeout, one retry, and a clear error if it still can't. The Docker image build now also retries flaky package and browser downloads. No change to the app itself.
- **Docker image builds again with Playwright 1.65.** Playwright 1.65's bundled browser installer needs a system library (`libatomic1`) that the slim base image doesn't include, so every image build since its release failed before Chromium could be installed. The image now installs it up front.

## [2.3.0] — 2026-11-03

### Added

- **Password policy, breached-password check, and strength meter** ([#269](https://github.com/jasonkryst/CareerSpyder/issues/269)). Registration, password reset, and change password now share one NIST SP 800-63B-style check (`app/security/password_policy.py`): a configurable minimum length (`PASSWORD_MIN_LENGTH`, default and floor 8), no composition rules, and rejection of repeated/sequential strings, the 10,000 most common passwords (bundled SecLists list, MIT), and passwords containing the site name, your username, or your email name. Setting `CHECK_BREACHED_PASSWORDS=true` also rejects passwords found in the Have I Been Pwned breach corpus using its k-anonymity range API — only the first 5 characters of the password's SHA-1 hash are sent — and fails open (accepts, logs a warning) if the API can't be reached; it's off by default for installs without outbound internet. Each rejection explains why and what to do instead. The three new-password forms gain a length hint and an advisory strength meter that announces its rating as text (a polite live region), not only colour, and never blocks submission. The login page is unchanged.

### Changed

- **New passwords that were previously accepted may now be rejected** if they're very common (e.g. `iloveyou`, `qwerty123`), a simple sequence, or contain your username/email name. Existing passwords are unaffected and still sign in.

## [2.2.1] — 2026-10-23

### Fixed

- **Jobs Map tiles blank on a CARTO key with website restrictions.** The site-wide `Referrer-Policy: same-origin` header stripped the `Referer` on Leaflet's cross-origin tile requests to `basemaps.cartocdn.com`, which a website-restricted `CARTO_API_KEY` then refused with a 403 (blank map). `/jobs/map` now sets a page-scoped `<meta name="referrer" content="strict-origin-when-cross-origin">`, which overrides the header for that page only and still sends CARTO a matching origin `Referer`; every other page keeps the stricter site-wide default.

## [2.2.0] — 2026-10-23

### Added

- **Redesigned filter bar on `/jobs` and `/sources`** ([#254](https://github.com/jasonkryst/CareerSpyder/issues/254)). The jobs filter bar's ~11 fields are now grouped into labeled sections (Search, Location, Status, and an admin-only User section) instead of one flat, unstructured row, and both pages' filter bars stack cleanly to a single column on narrow viewports instead of wrapping raggedly. The whole filter form now collapses behind a toggle by default (native `<details>`/`<summary>`, no JS) and opens automatically whenever a filter is already applied. Active filters render as removable chips above the panel — click a chip's "×" to drop just that one filter (a multi-select filter like State or Job status removes only that one value, leaving the others selected), or reset everything at once; every chip is a plain URL link, no JavaScript required. Pure CSS/markup/route restructuring — existing filter query params, their defaults, and the page's underlying data/pagination behavior are unchanged.

## [2.1.0] — 2026-10-23

### Added

- **Bulk enable/disable on `/sources`** ([#225](https://github.com/jasonkryst/CareerSpyder/issues/225)). Every source config gains an `enabled` flag (default `true`); disabled sources stay configured and keep their already-found jobs, but are skipped entirely on the next run — no adapter call, no entry in the progress bar, no failed-source report even if the site is down. A checkbox column plus a "select all on page" checkbox feed a bulk toolbar with **Enable selected** / **Disable selected** buttons, mirroring the `/jobs` bulk-status toolbar (#222). The source list gained a Status column (Enabled/Disabled badge) and a Status filter (All / Enabled only / Disabled only). The single-source edit form also gained an **Enabled** checkbox, so editing a disabled source doesn't silently re-enable it.

## [2.0.0] — 2026-10-23

### Added

- **Live run-progress feedback on "Run now"** ([#213](https://github.com/jasonkryst/CareerSpyder/issues/213)). The dashboard now polls a new `GET /run-status` endpoint while a scrape is in progress and shows which source is currently being scraped and how many of the configured sources have finished (e.g. "Scraping Acme Corp… (3/28)"). Progress is tracked in an in-memory, per-user store (`app/run_progress.py`) — no schema change, and it resets harmlessly on a container restart.
- **Bulk job status update on `/jobs`** ([#222](https://github.com/jasonkryst/CareerSpyder/issues/222)). A checkbox per row (plus a "select all on page" checkbox) feeds a bulk toolbar that applies one status to every selected job in a single request, instead of one page reload per job. Server-side ownership is enforced via the same `user_id` scoping as every other per-user mutation — a key belonging to another user is silently skipped, not trusted from the form. Capped at 200 keys per request.
- **Per-job notes field** ([#220](https://github.com/jasonkryst/CareerSpyder/issues/220)). A new nullable `jobs.notes` column lets a user record free-text context ("interviewed 2026-10-05", "applied via recruiter Jane") against a job, editable via a modal matching the existing duplicate-marking modal pattern. Notes are user-supplied text and render through Jinja2's normal autoescaping, same as every other job field.
- **Settings-import preview before committing** ([#221](https://github.com/jasonkryst/CareerSpyder/issues/221)). Uploading a `settings.json` file to `/settings/data/import` now shows a diff (added / updated / unchanged sources, plus changed preference keys) and requires a separate "Confirm import" before anything is written — replacing the old silent immediate overwrite. There's deliberately no "removed" section: `db.import_sources` only ever upserts, so nothing is ever deleted by an import, with or without the preview.

### Changed

- **`POST /settings/data/import` without `force=1` or `confirmed=1` now returns the diff preview (200) instead of committing (303).** A script or integration that previously POSTed a file and expected an immediate commit must add `force=1` (as a query parameter or form field) to keep that one-step behavior — see #221 above.

## [1.15.0] — 2026-10-22

### Fixed

- **Source form gave no indication of which fields were required for the selected source type (audit U5).** Each required field now shows a `*` marker, and the `required` attribute is toggled per-type in `showFieldsFor()` rather than left static — a static `required` on a field hidden by `display: none` silently blocks the whole form from submitting with no visible feedback, so it has to track the current selection exactly.
- **Found while fixing U5: selecting "Lever" in the source form hid the Board token field entirely.** It lived only inside the Greenhouse-only `.type-fields` container; Lever's own container had no input at all, making it impossible to set a board token for a Lever source through the UI. No prior test created a Lever source through the form, so this went unnoticed. Same class of bug as issue #35's `url` field, which was already fixed correctly.
- **Destructive-action confirmations (Delete source, Import settings) had no fallback if `<dialog>`/`showModal` wasn't supported (audit U6).** `confirm-modal.js` now falls back to `window.confirm()` in that case, instead of the form submitting immediately with no warning at all.

## [1.14.0] — 2026-10-22

### Added

- **Opt-in weekly check-in email** ([#226](https://github.com/jasonkryst/CareerSpyder/issues/226)). A new `/settings/preferences` checkbox ("Send a brief check-in email on Sunday even when there's nothing new") lets a user get a minimal "No new jobs this week. N source(s) configured, all healthy." email on quiet weeks. Off by default — the "clean run stays silent" behavior is unchanged unless a user explicitly opts in, and even then only fires on Sunday.

## [1.13.0] — 2026-10-22

### Added

- **"What's New" modal** ([#241](https://github.com/jasonkryst/CareerSpyder/issues/241)). Clicking the version number in the footer (any page) opens a dialog showing the current release's `CHANGELOG.md` entry. The content is read from `CHANGELOG.md` once at process startup and rendered server-side (`app/web/whats_new.py`) — no runtime fetch, so no CSP relaxation is needed for it.
- **Admin users page shows per-user source and job counts** ([#216](https://github.com/jasonkryst/CareerSpyder/issues/216)). `db.list_users` now returns `source_count` and `active_job_count` for each user, rendered as two new columns on `/users`.
- **Invite management: status, resend, and revoke** ([#217](https://github.com/jasonkryst/CareerSpyder/issues/217)). `/users` now lists every invite the admin has sent with a Pending/Accepted/Expired badge. A pending invite can be revoked (immediately expired, blocking registration) or resent (the old link is invalidated and a fresh one is issued inline), both scoped to the admin who created the invite.

### Fixed

- **`db.get_new_jobs` bound one SQL parameter per scraped job.** A single large source returning 65,535+ postings in one run would have exceeded PostgreSQL's per-statement parameter limit. Switched to `key = ANY(%s)` with a single array parameter.
- **Digest subject line ignored source failures when new jobs were also found.** It now mentions both, e.g. "CareerSpyder: 5 new job(s), 2 source(s) failed", instead of only the job count.

## [1.12.0] — 2026-10-22

### Changed

- **Documentation refreshed against the current codebase.** README,
  AGENTS.md, SECURITY.md, docs/USAGE.md, ROADMAP.md, and
  docs/issue-tiers.md no longer describe the pre-PostgreSQL design
  (SQLite, `sources.json` as the source of truth), now document
  `CARTO_API_KEY`, `GEOCODER_PROVIDER`, `TRUSTED_PROXIES`, and
  `GITHUB_TOKEN`, describe import as an upsert rather than a
  replacement, and match the current CI jobs and `master` ruleset.
  ROADMAP.md drops items that have already shipped, and
  docs/issue-tiers.md re-ranks every open issue. The in-app `/guide`
  page (`app/web/templates/guide.html`) gets the same corrections, since
  it had fallen out of sync with docs/USAGE.md.
- **`master`'s branch ruleset tightened.** `trivy-fs` is now a required
  status check alongside the other CI jobs. The disabled, redundant
  "Protect Main" ruleset (a strict subset of the active one, covering
  none of its status checks or code-scanning gates) was deleted so only
  one ruleset governs `master`. `integration-test` was deliberately left
  optional: it already runs with `continue-on-error: true` by design
  (live Infor-portal timeouts are expected noise), so GitHub reports its
  conclusion as success regardless of outcome — marking it "required"
  would be cosmetic. The repo-admin "always" bypass was kept as-is: this
  is a single-admin-owned repo, so it serves as a documented break-glass
  rather than a gap.

### Fixed

- **Four environment variables the app reads weren't wired through
  Docker Compose.** `CARTO_API_KEY`, `GEOCODER_PROVIDER`,
  `TRUSTED_PROXIES`, and `GITHUB_TOKEN` (plus `ADMIN_PASSWORD_HASH`,
  the documented alternative to `ADMIN_PASSWORD`) were read by the app
  but not passed through by `docker-compose.yml` or
  `docker-compose.prod.yml`'s `environment:` blocks, so setting them in
  `.env` had no effect. `.env.example` now documents all five.

## [1.11.2] — 2026-10-18

### Fixed

- **Wrong CARTO tile API key parameter.** The tile URL was appending
  `?api_key=` but CARTO's basemaps API expects `?key=`. A mismatched
  parameter name returns HTTP 200 with the key requirement watermarked
  into the tile image rather than an error, so the wrong key was invisible
  in the network tab.

## [1.11.1] — 2026-10-18

### Fixed

- **CSP blocked CARTO tile images.** The Content Security Policy `img-src`
  directive still listed `*.tile.openstreetmap.org` from before the v1.10.1
  tile-provider switch, causing browsers to silently block all tile requests
  and render the map grey. Updated to `*.basemaps.cartocdn.com`.

## [1.11.0] — 2026-10-18

### Added

- **CARTO API key support.** Set `CARTO_API_KEY` as a container environment
  variable to authenticate tile requests. When set, the key is appended to
  each tile URL as `?api_key=<key>`; when unset the map continues to use the
  free public basemaps endpoint unchanged.

## [1.10.1] — 2026-10-18

### Fixed

- **OSM tile blocking (issue #235).** The jobs map was loading tiles from
  `tile.openstreetmap.org`, which blocks self-hosted apps running on
  `localhost` or private IPs that cannot supply a valid Referer. Switched to
  CARTO Voyager tiles (`basemaps.cartocdn.com`), which have no such
  restriction.  Attribution now renders as required hyperlinks to both
  `openstreetmap.org/copyright` and `carto.com/attributions`.
- **Nominatim User-Agent version.** The geocoder's `User-Agent` header was
  hardcoded to `CareerSpyder/1.0`; it now reads the installed package version
  from `importlib.metadata` so it always matches `pyproject.toml`.

## [1.10.0] — 2026-10-12

### Added

- **Keyword filters now match company and location (issue #218).** `apply_keyword_filters` previously checked only job title. Include and exclude keywords now also match against company name and job location, so a filter for "Google" finds postings at Google Inc regardless of title.
- **Relative timestamps (issue #215).** All dates in the dashboard and jobs list now render as human-readable relative times ("3 hours ago", "2 days ago") with the full ISO timestamp shown on hover via `<abbr title>`.
- **Jump-to-page pagination (issue #224).** All paginated views (dashboard, jobs, sources) gain a "Go to page" input when there are more than 2 pages, letting users jump directly without clicking Prev/Next repeatedly.
- **Dashboard stat cards (issue #214).** A row of four stat cards at the top of the dashboard shows total jobs, jobs added this week, sources configured, and total scrape runs. Admins see aggregate counts across all users.
- **Run history source count and links (issue #219).** The run history table now shows "N / M failed" (failed count / total sources attempted). Failed source names link directly to their edit pages.

## [1.9.0] — 2026-10-12

### Added

- **Source health badges on sources list (issue #209).** A "Last run" column on the sources list shows a color-coded badge (`ok`, `failed`, or `never`) per source based on the most recent scrape run. URL-check runs are excluded.
- **Platform detector auto-focus (issue #210).** After the "Detect platform" widget pre-fills the Add Source form, the Name field now receives focus automatically so users can complete the form without clicking.
- **Send test email button (issue #211).** A "Send test email" button on the email settings page sends a test message using the current SMTP configuration. Rate-limited to 3 attempts per 10 minutes per user. Requires `SMTP_PASSWORD` env var.
- **Full-text keyword search on jobs list (issue #212).** A search box on `/jobs` and `/jobs/map` performs a combined ILIKE match on job title and company name. The map data endpoint is also wired to the same filter.

## [1.8.0] — 2026-10-04

### Added

- **Platform detector (issue #200 — "What the HR?").** The Add Source form now has a "Detect platform" widget. Paste any careers page URL and CareerSpyder identifies the HR platform (Greenhouse, Lever, Workday, LinkedIn, Indeed, and 6 more) and pre-fills the form fields. Detection runs URL-pattern matching first (no network) and falls back to fetching the page for platforms only identifiable by page content (TalentBrew, Infor, PhenomPeople, Findly). SSRF protection via the existing `safe_get` guard.
- **Report unsupported platforms.** When a URL is not recognized, a "Report as unsupported" button appears. With `GITHUB_TOKEN` set, it files a GitHub issue automatically. Without the token, it opens a pre-filled new-issue URL in the browser.
- New `GITHUB_TOKEN` env var (optional). Documented in `.env.example`.
- New `app/platform_detector.py` with `detect()` and `report_unsupported()` — both injectable for testing.
- `POST /sources/detect-platform` and `POST /sources/report-unsupported` JSON endpoints (auth-gated).

## [1.7.1] — 2026-10-04

### Security

- **M8 — Chromium sandbox opt-in.** New `CHROMIUM_SANDBOX=1` env var enables Chromium's OS-level sandbox inside the container when the host supports unprivileged user namespaces. Defaults to off (no-go on stock Docker without `--privileged`). Residual risk documented in `SECURITY.md`.
- **L5 — digest recipients capped at 5.** The preferences form now rejects more than 5 recipient addresses (400 + error message). JSON import silently truncates to 5.
- **L7 — updated `SECURITY.md`.** Replaced the "no-auth trusted-network" posture with the current multi-user model: authentication, session management, per-user isolation, CSRF protection, SSRF guard, SMTP TLS, and documented residual risks.
- **L8 — CI least-privilege token.** Added top-level `permissions: contents: read` to `ci.yml`. Pinned the Postgres image to a SHA256 digest in both compose files (Dependabot's docker ecosystem keeps it current). Passed `ALLOWED_HOSTS` and `CHROMIUM_SANDBOX` through to the container.

### Changed

- Updated docstrings in `csrf_protection.py` and `security_headers.py` to reflect the current auth model.
- `.env.example`: added `ALLOWED_HOSTS` and `CHROMIUM_SANDBOX` with documentation.
- `README.md`: added `ALLOWED_HOSTS` and `CHROMIUM_SANDBOX` to the config table.
- `ROADMAP.md`: replaced stale "minor hygiene" items with L6 (flash-via-query-string), the one accepted residual from the audit.

## [1.7.0] — 2026-09-29

### ⚠️ Upgrade notes (action required)

- **SMTP servers must present a valid, trusted certificate.** Digest and
  account-recovery email now verify the mail server's TLS certificate and
  hostname (both STARTTLS and port 465). A relay with a self-signed or
  otherwise untrusted certificate will fail with a logged
  `certificate verify failed` error; the scrape run itself still completes.
  Use a relay with a publicly trusted certificate.

### Security

(Outbound requests — phase 3 of the 2026-09-27 security audit,
docs/audits/2026-09-27-security-audit.md.)

- **H4 — the headless browser could be redirected into the local network.** Playwright only checks the first URL of a redirect chain, so a public career-site URL that redirected to an internal address was rendered. The browser guard now follows each redirect hop itself and checks it before requesting it, checks every request (not just the page itself) and every WebSocket the page opens, aborts cleanly if a hop can't be fetched, and blocks service workers.
- **M2 — the URL guard could be bypassed by DNS rebinding or CGNAT/Tailscale addresses.** Outbound requests now connect only to the exact address that was validated (no second DNS lookup), and every non-public range is blocked — including `100.64.0.0/10` (Tailscale), benchmarking/IETF ranges, IPv4-mapped IPv6 and NAT64.
- **M9 — "Check job URLs" didn't use the URL guard.** Job-link checks now go through the same guard; links that point at internal addresses are skipped, not marked removed.
- **M1 — SMTP didn't verify the server's certificate.** An on-path attacker could have captured `SMTP_PASSWORD`. Certificates and hostnames are now verified (see upgrade note).
- **L3 — source previews revealed internal network details.** A blocked URL now shows a generic "private or internal network address" message instead of the resolved IP.
## [1.6.0] — 2026-09-28

### ⚠️ Upgrade notes (action required)

- **`SECRET_KEY` is now required and validated.** The app refuses to start if
  it is unset, is a published placeholder (including the old `.env.example`
  value), or is shorter than 32 characters. Generate one with
  `python -c "import secrets; print(secrets.token_hex(32))"`.
- **Password-reset emails require `PUBLIC_BASE_URL`.** Without it, account
  recovery still shows "check your email" but no email is sent (an error is
  logged). Set it to the site's canonical URL, e.g. `https://jobs.example.com`.
- **Everyone is signed out once** when this version starts, because sessions
  now carry a password fingerprint that older cookies lack.
- **If `PUBLIC_BASE_URL` is `https://…`, sign in through that URL.** The
  session cookie is now marked `Secure` in that case, so opening the app over
  plain `http://<host>:32600` can no longer keep you signed in (login appears
  to do nothing).

### Security

(Authentication and sessions — phase 2 of the 2026-09-27 security audit,
docs/audits/2026-09-27-security-audit.md.)

- **H5 — password-reset links could point at an attacker's site.** Links were
  built from the request's `Host` header when `PUBLIC_BASE_URL` was unset.
  Reset links are now built only from `PUBLIC_BASE_URL`, and reset emails
  aren't sent without it; invite links prefer `PUBLIC_BASE_URL` too, falling
  back to the request URL when it's unset (admin-created invites, not
  attacker-influenced).

- **M6 — `SECRET_KEY` fell back to a public default.** Startup now fails on a
  missing, placeholder, or short key.

- **M5 — sessions couldn't be revoked and the cookie wasn't `Secure`.** Changing
  or resetting a password now signs out every other session. The session cookie
  is marked `Secure` when `PUBLIC_BASE_URL` is `https://`, and `SameSite=Lax`
  explicitly.

- **M7 — sign-in pages could stall the whole app.** Password hashing and
  verification run off the event loop and account-recovery email is sent in the
  background, so one slow request no longer blocks others. Unknown usernames
  take the same time as wrong passwords, and recovery responds the same for
  known and unknown emails. `/reset-password`, `/register`, and the
  change-password form are now rate-limited.

- **L1 — passwords over 72 bytes caused a server error.** They're now rejected
  with a clear message (bcrypt's limit).

- **L4 — one invite link could create several accounts.** Invites are claimed
  atomically; usernames must be 3–32 letters, digits, `.`, `_` or `-`.

### Fixed

- **A malformed invite token no longer causes a server error** on `/register`.

## [1.5.0] — 2026-09-27

### Security

(Tenant isolation — phase 1 of the 2026-09-27 security audit,
docs/audits/2026-09-27-security-audit.md.)

- **H1 — job actions were not limited to the job's owner.** Status, remove,
  duplicate, and location-override on `/jobs` looked jobs up by key alone,
  so any signed-in user could change another user's jobs. They now act only
  on the caller's own jobs (404 otherwise).

- **H2 — "Clear job cache" deleted every user's jobs.** It now clears only
  the caller's jobs.

- **H3 — scrape runs affected other users' jobs.** Each user's run marked
  every other user's jobs removed (and they were re-emailed when reactivated),
  and two users tracking the same job board collided so the second never
  received those jobs. Jobs are now owned per user: the primary key is
  `(user_id, key)` and every pipeline step (new-job detection, save, URL
  refresh, reconcile, emailed/status lookups, the URL checker) is scoped to
  the owner. Users whose sources were all deleted still have those jobs marked
  removed. The URL checker run by the scheduler is scoped to that run's
  owner; the admin's manual "Check job URLs" still checks every user's jobs.

- **M3 — any user's "Run now" ran everyone's sources and emailed everyone.**
  Members now run only their own sources; admins still run everyone. "Run now"
  and "Check job URLs" are limited to 3 per user per 10 minutes.

- **M4 — importing a shared settings file could overwrite another user's
  sources.** Imported sources whose id belongs to someone else get a new id;
  a new source never reuses a submitted id.

- **L2 — job filter dropdowns listed other users' locations.** Location and
  state filters now list only the viewer's own jobs' locations (admins still
  see all).

### Changed

- **Database migration 0003 runs on upgrade.** It changes the `jobs` primary
  key to `(user_id, key)`; any jobs without an owner are assigned to the
  first admin, or -- if no admin exists yet at upgrade time -- held in a
  side table and claimed by the admin account the first time it's created
  (or the next time the app starts, if one already exists). Runs
  automatically at container start (`alembic upgrade head`).

- **The admin's all-users job view is read-only for other users' rows.**
  Action controls are shown only on the admin's own jobs.

## [1.4.0] — 2026-09-22

### Fixed

- **Workday job links 404'd (issue #175).** Workday's `externalPath` is relative
  to the career site, but links were built from the host alone
  (`https://<tenant>.wd1.myworkdayjobs.com/job/...`). Links now include the site
  segment (`.../<site>/job/...`). Because the broken URL 404'd, the URL checker
  had also been marking every Workday job *removed* after each scrape. Each run
  now refreshes the stored URL of already-known jobs, so existing rows are healed
  on the next scrape. Expect Workday jobs that match your keywords to appear once
  in the next digest, since they were never emailed with a working link.

- **RUMC (Infor) failed most runs (issue #153).** The Infor adapter relaunched
  Chromium and replayed every "next" click for each results page, so a 20-page
  board meant 20 cold loads. Roughly one load in four had the board's iframe take
  more than 15 s, after which the adapter guessed the wrong board type and failed
  the whole source. All pages are now read from one browser session, the adapter
  waits up to 30 s for either board generation to render, and the initial load is
  retried once. A full RUMC scrape now takes about 11 s instead of several
  minutes.

- **TalentBrew could silently scrape only page 1 (issue #164).** If the
  `data-total-pages` marker is missing, a warning is now logged naming the source.

### Changed

- **"Check job URLs" runs in parallel with a 60 s budget (issue #166).** URLs are
  HEAD-checked on 8 worker threads, and URLs still unanswered after 60 s are left
  for the next pass. Previously a few unresponsive hosts (10 s timeout each) could
  hold the run lock, and block "Run now", for minutes.

- **Static assets are cached by the browser for a week (issue #167).** `/static`
  JS, CSS and images are served with `Cache-Control: public, max-age=604800`, and
  every template reference carries `?v=<app version>` so a release busts the
  cache. `manifest.json` and `offline.html` are served `no-cache`.

### Internal

- Tests can no longer make live HEAD requests through `run_once` or
  `/check-urls`: an autouse fixture routes the URL checker through an offline
  fake unless a test injects its own `http_head`.

## [1.3.0] — 2026-09-22

### Fixed

- **Missed daily scrape not caught up after a restart.** If the container restarted
  after the scheduled cron hour, today's scrape would never run. APScheduler's
  `misfire_grace_time` is now set to 3 600 s (covers brief outages), and a startup
  check triggers an immediate catch-up run when the last completed scrape was before
  today and the cron hour has already passed.

- **Settings import accepted arbitrarily large uploads (DoS vector).** The
  `/settings/data` import endpoint now rejects any upload larger than 1 MB with a
  413 response and a user-visible error message.

- **Concurrent test-preview requests could launch unlimited Playwright browsers.**
  The `/sources/test-preview` route now acquires a module-level `asyncio.Semaphore(3)`
  before launching the Playwright fetch, capping concurrent browser launches at three
  regardless of how many requests arrive simultaneously.

- **Special characters in `board_token` / `site_id` broke adapter API URLs.**
  Tokens containing `/`, `?`, `#`, spaces, or other URL-unsafe characters were
  interpolated directly into path segments of Greenhouse, Lever, and HealthcareSource
  API URLs. All three adapters now percent-encode the token/site-id with
  `urllib.parse.quote(token, safe="")` before embedding it.

- **Non-numeric `max_pages` caused an unhandled 500 error.** Source-form parsing
  for Infor, TalentBrew, Workday, and Findly sources called `int(form["max_pages"])`
  directly. The bare `int()` call has been removed; Pydantic v2's `model_validate`
  now handles the coercion and raises `ValidationError` (caught by the existing
  handler) for non-numeric values.

## [1.2.2] — 2026-09-22

### Fixed

- **Scheduled scrapes and digest emails not running.** Two related bugs prevented
  the cron job from ever scraping sources or sending emails after a fresh install:
  - `_seed_settings` did not write an initial `email_days` value, so new admin
    accounts had `email_days = NULL`.
  - The scheduler treated `NULL`/empty `email_days` as "no days configured →
    skip every day" instead of "not restricted → run every day." Any instance
    whose `email_days` was not explicitly set via Settings → Preferences would
    silently skip every scheduled run.
  - Fix: `_seed_settings` now inserts `email_days = 'mon,tue,wed,thu,fri,sat,sun'`
    for new rows; the scheduler treats an empty/NULL value as unrestricted (always
    runs), so existing instances are unblocked immediately on restart.
- **Duplicate-key filter in digest crossed user boundaries.** Jobs marked as
  duplicates by one user could suppress email entries for another user's digest;
  the filter is now scoped per user.

## [1.2.1] — 2026-09-21

### Fixed

- **Data isolation for multi-user deployments.** Several views were not properly
  scoped to the requesting user's data:
  - The jobs map (`/jobs/map/data`) now filters by the current user's jobs;
    previously all users' jobs were visible on any user's map.
  - "Check job URLs" now only checks the triggering user's active jobs (admin
    still checks all jobs, matching the all-users run behaviour).
  - The source-name filter dropdown on the jobs and map pages now only lists
    source names belonging to the current user (admin sees all).
  - The scheduler's unemailed-job rescue path now scopes to the user being
    processed, preventing one user's undelivered jobs from appearing in another
    user's digest email.

## [1.2.0] — 2026-09-21

### Added

- **Account recovery from the login page.** A "Forgot username or password?" link on
  the sign-in page opens a one-page recovery flow. Enter the email address associated
  with your account; if the email is registered and admin SMTP is configured, you'll
  receive an email containing your username and a time-limited password-reset link
  (expires in 1 hour). The response is always the same neutral confirmation to avoid
  revealing whether an email address is registered.

- **Password reset via email link.** The reset link from the recovery email leads to
  `/reset-password`, where you can set a new password. The link is invalidated
  immediately after use (the token embeds a fingerprint of the current password hash,
  so changing the password makes any earlier token fail). A successful reset redirects
  to the sign-in page.

- **Change password from Settings.** A new **Account** tab in Settings
  (`/settings/account`) lets any authenticated user (admin or member) change their
  password by supplying their current password and a new one. The tab appears after
  "Preferences" for all roles.

## [1.1.1] — 2026-09-21

### Fixed

- **Digest emails now send for all users, not just the admin.** Member-role
  users had empty SMTP fields in their settings row (seeded on invite
  registration). The scheduler was reading `smtp_host` from the running user's
  own row, so every member's digest was silently skipped. The scheduler now
  fetches SMTP config from the admin user's settings and uses it for all
  outgoing digests; each user's own preferences (recipients, schedule) are still
  respected per-user.

## [1.1.0] — 2026-09-21

### Added

- **Admin jobs page shows which user each job belongs to.** When the logged-in
  user is an admin, the Jobs table gains a **User** column showing the username
  that owns each job. Members see only their own jobs and no User column. New
  jobs are attributed to the user whose source found them; jobs already in the
  database before this release show an empty User cell.

### Changed

- **Email settings restricted to admin.** The `/settings/email` page (SMTP
  host/port/user and from-address) is now admin-only. Member-role users receive
  403 and are not shown the Email tab in the settings navigation. The
  `/settings` redirect now sends admins to `/settings/email` and members to
  `/settings/preferences`.

- **Admin dashboard shows all users' run history.** When the logged-in user is
  an admin, the run history table on the dashboard shows every user's job
  searches and URL checks across the whole instance. A **User** column identifies
  who triggered each run. Members continue to see only their own runs with no
  User column. Runs are attributed at creation time — both the scheduler
  (per-user) and the manual "Check job URLs" button now record `user_id` on
  each run row.

### Fixed

- **SMTP env vars now take effect on container restart.** Previously adding or
  changing `SMTP_HOST` / `SMTP_PORT` / `SMTP_USER` / `EMAIL_FROM` in Portainer
  after the first startup had no effect — the settings row was seeded once with
  `ON CONFLICT DO NOTHING` and never updated. The seeding step now syncs those
  four fields on every restart while leaving user-controlled preference columns
  (`email_to`, `email_days`, `resend_jobs`) untouched.


## [1.0.0] — 2026-09-20

### Added

- **Multi-user authentication.** CareerSpyder now requires a login. The first
  user (admin) is provisioned automatically from `ADMIN_USERNAME`,
  `ADMIN_PASSWORD`, and `ADMIN_EMAIL` environment variables on first startup.
  `SECRET_KEY` is required to sign session cookies.

- **Session-based auth.** Starlette `SessionMiddleware` (signed cookies) +
  `UserContextMiddleware` (sets `request.state.user` from session) + FastAPI
  `Depends(require_user)` / `Depends(require_admin)` guards on all routes.

- **Invite-based registration.** Admins generate invite links at `/users`;
  each link is single-use and expires after 7 days. New users register at
  `/register?token=<token>`.

- **Per-user data isolation.** Sources and settings are now per-user. Every
  route that reads or writes sources or settings passes `user_id` explicitly.

- **Sources moved to the database.** The `sources.json` file is replaced by a
  `sources` table (JSONB `config` column, FK to `users`). `CAREERSPYDER_SOURCES_PATH`
  is no longer used and can be removed from your configuration.

- **Admin user management UI** at `/users`: list all users, create invite
  links, and deactivate accounts.

### Changed

- **Scheduler is now multi-user aware.** `run_and_notify` iterates all users
  that have sources and runs each user's job independently. One user's fetch
  failure does not stop other users' runs.

- **`create_scheduler` signature changed:** `sources_path` parameter removed;
  now takes `(pool, run_cron, tz)`.

### Removed

- `CAREERSPYDER_SOURCES_PATH` environment variable (sources are stored in the
  database).
- File-based source management functions (`config.add_source`,
  `config.delete_source`, `config.update_source`, `config.get_source`,
  `config.import_sources_json`, `config.export_sources_json`) are no longer
  called by any route; `config.load_sources` / `config.add_source` remain in
  `app/config.py` for backward-compat with `test_config.py` unit tests.

## [0.66.0] — 2026-09-15

### Changed

- **PostgreSQL 17 replaces SQLite as the database engine.** `psycopg3`
  (`psycopg[pool]`) is the new driver; Alembic manages schema migrations.
  `DATABASE_URL` (standard PostgreSQL DSN) replaces `CAREERSPYDER_DB_PATH`.
  All public `db.py` function signatures are unchanged — callers pass a
  `psycopg.Connection` acquired from the app's connection pool.

- **Connection pool model.** `db.init_db(dsn)` now returns a
  `psycopg_pool.ConnectionPool`. Route handlers and background tasks acquire
  a connection per request via `with pool.connection() as conn:`.

- **Alembic schema management.** The hand-rolled `_add_column_if_missing` /
  `_migrate_jobs_table` inline migration system is removed. The initial
  migration (`alembic/versions/0001_initial_schema.py`) creates all tables
  and the PostgreSQL `haversine_miles` SQL function.

- **Docker Compose** gains a `postgres:17` service. `docker-compose up`
  now starts PostgreSQL and CareerSpyder together. `docker-entrypoint.sh`
  runs `alembic upgrade head` before uvicorn starts (no-op when already at
  head). The `careerspyder_data` volume is replaced by `careerspyder_pgdata`.

### Migration note

Clean start only — no data migration from existing SQLite databases. Export
any data you need before upgrading.

## [0.65.1] — 2026-09-15

### Fixed

- **Lawson-hybrid Infor portal detection (RUMC, Rush Oak Park).** The iframe probe
  that distinguishes Lawson-hybrid portals from true v2 portals now catches
  `playwright.sync_api.TimeoutError` explicitly (fixes ruff `BLE001`) and waits up
  to 15 s for `.slick-row` to appear inside `#parentIframe` (up from 5 s). The
  longer window prevents Rush Oak Park from being mis-classified as v2 in CI, where
  cold runner start-up slows the iframe XHR response.

### Added

- **Live integration tests for RUMC and Rush Oak Park Infor portals.** Two
  `@pytest.mark.integration` tests (`tests/integration/test_infor_live.py`) hit the
  real portals with a full Playwright browser. They skip automatically when the
  required env vars are absent (fork PRs stay green) and run in CI when the
  `INFOR_TEST_URL_RUMC` / `INFOR_TEST_URL_RUSH_OAK_PARK` GitHub Actions secrets are
  configured.

## [0.65.0] — 2026-09-15

### Added

- **Digest size controls in Preferences — per-company job cap and status exclusions.**
  Gmail collapses large digests as "quoted text" when consecutive emails share many
  identical job listings. Two new optional filters on the Preferences page reduce
  digest size before the email is assembled:

  - **Max jobs per company (0 = unlimited).** When set, each company section is
    capped at that many listings; a "… and N more — view all" note (linking to
    the Jobs page when `PUBLIC_BASE_URL` is set) is appended so nothing is silently
    dropped.

  - **Don't include jobs with status.** Checkboxes for each user-settable status
    (Not Interested, Rejected, Ignored, Applied, Accepted) let you exclude jobs
    you have already acted on from future digests.

  Both settings are stored in the `settings` table, exported/imported with
  settings.json, and take effect on the next scheduled (or manual) run with no
  restart needed.

  Note: duplicate jobs and listings removed from job boards are already excluded
  from every digest regardless of these settings.

## [0.64.0] — 2026-09-14

### Fixed

- **SMTP port 465 (implicit TLS) now works (issue I).** The emailer previously
  always used `STARTTLS`, which fails on port 465 because the server expects an
  immediate TLS handshake. Port 465 now uses `smtplib.SMTP_SSL`; all other ports
  continue to use `SMTP` + `STARTTLS`.

- **Pydantic validation errors shown as clean field messages, not raw tracebacks
  (issue J).** Source and import validation failures now display
  `field: message` pairs (e.g. "board_token: String should have at least 1
  character") instead of the raw pydantic error dump with internal type codes
  and documentation URLs.

- **"Status" filter label renamed to "Listing status" (issue K).** The filter
  that selects Active / Removed jobs was labelled "Status", clashing with
  the "Job status" filter (Applied / Ignored / etc.). It is now "Listing status".

- **Validation banners now carry `role="alert"` (issue L).** Error `<div>`s in
  the source form, settings/data, and settings/preferences pages now include
  `role="alert"` so assistive technologies announce them immediately.

- **sources.json writes are now protected by a threading lock (issue M).**
  Concurrent requests (two browser tabs, scheduler + UI) could race on the
  load → modify → save cycle and silently lose one write. A module-level
  `threading.Lock` in `config.py` serializes all read-modify-write operations.

### Changed

- **CI and local dev now match Docker's Python 3.14 runtime (issue N).** The
  Docker base image was already `python:3.14-slim` but CI workflows and the
  README both said 3.12. CI workflows are updated to `python-version: "3.14"`;
  a `.python-version` file is added for pyenv users; README updated. The package
  metadata stays `requires-python = ">=3.12"` so pip installs on earlier Pythons
  are not blocked for users who want to try.

## [0.63.0] — 2026-09-14

### Changed

- **Multi-select filter dropdowns for Source, State, and Job status (closes #100).** The
  **Search name**, **State**, and **Job status** filter dropdowns on the Jobs list and Map
  views now accept multiple selections simultaneously (hold Ctrl/Cmd to select more than one).
  URL params use repeated keys (`?source=A&source=B`). The database layer uses `IN (…)` for
  source and state, and `(IS NULL OR IN (…))` when "No status" is combined with other
  status values. The "All sources / All states" default options are removed — leaving nothing
  selected is equivalent to "show all".

## [0.62.0] — 2026-09-14

### Changed

- **Email digest: per-company "Newly identified / Already identified" split (resend mode).** When
  **Resend jobs** is enabled in settings, each company section in the digest email is now split
  into two sub-sections: **Newly identified** (jobs that have never appeared in a prior digest)
  and **Already identified** (jobs included in at least one previous email). Each sub-section
  shows a placeholder message when empty ("No newly identified jobs." / "No previously identified
  jobs."). When resend is disabled, the existing flat layout is unchanged — all jobs in that
  mode are already new by definition.

## [0.61.0] — 2026-09-14

### Fixed

- **Indeed dedup key normalization (audit Core-func M3 / DB C7).** The dedup
  key for Indeed job postings was built from the full href including rotating
  tracking params (`fccid`, `vjs`, `from`, `tk`, …), causing the same posting
  to be re-reported as new whenever a param changed. The key is now
  `indeed:{jk}` — the stable Indeed job ID only — matching how `linkedin.py`
  already strips its query string. ⚠️ Existing Indeed jobs will appear "new"
  once on the next run after this upgrade, then stabilize.
- **Zip-code geocoding now cached (audit Perf H2 / Security N1).** The `/jobs`
  and `/jobs/map/data` filter routes were calling Nominatim on every page render
  with no caching. A process-lifetime `lru_cache` wrapper now ensures the same
  zip code hits Nominatim exactly once.
- **Encoding correctness (audit i18n M1/M2).** `sources.json` reads and writes
  now use explicit `encoding="utf-8"` (was platform-default, CP1252 on Windows).
  `generic_html.py` sets `resp.encoding = resp.apparent_encoding` before reading
  `resp.text`, replacing the RFC-mandated ISO-8859-1 fallback with
  charset-normalizer detection for pages that omit a Content-Type charset.

## [0.60.0] — 2026-09-14

### Fixed

- **Infor adapter v2 list-view UI support.** The Rush Infor job portal
  (`rushprod-lm01.cloud.infor.com:1444`) upgraded from the old Slickgrid
  card-stack UI to a new list-view SPA. The previous selectors
  (`.inforCardstackCell`, `.slick-row`) no longer matched anything, causing
  the RUMC and Rush Oak Park sources to time out on every run. The adapter now
  auto-detects the UI generation: it tries `li[job-req]` / `.listview-heading`
  (v2) first, then falls back to the original card-stack selectors (v1), so
  both UI generations are supported without any config changes.

## [0.59.0] — 2026-09-07

### Added

- Updated manifest.

## [0.58.0] — 2026-09-07

### Added

- **Google Analytics via env var (issue #122).** Setting `GA_MEASUREMENT_ID` (a GA4
  Measurement ID, format `G-XXXXXXXXXX`) now loads the standard `gtag.js` snippet on every
  page and relaxes the CSP just enough to allow it (`googletagmanager.com` in `script-src`,
  `google-analytics.com`/`analytics.google.com` in `connect-src`). Leaving it unset disables
  tracking entirely — no external script is loaded and the CSP is unchanged from before this
  feature existed.

## [0.57.0] — 2026-09-07

### Security

- **SSRF hardening on all source-URL adapters (issue #131).** `GenericHtmlSource.url`,
  `LinkedInSource.url`, `IndeedSource.url`, `InforSource.url`, `TalentBrewSource.base_url`,
  `WorkdaySource.career_site_url`, and `PhenomPeopleSource.career_site_url` now reject any
  scheme other than `http`/`https` at save time. Every outbound request these adapters make
  (`requests` and Playwright's `page.goto`, including each redirect hop) is now validated
  against a new `app/security/ssrf_guard.py` module that resolves the hostname and rejects
  loopback/link-local/private/reserved targets before the request is made.
- **Origin/Sec-Fetch-Site check on state-changing requests (issue #131).** All `POST`/`PUT`/
  `PATCH`/`DELETE` routes now reject cross-origin requests via a new `OriginCheckMiddleware`,
  closing the gap that made the SSRF above exploitable blind from an unrelated malicious
  webpage. No cookies or session state were added.

### Fixed

- **SQLite WAL mode and busy_timeout (issue #132).** `init_db` now enables `PRAGMA
  journal_mode=WAL` and `PRAGMA busy_timeout=5000`, and the dashboard's "Check job URLs"
  background task now serializes against `orchestrator._run_lock` the same way overlapping
  scrapes already do — previously it could race a concurrent run on the shared connection
  with no coordination.
- **Non-blocking, cached location-override geocoding (issue #133).** Saving a manual location
  override now checks the `geocoded_locations` cache before calling Nominatim, and the
  (still-possible) network call is wrapped in `run_in_threadpool` so it can no longer freeze
  the app's single asyncio event loop for up to 10 seconds.
- **Accessible confirm modal (issue #134).** The shared `#confirm-modal` dialog that gates
  every delete/overwrite action now sets `aria-labelledby`/`aria-describedby`, so screen
  reader users hear what they're confirming, not just "Cancel, button."

### Testing

- Added real (mocked-Playwright) test coverage for `app/adapters/browser.py`'s
  `render_html` — the UA-spoofing workaround and navigation args are now asserted directly
  (issue #135).
- Added coverage for `app/adapters/infor.py`'s pagination/polling branch logic
  (disabled-button stop, zero-card stop, multi-page click loop) via a fake Playwright frame,
  and extracted the polling predicate into a pure `_title_changed` function (issue #136).

## [0.56.1] — 2026-09-03

### Changed

- **Docker host port changed from 8080 to 32600.** `docker-compose.yml` and
  `docker-compose.prod.yml` now map host port `32600` to the container's
  unchanged internal port `8080`, avoiding collisions with other services on
  the common `8080` port. Update bookmarks and firewall rules accordingly —
  the app is now reachable at `http://localhost:32600/`.

## [0.56.0] — 2026-09-03

### Changed

- **Dependency updates.** Bumped `pydantic` to `>=2.13.5`, `ruff` to `>=0.16.5`, the
  `python` base Docker image, `github/codeql-action` (`upload-sarif`) to `4.37.9`, and
  `hadolint/hadolint-action` to `3.5.0`. No behavior changes.

## [0.55.0] — 2026-08-31

### Added

- **"Check job URLs" result now appears as a dashboard row (issue #116).** Clicking
  the "Check job URLs" button now creates a run row in the dashboard table, showing
  "in progress" immediately and updating to the finished timestamp and count of URLs
  removed once complete. URL-check rows display a `"URLs removed"` cell label instead
  of `"New jobs"` in the responsive card layout to distinguish them from scrape runs.
  The button is JS-intercepted (like "Run now") so the in-progress row appears without
  a full page reload.

## [0.54.0] — 2026-08-31

### Changed

- **Content area widens on wide screens (issue #115).** `main` and `footer` now
  expand from a `60rem` cap to `80rem` when the viewport reaches `80rem` or wider
  (≈1280 px at the browser default font size), making better use of horizontal
  space on desktop monitors and large laptop displays. Narrower viewports are
  unchanged.

## [0.53.0] — 2026-08-31

### Fixed

- **Bare ZIP code search now works without ", USA" suffix (issue #117).** Searching
  by ZIP code radius (e.g. `60148`) previously failed unless the user typed
  `60148, USA` — Nominatim's free-text search can't reliably resolve a bare 5-digit
  number to a US postal code. `NominatimGeocoder` now detects the US ZIP pattern
  (`\d{5}` or `\d{5}-\d{4}`) and uses Nominatim's structured `postalcode` +
  `countrycodes=us` query parameters instead, which target the postal-code index
  directly. Free-text queries (city/state, full addresses) are unchanged.

## [0.52.0] — 2026-08-31

### Added

- **Trivy filesystem scan in CI (`trivy-fs` job).** A new `ci.yml` job runs
  Trivy against the repository source and `pyproject.toml` on every PR and
  push to master. It catches CVEs in Python dependencies before the Docker
  image is even built, complementing the existing container image scan.
- **SARIF upload for Trivy findings.** Both the new filesystem scan and the
  existing container image scan now upload results in SARIF format to the
  repository's **Security → Code scanning** dashboard. Vulnerabilities are
  tracked there over time alongside CodeQL findings. The container scan still
  gates the build — it fails on unresolved CRITICAL/HIGH findings — and now
  also reports them as code-scanning alerts.
- **`security-events: write` permission on the Docker build job.** Required
  for SARIF upload; previously omitted since only table-format output was used.

## [0.51.0] — 2026-08-31

### Fixed

- **"None" in Company field after a validation error (audit U1).** Submitting the Add
  Source form with Company left blank, then hitting a validation error, re-rendered the
  form with the literal text "None" in the Company input — `echo_source()` coerces a
  blank company to `None`, and the template's `{{ source.company if source else '' }}`
  rendered it because the echo object itself is always truthy. Fixed with
  `{{ source.company or '' }}`.
- **"Clear job cache" had no confirmation dialog (audit U3).** Every other destructive
  action on the Settings → Data page (Delete source, Import settings) used the app's
  `data-confirm-*` modal before submitting; Clear job cache was the lone exception
  despite its own warning about triggering a large digest email. Now wired to the same
  confirm-modal pattern.
- **Jobs Map container had no accessible name (audit A2).** The Leaflet `<div id="map">`
  had no `aria-label`, leaving the interactive region unnamed for screen-reader landmark
  navigation. Added `aria-label="Job locations map"`.

## [0.50.0] — 2026-08-30

### Added

- Dependabot

## [0.45.0] — 2026-08-25

### Added

- **State filter:** a State dropdown on the Jobs page and Jobs Map filters results by
  geocoded region (`geocoded_locations.region` as set by Nominatim). Populated dynamically
  from already-resolved job locations — no extra geocoding required.
- **Zip/location + radius filter:** a text input (zip code or city) paired with a miles
  dropdown (10 / 25 / 50 / 100 mi) on the Jobs page and Jobs Map. The input is geocoded
  on each filtered request via the existing Nominatim geocoder; jobs are filtered by
  haversine distance against their geocoded lat/lng. An inline warning is shown when the
  location string cannot be resolved, and the radius filter is skipped gracefully.
  Haversine distance is computed inside SQLite via a registered Python scalar function
  (`haversine_miles`) registered at DB init time.

### Changed

- **Live row updates** (issue #97): status, remove, duplicate, and location-override
  actions on the Jobs page now update in place via AJAX without refreshing the page,
  preserving active filters and sort state.
  - All four POST endpoints detect `Accept: application/json` and return a JSON response
    (`ok`, `message`, plus action-specific fields) instead of a redirect, so the existing
    HTML form fallback continues to work unchanged.
  - The status-change select submits via `fetch` on change; the remove trash-button
    intercepts form submit; the duplicate modal form submits via `fetch`; the
    location-override modal (which already used `fetch`) no longer calls
    `window.location.reload()`.
  - On success a toast notification is shown (using the existing `window.showToast` helper
    added to `toast.js`). On error the toast shows the server's detail message, and the
    status select reverts to its previous value.
  - Rows whose new state no longer matches the active filter (e.g. marked removed while
    the "Active" filter is on, or marked duplicate while duplicates are hidden) are dimmed
    to `opacity: 0.45` via a new `tr.filter-mismatch` CSS class rather than disappearing,
    so the user can keep acting on them.
  - A new `base_location` field is returned by `db.list_jobs` and exposed as a
    `data-base-location` attribute on the location cell, so the location override modal
    can restore the original geocoded location when an override is cleared.

### Added

- **Failed Source Links** (issue #93): failed sources are now clickable links in both
  the email digest and the web dashboard.
  - Each failed source name is rendered as a hyperlink to the source's career site:
    Greenhouse (`boards.greenhouse.io/<token>`), Lever (`jobs.lever.co/<token>`),
    HealthcareSource (`pm.healthcaresource.com/CS/<site_id>`), and any source type that
    carries an explicit URL field.
  - Email links open in a new tab (`target="_blank" rel="noopener noreferrer"`).
  - Web dashboard links use the existing `_external_link` macro (new tab + arrow glyph +
    screen-reader hint) and are rendered as a `<ul>` list rather than comma-separated text.
  - Backward-compatible: old runs with plain-string failed source records in the database
    are deserialized gracefully (name preserved, URL shown as absent).

### Added

- **Job Duplication & Secondary Sources** (issue #82):
  - Any job can now be manually marked as a duplicate via a flag button (&#128258;) in the
    Title column. An optional "duplicate of" note records what the canonical listing is.
    Duplicate jobs are hidden from `/jobs`, `/jobs/map`, and the email digest by default;
    a new **Duplicates** filter dropdown lets you include or view only duplicates.
    Clearing the flag restores a job to normal visibility.
  - Sources can be designated **Secondary** (e.g. Indeed, LinkedIn) via a checkbox in the
    source form. Jobs from secondary sources are tagged with a **2°** badge in the Jobs table.
    The email digest appends `[Secondary]` to the source attribution for those jobs.
    Secondary jobs that are marked duplicate are silently excluded from the digest even when
    `resend_jobs` is enabled.

- **Location Override** (issue #84): a map-pin button (&#128205;) in each job's Location cell
  opens a modal where you can type a replacement location. The location is validated against
  the geocoding provider before saving — if it cannot be resolved to map coordinates the save
  is rejected with an error. Overridden locations are flagged with a pencil icon (&#9998;) in
  the Jobs table and in each job's map popup. Clicking the pin on an already-overridden row
  pre-fills the current override and offers a **Clear override** button to revert.

### Changed

- Both `/jobs` and `/jobs/map` now default the Status filter to **Active** (non-removed jobs
  only) on first load. The filter dropdown and URL reflect this default; selecting "All" in
  the dropdown overrides it. "Clear filters" resets to the same Active default (issue #85).

### Added

- A full application audit covering security, UI/UX, and accessibility —
  see [docs/audits/2026-08-19-app-audit.md](docs/audits/2026-08-19-app-audit.md).
  No Critical findings; one High (SSRF via user-configured source URLs,
  gated by a Medium CSRF finding) plus several Medium/Low UX, robustness,
  and accessibility gaps, now tracked in [ROADMAP.md](ROADMAP.md).
- Jobs map now defaults to a view fitted to whatever's plotted (instead of always opening
  centered on the continental US at a fixed zoom), and always shows a fixed home-location
  pin.
- A **Not Interested** job status, alongside the existing Applied/Ignored/Accepted/Rejected
  set on the Jobs page.
- A "hide Not Interested jobs on the map" preference (Settings > Preferences), on by
  default, so marking a job Not Interested also drops its pin from `/jobs/map`.
- Digest emails now show each job's status (when one is set), its source name, a "View all
  jobs" link back to the web app (requires the new `PUBLIC_BASE_URL` env var — omitted
  when unset), and the timestamp of the run that produced the digest.
- Job location map (`/jobs/map`, linked from the Jobs page): background geocoding of job
  locations via a swappable provider (Nominatim/OpenStreetMap by default, no API key), a
  cache of resolved coordinates, and a Leaflet-based map with clustered markers and a
  per-location job list popup. The Jobs table also gains a Location filter and cleaner
  location display, deduping scraped location text variants into one normalized name
  (issue #49).
- PWA install support: CareerSpyder can now be installed from the browser's
  Add to Home Screen / install prompt (manifest, app icons, standalone
  window). A minimal service worker shows a branded offline page when the
  network is unavailable; it does not cache job/source data or enable
  offline browsing, since that data is always live. The app also gains a
  favicon for the first time.

### Changed

- The Jobs page's Map view link, the Jobs Map page's Table view link, and the Sources
  page's Add source link are now prominent buttons in the top-right of the page title
  instead of plain text links, via new reusable `.page-header`/`.btn` styles.

### Fixed

- On mobile/narrow viewports the last table row (which renders as a stacked card)
  now shows row separators between its fields. Previously, the global CSS rule that
  strips the bottom border from the last desktop table row also removed all internal
  separators inside the last mobile card (issue #83).

- `docker-compose.prod.yml` now mounts `/app/config` and `/app/data` from
  named Docker volumes (`careerspyder_config`, `careerspyder_data`) instead
  of fixed absolute host-path bind mounts. A bind mount still ties
  persistence to a specific host directory existing and staying put; named
  volumes are keyed by name and Docker creates them automatically, which is
  a better fit for a manually managed deploy host. `docker-compose.yml`
  (local dev/CI) is unaffected — it keeps its relative bind mounts, since
  it always runs from a known checkout directory.
- Docs (`README.md`, `docs/USAGE.md`, the in-app `/guide` page, and the Settings → Data
  import/export hint) now mention the Not Interested job status, the "hide Not Interested
  jobs on the map" preference, and the `/jobs/map` page, all of which had shipped without
  being reflected in these references.

## [0.17.0] — 2026-08-17

### Added

- Baseline security response headers (`X-Content-Type-Options`,
  `X-Frame-Options`, `Referrer-Policy`, `Content-Security-Policy`) applied
  app-wide via `app/web/security_headers.py`. Defense-in-depth only — the
  app still has no authentication, by design (see ROADMAP.md).
- `pytest-cov` coverage reporting in CI (`ci.yml`'s `test` job), and ruff's
  bandit-derived `S` rule set enabled in `pyproject.toml` for security
  linting.
- Docker image hardening: the server process now runs as a fixed
  non-root user (`1000:1000`), the `python:3.12-slim` base image is
  pinned by digest, and a `HEALTHCHECK` was added. A new
  `docker-entrypoint.sh` runs as root only long enough to `chown` the
  bind-mounted `./config`/`./data` to `1000:1000` on every start (so
  mismatched host ownership never breaks a deploy — no manual `chown`
  needed), then drops to the app user via `setpriv` before starting
  uvicorn. `docker.yml` now also lints the `Dockerfile` with hadolint
  and asserts the running server process isn't root (via `docker compose
  top`, since the image's default exec user is still root for the
  entrypoint's benefit). `dependabot.yml` now tracks the base image via
  the `docker` ecosystem. Closes ROADMAP's "Docker image hardening" item.
- `SECURITY.md` — vulnerability reporting and the project's documented
  security posture (trusted-network-only, no auth in v1).
- A real end-to-end `run_and_notify` test (`tests/test_scheduler.py`)
  exercising the actual orchestrator and digest builder together, rather
  than mocking both — closes ROADMAP's "scheduler test still mocks the
  orchestrator and digest builder" gap.

## [0.16.0] — 2026-08-17

### Changed

- Dates in the web UI (Jobs page found/removed/emailed/status-history
  timestamps, Dashboard run start/finish times) now display in the
  viewer's local timezone and locale instead of raw UTC. Formatting
  happens client-side, so the underlying data stays UTC and a
  JS-disabled browser still sees the original ISO timestamp. The digest
  email is unchanged (still UTC) since email clients can't reliably run
  JavaScript.

## [0.15.0] — 2026-08-16

### Added

- Job status tracking on the Jobs page — mark a job as Applied, Ignored,
  Accepted, or Rejected (or clear it back to no status) from an inline
  dropdown per row. Every change is timestamped and kept in a per-job
  history, viewable via an expandable "History" section on each row. A
  new Status filter narrows the table to a given status or to jobs with
  no status set (issue #48).

## [0.14.0] — 2026-08-16

### Added

- A toast confirmation appears after every save, update, or delete
  action (adding/editing/deleting a source, saving email or preference
  settings, clearing the job cache, importing settings) — auto-dismisses
  after a few seconds or can be closed manually (issue #45).
- Job posting links on the Jobs page now open in a new tab and show a
  `↗` icon indicating they leave the app (issue #46).

## [0.13.0] — 2026-08-16

### Added

- Column sorting (click a column header to sort ascending/descending)
  and light filters on the Jobs, Dashboard, and Sources tables — Jobs
  filters by company, source, removed/emailed status; Dashboard filters
  by whether a run had failed sources; Sources filters by type. All
  server-side and encoded in the URL, so results are correct across
  pagination and links are bookmarkable (issue #33).

## [0.12.0] — 2026-08-16

### Fixed

- "Run now" on the Dashboard silently did nothing on any day not
  included in the configured "check days" (Preferences) — the same
  day-of-week gate meant for the scheduled daily cron was incorrectly
  applied to the manual button too. Run now now always triggers a scrape
  regardless of the configured days (issue #42).
- Long unbroken strings (e.g. source URLs) on the Guide page overflowed
  their container instead of wrapping, widening the page past the
  viewport (issue #41).

### Added

- The Dashboard now shows past run executions in a paginated,
  auto-refreshing responsive table (reusing the former History page's
  table), with the Run now button at the top; the separate History page
  and nav link have been removed (issue #42).
- A themed, reusable confirm-modal dialog replaces the native
  `confirm()` popup previously used before importing settings, and now
  also guards source deletion, which previously had no confirmation at
  all (issue #40).

## [0.11.0] — 2026-08-16

### Fixed

- The source form had no visible URL field for `linkedin`/`indeed` sources
  — the only URL input lived inside the (hidden, for those types)
  `generic_html` fields panel, so there was no way to enter or edit one
  (issue #35). URL, and separately `max_pages`, are now each a single
  shared input revealed for every type that uses it.
- `max_pages` silently reverted to a type's default on save. Each of
  `infor`/`talentbrew`/`workday`/`findly` rendered its own `<input
  name="max_pages">`; a browser submits every same-named field in the DOM
  regardless of visibility, so on save the last one in document order
  silently overwrote whichever type was actually selected (issue #36).
  Consolidated to one shared field per the fix above.

### Added

- The "Test this source" preview on the source form now renders results
  as a table (Title, URL) instead of a long bullet list, paginated at 25
  rows per page (issue #37). Result URLs are scheme-sanitized
  server-side before being linked, matching the existing `/jobs`-page
  treatment of scraped URLs.

## [0.10.0] — 2026-08-16

### Added

- Main navigation collapses into a hamburger menu below a `40rem`
  viewport width; History, Jobs, and Sources tables switch to a
  stacked card layout at the same breakpoint (issue #34).
- Recipient email addresses (Preferences tab) are now validated both
  in the browser (`required` + native `type="email"` checking) and on
  the server — a malformed address is rejected with an inline error on
  save, and silently dropped (rather than failing the whole import) if
  present in an imported `preferences.email_to` list (issue #34).
- Importing settings now asks for confirmation before replacing the
  entire source list (issue #34).
- The History page has a **Refresh** button and auto-polls every 10
  seconds while any listed run is still in progress, stopping once it
  finishes (issue #34).

### Fixed

- Recipient email inputs now pick up the app's dark-mode styling —
  previously `input[type="email"]` was missing from the shared input
  CSS rule and fell back to browser-default (light) styling (issue
  #34).

## [0.9.0] — 2026-08-16

### Added

- Settings export/import (Data tab) now also covers Preferences-tab
  settings — check days, resend behavior, and digest recipients —
  alongside the existing source list, in one `settings.json` file
  (issue #29). `preferences` is optional in an uploaded file; if
  absent, stored preferences are left untouched, so old sources-only
  exports still import cleanly.

## [0.8.0] — 2026-08-14

### Added

- `/jobs` page (issue #28) listing every job CareerSpyder has ever found —
  company, search name, linked title, location, date found, date removed
  (if no longer found), age in days, whether/when it was included in a
  digest email, and a summary (first 250 characters) where available.
- Removal tracking: a job is marked removed when its source scrapes
  successfully but no longer returns it, or when its source is deleted
  from `sources.json` entirely. A removed job that reappears in a later
  run is automatically reactivated. Reconciliation uses each source's
  unfiltered results, so tightening `include_keywords`/`exclude_keywords`
  can never make a still-live posting look removed.
- Email tracking: a job's emailed timestamp is set only when the digest
  email containing it actually sends successfully.
- `summary` field for `greenhouse` and `lever` sources — both APIs
  already return a job description (Greenhouse needs `content=true` on
  the request; Lever returns it by default), truncated to 250 characters.
  Other source types don't populate it, since that would require an
  extra per-job HTTP request.

### Security

- Hardened `app/textutils.py::safe_url_scheme` (shared by the digest
  email and the new `/jobs` page) against a scheme-detection bypass: a
  control character or Unicode whitespace embedded inside a scheme name
  (e.g. a raw vertical tab in `"java<TAB>script:alert(1)"`, written
  mid-word) made the underlying URL parser fail to detect any scheme at
  all, letting the raw string through the http(s)-only allowlist
  unchecked.

## [0.7.0] — 2026-08-14

### Added

- Preferences tab: choose which days of the week to check for jobs and
  send a digest, choose whether a still-listed job is resent in every
  digest or emailed once ever, and add multiple digest recipients. The
  "To address" field moved from the Email tab to Preferences as part of
  this; the Email tab now holds SMTP transport config only.

## [0.6.0] — 2026-08-14

### Added

- Form layout and CSS polish: labels stack above their inputs (checkboxes
  and radios stay inline), `select`/checkbox/radio/file inputs now match
  the styled text inputs instead of rendering as unstyled browser
  defaults, and the source form's per-type fields get a visual grouping
  border so it's clear which fields apply to the selected source type.

## [0.5.0] — 2026-08-14

### Added

- Modernized the web UI's visual theme (red/white/black palette, card
  layout, primary-button styling) and moved the Light/Dark theme toggle
  out of the header into a new `/settings/preferences` tab, expanded to a
  three-way Light/Dark/System choice.
- `docker.yml`'s build/scan/smoke-test job now publishes the image to Docker
  Hub (`jasonkryst/careerspyder`, tagged `:latest` and with the
  `pyproject.toml` version) on every push to `master`, after the existing
  Trivy scan and smoke test pass — never on PRs.
- `docker-compose.prod.yml` — a pull-only compose file for Portainer/production
  deployment, separate from `docker-compose.yml` (which still builds from
  source, since CI needs to test each PR's actual code).
- `infor` source type, for employers on Infor's Global HR /
  CandidateSelfService platform (e.g. Rush University Medical Center).
  Drives Playwright directly to reach job listings nested in a
  same-origin iframe and paginated via a JS grid — no public API or
  static HTML is available on this platform. No per-job link exists on
  this platform; the digest links to the listing page itself.
- `healthcaresource` source type, for employers on the
  HealthcareSource/symplr talent platform (e.g. Rush Copley Medical
  Center). Calls a directly-callable JSON API (no browser needed) and
  fetches every posting in one call — real per-job URLs, unlike the
  `infor` source type.
- `talentbrew` source type, for employers on Radancy's TalentBrew
  career-site platform (e.g. Northwestern Medicine). Calls the
  platform's internal AJAX results endpoint with an explicit Title-A-Z
  sort for deterministic pagination — the default "Relevancy" sort was
  verified to produce heavily overlapping, unreliable pages on a real
  site. Paginates up to the platform's own reported total page count.
- `workday` source type, for employers on Workday's recruiting platform
  (e.g. Duly Health and Care). Calls Workday's public CXS jobs API
  directly — no auth, no browser, and the same adapter works for any
  Workday tenant. Handles two verified pagination quirks: the reported
  result total is only trustworthy on the first page, and paging past
  the real end silently wraps back to page 1 instead of returning empty.
- `phenompeople` source type, for employers on Phenom People's
  "CareerConnect" career-site platform (e.g. Ascension Health). Calls
  the platform's own internal, unauthenticated JSON search endpoint —
  no cookies, no CSRF token, no browser — and fetches every matching job
  in a single call. An optional `state` field scopes results to one of
  the platform's own facets, since the unfiltered listing was found to
  be personalized to the requester's own IP-geolocated location rather
  than a stable nationwide list.
- `findly` source type, for employers on the Findly/Radancy career-site
  platform (e.g. Advocate Health). Calls the platform's shared,
  cross-tenant JSON API directly (no browser needed), paginating in
  fixed pages of 500 up to a configurable `max_pages`, with an explicit
  deterministic sort — a live smoke test found the API's default
  ordering shifts across paginated requests, producing duplicate jobs
  without one.
- Enhanced web UI (#12): responsive layout down to narrow/mobile viewports,
  light/dark theme (follows `prefers-color-scheme` by default, with a
  manual toggle that persists via `localStorage`), accessibility
  improvements (skip-to-content link, semantic landmarks, scoped table
  headers, visible focus outlines, `aria-current` on the active nav link),
  server-side pagination on the `/history` and `/sources` tables (25 rows
  per page via `?page=`), and a footer showing the app name and version.
- Settings page Data tab (#14): `/settings/data` adds a job-cache clear
  (empties the `jobs` dedup table so the next run re-reports every
  currently known job as new) and sources.json import/export (export
  downloads the current source list; import validates and replaces it
  entirely, rejecting bad JSON or schema-invalid sources without touching
  the file on disk). The existing SMTP settings form moved to
  `/settings/email`; `/settings` now redirects there.

## [0.1.0] — 2026-08-11

Initial release. A self-hosted Docker app that scrapes configured job
sources daily, dedupes against SQLite, emails a digest of new postings, and
provides a server-rendered web UI for managing sources and settings. Built
from `docs/superpowers/specs/2026-08-09-careerspyder-design.md` via
`docs/superpowers/plans/2026-08-09-careerspyder-v1.md`.

### Added

- `Job` model and a SQLite-backed store (`jobs`, `runs`, `settings` tables)
  with dedup-by-key, run-history tracking, and first-boot settings seeding
  from environment variables.
- `sources.json` config schema (pydantic, discriminated by `type`) with
  CRUD helpers, and per-source `include_keywords` / `exclude_keywords`
  filtering.
- Five source adapters, all sharing the `fetch(source, **injectable_io) ->
  list[Job]` signature so tests never touch the network or launch a real
  browser:
  - `greenhouse` and `lever` — direct calls to each ATS's public JSON board
    API.
  - `generic_html` — CSS-selector scraping over plain HTTP, or over a
    headless-Chromium render when `render_js: true`.
  - `linkedin` and `indeed` — best-effort headless-Chromium scraping,
    isolated from the other adapters so their breakage can't cascade.
- Orchestrator that runs every configured source, applies keyword filters,
  dedupes new jobs against the store, and records per-run history with
  per-source failure isolation (one bad source never blocks the rest).
- Digest builder (new jobs grouped by company + a failed-sources section)
  and an SMTP emailer; the digest is sent only when a run has at least one
  new job or one failure, and stays silent on a clean run.
- In-process daily scheduler (APScheduler) wired to the orchestrator and
  emailer.
- FastAPI web UI: dashboard with a "Run now" button, run history, a
  sources list with add/edit/delete, a source form with a live "test this
  source" preview endpoint, and a settings page for SMTP host/port/from/to
  (the SMTP password is intentionally never shown or editable here — env
  var only).
- Docker packaging (`Dockerfile`, `docker-compose.yml`, `.dockerignore`)
  for deployment as a Portainer stack, verified via a manual smoke test
  against a real public Greenhouse board.

### Fixed

Found by a whole-branch code review after the initial build and addressed
before this release:

- A fresh deploy had no `sources.json`, which 500'd every source-management
  page and crashed the daily cron job; missing config is now treated as an
  empty source list.
- Required source fields (`board_token`, `url`, CSS selectors) accepted
  empty strings from the source form, since hidden fields for other source
  types are still submitted by the browser; these fields now reject blank
  values, and blank/whitespace input re-renders the form with an error
  instead of saving a broken source or crashing at scrape time.
- Invalid form submissions and unknown source IDs returned raw HTTP 500s
  instead of a re-rendered form or a 404.
- The "test this source" preview endpoint ran its adapter call
  synchronously inside an `async def` handler, which could block all HTTP
  handling on the single Uvicorn process for the duration of a slow
  scrape or a Playwright launch.
- `smtplib.SMTP()` had no connect timeout, so a single wedged SMTP
  connection could permanently stall every future scheduled run (given
  APScheduler's default of one job instance at a time); email-send
  failures are now caught and logged instead of propagating.
- The shared SQLite connection had no lock around a run, so an overlapping
  "Run now" click and daily cron (or two "Run now" clicks) could both see
  the same jobs as new and send duplicate digest emails.
- Scraped URLs from the `indeed` and `generic_html` adapters were stored
  as-is, producing dead relative links in digest emails; they're now
  resolved to absolute URLs against the source's URL.
- `sources.json` was rewritten non-atomically (direct truncate-and-write),
  risking a corrupted config file on a crash or full disk mid-write; saves
  now write to a temp file and atomically swap it in.
- Jinja2 templates were loaded from a path relative to the process's
  current working directory and weren't included in the installed
  package's package data, so an installed (non-source-tree) deployment of
  the package would have no templates to render.
