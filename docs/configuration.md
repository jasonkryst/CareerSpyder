← [Back to README](../README.md)

# Configuration

Environment variables, the per-type source field reference, and how secrets are handled. See [deployment.md](deployment.md) for running the container and [USAGE.md](USAGE.md) for example values for every source type.

## Environment variables

| Variable | Required | Purpose |
|---|---|---|
| `DATABASE_URL` | Yes | PostgreSQL DSN, e.g. `postgresql://user:pass@host:5432/careerspyder`. The provided compose files build this from `POSTGRES_PASSWORD`. |
| `POSTGRES_PASSWORD` | Yes (compose) | The database password. Both compose files refuse to start without it (there is no default). |
| `ADMIN_USERNAME` | Yes (first boot) | Username for the initial admin account. Ignored once an admin exists in the database. |
| `ADMIN_PASSWORD` | Yes (first boot) | Password for the initial admin account (plain text; hashed with bcrypt before storage). Ignored once an admin exists, and removed from the process environment after startup. Prefer `ADMIN_PASSWORD_HASH`, a pre-hashed bcrypt string, so the plain password never sits in the stack definition; once the admin exists, you can delete either variable. |
| `ADMIN_EMAIL` | No | Email address for the initial admin account (defaults to `{ADMIN_USERNAME}@localhost` if unset). |
| `SECRET_KEY` | Yes | A long random string used to sign session cookies. Generate with e.g. `python -c "import secrets; print(secrets.token_hex(32))"`. Changing this value invalidates all active sessions. **Required:** the app refuses to start if it is unset, a published placeholder, or shorter than 32 characters. |
| `SMTP_PASSWORD` | Yes, to send email | The SMTP account password. **Container env var only** — never written to disk, never shown or editable in the UI. See [Secrets](#secrets). |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `EMAIL_FROM`, `EMAIL_TO` | No | First-boot defaults only. They seed the `settings` table the very first time the database is empty; after that, `/settings` is the source of truth and these env vars are ignored. |
| `RUN_CRON` | No (default `0 7 * * *`) | Cron expression (5 fields: `min hour dom month dow`) controlling when the daily scrape runs. `0 7 * * *` means 07:00 every day in `TZ`. See [crontab.guru](https://crontab.guru) for reference. |
| `TZ` | No (default `UTC`) | Timezone the scheduler and `RUN_CRON` are interpreted in. |
| `PUBLIC_BASE_URL` | Yes, for password-reset emails | The site's canonical public URL (e.g. `https://jobs.example.com`). Password-reset links are built from it — without it, account-recovery emails are not sent. Also used for invite links and the digest's "View all jobs" link. If it starts with `https://`, the session cookie is marked `Secure`, so sign in through that URL rather than plain `http://host:port`. |
| `ALLOWED_HOSTS` | No | Comma-separated hostnames the app will serve (e.g. `jobs.example.com,localhost`). Requests with a non-matching `Host` header get a 400. When unset, it defaults to `PUBLIC_BASE_URL`'s host plus `localhost` and `127.0.0.1` (for Docker's healthcheck), so opening the app by bare IP stops working once `PUBLIC_BASE_URL` is set — add the IP here if you need it. With neither set, all hosts are accepted. |
| `SESSION_IDLE_HOURS` | No (default off) | Sign out a browser that hasn't been used for this many hours (e.g. `12`). Sessions always end after 7 days, on sign-out, and on a password change; this adds an inactivity limit. |
| `BIND_ADDRESS` | No (default `127.0.0.1`) | Compose only: the host interface port `32600` is published on. The loopback default keeps the plain-HTTP port off the LAN; set it to the host's LAN IP (or `0.0.0.0`) when the reverse proxy runs on another machine, and firewall the port to the proxy. See [deployment](deployment.md#behind-a-reverse-proxy). |
| `MEM_LIMIT` | No (default `2g`) | Compose only: the app container's memory limit. |
| `CHROMIUM_SANDBOX` | No | Set to `1` to enable Chromium's OS-level sandbox inside the container. Requires unprivileged user namespaces on the host (see [SECURITY.md](../SECURITY.md)). Leave unset (the default) when unsure. |
| `GA_MEASUREMENT_ID` | No | A GA4 Measurement ID (format `G-XXXXXXXXXX`) to enable Google Analytics page-view tracking. Without it, no `gtag.js` script is loaded and the CSP stays locked down to just this site. |
| `CARTO_API_KEY` | No | A CARTO basemaps API key, appended to `/jobs/map` tile requests as `?key=`. When unset, the map uses CARTO's free public basemaps endpoint. |
| `GEOCODER_PROVIDER` | No (default `nominatim`) | Which geocoding provider resolves job locations for the map and radius filter. |
| `TRUSTED_PROXIES` | Yes, behind a reverse proxy | Comma-separated IPs **or CIDR ranges** of reverse proxies whose `X-Forwarded-For` / `X-Real-IP` headers the rate limiter should trust. Behind Nginx Proxy Manager or another proxy in a Docker network, use `172.16.0.0/12` (covers every Docker bridge gateway, which can change between restarts). With a chain such as Cloudflare → NPM, list both (add Cloudflare's published ranges). When unset, the direct peer IP is always used. That's correct when nothing sits in front of the app, but behind a proxy every visitor then shares one sign-in limit, and a warning is logged the first time a forwarded header is ignored. See [Behind a reverse proxy](deployment.md#behind-a-reverse-proxy). |
| `CHECK_BREACHED_PASSWORDS` | No (default off) | Set to `true` to reject new passwords (registration, reset, change password) that appear in the [Have I Been Pwned](https://haveibeenpwned.com/Passwords) breach corpus. Uses the k-anonymity range API: only the first 5 hex characters of the password's SHA-1 leave the server. **Requires outbound HTTPS to `api.pwnedpasswords.com`** — leave unset on air-gapped installs. If the API is unreachable the check fails open (the password is accepted on the local rules) and a warning is logged. Login is never affected. See [SECURITY.md](../SECURITY.md#password-policy). |
| `PASSWORD_MIN_LENGTH` | No (default `8`) | Minimum length for new passwords, in characters. Values below 8 (the NIST SP 800-63B floor) are raised to 8, values above 64 lowered to 64. NIST recommends 15 when the password is the only factor. Existing passwords keep working at login regardless. |
| `GITHUB_TOKEN` | No | A fine-grained PAT with `issues: write` on this repo. When set, the source form's "Report as unsupported" button files a GitHub issue directly; otherwise it opens a pre-filled new-issue page. |

`docker-compose.yml` and `docker-compose.prod.yml` only pass through the
variables they list under `environment:` — add any optional variable above
that you set in `.env` (e.g. `CARTO_API_KEY`, `TRUSTED_PROXIES`,
`CHECK_BREACHED_PASSWORDS`) to your
compose file's `environment:` block too, or the container won't see it.

## Sources

Sources are managed through the `/sources` UI and stored per-user in the
PostgreSQL database. Each source has a generated `id` (used by the UI for
edit/delete links), a `type` that determines which adapter handles it and
which other fields are required, and two optional keyword filters.

Field reference:

| Type | Required fields | Notes |
|---|---|---|
| `greenhouse`, `lever` | `board_token` | The token in the ATS's board URL, e.g. `boards.greenhouse.io/<board_token>`. |
| `generic_html` | `url`, `selectors.job_card`, `selectors.title`, `selectors.link` | `selectors.location` is optional. Set `render_js: true` if the page needs JavaScript to populate listings (uses headless Chromium instead of a plain HTTP GET). |
| `linkedin`, `indeed` | `url` | Point at a job search results URL. Always uses headless Chromium — see the caveat below. |
| `infor` | `url` | For employers on Infor's Global HR / CandidateSelfService platform. `url` is the full listing page URL. `max_pages` (default 3) bounds how many pages of results are crawled per run — the board is sorted newest-first by default, so this captures the newest postings without a slow full-catalog crawl. All pages are read from a single headless-browser session (the board is loaded once, then paged in place), and the initial load is retried once if the board is slow to render. There is no per-job link on this platform (confirmed via direct investigation): the digest links to the listing page itself, not the individual posting. |
| `healthcaresource` | `site_id` | For employers on the HealthcareSource/symplr talent platform (e.g. `pm.healthcaresource.com/CS/<site_id>`). Calls a directly-callable JSON API — no browser needed. Unlike `infor`, this platform has real per-job URLs and fetches every posting in one call (no pagination limit needed). |
| `talentbrew` | `base_url` | For employers on Radancy's TalentBrew career-site platform (e.g. `jobs.nm.org`). `base_url` is just the site's origin. Calls the platform's own internal AJAX results endpoint with an explicit Title-A-Z sort — the default "Relevancy" sort was found to paginate unreliably (heavily overlapping pages), so this adapter deliberately avoids it. Paginates automatically up to the platform's own reported total page count, capped by `max_pages` (default 60) as a safety backstop. A live smoke test found a small (~0.5%) rate of duplicate job keys even with the deterministic sort, likely from ties in title text at page boundaries on a constantly-changing live board — harmless, since the orchestrator already dedupes by key before persisting. |
| `workday` | `career_site_url` | For employers on Workday's recruiting platform — one of the largest ATS platforms, and this adapter works identically for any Workday tenant, not just the one it was built against. `career_site_url` is the full career site URL (e.g. `https://<tenant>.wd1.myworkdayjobs.com/<site>`); the API URL and job-detail links (`<career_site_url>/job/...`) are both derived from it. No auth, no browser needed. Two verified API quirks are handled internally: the reported result total is only trustworthy on the first page (later pages report 0 regardless), and requesting a page past the real end silently wraps back to page 1 instead of returning empty — the adapter freezes the total from page 1 and never crosses that computed boundary. |
| `phenompeople` | `career_site_url` | For employers on Phenom People's "CareerConnect" career-site platform (e.g. `jobs.ascension.org`). Calls the platform's own internal, unauthenticated JSON search endpoint (`POST {career_site_url}/widgets`) — no cookies, CSRF token, or tenant ID needed; verified directly to work with a cookie-free request. A single call with a generously large page size returns every matching job at once, same tradeoff as `healthcaresource`. The optional `state` field maps to the platform's own "State" facet (e.g. `"Illinois"`) — worth setting explicitly, since the site's *unfiltered* search results are personalized to the requester's own IP-geolocated location rather than being a stable nationwide list. Job-detail URLs are built as `{career_site_url}/us/en/job/{job_id}` — verified the platform ignores any title-slug suffix entirely, so none is generated. |
| `findly` | `org_id`, `career_site_url` | For employers on the Findly/Radancy career-site platform (e.g. Advocate Health at `careers.aah.org`, WordPress sites running the "CWS" plugin). Calls the platform's shared, cross-tenant, unauthenticated JSON API (`jobsapi-internal.m-cloud.io/api/job`) — no cookies or site-specific auth needed, just the numeric `org_id` tenant identifier (found in the target site's `cws_opts` JS object). Paginates in fixed pages of 500 (the platform's own cap — larger `Limit` values silently return zero results) up to `max_pages` (default 20), always with an explicit `open_date`/descending sort — a live smoke test found the API's *default* ordering is unstable across pages (210 duplicate job keys, ~8%, without an explicit sort; zero with one). Each record already carries an absolute, resolvable job-detail `url`, so no slug reconstruction is needed. `career_site_url` is captured for documentation only; the adapter doesn't read it. |

`include_keywords` / `exclude_keywords` are optional on every type and
default to no additional filtering beyond what the source itself returns.
`board_token`, `url`, and the required `selectors` fields must be
non-empty — the web form rejects blanks (including whitespace-only
values) before saving.

## Secrets

The SMTP **password** stays a container env var (`SMTP_PASSWORD`) only —
never written to the database, never shown or editable in the UI. Every
other setting (host, port, from/to addresses) is editable at runtime
through `/settings`, persisted in the database, and survives restarts and
redeploys.
