# NEXUS

NEXUS is an original, AI-native workflow automation and agent orchestration platform. It combines a visual workflow builder, a durable execution engine, application integrations, AI agents, multi-agent teams, and natural-language workflow generation.

NEXUS runs locally with Docker Compose, or in production with Supabase sign-in and database, and is designed for growth into a multi-tenant commercial service. It is an independent product. It is not a fork of n8n, Make, Zapier, Activepieces, or any other automation platform.

## What works in this repository

This repository contains a working application, not a mockup:

- Authenticated workspaces with role-based membership
- Visual Workflow Studio with a persisted graph, undo/redo, import/export, save, publish, test, and manual run
- A real execution engine: validation, dependency planning, branching, bounded loops, retries, timeouts, cancellation, webhook triggers, scheduled triggers, and durable history
- User code runs only in a verified rootless container and fails closed when none is available
- Integration hub with credentialed connectors for Gmail, Google Drive, Google Sheets, Telegram, GitHub, Slack, Discord, Notion, generic REST, and generic webhooks
- Encrypted credential storage; secrets are never returned to the browser
- Agent Studio and an executable agent runtime with tools, memory, iteration limits, token tracking, and human approval
- Multi-agent teams: supervisor, research, analysis, execution, and verification, plus custom teams
- Natural-language workflow generation that produces a draft graph and never activates it without user approval
- Execution Center with node-level status, logs, retry, and cancel
- Automated tests, GitHub Actions, Docker Compose, and self-host documentation

Live calls to third-party APIs require credentials you supply. Until those credentials are configured and a connection test succeeds, NEXUS shows the integration as **not connected**. Test suites use a local mock integration environment and do not claim those mocks are real external services.

## Architecture at a glance

| Layer | Choice |
| --- | --- |
| Frontend | React, TypeScript, Vite, Tailwind CSS, React Flow, Zustand, Monaco |
| Backend | Python 3.12, FastAPI, Pydantic, SQLAlchemy, Alembic |
| Database | PostgreSQL |
| Queue / cache | Redis |
| Execution | Independent NEXUS engine with durable state and a worker process |
| AI | Provider abstraction for Grok and OpenAI-compatible APIs |
| Packaging | Docker, Docker Compose, GitHub Actions |

Read [ARCHITECTURE.md](ARCHITECTURE.md), [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md), [SECURITY.md](SECURITY.md), and [DEVELOPMENT.md](DEVELOPMENT.md) for the design.

## Requirements

- Python 3.12+
- Node.js 22+
- PostgreSQL 16+
- Redis 7+
- Docker and Docker Compose for the container path

## Local setup

1. Copy environment placeholders:

```bash
cp .env.example .env
```

2. Generate secrets and put them in `.env`. Do not commit `.env`.

```bash
python3 -c "import secrets; print('NEXUS_SECRET_KEY=' + secrets.token_urlsafe(48))"
python3 -c "from cryptography.fernet import Fernet; print('NEXUS_ENCRYPTION_KEY=' + Fernet.generate_key().decode())"
```

The Fernet command requires the backend virtualenv from step 4. You can also generate the encryption key after installing backend dependencies.

`.env.example` sets `NEXUS_ALLOW_LOCAL_AUTH=true` for local development. Local auth is opt-in, and the API refuses to start when neither this setting nor Supabase is configured.

3. Start PostgreSQL and Redis, then create a database:

```bash
createuser nexus --pwprompt
createdb -O nexus nexus
```

Set `DATABASE_URL` in `.env` to your local PostgreSQL URL.

4. Backend:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

In a second terminal, start the worker:

```bash
cd backend
source .venv/bin/activate
python -m app.worker
```

5. Frontend:

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. The Vite dev server proxies `/api` and `/hooks` to the API on port 8000.

6. Register the first account. The first user receives a personal workspace.

For the hosted preview, set `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY` on the frontend. See [DEPLOYMENT.md](DEPLOYMENT.md). Do not commit `.env` or `.env.local`.

## Docker Compose

```bash
cp .env.example .env
# Fill NEXUS_SECRET_KEY and NEXUS_ENCRYPTION_KEY
docker compose up --build
```

The UI is served at `http://localhost:8080`. The API is available at `http://localhost:8000`. The API container applies the Alembic migrations, and the worker waits up to five minutes for them.

Compose is for development and evaluation. It uses local accounts and a local PostgreSQL container. Its containers have no nested container runtime, so Python code nodes fail with a clear error there. To use code nodes, run the worker directly on a host with rootless Podman or Docker.

## Tests

```bash
cd backend
source .venv/bin/activate
pytest -q

cd ../frontend
npm test
```

Backend tests use PostgreSQL database `nexus_test` when `NEXUS_TEST_DATABASE_URL` is set, or when `DATABASE_URL` points at a PostgreSQL database whose name ends in `_test`. Otherwise they use a local SQLite file. The application database is never reused. CI sets both URLs to the PostgreSQL test service and runs the concurrent polling and event tests.

## Required credentials for live integrations

None of these are required to run the platform, tests, or mock-backed development. They are required only for live third-party calls:

| Purpose | Variables |
| --- | --- |
| Session signing | `NEXUS_SECRET_KEY` |
| Credential encryption | `NEXUS_ENCRYPTION_KEY` |
| Grok | `XAI_API_KEY` or a workspace model-provider credential |
| OpenAI-compatible models | `OPENAI_API_KEY` and optional `OPENAI_BASE_URL` |
| Google OAuth | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` |
| GitHub OAuth | `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` |
| Slack OAuth | `SLACK_CLIENT_ID`, `SLACK_CLIENT_SECRET` |
| Notion OAuth | `NOTION_CLIENT_ID`, `NOTION_CLIENT_SECRET` |
| Discord OAuth | `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET` |
| Telegram | Bot token stored as an encrypted credential |
| Public webhook base | `NEXUS_PUBLIC_URL` |

See [.env.example](.env.example) for the full placeholder list.

## Deployment

Production (`NEXUS_ENV=production`) requires a Supabase project for sign-in and for the PostgreSQL database. Local accounts are disabled, and the API and worker refuse to start without valid Supabase settings. The Compose file does not work in this mode, because it points at its own local database.

[DEPLOYMENT.md](DEPLOYMENT.md) covers the hosted setup on Render, Supabase, and Vercel. To run the same API and worker containers on your own servers, follow [Self-hosted production](DEPLOYMENT.md#self-hosted-production).

This release is a functional foundation. It is not claimed as a hardened multi-region SaaS.

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md)
- [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md)
- [SECURITY.md](SECURITY.md)
- [DEVELOPMENT.md](DEVELOPMENT.md)
- [ROADMAP.md](ROADMAP.md)
- [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md)

## License

Application source in this repository is provided for the NEXUS project. Third-party libraries remain under their own licenses; see [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
