# Issue Tier List

Open GitHub issues ranked by **impact × complexity**. Work top-down; re-tier
when issues are opened/closed (see "Maintaining this list" at the bottom).

**Last reviewed:** 2026-12-24 (branch `docs/security-audit-2026-12-24`, v2.4.6). Added the eleven security-audit issues

## Rubric

| | Meaning |
|---|---|
| **Impact H** | Wrong/missing jobs or broken links for the user today, or a user-reported failure |
| **Impact M** | Reliability/latency problem that bites under load or on bad days |
| **Impact L** | Hygiene, diagnosability, or micro-optimization |
| **Effort XS** | < 1 hr, one file, obvious fix |
| **Effort S** | A few hours, one module + tests |
| **Effort M** | ~1 day, touches several modules |
| **Effort L** | Multi-day feature, schema + UI |

| Tier | Rule |
|---|---|
| **1 — Do next** | High impact, any effort ≤ M |
| **2 — Quick wins** | Low/medium impact, XS–S effort |
| **3 — Worth doing** | Medium impact, S–M effort |
| **4 — Backlog / reconsider** | Low impact or L effort, or premise needs re-checking |

## Open

| Tier | # | Title | Impact | Effort |
|---|---|---|---|---|
| 1 | [#240](https://github.com/jasonkryst/CareerSpyder/issues/240) | Pipeline security (match BookWheel #257 ruleset baseline) | H | XS |
| 2 | [#325](https://github.com/jasonkryst/CareerSpyder/issues/325) | security: report-unsupported — unthrottled GitHub issue filing, markdown injection | M | XS |
| 2 | [#329](https://github.com/jasonkryst/CareerSpyder/issues/329) | security: per-user rate limits on preview / detect-platform / location-override | M | XS |
| 2 | [#328](https://github.com/jasonkryst/CareerSpyder/issues/328) | security: response-size cap + total deadline on outbound fetches | M | S |
| 2 | [#334](https://github.com/jasonkryst/CareerSpyder/issues/334) | security: fail-open deployment defaults (POSTGRES_PASSWORD, port binding, ALLOWED_HOSTS) | L | XS |
| 2 | [#330](https://github.com/jasonkryst/CareerSpyder/issues/330) | security: scrub secrets from Chromium's environment | L | XS |
| 2 | [#332](https://github.com/jasonkryst/CareerSpyder/issues/332) | security: HSTS, Cache-Control: no-store, CSP base-uri/form-action | L | S |
| 2 | [#333](https://github.com/jasonkryst/CareerSpyder/issues/333) | security: Findly URL scheme, failed-source link filter, source id/length limits | L | S |
| 2 | [#331](https://github.com/jasonkryst/CareerSpyder/issues/331) | security: per-account + IPv6 /64 auth rate limits; prune buckets | L | S |
| 3 | [#326](https://github.com/jasonkryst/CareerSpyder/issues/326) | security: revoke sessions on logout / sign out everywhere | M | M |
| 4 | [#327](https://github.com/jasonkryst/CareerSpyder/issues/327) | security: browser SSRF guard DNS rebinding (pinned egress proxy) | M | L |
| 4 | [#335](https://github.com/jasonkryst/CareerSpyder/issues/335) | security: verify digest recipients | L | M |
| 4 | [#91](https://github.com/jasonkryst/CareerSpyder/issues/91) | Auto-dedup engine for secondary sources | M | L |

Untracked limitations (no issue filed) live in [ROADMAP.md](../ROADMAP.md).

### #325–#335 — 2026-12-24 security audit
Five Medium and six Low findings, none Critical or High. Full write-up, OWASP mapping and the
verified-good list are in [docs/audits/2026-12-24-security-audit.md](audits/2026-12-24-security-audit.md),
with notes for the NPM / Portainer / Proxmox deployment. Several fixes are
configuration rather than code: NPM's HSTS toggle (#332), a narrower `TRUSTED_PROXIES` (#331),
Proxmox firewall rules for port 32600 (#334), and removing `ADMIN_PASSWORD` from the Portainer stack (#330).

### #240 — Pipeline security · H / XS
Mostly in place already: the active "Default Branch Protection" ruleset on
`master` requires `lint`, `typecheck`, `test`, `dependency-audit`,
`build-scan-smoketest`, `Analyze Python`, and `CodeQL`; blocks deletion and
force-push; and gates on CodeQL/Trivy code-scanning alerts (high or
higher). Remaining gaps vs. BookWheel #257: `integration-test` and
`trivy-fs` run in CI but aren't required checks; the admin role has
"always" bypass (decide and record whether that's intended); and a
disabled duplicate ruleset ("Protect Main") should be deleted. All repo
settings — no code change.

### #91 — Auto-dedup engine · M / L
Useful if secondary sources (Indeed/LinkedIn) are a big share of the feed;
manual duplicate flagging (#82) covers it today. New table, similarity scoring,
review UI, tests — a multi-day feature. Deliberately kept out of the v1.4.0 fix
branch; brainstorm → spec → plan on its own branch before starting. The
scoring function can be built and unit-tested standalone first.

## Already shipped — close

| # | Title | Evidence |
|---|---|---|
| #223 | Job status select — AJAX save to preserve scroll position | `jobs.html`'s status `<select>` saves via `fetch()` with a toast and no `onchange` submit; covered by `tests/web/e2e/test_job_status.py`. |
| #241 | "What's New" modal | Clicking the version number in the footer opens a dialog with the current release's `CHANGELOG.md` entry, server-rendered by `app/web/whats_new.py`. `v1.13.0`. |
| #216 | Admin users page — per-user job and source counts | `db.list_users` returns `source_count`/`active_job_count`; `/users` renders them as two new columns. `v1.13.0`. |
| #217 | Invite management — expiry date, resend, revoke | `/users` lists every invite with a Pending/Accepted/Expired badge; `db.revoke_invite`/`db.resend_invite` (scoped to the creating admin) back new `POST /users/invites/{token}/revoke` and `POST /users/invite/resend` routes. `v1.13.0`. |
| #226 | Digest — opt-in weekly check-in on clean runs | `send_weekly_checkin` preference (off by default) in `/settings/preferences`; `build_digest`'s `force_checkin` param returns a minimal "all clear" digest instead of `None`, only on Sunday. `v1.14.0`. |
| #213 | Live run progress feedback during "Run now" | `GET /run-status` polling endpoint backed by `app/run_progress.py`'s in-memory per-user store, written from `orchestrator.run_once` per source; dashboard polls it and shows "Scraping \<source\>… (done/total)". `v2.0.0`. |
| #222 | Bulk job status update via multi-select | Checkbox column + "select all on page" + bulk toolbar on `/jobs`, backed by `db.bulk_set_status` (ownership-scoped via SQL, capped at 200 keys/request). `v2.0.0`. |
| #220 | Per-job notes field | Nullable `jobs.notes` column (migration `0006`); edit modal mirrors the duplicate-marking modal; `db.set_job_notes`/`POST /jobs/notes`. `v2.0.0`. |
| #221 | Settings import — diff/preview before commit | Uploading now renders an inline diff (added/updated/unchanged sources, changed preference keys) with a "Confirm import" step before any write; `app/config.py::diff_import`. Simpler single-page flow, not a separate token-backed route. The old immediate-overwrite behavior remains as a `force=1` escape hatch for scripted imports. `v2.0.0`. |
| #225 | Sources list — bulk enable/disable | Every source gains an `enabled` flag (default `true`); `app/orchestrator.py::run_once` skips disabled sources entirely while leaving their already-found jobs untouched. Checkbox column + bulk toolbar (Enable/Disable selected) on `/sources`, backed by `db.bulk_set_enabled` (ownership-scoped, capped at 200 ids/request); Status column and filter; single-source edit form gained an Enabled checkbox. `v2.1.0`. |
| #269 | Password security — breached-password check + strength meter | `app/security/password_policy.py` shared by register/reset/change-password: NIST-style length (`PASSWORD_MIN_LENGTH`, default 8), SecLists top-10k + sequence + context-word blocklist, opt-in fail-open HIBP k-anonymity check (`CHECK_BREACHED_PASSWORDS`). Advisory text-first strength meter (`password-strength.js`) on those three forms, not login. `v2.3.0`. |
| #254 | Jobs/sources filter bar layout unstructured and not responsive | `/jobs`'s ~11 filter fields grouped into labeled `<fieldset>` sections (Search/Location/Status/Admin), responsive single-column stacking under 40rem, and the whole panel collapsed behind a `<details>`/`<summary>` toggle by default (native, no JS) that auto-opens when a filter is active. Active filters render as removable chips (`app/web/query_params.py::remove_filter_url`/`remove_filter_value_url`, multi-value-safe unlike `query_url`). `v2.2.0`. |
| #291 | Sign-in behind Nginx Proxy Manager: shared lockout, case-sensitive username, no wait time, no admin reset | `TRUSTED_PROXIES` takes CIDRs and the limiter walks `X-Forwarded-For` right-to-left past trusted hops (one-time warning for an untrusted peer that sends one); `db.get_user_by_username`/`get_user_by_email` match case-insensitively, emails stored normalized (migration `0007`); 429s carry `Retry-After` + minutes; `python -m app.cli reset-password`. `v2.4.0`. |

## Resolved in v1.10.0 (`feat/quick-wins-phase2`)

| # | Title | Resolution |
|---|---|---|
| #218 | Keyword filters only match title | `apply_keyword_filters` now searches title, company, and location. |
| #215 | Dates shown as raw ISO strings | Added `\|timeago` Jinja2 filter; all date cells show relative time with ISO on hover. |
| #224 | No way to jump to a page | Jump-to-page form added to all paginated views (dashboard, jobs, sources) when total pages > 2. |
| #214 | Dashboard has no at-a-glance stats | Four stat cards (total jobs, new this week, sources, runs) added to dashboard header. |
| #219 | Run history doesn't show source counts | Runs now store `source_count`; table shows "N / M failed" with links to failed source edit pages. |

## Resolved in v1.9.0 (`feat/quick-wins-phase1`)

| # | Title | Resolution |
|---|---|---|
| #209 | No source health status visible | Health badges (ok/failed/never) added to sources list Last run column. |
| #210 | Platform detector doesn't focus name field | Auto-focuses Name input after platform pre-fill. |
| #211 | No way to test email settings | "Send test email" button on email settings page, rate-limited 3/10 min. |
| #212 | Keyword search only finds by title | Full-text ILIKE search on title + company wired to /jobs and /jobs/map. |

## Resolved in v1.4.0 (`fix/issue-tiers`)

| # | Title | Resolution |
|---|---|---|
| #175 | Workday job URLs 404 | Links include the career-site segment; `db.refresh_job_urls` heals existing rows each run. The 404 had also made the URL checker mark every Workday job removed. |
| #153 | RUMC Infor source failing | Root cause: one cold Chromium load per results page (20 for RUMC), ~25% of which hit a >15 s iframe render and were misdetected as v2. Now one browser session for all pages, a combined v1/v2 readiness wait (30 s), and one retry of the initial load. |
| #164 | TalentBrew silent under-scrape | Warning logged when `data-total-pages` is missing. |
| #166 | URL checker sequential under `_run_lock` | 8-worker thread pool with a 60 s overall deadline. |
| #167 | No Cache-Control on static assets | `max-age=604800` + `?v={{ app_version }}` cache-busting; manifest/offline page `no-cache`. |
| #165 | Cache `/jobs` filter data | Closed won't-fix: premise stale (sources are in Postgres, not `sources.json`), and the DISTINCT queries are sub-millisecond — caching only adds invalidation risk. |
| #163, #162, #161 | board_token encoding, preview semaphore, import size cap | Already fixed in PR #186; closed by the v1.4.0 PR. |
| #159, #158 | Malformed-record isolation, reactivated-job digest | Already fixed in PR #168; closed by the v1.4.0 PR. |

## Maintaining this list

- When an issue closes, move it off the table.
- New issues: score Impact + Effort with the rubric, drop into the matching tier.
- Re-verify "Tier 4 premise" notes against master when re-reviewing — code moves
  under issues.
- Use `Closes #N` in PR bodies so issues close on merge and don't linger here.
- Bump **Last reviewed** each pass.
