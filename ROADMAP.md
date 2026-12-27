# NEXUS roadmap

This roadmap separates the current foundation from later product work. Status is based on what the repository actually implements.

## Foundation — current delivery target

- [x] Architecture, schema, security, and development docs
- [ ] Authenticated workspaces and role foundations
- [ ] Workflow Studio with real persistence
- [ ] Execution engine with durable history
- [ ] Node catalog across the required categories
- [ ] Initial connectors with encrypted credentials
- [ ] Agent runtime and Agent Studio
- [ ] Multi-agent team foundations
- [ ] Natural-language draft workflow generation
- [ ] Execution Center, approvals, webhooks, schedules
- [ ] Automated tests and CI
- [ ] Docker Compose self-host path

Checkboxes above are updated as implementation lands. Documentation existing first does not mean the runtime is finished.

## Next

- Stronger worker isolation with container-per-execution
- Binary data and file storage for Drive and Gmail attachments
- Polling triggers with durable cursors
- Workflow version diff and rollback UI
- Personal API tokens with scopes
- Email invitation flow for team members
- Per-workspace usage quotas
- WebSocket execution streaming
- Additional connectors based on user demand
- Expression language for node parameters, sandboxed and documented

## Later

- Horizontal multi-main API with leader election for pollers
- Postgres row-level security as a second isolation layer
- External secret managers
- Marketplace packaging for community nodes
- Billing and plan limits for a hosted SaaS
- SOC2-oriented control evidence
- Mobile companion for approvals

## Explicit non-goals for the foundation

- Pixel-level imitation of another vendor's editor
- Claiming live vendor connectivity without credentials and a successful auth test
- Running untrusted code inside the API process
