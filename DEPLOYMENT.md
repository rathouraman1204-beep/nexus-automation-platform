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
