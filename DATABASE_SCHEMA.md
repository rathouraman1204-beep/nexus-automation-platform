# NEXUS database schema

PostgreSQL is the system of record. Schema changes are applied with Alembic. Every tenant-owned row includes `workspace_id` and a foreign key to `workspaces.id`. Identifiers are UUIDs.

## Conventions

- Timestamps are `timestamptz`, stored in UTC.
- Soft operational states use string enums checked by the application.
- Secrets are stored only in `credentials.encrypted_payload`.
- JSON documents use `jsonb`.
- Deletes that would orphan execution history are restricted; user-facing delete archives definitions instead of removing history.

## Entity relationship summary

```
users 1---* workspace_memberships *---1 workspaces
workspaces 1---* workflows 1---* workflow_versions
workflow_versions 1---* workflow_nodes
workflow_versions 1---* workflow_connections
workspaces 1---* credentials
workspaces 1---* agents 1---* agent_tools
agents 1---* agent_memories
agents 1---* agent_conversations 1---* agent_messages
agents 1---* agent_executions
workflows 1---* workflow_executions 1---* execution_node_runs
workflow_executions 1---* execution_logs
workspaces 1---* webhook_registrations
workspaces 1---* event_registrations 1---* event_records
workspaces 1---* poll_jobs
workspaces 1---* scheduled_jobs
workspaces 1---* audit_events
workspaces 1---* usage_records
workspaces 1---* approval_requests
workspaces 1---* agent_teams
```

## Tables

### users

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| email | citext unique | Login identifier |
| password_hash | text | Argon2id. Supabase-provisioned users store the unusable marker `!supabase`. |
| display_name | text | |
| is_active | boolean | |
| supabase_user_id | uuid unique | Mapped from the verified Supabase `sub` claim |
| email_verified | boolean | Local accounts default to verified; Supabase accounts require confirmation |
| created_at / updated_at | timestamptz | |

`profiles` is a one-to-one projection of `users` (`id`, `email`, `display_name`) kept in sync by PostgreSQL triggers.

Row-level security is enabled on every table in this schema by Alembic revision `e7b3d2c19a40`. When this database is hosted on Supabase, `supabase/migrations/20261227181000_nexus_schema_rls.sql` adds the Supabase provisioning trigger and removes all table access from the `anon` and `authenticated` roles.

### workspaces

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | Tenant boundary |
| name | text | |
| slug | text unique | |
| settings | jsonb | Execution defaults, appearance, notifications |
| created_at / updated_at | timestamptz | |

### workspace_memberships

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| user_id | uuid fk | |
| role | text | `owner`, `admin`, `editor`, `viewer` |
| created_at | timestamptz | |

Unique `(workspace_id, user_id)`.

### workflows

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | Indexed |
| name | text | |
| description | text | |
| status | text | `draft`, `published`, `archived` |
| draft_version_id | uuid null | |
| published_version_id | uuid null | |
| created_by | uuid fk users | |
| created_at / updated_at | timestamptz | |

### workflow_versions

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| workflow_id | uuid fk | |
| version_number | integer | Unique per workflow |
| schema_version | integer | Currently 1 |
| definition | jsonb | Full `nexus.workflow` document |
| created_by | uuid | |
| created_at | timestamptz | |

### workflow_nodes

Normalized projection of the version definition for query and inspection.

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| workflow_version_id | uuid fk | |
| node_key | text | Stable id inside the document |
| type | text | |
| name | text | |
| parameters | jsonb | |
| position | jsonb | |
| credential_id | uuid null | |

Unique `(workflow_version_id, node_key)`.

### workflow_connections

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| workflow_version_id | uuid fk | |
| connection_key | text | |
| source_node_key | text | |
| source_handle | text | |
| target_node_key | text | |
| target_handle | text | |

### credentials

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | Indexed |
| name | text | |
| integration_key | text | |
| auth_type | text | |
| encrypted_payload | bytea | Fernet ciphertext |
| metadata | jsonb | Non-secret labels, scopes, account hint |
| status | text | `untested`, `connected`, `error`, `revoked` |
| last_tested_at | timestamptz null | |
| created_by | uuid | |
| created_at / updated_at | timestamptz | |

`status` becomes `connected` only after a successful connection test.

### integrations

Catalog rows so the hub can be queried and documented. Runtime connector code remains the source of behavior.

| Column | Type | Notes |
| --- | --- | --- |
| key | text pk | |
| name | text | |
| category | text | |
| auth_types | jsonb | |
| documentation | text | |

### agents

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| name | text | |
| description | text | |
| instructions | text | |
| provider | text | |
| model | text | |
| model_config | jsonb | Temperature, max tokens |
| memory_config | jsonb | |
| max_iterations | integer | |
| timeout_seconds | integer | |
| permissions | jsonb | Approval policy, allowed tools |
| status | text | `active`, `paused`, `disabled` |
| created_by | uuid | |
| created_at / updated_at | timestamptz | |

### agent_tools

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| agent_id | uuid fk | |
| tool_key | text | |
| config | jsonb | |
| credential_id | uuid null | |
| requires_approval | boolean | |

### agent_memories

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| agent_id | uuid fk | |
| kind | text | `fact`, `summary`, `preference` |
| content | text | |
| metadata | jsonb | |
| created_at | timestamptz | |

### agent_conversations

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| agent_id | uuid fk | |
| title | text | |
| created_by | uuid | |
| created_at / updated_at | timestamptz | |

### agent_messages

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| conversation_id | uuid fk | |
| role | text | |
| content | text | |
| tool_calls | jsonb | |
| token_usage | jsonb | |
| created_at | timestamptz | |

### agent_executions

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| agent_id | uuid null | |
| team_id | uuid null | |
| conversation_id | uuid null | |
| status | text | |
| input | jsonb | |
| output | jsonb | |
| error | text null | |
| iteration_count | integer | |
| token_usage | jsonb | |
| started_at / finished_at | timestamptz | |

### agent_teams

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| name | text | |
| description | text | |
| members | jsonb | Role to agent id map |
| max_delegation_depth | integer | |
| max_hops | integer | |
| status | text | |
| created_at / updated_at | timestamptz | |

### workflow_executions

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | Indexed |
| workflow_id | uuid fk | |
| workflow_version_id | uuid fk | |
| trigger_type | text | `manual`, `test`, `webhook`, `schedule`, `poll`, `event`, `retry` |
| status | text | `queued`, `running`, `waiting`, `succeeded`, `failed`, `cancelled` |
| input | jsonb | |
| output | jsonb | |
| error | text null | |
| cancel_requested | boolean | |
| started_at / finished_at | timestamptz | |
| created_at | timestamptz | |

Indexes: `(workspace_id, created_at desc)`, `(status)`, `(workflow_id, created_at desc)`.

### execution_node_runs

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| execution_id | uuid fk | |
| node_key | text | |
| node_type | text | |
| status | text | |
| attempt | integer | |
| input | jsonb | |
| output | jsonb | |
| error | text null | |
| started_at / finished_at | timestamptz | |

### execution_logs

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| execution_id | uuid fk | |
| node_key | text null | |
| level | text | |
| message | text | Redacted |
| data | jsonb | Redacted |
| created_at | timestamptz | |

### webhook_registrations

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| workflow_id | uuid fk | |
| path_token | text unique | Unguessable public path |
| secret_hash | text | HMAC secret hash |
| encrypted_secret | bytea null | Fernet ciphertext used only to verify webhook HMAC. Null on older rows, which reject requests until rotated. |
| is_active | boolean | |
| created_at | timestamptz | |

### poll_jobs

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| workflow_id | uuid fk | |
| node_key | text | |
| url | text | SSRF-checked poll target |
| interval_seconds | integer | |
| items_path | text | |
| id_field | text | |
| cursor | jsonb | Durable seen-id set |
| next_poll_at | timestamptz | Indexed |
| last_poll_at | timestamptz null | |
| last_error | text null | |
| is_active | boolean | |

### event_registrations

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| workflow_id | uuid fk | |
| path_token | text unique | Public event URL token |
| is_active | boolean | |
| created_at | timestamptz | |

### event_records

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| registration_id | uuid fk | |
| workflow_id | uuid fk | |
| execution_id | uuid null | |
| payload | jsonb | |
| idempotency_key | text null | Unique per registration when present. Keys over 200 characters are stored as `sha256:<hex>`. |
| status | text | |
| created_at | timestamptz | |

### scheduled_jobs

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| workflow_id | uuid fk | |
| cron | text | |
| timezone | text | |
| next_run_at | timestamptz | Indexed |
| last_run_at | timestamptz null | |
| is_active | boolean | |

### approval_requests

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| execution_id | uuid null | |
| agent_execution_id | uuid null | |
| action | text | |
| payload | jsonb | Redacted preview |
| status | text | `pending`, `approved`, `rejected`, `expired` |
| decided_by | uuid null | |
| decided_at | timestamptz null | |
| created_at | timestamptz | |

### audit_events

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid null | |
| actor_user_id | uuid null | |
| action | text | |
| resource_type | text | |
| resource_id | text | |
| ip | text null | |
| data | jsonb | No secrets |
| created_at | timestamptz | |

### usage_records

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| kind | text | `execution`, `agent_tokens`, `webhook` |
| quantity | numeric | |
| unit | text | |
| metadata | jsonb | |
| created_at | timestamptz | |

### workspace_kv

Workspace-scoped key/value storage used by storage nodes.

| Column | Type | Notes |
| --- | --- | --- |
| id | uuid pk | |
| workspace_id | uuid fk | |
| key | text | Unique per workspace |
| value | jsonb | |
| created_at / updated_at | timestamptz | |

### oauth_states

| Column | Type | Notes |
| --- | --- | --- |
| state | text pk | |
| workspace_id | uuid | |
| user_id | uuid | |
| integration_key | text | |
| redirect_uri | text | |
| expires_at | timestamptz | |
| consumed_at | timestamptz null | |

## Migrations

`backend/alembic` owns the revision history. Application boot does not auto-create production tables. Development and tests may use the same migrations.

## Tenant isolation

API data access goes through workspace-scoped queries. Foreign keys prevent a node, credential, or execution from pointing at another workspace's parent without failing application checks. PostgreSQL row-level security enforces the same boundary for authenticated API requests through the `nexus_rls` role.
