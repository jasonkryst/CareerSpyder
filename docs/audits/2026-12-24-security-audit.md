# CareerSpyder security audit — 2026-12-24

**Scope:** Full-application security review of `master` at `v2.4.5`
(`d37f7a0`): authentication and sessions, authorization and tenant
isolation, CSRF, XSS (server templates, client JS, the digest email), SQL
injection, SSRF (the `requests` and Playwright paths), rate limiting,
security headers, secrets handling, resource exhaustion, and the
container/compose deployment. Mapped to the OWASP Top 10 (2021).

**Method:** A static review of every route in `app/web/`, the `app/db.py`
query builders, every adapter's outbound calls, `app/security/`, the
templates and static JS, `Dockerfile`, `docker-compose.yml`, and
`docker-entrypoint.sh`. The one finding that could be reproduced without
a server (S9's Findly `javascript:` URL) was checked against the pydantic
model directly. Findings already fixed or accepted in the
[2026-09-27 audit](2026-09-27-security-audit.md) and SECURITY.md's
"Residual risks" section are not raised again. Where a gap remains next to
an earlier fix, it is filed as a follow-up and the earlier ID is cited.

**Severity:** Nothing is Critical or High. The app's invite-only, small,
trusted-group model (SECURITY.md) limits who can reach most of these
findings. Severities below assume a malicious *member*, or a malicious
*page that a member points a source at*, rather than an anonymous
attacker, except where a finding says "unauthenticated".

**Deployment context:** Production runs the compose stack in Docker,
managed by Portainer on Proxmox, with Nginx Proxy Manager (NPM)
terminating TLS in front. The notes below say how that setup affects each
finding.

| Finding | Effect of the NPM / Portainer / Proxmox setup |
|---|---|
| S8 (HSTS) | NPM can send HSTS today: proxy host → SSL → *HSTS Enabled*. Turn it on there. The app-side header stays as defense in depth, since a Proxmox-LAN client that hits port 32600 directly would bypass NPM. `Cache-Control: no-store` and the CSP additions still need app changes. |
| S10 (port binding) | Binding to `127.0.0.1` only works if NPM shares the Docker host. If NPM is on the same Docker host, put both on a shared Docker network and drop the `ports:` mapping entirely. If NPM runs in another LXC/VM, bind to the interface NPM uses and restrict `32600/tcp` to NPM's IP with the Proxmox firewall (Datacenter/Node/VM → Firewall), so LAN clients can't bypass TLS. |
| S7 / rate limiting | Set `TRUSTED_PROXIES` to NPM's exact address (its container IP on the shared network, or its LXC/VM IP) instead of the broad `172.16.0.0/12`. Every container on every bridge falls inside that range, including other Portainer stacks, and so can traffic forwarded by Docker's userland proxy. A trusted peer can forge `X-Forwarded-For` and get around the login limit. |
| S6 (secrets) | Env vars set in a Portainer stack are visible to any Portainer user with access to that environment (*Container → Inspect*, the stack editor). After the first start, drop `ADMIN_PASSWORD` from the stack (keep `ADMIN_PASSWORD_HASH`), and limit Portainer access to admins. |
| S2 (sessions) | NPM's TLS plus `PUBLIC_BASE_URL=https://…` already makes the session cookie `Secure`. Revocation is fixed in the app (v2.5.0); nothing to change in NPM. |
| S4 (DoS) | A compose `mem_limit`, or the Portainer container resource limit, keeps a memory blow-up inside the container instead of reaching the Proxmox guest. |

---

## Summary

All eleven findings are fixed in **v2.5.0**; the Status column says how.

| ID | Finding | OWASP | Severity | Issue | Status |
|---|---|---|---|---|---|
| S1 | `/sources/report-unsupported` files unlimited GitHub issues with the server's token; markdown/@mention injection | A01/A04 | Medium | [#325](https://github.com/jasonkryst/CareerSpyder/issues/325) | Fixed: per-user limit (3/h), token only for admins, host/URL sanitized and fenced |
| S2 | Logout doesn't revoke the session; stolen cookies stay valid up to 7 days; no "sign out everywhere" | A07 | Medium | [#326](https://github.com/jasonkryst/CareerSpyder/issues/326) | Fixed: server-side session table; logout revokes; sign out other devices; idle timeout opt-in |
| S3 | Browser SSRF guard re-resolves DNS for documents and sub-resources (rebinding), not just WebSockets | A10 | Medium | [#327](https://github.com/jasonkryst/CareerSpyder/issues/327) | Fixed: per-launch loopback egress proxy pins every browser connection |
| S4 | No response-size cap or total deadline on outbound fetches | A04 | Medium | [#328](https://github.com/jasonkryst/CareerSpyder/issues/328) | Fixed: 10 MB cap, 60 s total deadline, browser HTML capped |
| S5 | Preview, detect-platform and location-override have no per-user rate limit | A04 | Medium | [#329](https://github.com/jasonkryst/CareerSpyder/issues/329) | Fixed: per-user limits; process-wide Nominatim throttle |
| S6 | Unsandboxed Chromium inherits every app secret from the environment | A05 | Low | [#330](https://github.com/jasonkryst/CareerSpyder/issues/330) | Fixed: allowlisted Chromium env; `ADMIN_PASSWORD` dropped after seeding |
| S7 | Auth rate limits are per-IP only: no per-account limit, IPv6 per-address, unbounded bucket dict | A07 | Low | [#331](https://github.com/jasonkryst/CareerSpyder/issues/331) | Fixed: per-username and per-email limits, IPv6 /64, bucket sweep + cap |
| S8 | Missing HSTS, `Cache-Control: no-store`, CSP `base-uri`/`form-action` | A05 | Low | [#332](https://github.com/jasonkryst/CareerSpyder/issues/332) | Fixed: HSTS on https, no-store, CSP base-uri/form-action, Permissions-Policy, COOP |
| S9 | Findly `career_site_url` accepts `javascript:`; failed-source links unfiltered; unconstrained source ids and text lengths | A03 | Low | [#333](https://github.com/jasonkryst/CareerSpyder/issues/333) | Fixed: URL/length/id validation, `safe_href` filter, migration 0008 repairs rows |
| S10 | Fail-open deployment defaults (`POSTGRES_PASSWORD=dev`, all-interfaces port, `ALLOWED_HOSTS=*`) | A05 | Low | [#334](https://github.com/jasonkryst/CareerSpyder/issues/334) | Fixed: required DB password, loopback bind, caps dropped, `ALLOWED_HOSTS` default |
| S11 | Digest recipients are unverified: the instance can relay mail to arbitrary addresses | A04 | Low | [#335](https://github.com/jasonkryst/CareerSpyder/issues/335) | Fixed: confirmed recipients only for members; rate-limited confirmations |

---

## Medium

### S1. GitHub issue filing is unthrottled and injectable — *internal*

`app/web/routes_sources.py:242`; `app/platform_detector.py::report_unsupported`

Any signed-in user can make the server create an issue on the maintainer's
repo with `GITHUB_TOKEN`. Nothing limits the rate, so one loop can burn the
token's quota and fill the repo with spam attributed to the operator. The
submitted URL goes verbatim into the issue title and inside a single
backtick code span in the body. A URL that contains a backtick ends the
span, so the rest renders as Markdown: `@mentions` notify real GitHub users,
and links and images render.

**Fix:** a per-user rate limit; only http(s) URLs, length-capped, with
backticks and `@` neutralized or only the host sent; consider making the
token path admin-only.

### S2. Sessions survive logout — *external (stolen cookie)*. Follow-up to M5.

`app/web/routes_auth.py::logout`; `app/web/auth.py`; `app/web/main.py`

Sessions are Starlette signed cookies (7-day `max_age`) with no server-side
state. M5 added a password-hash fingerprint, so a password change or a
deactivation kills every session. Logout only clears the cookie in *this*
browser, though, so a copy captured earlier keeps working for the rest of
its 7 days. Users can't sign out everywhere without changing their
password, and there's no idle timeout. (Starlette 1.9 re-signs the cookie
only when the session changes, so the 7 days count from login, not from
last use.)

**Fix:** a per-user `session_epoch` column, carried in the session and
checked next to `pw_fp`. Logout, or "sign out of all devices", increments
it.

### S3. Browser guard rebinding window covers more than WebSockets — *external content*. Follow-up to M2/H4.

`app/security/ssrf_guard.py::make_route_handler`

The `requests` path pins the validated IP. The Playwright path checks
first and connects second: `route.fetch()` (documents) and
`route.continue_()` (sub-resources) both make Playwright or Chromium resolve
the host again. So a TTL-0 rebinding domain can reach loopback, link-local,
the compose network, or the LAN through any JS-rendered source. Until this
audit, SECURITY.md listed only the WebSocket case.

**Fix:** route Chromium through a local pinned egress proxy that reuses
`_resolve_public_ip`. Pinning the top-level host with
`--host-resolver-rules` is a partial fix. SECURITY.md's residual-risks
section has been updated in the meantime.

### S4. Outbound responses are unbounded — *external content*

`app/security/ssrf_guard.py::safe_request`; every adapter's `resp.text` / `resp.json()`

`requests` loads the whole body into memory and decompresses gzip
transparently. Its `timeout` is a between-bytes limit, not a total one. A
page a member picks can therefore exhaust the container's memory with a
large body or a gzip bomb, taking down the scheduler and web UI for every
tenant. It can also hold a worker, `_run_lock`, or a preview-semaphore slot
indefinitely by dripping bytes.

**Fix:** stream with a cap on decoded bytes and a wall-clock deadline
inside `safe_request`.

### S5. Expensive endpoints without per-user limits — *internal*

`/sources/test-preview` (Chromium launch, global `Semaphore(3)` only),
`/sources/detect-platform` (outbound fetch), and `/jobs/location-override`.
The last one makes a live Nominatim call that skips the geocoding service's
1 req/s pacing, which risks an IP ban that would stop geocoding for every
user.

**Fix:** a `ratelimit.check` per user on each endpoint, plus a global
Nominatim throttle.

---

## Low

- **S6. Chromium inherits secrets** (follow-up to M8). Playwright passes the
  app's full environment, including `SECRET_KEY`, `SMTP_PASSWORD`,
  `DATABASE_URL`, `GITHUB_TOKEN` and plaintext `ADMIN_PASSWORD`, to an
  unsandboxed browser that renders pages members choose. Fix: launch with
  a minimal `env=` and pop `ADMIN_PASSWORD` after seeding. Document that a
  shared uid still exposes the server process's `/proc/<pid>/environ`.
- **S7. Per-IP-only auth throttling** *(unauthenticated)*. No per-username
  login limit (distributed guessing), IPv6 is keyed by full address rather
  than `/64`, the `_buckets` dict never drops empty keys (memory grows with
  unique source addresses), and `/account-recovery` has no per-target-email
  limit (mail-bombing one user from many IPs).
- **S8. Missing headers.** No HSTS when `PUBLIC_BASE_URL` is https; no
  `Cache-Control: no-store` on authenticated pages (invite tokens, notes and
  exports can come back via cache or the Back button after logout); no CSP
  `base-uri`/`form-action`, which are the cheap backstop given the accepted
  `'unsafe-inline'`; no `Permissions-Policy` or COOP.
- **S9. Validation gaps, a latent stored XSS.** `FindlySource.career_site_url`
  is a plain `str` (verified: `javascript:` accepted), and
  `_history_rows.html` renders `fs.url` through `external_link` with no
  `safe_url_scheme`. That branch only runs for legacy failed-source entries
  without a `source_id`, so nothing is exploitable today, but `_external_link.html`
  should filter every URL. Source ids are unconstrained strings, and free-text
  fields have no `max_length`.
- **S10. Deployment defaults.** `POSTGRES_PASSWORD` falls back to `dev`;
  port 32600 is published on all interfaces, which bypasses the proxy's
  TLS; unset `ALLOWED_HOSTS` means `*`, and admin invite links then fall back
  to the `Host` header when `PUBLIC_BASE_URL` is unset; no
  `no-new-privileges`, `cap_drop`, or memory limit in compose.
- **S11. Unverified digest recipients** (follow-up to L5). Recipients are
  capped and syntax-checked but never confirmed. A member can send
  steerable digest content, as the admin's SMTP identity, to third parties
  on demand through **Run now**.

---

## Verified-good (no action)

- **SQL injection (A03).** Every value is bound with `%s`. The only
  interpolated fragments are `ORDER BY` columns from `_JOB_SORT_COLUMNS` /
  `_RUN_SORT_COLUMNS` (unknown keys fall back to a default), `ASC`/`DESC`
  from a two-way branch, `IN (...)` placeholder lists built from `%s`
  counts, and fixed `WHERE` clause strings. `ILIKE` search terms are bound.
  `%`/`_` wildcards inside them aren't escaped, which only affects the
  user's own result set.
- **XSS (A03).** Jinja2 autoescape throughout. The only `|safe` is the
  What's New modal, rendered from the repo's own `CHANGELOG.md`. Scraped job
  URLs pass through `safe_url_scheme` before `/jobs`, `/jobs/map/data` and
  the preview JSON. Client JS uses `textContent` or an escaping helper
  (`escText`, `escapeHtml`) before every `innerHTML`. The digest escapes
  every field and neutralizes non-http(s) schemes. The one gap is S9.
- **CSRF.** `OriginCheckMiddleware` rejects unsafe methods unless
  `Sec-Fetch-Site` is `same-origin`/`none` (so `same-site` sibling subdomains
  are blocked), or, without that header, unless `Origin` matches exactly.
  The cookie is `SameSite=Lax`, and logout is POST-only. JSON endpoints
  (`detect-platform`, `report-unsupported`) are covered by the same check.
- **Session fixation and hijacking.** Sessions are signed client-side
  cookies, so there's no server-side id an attacker can plant before login.
  The cookie is `HttpOnly`, and `Secure` under https. The password-hash
  fingerprint revokes sessions on a password change or reset (M5), and
  `is_active` is re-checked on every request. Gaps: S2, S8 (HSTS).
- **Open redirect.** `_safe_next` rejects schemes, netlocs, `//`,
  backslashes and control characters.
- **Authentication.** bcrypt with a 72-byte cap. A dummy-hash comparison
  equalizes login timing for unknown usernames. Recovery email goes out as
  a background task, so response time doesn't reveal which addresses exist.
  Reset tokens are itsdangerous-signed, expire after 1 h, and are bound to
  the password-hash fingerprint, so they're single-use in effect. Reset
  links are built only from `PUBLIC_BASE_URL`, never from `Host`. Invite
  tokens are UUIDv4, expire after 7 days, and are claimed atomically.
- **Authorization and tenant isolation (A01).** Every mutating job and
  source query filters on `current_user["id"]`. Admin cross-user access is
  read-only (job and run lists). `/users`, `/settings/email` and the test
  email require `require_admin`, and invite revoke/resend are scoped to the
  creating admin. `geocoded_locations` is a shared cache, but its values
  always come from the geocoder for the exact key string, so one member
  can't poison another tenant's coordinates.
- **Secrets.** `SMTP_PASSWORD` is env-only and goes only to the
  admin-configured SMTP host (`get_admin_smtp_settings`), over verified TLS.
  `SECRET_KEY` fails closed. Gap: S6.
- **SSRF on the `requests` path (A10).** Every user-influenced outbound call
  (`generic_html`, `talentbrew`, `workday`, `phenompeople`,
  `platform_detector.detect`, the URL checker) uses `safe_get`, `safe_post`
  or `safe_head` with IP pinning, `trust_env=False` and hop-by-hop redirect
  checks. Fixed-host adapters (`greenhouse`, `lever`, `findly`,
  `healthcaresource`, Nominatim, HIBP, GitHub) use plain `requests` against
  constant hosts. Every Playwright page installs the guard and blocks
  service workers. Gap: S3.
- **Uploads.** Settings import is capped at 1 MB, fully validated against
  `SourcesFile` before any write, and re-ids sources owned by another user.
- **Dependencies and CI.** Actions are SHA-pinned and images
  digest-pinned. Dependabot, pip-audit, Trivy, hadolint and CodeQL are
  required checks. No open code-scanning alerts at the time of the audit.
