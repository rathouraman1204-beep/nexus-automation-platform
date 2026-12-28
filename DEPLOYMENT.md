# NEXUS preview and authentication deployment

This document covers the frontend on Vercel, the API and worker on Render or your own servers, and Supabase for sign-in and PostgreSQL. It does not claim that the FastAPI backend is deployed.

## Database layout

NEXUS stores all application data in one PostgreSQL database, the one named by `DATABASE_URL`. For a Supabase-hosted deployment that database is the Supabase project's PostgreSQL database.

Two sets of changes build the schema. For Supabase, apply both with the single command in [Migration procedure](#migration-procedure). Do not run them separately.

- The Alembic revisions in `backend/alembic` create the tables. Revision `e7b3d2c19a40` adds `profiles`, creates the restricted `nexus_rls` role, and enables row-level security on every NEXUS table.
- `supabase/migrations/20261227181000_nexus_schema_rls.sql` adds the `auth.users` provisioning trigger and removes all table access from the Supabase `anon` and `authenticated` roles. The browser uses Supabase only for sign-in.

FastAPI connects as the schema owner and switches each authenticated request to `nexus_rls`. Workspace data is visible only for the workspace selected by that request, and only while the signed-in user is a member. Webhooks, events, and worker executions are limited to the workspace that owns the trigger or execution.

## Frontend (Vercel)

Vercel project settings already used by this repository:

- Root directory: `frontend`
- Framework: Vite
- Install: `npm install`
- Build: `npm run build`
- Output: `dist`

Set these environment variables and redeploy. They are public frontend values. Vercel keeps Preview and Production values separately, so set them for **both** environments. Merging to `main` redeploys Production, and without them that site shows the unconfigured sign-in state:

```
VITE_SUPABASE_URL=https://pbrjolwhmtccbmtgskmh.supabase.co
VITE_SUPABASE_PUBLISHABLE_KEY=sb_publishable_yOgPu7TrEwA9swEN0Knq1w_VB9TGhi4
```

Set this only after the API is actually hosted, for each environment that should use it:

```
VITE_API_BASE_URL=https://your-api.example
```

Never add a Supabase service-role key, JWT secret, database password, `NEXUS_SECRET_KEY`, or `NEXUS_ENCRYPTION_KEY` to Vercel frontend environment variables. The app checks the key when it loads in the browser and disables sign-in if it is not a publishable key. The build does not check it, so a secret key set by mistake would still be published.

`frontend/vercel.json` rewrites client routes to `index.html`.

## Backend

The execution engine, connectors, agents, webhooks, and encrypted credential vault run in FastAPI. A frontend build does not deploy that API.

Required backend environment:

- `NEXUS_ENV=production`
- `DATABASE_URL` for the PostgreSQL database above
- `REDIS_URL`
- `NEXUS_SECRET_KEY` and `NEXUS_ENCRYPTION_KEY`
- `NEXUS_CORS_ORIGINS` including every Vercel origin that calls the API, both Preview and Production
- `NEXUS_PUBLIC_URL` set to the public API origin
- `NEXUS_ALLOW_MOCK_INTEGRATIONS=false`
- `NEXUS_INLINE_WORKER=false` with a separate worker process
- `SUPABASE_URL=https://pbrjolwhmtccbmtgskmh.supabase.co`
- `SUPABASE_PUBLISHABLE_KEY` (publishable only)
- `NEXUS_ALLOW_LOCAL_AUTH` unset or `false`

Production refuses to start when Supabase settings are missing or invalid, or when local auth is enabled. `SUPABASE_JWT_ISSUER` and `SUPABASE_JWKS_URL` are optional and must match `SUPABASE_URL`.

FastAPI verifies Supabase JWTs with the project JWKS and checks issuer, audience, expiry, subject, and role. It then confirms with Supabase Auth that the account exists and its email is verified. The verified `sub` maps to `users.supabase_user_id`.

## Compatibility path

- Local auth is opt-in. Development, test, and self-hosted installs that use `/api/auth/register` and `/api/auth/login` must set `NEXUS_ALLOW_LOCAL_AUTH=true` with `NEXUS_ENV` set to `development`, `local`, or `test`.
- If neither Supabase nor that opt-in is configured, the API refuses to start and rejects auth requests.
- Production accepts only Supabase sessions.
- Existing local accounts are not linked automatically by email. To migrate one, verify ownership out of band and set `users.supabase_user_id` to the Supabase user id as a database administrator.

## Auth redirect URLs

In Supabase Auth URL configuration, set the Site URL to the main frontend origin. Then allow these URLs for every Preview and Production origin you use:

- `<origin>/auth/callback`
- `<origin>/reset-password`

Email links use PKCE, so the link must be opened in the same browser that requested it to sign in automatically.

## Hosted deployment on Render

`render.yaml` defines three Render resources in the `singapore` region, the closest Render region to the Supabase project in `ap-south-1`:

| Resource | Type | Plan | Monthly cost |
| --- | --- | --- | --- |
| `nexus-api` | Web service (Docker) | `0.5c-512mb` | $7 |
| `nexus-worker` | Background worker (Docker) | `0.5c-512mb` | $7 |
| `nexus-redis` | Key Value | `256mb` | $10 |
| Total compute | | | **$24** |

Prices are from https://render.com/pricing as checked on 2026-12-28. The Hobby workspace is $0 per month plus compute and includes 5 GB of bandwidth and 500 build minutes. Extra bandwidth is $0.15 per GB and extra build minutes are $5 per 1,000. The Pro workspace adds $25 per month. Background workers have no free plan. The paid Key Value plan persists queued jobs to disk. Supabase and Vercel charges are separate.

No Render database is created. Both services use the Supabase PostgreSQL database.

### Database connection

Use the Supabase **shared pooler in session mode** on port `5432`. It is reachable over IPv4 and keeps a stable session. The direct connection `db.<ref>.supabase.co` is IPv6-only unless the IPv4 add-on is enabled.

```
postgresql://postgres.pbrjolwhmtccbmtgskmh:<password>@<pooler-host>:5432/postgres?sslmode=require
```

Copy the exact pooler host from the Supabase dashboard's Connect dialog. URL-encode special characters in the password. The `postgresql://` scheme is accepted and converted to the psycopg driver.

The RLS role switch uses `set_config(..., true)` inside each transaction and is reapplied whenever a transaction begins. Production rejects port `6543` (transaction pooling), which does not support prepared statements or pipelining on the shared pooler. The API uses at most 6 connections and the worker at most 3.

### Migration procedure

Run these steps from a trusted machine before creating the Render services. They only move the schema forward. Render never runs them.

1. Take or confirm a Supabase backup.
2. Install backend dependencies and set the connection string without writing it to a file:

   ```bash
   cd backend
   python3 -m venv .venv && . .venv/bin/activate
   pip install -r requirements.txt
   read -rs DATABASE_URL && export DATABASE_URL
   ```

3. Check for conflicting tables, an unknown Alembic revision, a conflicting `auth.users` trigger, missing Supabase roles, and the `CREATEROLE` privilege:

   ```bash
   python -m app.deploy preflight
   ```

4. Apply the Alembic migrations and the Supabase SQL migration together:

   ```bash
   python -m app.deploy migrate --supabase-sql ../supabase/migrations/20261227181000_nexus_schema_rls.sql
   ```

   This runs `alembic upgrade head` and the Supabase SQL in a single transaction. Before committing, it checks the revision, required tables, the `nexus_rls` role, grants, policies, browser-role restrictions, the `auth.users` triggers, and a live role switch. Any error rolls back the whole migration, so a failed run leaves the database unchanged and the same command can be rerun after fixing the cause. A successful run can also be repeated safely. Concurrent runs wait for each other.

   The upgrade path creates tables and columns and backfills missing `profiles` rows. The only `DROP` statements recreate NEXUS triggers and policies. Existing rows are kept. The migration also removes the default `anon` and `authenticated` grants for future tables created in `public` by the migration user.

5. Clear the variable with `unset DATABASE_URL`.

Never run `alembic downgrade`, `supabase db reset`, or drop statements against the live database. In production the API and worker do not create or alter tables at startup. They verify the schema and refuse to start if it is not ready. The API's only startup write inserts missing rows into the `integrations` catalog.

### Environment variables

Shared by both services through the `nexus-shared` group:

| Variable | Value |
| --- | --- |
| `NEXUS_ENV` | `production` |
| `NEXUS_SECRET_KEY` | Generated by Render |
| `NEXUS_ALLOW_MOCK_INTEGRATIONS` | `false` |
| `NEXUS_INLINE_WORKER` | `false` |
| `NEXUS_ALLOW_LOCAL_AUTH` | `false` |
| `SUPABASE_URL` | `https://pbrjolwhmtccbmtgskmh.supabase.co` |
| `SUPABASE_PUBLISHABLE_KEY` | The project's publishable key |
| `SUPABASE_JWT_AUDIENCE` | `authenticated` |
| `NEXUS_LOG_LEVEL` | `INFO` |
| `NEXUS_CODE_RUNTIME` | `disabled` |

Stored in a `nexus-secrets` environment group that you create in the Render dashboard before applying the Blueprint. Both services link this group, so they read the same values:

| Variable | Value |
| --- | --- |
| `DATABASE_URL` | Session pooler URL with `sslmode=require` |
| `NEXUS_ENCRYPTION_KEY` | A Fernet key |
| `NEXUS_CORS_ORIGINS` | Exact Vercel origins, comma-separated, for example `https://<production>.vercel.app,https://<preview>.vercel.app` |

Wired automatically:

| Variable | Source |
| --- | --- |
| `REDIS_URL` | Private-network connection string of `nexus-redis` (`redis://red-...:6379`) |
| `NEXUS_PUBLIC_URL` | The API's `RENDER_EXTERNAL_URL` (`https://<api>.onrender.com`) |

If this database already holds encrypted credentials, reuse the Fernet key that encrypted them. Otherwise generate a new key locally. Store it in a password manager:

```bash
python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"
```

Losing or changing `NEXUS_ENCRYPTION_KEY` makes stored credentials unreadable. Both services refuse to start if the configured key cannot decrypt an existing stored credential or webhook secret. Never put `DATABASE_URL`, `REDIS_URL`, `NEXUS_SECRET_KEY`, or `NEXUS_ENCRYPTION_KEY` in Git or in Vercel frontend variables.

### Render deployment steps

1. Complete the migration procedure above.
2. Prepare and save the Fernet key.
3. In the Render dashboard open **Environment Groups > New Environment Group**. Name it exactly `nexus-secrets` and add `DATABASE_URL`, `NEXUS_ENCRYPTION_KEY`, and `NEXUS_CORS_ORIGINS`. Leave the group outside any project environment.
4. Choose **New > Blueprint**, select this repository, and pick the branch that contains `render.yaml`.
5. Review the three resources and their plans.
6. Apply the Blueprint. Each service runs `python -m app.deploy verify` before starting.
7. Confirm both `nexus-api` and `nexus-worker` list `nexus-shared` and `nexus-secrets` under linked environment groups. Do not define those variables on an individual service, because a service-level value overrides the group.
8. Open `https://<api>.onrender.com/api/ready`. A 200 response with `database` and `redis` set to `true` confirms API readiness only.
9. Confirm worker availability separately: the `nexus-worker` logs show `worker started`, and `/api/ready` reports `worker.state` as `polling` or `busy`.
10. Auto-deploy is off. Deploy later changes manually from the dashboard. Turn off **Auto Sync** on the Blueprint if you also want Blueprint file changes to wait for a manual sync.

If you change a value in `nexus-secrets`, redeploy both services. If you add a custom API domain, set `NEXUS_PUBLIC_URL` to that origin in `render.yaml` for both services and sync the Blueprint.

### Runtime behavior

- **API readiness:** Render checks `/api/ready`, which returns 503 when PostgreSQL or Redis is unreachable. The worker's state does not change this status code. `/api/health` reports status, auth mode, and sandbox capabilities.
- **Worker availability:** Render has no health check for background workers. `/api/ready` includes an informational `worker` object. `worker.state` is `polling` while the worker waits for jobs, `busy` while it processes one, `offline` when no recent heartbeat exists, and `unknown` when Redis cannot be read. `worker.queuedJobs` is the number of jobs waiting in Redis. A completed execution is the end-to-end proof that the worker consumes jobs.
- **Startup order:** Run migrations manually before deploying. Both services verify production configuration, schema, and the encryption key before serving. The worker also waits up to five minutes for PostgreSQL and Redis.
- **Shutdown:** The API drains requests for up to 25 seconds. On `SIGTERM` the worker finishes its current job and exits, with up to 120 seconds allowed.
- **Recovery:** On startup the worker requeues `queued` and `running` executions. It also requeues executions that stayed `queued` while the Redis queue was empty. A Redis lock allows one active worker, so an overlapping deploy waits for the previous worker to stop.
- **Queue outage:** In production, an execution that cannot be enqueued stays `queued` until the worker recovers it.
- **Logging:** API and worker write JSON logs to stdout. Request logs use route templates, so webhook tokens and query strings are not logged. API docs are disabled in production.
- **Execution view:** The execution detail page refreshes while an execution is queued or running.

### Code sandbox on Render

Render services cannot run a nested rootless Docker or Podman runtime. The Blueprint sets `NEXUS_CODE_RUNTIME=disabled`, so Python code nodes fail with "User code execution requires a verified rootless container runtime". Other nodes are unaffected.

### After the backend is deployed

1. Copy the API URL from the Render dashboard.
2. In Vercel, set `VITE_API_BASE_URL` for **Preview** and **Production** to that URL without a trailing slash.
3. Set `NEXUS_CORS_ORIGINS` in the `nexus-secrets` group to the exact frontend origins, including `https://` and no path. List every Preview and Production origin. Redeploy both services after changing it.
4. In Supabase Auth URL configuration, allow `<origin>/auth/callback` and `<origin>/reset-password` for each of those origins.
5. Redeploy the Vercel Preview and Production deployments so the new variable is built in.
6. Check API readiness with `curl https://<api>/api/health` and `curl https://<api>/api/ready`. Then check the worker with the steps below.
7. Check that `curl -i https://<api>/api/auth/me` returns 401 without a token.

### Self-hosted production

The API and worker also run on your own servers. Supabase still provides sign-in and PostgreSQL.

1. Complete the [Migration procedure](#migration-procedure).
2. Build `backend/Dockerfile` and run it twice with the same environment: once with its default command for the API, and once with `python -m app.worker`. Run `python -m app.deploy verify` in the image first to check the configuration.
3. Set every variable in [Environment variables](#environment-variables) yourself, including a random `NEXUS_SECRET_KEY` of at least 32 characters. Set `REDIS_URL` to a Redis 7 server on a private network, and `NEXUS_PUBLIC_URL` to the public HTTPS origin of the API.
4. Leave `NEXUS_CODE_RUNTIME=disabled` unless the worker runs on a host with rootless Podman or Docker.
5. Build `frontend/Dockerfile` with the `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY` build arguments. Its nginx configuration forwards `/api`, `/hooks`, and `/events` to a host named `api` on port 8000.
6. Terminate TLS at a reverse proxy in front of the web container, and register OAuth redirect URIs as `<NEXUS_PUBLIC_URL>/api/oauth/callback`.

### Hosted verification checklist

API readiness:

- [ ] `/api/ready` returns 200 with `database` and `redis` set to `true`.
- [ ] `/api/health` shows `environment` `production`, `auth.supabase` `true`, and `auth.local` `false`.

Worker availability (checked separately, because `/api/ready` returns 200 even when the worker is down):

- [ ] The `nexus-worker` service is live and its logs show `worker started`.
- [ ] `/api/ready` reports `worker.state` as `polling` or `busy`, and `worker.queuedJobs` does not keep growing.
- [ ] A workflow run leaves `queued` and reaches `succeeded`, and the worker logs show `job finished` for that execution id.

Application flows:

- [ ] Sign up and confirm the email address from the confirmation link.
- [ ] Log in, reload the page, and confirm the session is restored and refreshed.
- [ ] Confirm a personal workspace was created with the owner role.
- [ ] Confirm the dashboard loads without the "NEXUS backend is not connected" message.
- [ ] Create a workflow, save it, and confirm it persists after reload.
- [ ] Confirm execution logs and node results appear.
- [ ] Publish a webhook workflow, copy its secret and URL from the Studio, and confirm a signed request runs it and an unsigned request returns 401.
- [ ] With a second account, request the first account's workspace and confirm a 404.
