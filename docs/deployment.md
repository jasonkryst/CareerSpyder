← [Back to README](../README.md)

# Deployment

Every push to `master` that passes `docker.yml`'s build/scan/smoke-test job
publishes the image to Docker Hub as
[`jasonkryst/careerspyder`](https://hub.docker.com/r/jasonkryst/careerspyder),
tagged both `:latest` and with the version from `pyproject.toml` (bump that
version before merging a release-worthy change — otherwise the next push
just overwrites the same version tag).

Two compose files, for two different purposes:

- **`docker-compose.yml`** — builds the image from source (`build: .`).
  Used by local development and by `docker.yml`'s CI job, which needs to
  test *this* PR's code, not whatever's currently published.
- **`docker-compose.prod.yml`** — pulls `jasonkryst/careerspyder:latest`
  instead of building. Use this one for a Portainer stack on a
  Proxmox-hosted Docker host (or anywhere else Docker runs) — no build
  context, no Playwright/Chromium install on the deploy host, just a pull
  and restart:
  ```bash
  docker compose -f docker-compose.prod.yml pull
  docker compose -f docker-compose.prod.yml up -d
  ```

All persistent state lives in PostgreSQL. `docker-compose.yml` bind-mounts
`./data/postgres` for the database files — fine for local dev and CI.
`docker-compose.prod.yml` uses a named Docker volume (`careerspyder_pgdata`)
instead — Docker keys these by name rather than host path, so they survive
pulls and container recreation. Docker creates the volume automatically on
the first `up -d`; no host directory setup is needed. To back up the
database:
```bash
docker exec -t careerspyder-postgres-1 \
  pg_dump -U careerspyder careerspyder > careerspyder.sql
```

Exposed port: `32600` (mapped to the container's internal port 8080),
published on **`127.0.0.1` by default** so the plain-HTTP port isn't
reachable from the LAN around the proxy's TLS. Set `BIND_ADDRESS` to change
that (see below). `POSTGRES_PASSWORD` is required: compose refuses to start
without it.

### Container hardening

Both compose files run the app container with `no-new-privileges`, all
Linux capabilities dropped except the five the entrypoint needs to `chown`
`/app/config` and drop to uid 1000 (`CHOWN`, `DAC_OVERRIDE`, `FOWNER`,
`SETUID`, `SETGID`; the server itself ends with none), a memory limit
(`MEM_LIMIT`, default `2g`) and a 512-process limit. Portainer stacks pick
these up from the compose file; re-paste it after upgrading to 2.5.0.

## Behind a reverse proxy

With Nginx Proxy Manager (or any proxy) in front, the app sees every request
coming from the proxy. Tell the rate limiter which peers are proxies so it
rate-limits each visitor separately instead of one shared bucket:

```dotenv
# .env: any Docker bridge gateway (NPM on the same host)
TRUSTED_PROXIES=172.16.0.0/12
# Cloudflare → NPM → app: also list Cloudflare's ranges
# TRUSTED_PROXIES=172.16.0.0/12,173.245.48.0/20,103.21.244.0/22,...
```

The limiter reads `X-Forwarded-For` from the right and skips every trusted
proxy. The first address it reaches that isn't trusted is the visitor, so one
proxy or a chain both work, provided every proxy in the chain is listed.
Anything a visitor writes into the header themselves sits to the left of that
address and is never used. If the app logs `X-Forwarded-For received from
<ip>, which is not in TRUSTED_PROXIES`, add that `<ip>` (or its network).
`TRUSTED_PROXIES` must also be listed under `environment:` in your compose
file (both shipped compose files already pass it through).

### Where the proxy runs

- **Same Docker host as the app** (NPM in the same Portainer environment):
  keep the default `BIND_ADDRESS=127.0.0.1`, or better, put NPM and
  CareerSpyder on a shared Docker network and point NPM at
  `careerspyder:8080`, with no published port needed.
- **Another host** (NPM in its own LXC or VM): set `BIND_ADDRESS` to this
  host's LAN IP (or `0.0.0.0`), point NPM at `http://<host-ip>:32600`, and
  allow port 32600 only from NPM's IP in the Proxmox firewall.

Either way, set `PUBLIC_BASE_URL` to the `https://` address NPM serves.
`ALLOWED_HOSTS` then defaults to that host (plus `localhost` for the
healthcheck), so requests that skip the proxy or forge `Host` get a 400.
Narrow `TRUSTED_PROXIES` to NPM's own address once you know it. The app
sends `Strict-Transport-Security` on `https://` installs; enabling HSTS in
NPM's SSL tab as well is harmless.

## Resetting a password without email

Account recovery needs SMTP. Without it, an admin can set a password from the
Docker host:

```bash
docker compose exec careerspyder python -m app.cli reset-password <username>

# or, for scripts:
echo "$NEW_PASSWORD" | docker compose exec -T careerspyder \
  python -m app.cli reset-password <username> --password-stdin
```

The username is case-insensitive. The new password must pass the same policy
as sign-up. The reset signs the account out everywhere and voids any reset
links already emailed. Exit codes: `0` done, `1` no such user, `2` password
rejected, `3` no password entered.

## Container user

The server itself runs as a fixed non-root user (uid/gid `1000:1000`), not
root. No manual host setup is required for this: `docker-entrypoint.sh`
runs once as root on every container start, `chown -R`s `/app/config` to
`1000:1000`, then hands off to the app user via `setpriv` to apply any
pending Alembic migrations (`alembic upgrade head`) and start uvicorn. The
database runs in its own `postgres` container.
