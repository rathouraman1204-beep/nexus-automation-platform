# NEXUS preview and authentication deployment

This document covers the hosted preview path. It does not claim that the FastAPI backend is deployed.

## Database layout

NEXUS stores all application data in one PostgreSQL database, the one named by `DATABASE_URL`. For a Supabase-hosted deployment that database is the Supabase project's PostgreSQL database.

1. Run the Alembic migrations against that database:

   ```bash
   cd backend
   DATABASE_URL=postgresql+psycopg://... alembic upgrade head
   ```

   Revision `e7b3d2c19a40` adds `profiles`, creates the restricted `nexus_rls` role, and enables row-level security on every NEXUS table. The migration role needs `CREATEROLE`.

2. Apply `supabase/migrations/20261227181000_nexus_schema_rls.sql` to the same database with the Supabase CLI or SQL editor. It adds the `auth.users` provisioning trigger and read-only client policies on top of the Alembic tables.

FastAPI connects as the schema owner and switches each authenticated request to `nexus_rls`. Workspace data is visible only for the workspace selected by that request, and only while the signed-in user is a member. Webhooks, events, and worker executions are limited to the workspace that owns the trigger or execution.

## Frontend (Vercel)

Vercel project settings already used by this repository:

- Root directory: `frontend`
- Framework: Vite
- Install: `npm install`
- Build: `npm run build`
- Output: `dist`

Set these Preview environment variables and redeploy. They are public frontend values:

```
VITE_SUPABASE_URL=https://pbrjolwhmtccbmtgskmh.supabase.co
VITE_SUPABASE_PUBLISHABLE_KEY=sb_publishable_yOgPu7TrEwA9swEN0Knq1w_VB9TGhi4
```

Set this only after the API is actually hosted:

```
VITE_API_BASE_URL=https://your-api.example
```

Never add a Supabase service-role key, JWT secret, database password, `NEXUS_SECRET_KEY`, or `NEXUS_ENCRYPTION_KEY` to Vercel frontend environment variables. The build rejects a non-publishable key.

`frontend/vercel.json` rewrites client routes to `index.html`.

## Backend

The execution engine, connectors, agents, webhooks, and encrypted credential vault run in FastAPI. A frontend build does not deploy that API.

Required backend environment:

- `NEXUS_ENV=production`
- `DATABASE_URL` for the PostgreSQL database above
- `REDIS_URL`
- `NEXUS_SECRET_KEY` and `NEXUS_ENCRYPTION_KEY`
- `NEXUS_CORS_ORIGINS` including the Vercel preview origin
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

In Supabase Auth URL configuration, set the Site URL to the preview origin and allow:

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

Run these steps once from a trusted machine before creating the Render services. They only move the schema forward.

1. Take or confirm a Supabase backup.
2. Install backend dependencies and set the connection string without writing it to a file:

   ```bash
   cd backend
   python3 -m venv .venv && . .venv/bin/activate
   pip install -r requirements.txt
   read -rs DATABASE_URL && export DATABASE_URL
   ```

3. Check for conflicting tables and the `CREATEROLE` privilege:

   ```bash
   python -m app.deploy preflight
   ```

4. Apply the Alembic migrations, then the Supabase SQL migration on the same database, then verify:

   ```bash
   python -m app.deploy migrate --supabase-sql ../supabase/migrations/20261227181000_nexus_schema_rls.sql
   ```

   This runs `alembic upgrade head`, applies the Supabase SQL in one transaction, and checks the revision, required tables, the `nexus_rls` role, grants, policies, browser-role restrictions, the `auth.users` triggers, and a live role switch.

5. Clear the variable with `unset DATABASE_URL`.

Never run `alembic downgrade`, `supabase db reset`, or drop statements against the live database. In production the API and worker do not create or alter tables at startup. They verify the schema and refuse to start if it is not ready.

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

Entered in the Render dashboard when the Blueprint is created. The worker references the API's values, so both services share them:

| Variable | Value |
| --- | --- |
| `DATABASE_URL` | Session pooler URL with `sslmode=require` |
| `NEXUS_ENCRYPTION_KEY` | A Fernet key |
| `NEXUS_CORS_ORIGINS` | Exact Vercel preview origin, for example `https://<preview>.vercel.app` |

Wired automatically:

| Variable | Source |
| --- | --- |
| `REDIS_URL` | Internal connection string of `nexus-redis` |
| `NEXUS_PUBLIC_URL` | The API's `onrender.com` URL |

Generate the Fernet key locally and store it in a password manager:

```bash
python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"
```

Losing or changing `NEXUS_ENCRYPTION_KEY` makes stored credentials unreadable. Never put `DATABASE_URL`, `REDIS_URL`, `NEXUS_SECRET_KEY`, or `NEXUS_ENCRYPTION_KEY` in Git or in Vercel frontend variables.

### Render deployment steps

1. Complete the migration procedure above.
2. Generate and save the Fernet key.
3. In the Render dashboard choose **New > Blueprint**, select this repository, and pick the branch that contains `render.yaml`.
4. Review the three resources and their plans.
5. Enter `DATABASE_URL`, `NEXUS_ENCRYPTION_KEY`, and `NEXUS_CORS_ORIGINS` when prompted.
6. Apply the Blueprint. Each service runs `python -m app.deploy verify` before starting.
7. Confirm `nexus-worker` shows the same `DATABASE_URL` and `NEXUS_ENCRYPTION_KEY` as `nexus-api`.
8. Open `https://<api>.onrender.com/api/ready` and confirm `database`, `redis`, and `worker` are `true`.
9. Auto-deploy is off. Deploy later changes manually from the dashboard.

If you rotate a shared secret, update it on `nexus-api` and resync the Blueprint so the worker picks it up. If you add a custom API domain, replace `NEXUS_PUBLIC_URL` on both services with that origin.

### Runtime behavior

- **Health:** Render checks `/api/ready`, which returns 503 when PostgreSQL or Redis is unreachable. `/api/health` reports status, auth mode, and sandbox capabilities.
- **Startup order:** Migrations run first. Both services verify configuration and schema before serving. The worker also waits up to five minutes for PostgreSQL and Redis.
- **Shutdown:** The API drains requests for up to 25 seconds. On `SIGTERM` the worker finishes its current job and exits, with up to 120 seconds allowed.
- **Recovery:** On startup the worker requeues `queued` and `running` executions. It also requeues executions that stayed `queued` while the Redis queue was empty. A Redis lock allows one active worker, so an overlapping deploy waits for the previous worker to stop.
- **Queue outage:** In production, an execution that cannot be enqueued stays `queued` until the worker recovers it.
- **Logging:** API and worker write JSON logs to stdout. Request logs use route templates, so webhook tokens and query strings are not logged. API docs are disabled in production.
- **Execution view:** The execution detail page refreshes while an execution is queued or running.

### Code sandbox on Render

Render services cannot run a nested rootless Docker or Podman runtime. The Blueprint sets `NEXUS_CODE_RUNTIME=disabled`, so Python code nodes fail with "User code execution requires a verified rootless container runtime". Other nodes are unaffected.

### After the backend is deployed

1. Copy the API URL from the Render dashboard.
2. In Vercel, set `VITE_API_BASE_URL` for **Preview** to that URL without a trailing slash.
3. Set `NEXUS_CORS_ORIGINS` on Render to the exact preview origin, including `https://` and no path. Each distinct preview origin must be listed.
4. In Supabase Auth URL configuration, allow `<preview-origin>/auth/callback` and `<preview-origin>/reset-password`.
5. Redeploy the Vercel preview so the new variable is built in.
6. Check `curl https://<api>/api/health` and `curl https://<api>/api/ready`.
7. Check that `curl -i https://<api>/api/auth/me` returns 401 without a token.

### Hosted verification checklist

- [ ] Sign up and confirm the email address from the confirmation link.
- [ ] Log in, reload the page, and confirm the session is restored and refreshed.
- [ ] Confirm a personal workspace was created with the owner role.
- [ ] Confirm the dashboard loads without the "NEXUS backend is not connected" message.
- [ ] Create a workflow, save it, and confirm it persists after reload.
- [ ] Run the workflow and confirm the worker moves it from `queued` to `succeeded`.
- [ ] Confirm execution logs and node results appear.
- [ ] With a second account, request the first account's workspace and confirm a 404.
