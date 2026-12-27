# NEXUS preview and authentication deployment

This document covers the hosted preview path. It does not claim that the FastAPI backend is deployed.

## Frontend (Vercel)

Vercel project settings already used by this repository:

- Root directory: `frontend`
- Framework: Vite
- Install: `npm install`
- Build: `npm run build`
- Output: `dist`

Set these Preview environment variables. They are public frontend values:

```
VITE_SUPABASE_URL=https://pbrjolwhmtccbmtgskmh.supabase.co
VITE_SUPABASE_PUBLISHABLE_KEY=sb_publishable_yOgPu7TrEwA9swEN0Knq1w_VB9TGhi4
```

Optional, only after the API is actually hosted:

```
VITE_API_BASE_URL=https://your-api.example
```

Never add a Supabase service-role key, JWT secret, database password, `NEXUS_SECRET_KEY`, or `NEXUS_ENCRYPTION_KEY` to Vercel frontend environment variables.

`frontend/vercel.json` rewrites client routes to `index.html`.

## Backend (not implied by a successful Vercel build)

The execution engine, connectors, agents, webhooks, and encrypted credential vault run in FastAPI. A green frontend build does not deploy that API.

Required backend environment:

- `DATABASE_URL` for PostgreSQL
- `REDIS_URL`
- `NEXUS_SECRET_KEY` and `NEXUS_ENCRYPTION_KEY`
- `NEXUS_CORS_ORIGINS` including the Vercel preview origin
- `SUPABASE_URL=https://pbrjolwhmtccbmtgskmh.supabase.co`
- `SUPABASE_PUBLISHABLE_KEY` (publishable only)
- `SUPABASE_JWT_ISSUER=https://pbrjolwhmtccbmtgskmh.supabase.co/auth/v1`
- `SUPABASE_JWT_AUDIENCE=authenticated`
- `NEXUS_ALLOW_LOCAL_AUTH=true` while local self-host and existing tests still use NEXUS-issued tokens

Apply Alembic revision `c4e8a91b2d70` before starting the API.

FastAPI verifies Supabase JWTs with the project JWKS, issuer, audience, expiry, and subject. It then maps `sub` onto the existing `users` / `workspaces` / `workspace_memberships` model. Browser-supplied workspace IDs are still checked against membership.

## Supabase schema

Apply `supabase/migrations/20261227181000_nexus_schema_rls.sql` with a privileged database role. The publishable key cannot create tables or policies.

The migration enables RLS on every exposed user-data table. Credential ciphertext, webhook secrets, and OAuth state are not granted to `anon` or `authenticated`.

## Compatibility path

- Existing `/api/auth/register` and `/api/auth/login` remain for local development, CI, and self-host installs that have not configured Supabase.
- When the React app has `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY`, the UI uses Supabase email/password auth instead of a second demo login page.
- A verified Supabase user is provisioned into the existing NEXUS user and workspace tables on first API contact.

## Auth redirect URLs

In the Supabase Auth settings, allow the Vercel preview origin for:

- Site URL
- Redirect URLs for email verification and password reset (`/login`, `/reset-password`)
