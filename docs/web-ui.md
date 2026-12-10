← [Back to README](../README.md)

# Web UI reference

What each page does. For a step-by-step walkthrough see [USAGE.md](USAGE.md) (also in-app at `/guide`).

Every save, update, or delete action across these pages shows a brief
toast confirmation in the top-right corner. Dates are stored as UTC but
displayed in your browser's local timezone. Clicking the version number in
the footer (any page) opens a "What's new" dialog showing that release's
CHANGELOG.md entry.

| Page | Purpose |
|---|---|
| `/` (Dashboard) | Stat cards (total jobs, new this week, sources, runs), a **Run now** button (always triggers an immediate scrape, regardless of configured check days; rate-limited), plus a paginated, auto-refreshing, sortable table of past runs — start/finish time, new job count, "N / M sources failed" with links to the failed sources — filterable by whether a run had failed sources. |
| `/jobs` | Every job CareerSpyder has ever found — company, search name, linked title (opens in a new tab), location, dates found/removed, age, emailed status, status (Applied/Ignored/Accepted/Rejected/Not Interested, with a per-job change history), and a summary where available. Sortable by company, title, date found, or age; filterable by free-text search (title + company), company, source, location, state, zip/radius (geocoded haversine), listing status (active/removed), emailed, job status, and duplicates, grouped into labeled sections (Search/Location/Status) behind a collapsible **Filters** panel that stays open while filters are applied. Active filters show as removable chips above the panel (click a chip's × to drop just that one, or **Clear filters** to reset all). Changing a job's status saves in place without a page reload. **Defaults to Active jobs only** (select "All" in the **Listing status** filter to see removed jobs too). A **Map view** link shows the same filtered jobs as pins on a map. |
| `/jobs/map` | The same filtered jobs as clustered pins (via Leaflet + Leaflet.markercluster) with a per-location job list popup, plus a fixed home-location marker. The initial view fits itself to whatever's plotted. **Defaults to Active jobs only**, same as the table. Shares the same state and zip/radius filter controls as the Jobs table. Jobs marked Not Interested are excluded by default (toggle in `/settings/preferences`); jobs whose location couldn't be resolved are excluded from the map but still filterable/visible in the table under "Other / Unresolved". |
| `/sources` | Sortable (name/type/company) and type/status-filterable (via the same collapsible **Filters** panel + removable chips as `/jobs`) table of configured sources with a last-run health badge (ok/failed/never) and an Enabled/Disabled status badge, Edit/Delete actions (delete asks for confirmation via a themed dialog), and an **Add source** button. A checkbox column plus a bulk toolbar (**Enable selected** / **Disable selected**) lets you pause a group of sources at once — a disabled source is skipped on the next run (no adapter call, not counted in "Run now" progress) but stays configured and keeps its already-found jobs. |
| `/sources/new`, `/sources/{id}/edit` | A form for one source; the `type` field determines which other fields are shown. Includes a **Test this source** button that runs the adapter once against the in-progress (unsaved) form values and previews the jobs it currently finds — useful for validating `generic_html` selectors before committing. |
| `/login`, `/logout` | Login form (username + password). Authenticated sessions are signed cookies; logging out invalidates the session. Unauthenticated access to any protected route redirects here. |
| `/users` | Admin-only. Lists all users with their status and per-user source/job counts; generates invite links (7-day expiry) for new users. Invites are listed with a Pending/Accepted/Expired badge — a pending invite can be resent (invalidates the old link and issues a fresh one) or revoked (invalidates it immediately). Admins can deactivate any account except their own. |
| `/register?token=…` | Invite-only registration. Accepts the token from a `/users` invite link; creates a new account on submission. |
| `/settings/email` | SMTP host/port/from address, plus a rate-limited **Send test email** button. The SMTP password is intentionally not present here (see [Secrets](configuration.md#secrets)). |
| `/settings/data` | Clear the job dedup cache (the next run will re-report every currently known job as new and may send a large digest email), and export/import a `settings.json` of your sources and preferences (max 1 MB; import adds or updates sources by id without deleting any). Uploading a file shows a diff preview (added/updated/unchanged sources, changed preference keys) and nothing is written until you click **Confirm import**; a `force=1` query param or form field skips the preview and commits immediately, for scripted/automated imports. |
| `/settings/account` | Change your own password (signs out your other sessions). |
| `/settings/preferences` | Light/Dark/System theme choice (client-side, `localStorage` only). Also: which days of the week to check for jobs and send a digest, whether a still-listed job is resent every digest or emailed once ever, one or more recipient addresses (server-stored, validated client- and server-side), whether Not Interested jobs are hidden from `/jobs/map` (on by default), and an opt-in weekly check-in email sent on Sunday even when a run finds nothing new (off by default — a clean run otherwise stays silent). |

CareerSpyder can also be installed as an app from your browser's
install/Add to Home Screen prompt, for a standalone window and app icon.
