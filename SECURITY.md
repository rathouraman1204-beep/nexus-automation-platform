# NEXUS security

Security is a release requirement. This document describes the controls implemented in the current foundation and the residual risks.

## Authentication

- Passwords are hashed with Argon2id. Plaintext passwords are never stored or logged.
- Local sessions use signed JWT access tokens with expiry. The signing key comes from `NEXUS_SECRET_KEY`. Local auth is off unless `NEXUS_ALLOW_LOCAL_AUTH=true` is set in a `development`, `local`, or `test` environment.
- Production requires Supabase. Missing or invalid auth configuration stops startup and rejects requests.
- Supabase access tokens are accepted after verifying the JWKS signature, issuer, audience, expiry, subject, and role.
- Authorization uses the verified subject and workspace membership. User-editable metadata is never used for authorization; it only seeds the initial display name.
- Unverified Supabase accounts cannot load workspace APIs.
- Tokens are sent as `Authorization: Bearer` and are not written to application logs.
- Inactive users cannot authenticate.

## Authorization and tenancy

- Every workspace route requires membership.
- Roles: `owner`, `admin`, `editor`, `viewer`.
- Viewers can read. Editors can change workflows and agents. Admins manage credentials and members. Owners manage workspace deletion foundations.
- Resource lookups are scoped by workspace. A valid UUID from another workspace returns not found.
- On PostgreSQL, authenticated requests run as the restricted `nexus_rls` role. Row-level security limits workspace tables to the selected workspace of a current member.
- Supabase browser roles have no access to any NEXUS table. The browser uses Supabase only for sign-in, and all data goes through the API.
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

- Webhook URLs contain an unguessable path token.
- Every webhook request needs a valid HMAC-SHA256 signature of the raw body, in every environment. Missing, malformed, and wrong signatures return 401.
- Publish generates a webhook secret, returns it once, and stores a keyed hash plus a Fernet-encrypted copy. The encrypted copy is used only to verify HMAC-SHA256 against the raw request body. The plaintext secret is not stored, logged, or returned again.
- An editor can rotate the secret. The old one stops working immediately, the new one is returned once, and the rotation is audited.
- Registrations created before signatures were required have no usable secret. They reject every request until the secret is rotated or the workflow is republished.
- Event trigger URLs are not signed. Their unguessable token is the only protection, so treat them as secrets.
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

The earlier restricted Python subprocess is not a secure boundary against hostile Python code. NEXUS no longer uses that subprocess for user code.

User code runs only when the container runtime is verified rootless. A reachable Docker or Podman daemon is not enough. If rootless mode cannot be established, code nodes fail closed.

- Rootless Podman or Docker, verified at runtime
- No network (`--network none`)
- Read-only root filesystem
- Read-only bind of the runner directory
- Temporary `/tmp` with `noexec`, `nosuid`, and `nodev`
- All capabilities dropped
- `no-new-privileges`
- Unprivileged user `65534`
- CPU, memory, and process limits
- Containers are stopped and removed on timeout, cancellation, or excess output
- Output is capped while it streams
- No host credentials, no Docker socket, and no extra mounts
- Default runtime seccomp filter

`GET /api/health` reports the active isolation capabilities. If no container runtime is available, code nodes fail closed. They do not fall back to the host Python process.

AppArmor is reported from the running container. If the container reports `kernel`, `unconfined`, or no profile, NEXUS records AppArmor as not enforced. It does not claim AppArmor protection in that case.

This is stronger isolation than a restricted interpreter. It is still not a dedicated VM or gVisor sandbox. A container shares the host kernel.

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

- Container isolation is weaker than a dedicated VM or gVisor. AppArmor profile enforcement depends on the host.
- Webhook requests without a valid HMAC signature are rejected. Callers must sign the raw body with the secret shown once when it is issued.
- A stolen `NEXUS_ENCRYPTION_KEY` decrypts stored credentials.
- Self-hosted operators control TLS, backups, and host hardening.
- Live third-party behavior depends on provider APIs and granted scopes.

Do not represent this foundation as production-certified. It implements the controls listed above and tests the critical paths.
