# Third-party licenses

NEXUS is an original implementation. It does not include n8n source code, n8n branding, or other vendors' proprietary assets.

The application depends on third-party open-source libraries. Each library remains under its own license. This file lists the direct dependencies used to build and run NEXUS. Transitive dependencies are resolved by pip and npm and carry their own license texts in the installed packages.

License texts for installed packages are available in the package metadata after install:

- Python: `backend/.venv/lib/python3.12/site-packages/*/LICENSE*` or the package `METADATA`
- Node: `frontend/node_modules/*/LICENSE*`

## Backend

| Package | License |
| --- | --- |
| FastAPI | MIT |
| Uvicorn | BSD-3-Clause |
| Pydantic | MIT |
| pydantic-settings | MIT |
| SQLAlchemy | MIT |
| Alembic | MIT |
| psycopg | LGPL-3.0-only |
| Redis Python client | MIT |
| HTTPX | BSD-3-Clause |
| cryptography | Apache-2.0 OR BSD-3-Clause |
| argon2-cffi | MIT |
| PyJWT | MIT |
| python-multipart | Apache-2.0 |
| email-validator | CC0-1.0 |
| croniter | MIT |
| orjson | Apache-2.0 OR MIT |
| pytest | MIT |
| pytest-asyncio | Apache-2.0 |

psycopg is used as an installed library under LGPL-3.0. NEXUS does not modify psycopg source.

## Frontend

| Package | License |
| --- | --- |
| React | MIT |
| React DOM | MIT |
| Vite | MIT |
| TypeScript | Apache-2.0 |
| Tailwind CSS | MIT |
| @xyflow/react | MIT |
| Zustand | MIT |
| Monaco Editor / @monaco-editor/react | MIT |
| DOMPurify (override for Monaco) | Apache-2.0 OR MPL-2.0 |
| React Router | MIT |
| Lucide React | ISC |
| @supabase/supabase-js | MIT |
| Vitest | MIT |
| Testing Library | MIT |

## Infrastructure

| Component | License |
| --- | --- |
| PostgreSQL | PostgreSQL License |
| Redis | RSALv2 / SSPLv1 for Redis 7.4+ packages vary by distribution; Ubuntu packages follow the distro |
| Docker base images | See the upstream image licenses |

## Research references

Public documentation for n8n, Make, Zapier, LangGraph, Temporal, and Activepieces was read to understand category architecture. No source from those projects was copied into NEXUS.

## Adding a dependency

Record the package and license here in the same pull request that adds it. Do not add a dependency whose license is incompatible with distributing this application.
