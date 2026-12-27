# NEXUS security

Security is a release requirement. This document describes the controls implemented in the current foundation and the residual risks.

## Authentication

- Passwords are hashed with Argon2id. Plaintext passwords are never stored or logged.
- Sessions use signed JWT access tokens with expiry. The signing key comes from `NEXUS_SECRET_KEY`.
- Tokens are sent as `Authorization: Bearer` and are not written to application logs.
- Inactive users cannot authenticate.

## Authorization and tenancy

- Every workspace route requires membership.
- Roles: `owner`, `admin`, `editor`, `viewer`.
- Viewers can read. Editors can change workflows and agents. Admins manage credentials and members. Owners manage workspace deletion foundations.
- Resource lookups are scoped by workspace. A valid UUID from another workspace returns not found.
- Tool execution checks the agent's permission set before the tool runs.

## Credential protection

- Credential payloads are encrypted with Fernet using `NEXUS_ENCRYPTION_KEY` before insert.
- API responses return metadata only: name, integration, status, last test time, and a non-secret account hint.
- Connection tests decrypt in process memory and discard the plaintext after the outbound call.
- Deletion removes the ciphertext and writes an audit event.
- Logs and execution records pass through a redactor that strips authorization headers, tokens, passwords, and known secret fields.

## OAuth

- Authorization starts only for a signed-in member with credential permission.
- `state` is random, stored server-side, bound to user, workspace, and integration, and expired.
- Callbacks reject unknown, expired, or already consumed state.
- Redirect URIs must match the configured public URL.
- Tokens from the provider are written only into encrypted credential storage.

## Webhooks

- Production webhook URLs contain an unguessable path token.
- When a secret is configured, NEXUS verifies an HMAC signature header before enqueueing.
- Unsigned development hooks are rejected in production unless the registration explicitly uses a shared secret.
- Webhook payloads are size-limited.

## SSRF protection

HTTP, REST, and AI-provider calls that accept user-supplied URLs:

- Allow only `http` and `https`
- Resolve DNS and reject loopback, link-local, private, multicast, and metadata addresses
- Reject URLs with credentials in the authority
- Re-check the resolved address after redirects
- Disable redirects to blocked networks
- Apply timeouts and response size limits

The local mock integration server used by tests is reachable only when `NEXUS_ALLOW_MOCK_INTEGRATIONS=true`, which is off in production.

## Execution sandbox

User code never runs with `eval` or `exec` inside the API or worker process. The code node:

- Writes the runner to a temporary directory
- Starts a fresh Python interpreter subprocess
- Passes input on stdin as JSON
- Applies CPU, memory, file-descriptor, process, and file-size rlimits
- Starts a new session and times out the child
- Strips environment variables except `PATH`, `HOME`, and `TMPDIR` inside the temp directory
- Allows a small import list and blocks `socket`, `os`, and other unlisted modules
- Restricts `open()` to read-only access inside the sandbox directory
- Caps source and output size
- When the host allows unprivileged user namespaces, launches the child through `unshare --user --map-root-user --net` so the sandbox has no network

`GET /api/health` reports the active isolation capabilities, including whether the network namespace is available.

This is process and, where possible, network-namespace isolation. It is not a virtual machine, container-per-execution, or gVisor sandbox. Hostile code on a shared host remains a residual risk; production deployments should run workers with additional OS-level restrictions.

## Input validation and rate limiting

- Pydantic models validate API bodies.
- Node parameters are validated against the node schema before save and before run.
- Auth, webhook, and AI endpoints are rate-limited in Redis, with an in-memory fallback for single-process development.
- File and payload sizes are capped.

## Approval policies

Sensitive actions can require a human checkpoint:

- Sending external messages
- Deleting remote files or records
- Changing repositories
- Publishing AI-generated workflows

Approval requests store a redacted preview. Execution waits durably until approve, reject, cancel, or timeout.

AI-generated workflows are saved as drafts. Activation is a separate authorized action.

## Audit

Audit events cover registration, login failure bursts, credential create/test/delete, OAuth connect, workflow publish, approval decisions, and membership changes. Audit rows never include secret values.

## Secret handling in the repository

- `.env` is gitignored.
- `.env.example` contains placeholders only.
- CI generates ephemeral keys and does not use production credentials.
- Documentation examples use fake tokens.

## Least privilege

Connectors request the minimum OAuth scopes needed for the implemented actions. Workspace API tokens, when added, will be scoped; the current foundation uses user sessions.

## Residual risks

- Sandbox isolation is process-level, plus a network namespace when the host allows it. It is weaker than a dedicated VM or gVisor.
- A stolen `NEXUS_ENCRYPTION_KEY` decrypts stored credentials.
- Self-hosted operators control TLS, backups, and host hardening.
- Live third-party behavior depends on provider APIs and granted scopes.

Do not represent this foundation as production-certified. It implements the controls listed above and tests the critical paths.
