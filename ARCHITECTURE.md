# NEXUS architecture

## Purpose

NEXUS is an AI-native automation platform. Users design workflows on a canvas, connect applications, run agents, and inspect every execution. The system is modular so the editor, API, engine, workers, and connectors can scale independently.

This document defines the structure implemented in this repository.

## Competitive research, used as design input only

Public product documentation was reviewed for category patterns. NEXUS does not copy restricted source, branding, or interface artwork.

| System | Useful pattern adopted independently |
| --- | --- |
| n8n | Separate editor/API process from execution workers; persist every execution; isolate user code from the main process; draft vs published workflow versions |
| Make | Graph of modules; each step consumes structured input bundles and emits output bundles; routers and iterators as first-class control flow |
| Zapier | Trigger then actions; independent steps; an engine that owns retries, logging, and throttling |
| LangGraph | Checkpointed agent state; interrupts for human approval; explicit iteration limits |
| Temporal | Durable execution state that survives process restarts; cancellation; timeouts; retry policies |
| Activepieces | Queue-backed workers; integrations as versioned pieces with auth, actions, and triggers |

NEXUS uses its own graph schema (`nexus.workflow` v1), its own node catalog, and an original interface.

## System context

```
Browser (React)
    |  HTTPS / JSON / WebSocket-ready polling
    v
API process (FastAPI)
    |-- Auth, workspaces, workflows, agents, credentials, executions
    |-- Webhook ingress
    |-- Enqueue execution jobs
    v
PostgreSQL  <---- durable definitions, credentials (encrypted), execution state
Redis       <---- job queue, rate limits, short-lived locks
    ^
    |
Worker process
    |-- Workflow engine
    |-- Agent runtime
    |-- Scheduler
    |-- Connector HTTP clients
    '-- Code sandbox (rootless container)
```

A single-node install runs API and worker on one machine. A larger install runs one or more API processes, webhook-capable API replicas, and one or more workers. Only the scheduler leader enqueues due schedules; leadership uses a Redis lock.

## Repository layout

```
backend/                 FastAPI application, engine, connectors, tests
frontend/                React application and component tests
docs are root markdown   architecture, schema, security, development, roadmap
.github/workflows/       CI
docker-compose.yml       self-host stack
```

## Backend modules

| Module | Responsibility |
| --- | --- |
| `app.api` | HTTP routers, request validation, authorization |
| `app.core` | Settings, security primitives, rate limits, logging redaction |
| `app.db` | SQLAlchemy models, sessions, tenant filters |
| `app.engine` | Workflow schema, validation, planning, execution, retries, cancellation |
| `app.nodes` | Built-in node catalog: schemas, validation, execution |
| `app.integrations` | Connector framework and initial application connectors |
| `app.agents` | Model providers, tool calling, memory, teams, approvals |
| `app.services` | Credential vault, audit, usage, workflow generation |
| `app.worker` | Queue consumer, scheduler loop, recovery of interrupted runs |

The workflow engine does not import HTTP routers. Lifecycle persistence is injected so the engine can run under tests without the web process.

## Frontend modules

| Area | Responsibility |
| --- | --- |
| Shell | Auth gate, workspace switcher, navigation, theme |
| Workspace | Overview, recent work, usage, system status |
| Workflow Studio | Canvas, node library, inspector, AI builder, import/export |
| Agent Studio | Agent definition, tools, memory, test chat, activity |
| Integration Hub | Searchable catalog, auth forms, connection tests |
| Execution Center | History, filters, node inspection, retry, cancel |
| Credential Manager | Encrypted secrets metadata, test, delete |
| Settings | Profile, workspace, team foundations, providers, appearance |

Client state for the canvas lives in Zustand with an undo stack. Server state is loaded through the typed API client. The UI never receives decrypted credential payloads.

## Workflow definition

Workflows are versioned JSON documents:

```json
{
  "schema": "nexus.workflow",
  "schemaVersion": 1,
  "name": "Invoice intake",
  "nodes": [],
  "connections": [],
  "settings": {
    "timezone": "UTC",
    "timeoutSeconds": 300,
    "maxLoopIterations": 25
  }
}
```

Each node has `id`, `type`, `name`, `position`, `parameters`, and optional `credentialId`. Each connection has `id`, `source`, `sourceHandle`, `target`, and `targetHandle`.

Compatibility rules:

- Readers accept `schemaVersion` 1.
- Unknown node types fail validation instead of being dropped.
- New optional fields are ignored by older readers only when `schemaVersion` is unchanged; breaking changes require a new schema version and a migration.
- Export and import use this same document. Import creates a new draft version.

Draft and published versions are separate. Manual tests run the draft. Production webhooks and schedules run the published version.

## Execution model

1. A trigger creates an execution row in `queued` state.
2. The worker loads the workflow version, validates nodes and connections, and builds an execution plan.
3. The plan is a dependency graph. Ready nodes run when all required predecessors have produced output, except exclusive branches, which run only the selected handle.
4. Each node receives a list of items. Output items are stored on the node run and passed downstream.
5. After every node, the engine checkpoints status, input, output, logs, and timing.
6. Failures apply the node retry policy, then fail the execution unless an error path exists.
7. Cancellation flips a durable flag. The engine checks it between nodes and while a code container runs. The workflow's `timeoutSeconds` is checked at the same points.
8. Approval nodes persist a waiting checkpoint and release the worker. Approval resumes the same execution.

A Loop node sends one item at a time to its `loop` output, then sends all items to `done`. Items connected back to the loop replace the `done` items. Loops are bounded by `maxLoopIterations`. The engine rejects graphs that exceed the configured node or item limits.

Default ready-node order is topological, then canvas position (top to bottom, then left to right) so runs are deterministic.

## Node system

Every node type declares:

- Category
- Input schema
- Output schema
- Parameter schema
- Credential requirement, if any
- Validation
- Execution implementation

Categories: triggers, applications, AI, transform, logic, HTTP, storage, schedule, code, utilities.

## Integration framework

A connector provides:

- Metadata and documentation
- Auth modes: API key, bot token, OAuth2, or none
- Connection test that must succeed before the credential is marked connected
- Actions and triggers with input validation and output schemas
- Error mapping that never includes secret material

OAuth uses a random `state` value stored server-side with expiry and the initiating user and workspace. Callbacks reject missing, reused, or expired state.

Generic HTTP and REST nodes apply SSRF controls before any request.

## AI system

`ModelProvider` is the only interface agents and AI nodes use. Implementations:

- Grok via the xAI OpenAI-compatible API
- Generic OpenAI-compatible providers
- A deterministic local provider used only when explicitly selected for tests

Agents store instructions, model config, tools, memory policy, and limits. The runtime loops: build context, call the model, validate tool calls, check permissions, optionally pause for approval, execute tools, record tokens and cost estimates, stop at the iteration limit or cancellation.

Teams use structured messages: `delegate`, `result`, `question`, `reject`. A supervisor may delegate. Delegation depth and hop count are capped to prevent loops. Shared task state is persisted per team run.

## Natural-language builder

The builder:

1. Interprets the request against the node and connector catalog.
2. Produces a plan listing required integrations and missing credentials.
3. Emits a `nexus.workflow` v1 graph.
4. Validates the graph with the same validator used by the engine.
5. Returns the graph as a draft. The canvas shows it for editing.
6. Test runs are explicit user actions.
7. Publish/activate requires a separate user confirmation.

If no model provider is configured, the builder uses a catalog-grounded planner that still emits a valid graph for recognized patterns and otherwise returns a clear configuration error. It does not invent a successful live integration.

## Queue and scheduling

Jobs are stored in Redis lists with a processing lock. If Redis is unavailable at boot in development, the API can run an inline worker, but production Compose always runs Redis and a dedicated worker.

The scheduler polls `scheduled_jobs` for due rows, enqueues executions, and writes the next run time. Webhook registrations map a public path and secret to a published workflow. Polling triggers store a durable cursor in `poll_jobs` and start a run only for unseen item ids. Event triggers persist each inbound payload in `event_records` before starting the published workflow.

## Data isolation

Every business table carries `workspace_id` except global user identity. Queries used by the API always filter by the authenticated membership. Cross-workspace identifiers return 404.

## Observability

Executions, node runs, and logs are queryable. Application logs redact tokens, passwords, and authorization headers. Audit events record auth, credential, publish, approval, and membership changes.

## Technology decisions

- FastAPI and Pydantic keep request, node, and connector schemas in one type system.
- PostgreSQL stores durable state. Redis is not the source of truth for executions.
- React Flow is the canvas library; NEXUS owns node chrome, inspectors, and interaction design.
- LangGraph is not a runtime dependency. The agent loop is implemented in NEXUS so checkpointing, approvals, and tool permissions stay aligned with the workflow engine. The design follows the same checkpoint and interrupt ideas described in public LangGraph docs.
- User code runs in a rootless container with no network, a read-only filesystem, no environment secrets, and CPU, memory, process, time, and output limits.

## Out of scope for this foundation

- Multi-region active-active
- Marketplace billing
- Hundreds of third-party connectors
- Exactly-once delivery across external APIs that do not offer idempotency keys

Those items are tracked in [ROADMAP.md](ROADMAP.md).
