# Deploying JSAN GeoDiscover to Railway

The application ships as one web service backed by one PostgreSQL database. The
image contains the discovery engine only — the customer demonstration workspace
and its seeded workbooks were removed, so a deployment starts with an empty
database and shows nothing it did not fetch itself.

Every deploy creates the schema and reapplies the administrator sign-in, so a
redeploy is safe to repeat.

---

## 1. Commit and push

Railway builds from GitHub, so anything still uncommitted will not be deployed.
Confirm the tree is clean and pushed before you start:

```bash
git status --short      # expect no output
git push origin deploy/railway
```

## 2. Create the project

1. In Railway choose **New Project → Deploy from GitHub repo** and pick this
   repository.
2. Select the branch you pushed (`deploy/railway`).
3. Railway reads `railway.json` and builds the root `Dockerfile`. No build
   settings need changing.

## 3. Add the database

In the same project choose **New → Database → Add PostgreSQL**. Railway creates
it and exposes its connection string to the project.

## 4. Set the variables

On the web service, **Variables → Raw Editor**, paste this and fill in the
secrets:

```
ENGINE_DATABASE_URL=${{Postgres.DATABASE_URL}}

JWT_SECRET=<64+ random characters>
DEMO_ADMIN_EMAIL=admin@jsanconsulting.com
DEMO_ADMIN_PASSWORD=<strong password>
```

Generate the secret with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

`${{Postgres.DATABASE_URL}}` is Railway's reference syntax — it resolves to the
database in the same project.

**`JWT_SECRET` and `DEMO_ADMIN_PASSWORD` have no defaults.** The container exits
on boot if either is missing, so set both before the first deploy.

`CORS_ORIGINS` is not needed. The interface is served by the same service that
serves the API and calls it at the relative path `/api/v1`, so no cross-origin
request is made. Set it only if you host a separate front end elsewhere.

Optional provider keys, all off by default — leave a key empty and that provider
simply cannot be selected for a sweep:

```
HERE_API_KEY=
GOOGLE_MAPS_API_KEY=
AWS_REGION=ap-southeast-1
AWS_LOCATION_API_KEY=
AWS_ACCESS_KEY_ID=
AWS_SECRET_ACCESS_KEY=
```

Spend guardrails are worth setting before anyone runs a live sweep, because the
call caps alone are generous:

```
GOOGLE_MAX_SPEND_PER_RUN_USD=5.0
GRAB_MAX_SPEND_PER_RUN_USD=5.0
```

## 5. Deploy and open it

Deploy, then **Settings → Networking → Generate Domain**. The service serves the
interface at `/` and reports health at `/health`.

Sign in with `DEMO_ADMIN_EMAIL` / `DEMO_ADMIN_PASSWORD`.

---

## What each deploy does

`release.py` runs on boot and is safe to repeat:

1. Creates the `engine` PostgreSQL schema if it does not exist.
2. Creates any missing tables.
3. Creates the administrator account, or reapplies its password if it already
   exists.
4. Starts uvicorn on `$PORT` with proxy headers enabled.

No project, candidate or finding data is seeded. The administrator account is
created because the API is entirely behind a login and nothing else could create
the first user.

Rotating `DEMO_ADMIN_PASSWORD` and redeploying changes the password, because it
is reapplied on every boot.

---

## Why the engine uses its own schema

The engine's table names (`users`, `projects`, `poi_candidates` and others) are
generic enough to collide with anything else sharing the database, so on
PostgreSQL it is confined to a schema named `engine`, created automatically on
boot. On SQLite this does not apply and the setting is ignored.

---

## Things to know

**Scraping runs in-process.** A sweep runs on a background thread inside the web
container, so a redeploy mid-run cancels it. Any sweep left `RUNNING` by a
shutdown is marked interrupted on the next boot; just start it again. Records
already processed keep their findings.

**Live sweeps cost money.** Google and Amazon Location bill per call. The
`*_MAX_SPEND_PER_RUN_USD` ceilings stop a run before it crosses them, but the
rates in `config.py` are defaults — verify them against your own billing console
before quoting a cost to anyone.

**A single replica is correct.** `numReplicas` is 1 in `railway.json`. Sweep jobs
hold state on a background thread in one container, so scaling out would split
that state.

---

## Running the same image locally

```bash
docker build -t geodiscover .
docker run --rm -p 8000:8000 \
  -e JWT_SECRET=local-dev-secret-change-me \
  -e DEMO_ADMIN_PASSWORD=local-admin-pass \
  -e ENGINE_DATABASE_URL=sqlite:////app/data/discovery_engine.db \
  geodiscover
```

Then open <http://localhost:8000>.

---

## If a deploy fails

| Symptom | Cause |
|---|---|
| Container exits immediately, `ValidationError ... jwt_secret` | `JWT_SECRET` or `DEMO_ADMIN_PASSWORD` not set. Both are required and have no default. |
| `Can't load plugin: sqlalchemy.dialects:postgres` | A URL bypassed normalisation. Confirm `ENGINE_DATABASE_URL` starts with `postgres://`, `postgresql://` or `postgresql+psycopg://`. |
| `no such table: users` / `relation "users" does not exist` | The boot sequence did not reach `create_all`. Check the deploy log for an earlier exception. |
| Health check times out | The service binds `$PORT`; confirm no variable overrides `PORT` with a value Railway is not routing to. |
| Login fails after changing the password | Redeploy — the password is applied at boot. |
| Login fails on a brand-new deploy | Check the deploy log for `Created administrator account`. Its absence means boot failed before seeding. |
