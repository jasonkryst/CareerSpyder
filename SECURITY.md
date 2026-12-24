# Security Policy

## Reporting a vulnerability

Please report suspected vulnerabilities privately via [GitHub Security
Advisories](https://github.com/jasonkryst/CareerSpyder/security/advisories/new)
rather than a public issue. Include reproduction steps and the affected
version (`pyproject.toml`'s `version`, or the image tag if using Docker).

## Supported versions

Only the latest `master`/release is supported. There's no LTS branch —
apply updates by pulling the latest image or re-deploying from `master`.

## Security model

CareerSpyder is a **private, invite-only multi-user app** designed for a
small trusted group (a household, a team) behind a reverse proxy with TLS.
It is **not** designed for open-internet self-registration.

### Authentication and sessions

- Users sign in with username + password (bcrypt-hashed, max 72 bytes).
- New accounts are created by an admin via invite links (time-limited,
  single-use tokens).
- Sessions use signed cookies (`SECRET_KEY` ≥ 32 random characters,
  required — the app refuses to start without one). Session cookies are
  `HttpOnly`, `SameSite=Lax`, and `Secure` when `PUBLIC_BASE_URL` starts
  with `https://`.
- **Sessions are also recorded server-side** (`user_sessions`, migration
  `0009`, #326). The cookie carries a random session id that must match a
  live row, so:
  - signing out deletes the row, and a copied cookie stops working at once;
  - **Settings → Account → Sign out of all other devices** ends every other
    session and keeps the current one;
  - the 7-day lifetime is enforced from the row's creation time, not just
    the cookie's own expiry;
  - an optional idle timeout, `SESSION_IDLE_HOURS`, ends sessions unused
    for that long (off by default).
  Each sign-in issues a fresh id; cookies from before 2.5.0 carry none and
  are signed out once.
- Password changes, password resets, deactivation and role changes revoke
  all of the affected user's sessions immediately.
- The post-login `next` redirect (`app/web/routes_auth.py::_safe_next`)
  only follows a rooted same-site path. Absolute and scheme-only URLs,
  protocol-relative `//host`, backslashes (which browsers read as `/`), and
  control characters (which browsers strip) all fall back to `/`.

### Password policy

New passwords — on invite registration, password reset, and change
password — go through one shared check, `app/security/password_policy.py`,
modelled on NIST SP 800-63B §3.1.1.2 (#269). **Login is never subject to
it**, so existing passwords keep working.

- **Length:** at least `PASSWORD_MIN_LENGTH` characters (default and floor
  8, capped at 64), counted in Unicode characters; at most 72 bytes
  (bcrypt's limit). No composition rules — spaces and passphrases welcome.
- **Blocklist:** repeated characters and simple sequences (`aaaaaaaa`,
  `87654321`), the bundled SecLists top-10,000 common passwords
  (case-insensitive; see [docs/third-party-notices.md](docs/third-party-notices.md)),
  and context words — the site name, the user's username, and the local
  part of their email (containment for words of 3+ characters; an exact
  match always).
- **Breached passwords (opt-in):** with `CHECK_BREACHED_PASSWORDS=true`
  the server queries `https://api.pwnedpasswords.com/range/<first 5 hex of
  SHA-1>` with `Add-Padding: true` and a 3 s timeout, and matches the
  returned suffixes locally (k-anonymity) — neither the password nor its
  full hash leaves the server. A timeout, network error, or non-2xx
  response **fails open**: the password is accepted on the local rules and
  a warning (with no password data) is logged, so an HIBP outage can't lock
  anyone out of a reset. Off by default so installs without outbound
  internet never attempt the call. The URL is a fixed constant, not
  user-supplied, so it isn't routed through the SSRF guard.
- **Strength meter:** `app/web/static/password-strength.js` shows an
  advisory rating on the three new-password forms (never on login). It's
  announced as text in a polite live region — the coloured bar is
  `aria-hidden` decoration — and never blocks submission; the server-side
  policy is the rule.
- Rejection messages are specific (why, and what to do instead) and live
  in one `MESSAGES` dict, ready for a future i18n layer.

### Per-user data isolation

- Each user's jobs, sources, run history, and settings are scoped by
  `user_id` at the database layer. Every query filters by the
  authenticated user's ID.
- Admin users can view (read-only) all users' jobs for oversight, but
  cannot modify another user's data.
- Source IDs submitted in forms are validated against the current user's
  sources — submitting another user's source ID has no effect.

### Required configuration

| Variable | Purpose |
|----------|---------|
| `SECRET_KEY` | Signs session cookies and password-reset links. Must be ≥ 32 random characters. Generate with: `python -c "import secrets; print(secrets.token_hex(32))"` |
| `PUBLIC_BASE_URL` | The site's canonical HTTPS URL. Enables `Secure` session cookies, and is used for invite/reset links. |
| `ALLOWED_HOSTS` | Comma-separated hostnames the app will serve (e.g. `jobs.example.com,localhost`). When unset, it defaults to `PUBLIC_BASE_URL`'s host plus `localhost` and `127.0.0.1` (for the healthcheck), so a request for the bare IP or a forged `Host` gets a 400. Only with neither set are all hosts accepted. |
| `TRUSTED_PROXIES` | Recommended behind a reverse proxy: comma-separated proxy IPs or CIDR ranges (e.g. `172.16.0.0/12`) whose forwarded-for headers the rate limiter trusts (see [Rate limiting](#rate-limiting)). |

### Rate limiting

Login, registration, account recovery, and password reset are rate-limited
per client IP; **Run now**, URL checks, test emails, and password changes
are rate-limited per user. Since 2.5.0 (#325, #329, #331):

- **Per account, too.** Failed sign-ins are also counted per username (20
  an hour, unknown usernames included), so spreading guesses across many
  IPs doesn't help. Recovery emails are capped at 3 an hour per address.
- **IPv6 by /64.** IPv6 clients are grouped by /64 prefix (one subscriber's
  allocation), and IPv4-mapped addresses count as their IPv4 address.
- **Outbound-triggering endpoints.** Source preview (10 per 10 min),
  platform detection (20 per 10 min), "Report as unsupported" (3 an hour)
  and location overrides that miss the geocode cache (30 per 10 min) are
  limited per user. Nominatim lookups are spaced at least a second apart
  across the whole process, per its usage policy.
- **Bounded memory.** Expired buckets are swept and the bucket table is
  capped, so a flood of distinct keys can't grow it without limit. Limits are in-memory (per process). Behind a
reverse proxy, set `TRUSTED_PROXIES` to the proxies' IPs or CIDR ranges so
the limiter reads the client IP from `X-Forwarded-For`. Without it, every
client shares the proxy's IP and one bucket, and a one-time warning naming
the untrusted peer is logged.

- **Right-to-left walk.** `X-Forwarded-For` is read from the right, skipping
  trusted proxies. The first untrusted address is the client, so chains
  (e.g. Cloudflare → NPM) work as long as every hop is listed. Entries to
  the left of that address were written by the client and are never used.
- **Untrusted peers.** Forwarded headers from a peer that isn't trusted are
  ignored, so they can't be spoofed to dodge the limit. Invalid
  `TRUSTED_PROXIES` entries are skipped with a warning.
- **Wait time.** A rate-limited sign-in, registration or password reset
  answers `429` with a `Retry-After` header, and the page says how many
  minutes to wait. Account recovery deliberately answers the same whether or
  not it's limited, so it doesn't reveal anything.

### Sign-in identifiers

Usernames and emails are matched case- and whitespace-insensitively at
sign-in, at registration (a name differing only by case counts as taken),
and in account recovery. Usernames keep their display case. Emails are
stored trimmed and lowercased, and migration `0007` normalizes existing
rows, leaving any that would collide for an admin to resolve. An admin
without SMTP can reset a password with `python -m app.cli reset-password
<username>`, which applies the password policy and, because sessions and
reset links are bound to the password hash, revokes both.

### CSRF protection

State-changing requests (POST/PUT/PATCH/DELETE) are checked against the
`Origin` and `Sec-Fetch-Site` headers that modern browsers attach
automatically. This complements the `SameSite=Lax` session cookie: a
cross-origin `<form>` POST from a malicious page is blocked even though
the browser would send the cookie. Requests carrying neither header
(non-browser API clients, older browsers) are allowed through because they
carry no session cookie and therefore have no session to abuse.

### SSRF guard (outbound requests)

All user-supplied URLs (source URLs, preview fetches, URL checker) pass
through an SSRF guard (`app/security/ssrf_guard.py`) that:

- Resolves hostnames and blocks all non-global IP ranges (private,
  loopback, link-local, NAT64, IPv4-mapped IPv6).
- Pins the validated IP address to defeat DNS rebinding between check and
  connect.
- Returns a generic "URL is not allowed" error that does not leak the
  resolved IP.
- Caps each response at 10 MB and each request at 60 seconds in total,
  however slowly the server trickles bytes (#328). Browser-rendered pages
  are capped at the same size.

The headless browser (Playwright/Chromium) has an additional guard layer
that intercepts every HTTP(S) request and WebSocket the page opens via
`page.route()` and `page.route_web_socket()`, walks redirect chains
hop-by-hop (since Chromium follows 3xx redirects outside Playwright's
routing), and blocks service workers. Since 2.5.0 every launch also sends
all of Chromium's traffic through a per-launch **egress proxy** on
`127.0.0.1` (`app/security/egress_proxy.py`, #327). Chromium never resolves
a hostname itself: the proxy resolves it once with the same resolver,
refuses the connection if any answer is internal, and dials exactly the
vetted IP. Chromium's built-in loopback bypass is removed, so `127.0.0.1`
is refused as well. Chromium is launched with an allowlisted environment,
so `SECRET_KEY`, `SMTP_PASSWORD`, `DATABASE_URL` and other secrets never
reach the browser process (#330).

### Response headers

Every response carries `Content-Security-Policy` (including `base-uri
'none'` and `form-action 'self'`), `X-Content-Type-Options`,
`X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`,
`Cross-Origin-Opener-Policy: same-origin`, and `Cache-Control: no-store`
unless a route sets its own (static files). `Strict-Transport-Security` is
sent when `PUBLIC_BASE_URL` is `https://` (#332).

### Digest recipients

A member's digest goes only to their own account email and to addresses
that confirmed through a signed link emailed to them (GET shows a button;
only the POST confirms, so mail scanners that prefetch links can't). At
most one confirmation goes to an address per day, and 10 per member per
day; an import can start confirmation but never skips it. Admins, who own
the SMTP account, are exempt (#335).

### SMTP

SMTP connections verify server certificates for both STARTTLS (port 587)
and implicit TLS (port 465). Self-signed certificates are rejected.
`SMTP_PASSWORD` is a container env var only — never written to disk, never
shown or editable in the UI.

## Residual risks (not vulnerabilities)

These are known, accepted limitations documented here so they are not
reported as new findings:

- **Browser DNS rebinding — closed in 2.5.0.** Earlier releases noted
  that Chromium re-resolved hostnames after the route handler's check, for
  page loads, sub-resources and WebSockets. The egress proxy (#327) now
  makes every browser connection to the IP the guard vetted, so this is no
  longer a residual risk.
- **Sub-resource redirects are vetted by the proxy, not the route
  handler.** The route handler still doesn't walk redirect chains for
  images, scripts and other non-document requests, but each hop is a new
  connection through the egress proxy, which refuses internal addresses.
- **Chromium sandbox is off by default in Docker.** Most Docker runtimes
  do not allow unprivileged user namespaces, which Chromium's sandbox
  requires. Set `CHROMIUM_SANDBOX=1` if your host supports it (rootless
  Docker, or `sysctl kernel.unprivileged_userns_clone=1`). Enabling it
  when unsupported crashes the browser process. See Task 13 in the
  [security remediation plan](docs/superpowers/plans/2026-09-27-security-remediation.md).
- **Flash messages travel as query-string parameters (L6).** After a
  redirect (e.g. "Source saved"), `app/web/flash.py` passes the
  success/error message in the URL's query string rather than in the
  session. This is cosmetic (the
  message is HTML-escaped in the template), not exploitable, but could be
  moved into the session for cleanliness. Tracked in
  [ROADMAP.md](ROADMAP.md).
- **CSP allows inline scripts and styles.** The app uses genuine inline
  `<script>` blocks and has no nonce/hash plumbing. This is a known
  trade-off, not an oversight.

## Supply chain and CI

GitHub Actions are pinned by commit SHA and the Docker base images by
digest; Dependabot proposes updates weekly. Every PR runs Ruff (including
flake8-bandit rules), mypy, pytest, pip-audit, Trivy (filesystem and
image), hadolint, and CodeQL. A repository ruleset on `master` requires
these checks to pass, blocks merges on high-or-higher CodeQL/Trivy
alerts, and rejects force-pushes and branch deletion.

## Audit history

- **2026-12-24:** Full-application security review of v2.4.5 against the
  OWASP Top 10 (auth and sessions, tenant isolation, CSRF, XSS, SQL
  injection, SSRF, rate limiting, headers, secrets, resource exhaustion,
  deployment). No Critical or High findings. SQL injection, template XSS,
  CSRF, open redirect, and tenant isolation were verified sound. Five
  Medium and six Low findings were filed as #325–#335, and all were fixed
  in v2.5.0. See
  [docs/audits/2026-12-24-security-audit.md](docs/audits/2026-12-24-security-audit.md).
- **2026-11-11:** Resolved the two open CodeQL alerts. #15
  (`py/polynomial-redos`): the digest-recipient email regex backtracked
  quadratically and could be reached by any signed-in user through
  preferences or a settings import. It now uses a linear pattern plus a
  254-character cap. #4 (`py/url-redirection`): the login `next` check
  accepted `/\evil.example.com`. That wasn't exploitable, because Starlette
  percent-encodes the backslash, but the check now rejects it itself (v2.3.3).
- **2026-09-27:** Comprehensive security audit covering auth, CSRF, SSRF,
  SQLi, rate limiting, session management, and CVE scanning. Remediated
  across three phases (v1.5.0 tenant isolation, v1.6.0 auth hardening,
  v1.7.0 outbound requests) plus a fourth phase for hardening and
  documentation.
- **2026-09-04:** Full application audit (security, testing, a11y, i18n,
  performance, database, core functionality, devops/code quality).
