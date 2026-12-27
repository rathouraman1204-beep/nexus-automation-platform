-- NEXUS Supabase schema. Apply with the SQL editor or `psql` using a privileged
-- database role. Do not apply this from the browser. The publishable key cannot
-- create tables or policies.
--
-- Identity: auth.users.id is the only subject used by RLS (auth.uid()).
-- user_metadata is never consulted for authorization.
-- Credential ciphertext, webhook secrets, and OAuth state stay off the client.

create extension if not exists pgcrypto;

create table if not exists public.profiles (
  id uuid primary key references auth.users (id) on delete cascade,
  email text not null unique,
  display_name text not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.workspaces (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  slug text not null unique,
  settings jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.workspace_memberships (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  user_id uuid not null references public.profiles (id) on delete cascade,
  role text not null check (role in ('owner', 'admin', 'editor', 'viewer')),
  created_at timestamptz not null default now(),
  unique (workspace_id, user_id)
);

create index if not exists ix_workspace_memberships_workspace_id on public.workspace_memberships (workspace_id);
create index if not exists ix_workspace_memberships_user_id on public.workspace_memberships (user_id);

create table if not exists public.workflows (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  name text not null,
  description text not null default '',
  status text not null default 'draft',
  draft_version_id uuid,
  published_version_id uuid,
  created_by uuid not null references public.profiles (id),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists ix_workflows_workspace_id on public.workflows (workspace_id);

create table if not exists public.workflow_versions (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  workflow_id uuid not null references public.workflows (id) on delete cascade,
  version_number integer not null,
  schema_version integer not null default 1,
  definition jsonb not null,
  created_by uuid not null references public.profiles (id),
  created_at timestamptz not null default now(),
  unique (workflow_id, version_number)
);
create index if not exists ix_workflow_versions_workspace_id on public.workflow_versions (workspace_id);

create table if not exists public.workflow_nodes (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  workflow_version_id uuid not null references public.workflow_versions (id) on delete cascade,
  node_key text not null,
  type text not null,
  name text not null,
  parameters jsonb not null default '{}'::jsonb,
  position jsonb not null default '{}'::jsonb,
  credential_id uuid,
  unique (workflow_version_id, node_key)
);
create index if not exists ix_workflow_nodes_workspace_id on public.workflow_nodes (workspace_id);

create table if not exists public.workflow_connections (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  workflow_version_id uuid not null references public.workflow_versions (id) on delete cascade,
  connection_key text not null,
  source_node_key text not null,
  source_handle text not null default 'main',
  target_node_key text not null,
  target_handle text not null default 'main'
);
create index if not exists ix_workflow_connections_workspace_id on public.workflow_connections (workspace_id);

create table if not exists public.credentials (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  name text not null,
  integration_key text not null,
  auth_type text not null,
  encrypted_payload bytea not null,
  metadata jsonb not null default '{}'::jsonb,
  status text not null default 'untested',
  last_tested_at timestamptz,
  created_by uuid not null references public.profiles (id),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists ix_credentials_workspace_id on public.credentials (workspace_id);

create table if not exists public.agents (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  name text not null,
  description text not null default '',
  instructions text not null default '',
  provider text not null default 'grok',
  model text not null default 'grok-2-latest',
  model_config jsonb not null default '{}'::jsonb,
  memory_config jsonb not null default '{}'::jsonb,
  max_iterations integer not null default 8,
  timeout_seconds integer not null default 120,
  permissions jsonb not null default '{}'::jsonb,
  status text not null default 'active',
  created_by uuid not null references public.profiles (id),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists ix_agents_workspace_id on public.agents (workspace_id);

create table if not exists public.agent_tools (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  agent_id uuid not null references public.agents (id) on delete cascade,
  tool_key text not null,
  config jsonb not null default '{}'::jsonb,
  credential_id uuid,
  requires_approval boolean not null default false
);
create index if not exists ix_agent_tools_workspace_id on public.agent_tools (workspace_id);

create table if not exists public.agent_memories (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  agent_id uuid not null references public.agents (id) on delete cascade,
  kind text not null default 'fact',
  content text not null,
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);
create index if not exists ix_agent_memories_workspace_id on public.agent_memories (workspace_id);

create table if not exists public.agent_conversations (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  agent_id uuid not null references public.agents (id) on delete cascade,
  title text not null default 'Conversation',
  created_by uuid not null references public.profiles (id),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists ix_agent_conversations_workspace_id on public.agent_conversations (workspace_id);

create table if not exists public.agent_messages (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  conversation_id uuid not null references public.agent_conversations (id) on delete cascade,
  role text not null,
  content text not null default '',
  tool_calls jsonb,
  token_usage jsonb,
  created_at timestamptz not null default now()
);
create index if not exists ix_agent_messages_workspace_id on public.agent_messages (workspace_id);

create table if not exists public.agent_teams (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  name text not null,
  description text not null default '',
  members jsonb not null default '{}'::jsonb,
  max_delegation_depth integer not null default 3,
  max_hops integer not null default 8,
  status text not null default 'active',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists ix_agent_teams_workspace_id on public.agent_teams (workspace_id);

create table if not exists public.agent_executions (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  agent_id uuid references public.agents (id),
  team_id uuid references public.agent_teams (id),
  conversation_id uuid,
  status text not null default 'queued',
  input jsonb not null default '{}'::jsonb,
  output jsonb,
  error text,
  iteration_count integer not null default 0,
  token_usage jsonb not null default '{}'::jsonb,
  cancel_requested boolean not null default false,
  started_at timestamptz,
  finished_at timestamptz,
  created_at timestamptz not null default now()
);
create index if not exists ix_agent_executions_workspace_id on public.agent_executions (workspace_id);

create table if not exists public.workflow_executions (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  workflow_id uuid not null references public.workflows (id) on delete cascade,
  workflow_version_id uuid not null references public.workflow_versions (id),
  trigger_type text not null,
  status text not null default 'queued',
  input jsonb not null default '{}'::jsonb,
  output jsonb,
  error text,
  cancel_requested boolean not null default false,
  started_at timestamptz,
  finished_at timestamptz,
  created_at timestamptz not null default now()
);
create index if not exists ix_workflow_executions_workspace_id on public.workflow_executions (workspace_id);
create index if not exists ix_workflow_executions_status on public.workflow_executions (status);

create table if not exists public.execution_node_runs (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  execution_id uuid not null references public.workflow_executions (id) on delete cascade,
  node_key text not null,
  node_type text not null,
  status text not null default 'pending',
  attempt integer not null default 1,
  input jsonb,
  output jsonb,
  error text,
  started_at timestamptz,
  finished_at timestamptz
);
create index if not exists ix_execution_node_runs_workspace_id on public.execution_node_runs (workspace_id);

create table if not exists public.execution_logs (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  execution_id uuid not null references public.workflow_executions (id) on delete cascade,
  node_key text,
  level text not null default 'info',
  message text not null,
  data jsonb,
  created_at timestamptz not null default now()
);
create index if not exists ix_execution_logs_workspace_id on public.execution_logs (workspace_id);

create table if not exists public.webhook_registrations (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  workflow_id uuid not null references public.workflows (id) on delete cascade,
  path_token text not null unique,
  secret_hash text not null,
  encrypted_secret bytea,
  secret_hint text not null default '',
  is_active boolean not null default true,
  created_at timestamptz not null default now()
);
create index if not exists ix_webhook_registrations_workspace_id on public.webhook_registrations (workspace_id);

create table if not exists public.scheduled_jobs (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  workflow_id uuid not null references public.workflows (id) on delete cascade,
  cron text not null,
  timezone text not null default 'UTC',
  next_run_at timestamptz not null,
  last_run_at timestamptz,
  is_active boolean not null default true
);
create index if not exists ix_scheduled_jobs_workspace_id on public.scheduled_jobs (workspace_id);

create table if not exists public.approval_requests (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  execution_id uuid references public.workflow_executions (id),
  agent_execution_id uuid,
  node_key text,
  action text not null,
  payload jsonb not null default '{}'::jsonb,
  status text not null default 'pending',
  decided_by uuid,
  decided_at timestamptz,
  created_at timestamptz not null default now()
);
create index if not exists ix_approval_requests_workspace_id on public.approval_requests (workspace_id);

create table if not exists public.audit_events (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid,
  actor_user_id uuid,
  action text not null,
  resource_type text not null,
  resource_id text not null default '',
  ip text,
  data jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);
create index if not exists ix_audit_events_workspace_id on public.audit_events (workspace_id);

create table if not exists public.usage_records (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  kind text not null,
  quantity numeric(18, 4) not null default 1,
  unit text not null default 'count',
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);
create index if not exists ix_usage_records_workspace_id on public.usage_records (workspace_id);

create table if not exists public.oauth_states (
  state text primary key,
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  user_id uuid not null references public.profiles (id) on delete cascade,
  integration_key text not null,
  redirect_uri text not null,
  expires_at timestamptz not null,
  consumed_at timestamptz
);

create table if not exists public.poll_jobs (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  workflow_id uuid not null references public.workflows (id) on delete cascade,
  node_key text not null,
  url text not null,
  interval_seconds integer not null default 60,
  items_path text not null default 'items',
  id_field text not null default 'id',
  cursor jsonb not null default '{}'::jsonb,
  next_poll_at timestamptz not null,
  last_poll_at timestamptz,
  last_error text,
  is_active boolean not null default true
);
create index if not exists ix_poll_jobs_workspace_id on public.poll_jobs (workspace_id);

create table if not exists public.event_registrations (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  workflow_id uuid not null references public.workflows (id) on delete cascade,
  path_token text not null unique,
  is_active boolean not null default true,
  created_at timestamptz not null default now()
);
create index if not exists ix_event_registrations_workspace_id on public.event_registrations (workspace_id);

create table if not exists public.event_records (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  registration_id uuid not null references public.event_registrations (id) on delete cascade,
  workflow_id uuid not null references public.workflows (id) on delete cascade,
  execution_id uuid,
  payload jsonb not null default '{}'::jsonb,
  idempotency_key text,
  status text not null default 'received',
  created_at timestamptz not null default now(),
  unique (registration_id, idempotency_key)
);
create index if not exists ix_event_records_workspace_id on public.event_records (workspace_id);

create table if not exists public.workspace_kv (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  key text not null,
  value jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (workspace_id, key)
);
create index if not exists ix_workspace_kv_workspace_id on public.workspace_kv (workspace_id);

create or replace function public.is_workspace_member(ws uuid)
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select exists (
    select 1
    from public.workspace_memberships m
    where m.workspace_id = ws
      and m.user_id = auth.uid()
  );
$$;

create or replace function public.workspace_role(ws uuid)
returns text
language sql
stable
security definer
set search_path = public
as $$
  select m.role
  from public.workspace_memberships m
  where m.workspace_id = ws
    and m.user_id = auth.uid()
  limit 1;
$$;

create or replace function public.handle_new_auth_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
declare
  workspace_id uuid;
  workspace_slug text;
  display text;
begin
  display := coalesce(nullif(split_part(new.email, '@', 1), ''), 'NEXUS user');
  insert into public.profiles (id, email, display_name)
  values (new.id, lower(new.email), display)
  on conflict (id) do update
    set email = excluded.email,
        updated_at = now();

  if new.email_confirmed_at is null then
    return new;
  end if;

  if exists (select 1 from public.workspace_memberships where user_id = new.id) then
    return new;
  end if;

  workspace_slug := regexp_replace(lower(display), '[^a-z0-9]+', '-', 'g') || '-' || substr(replace(new.id::text, '-', ''), 1, 6);
  insert into public.workspaces (name, slug, settings)
  values (display || '''s workspace', workspace_slug, '{}'::jsonb)
  returning id into workspace_id;

  insert into public.workspace_memberships (workspace_id, user_id, role)
  values (workspace_id, new.id, 'owner');

  return new;
end;
$$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute procedure public.handle_new_auth_user();

drop trigger if exists on_auth_user_confirmed on auth.users;
create trigger on_auth_user_confirmed
  after update of email_confirmed_at on auth.users
  for each row
  when (old.email_confirmed_at is null and new.email_confirmed_at is not null)
  execute procedure public.handle_new_auth_user();

revoke all on function public.is_workspace_member(uuid) from public;
revoke all on function public.workspace_role(uuid) from public;
grant execute on function public.is_workspace_member(uuid) to authenticated;
grant execute on function public.workspace_role(uuid) to authenticated;

alter table public.profiles enable row level security;
alter table public.workspaces enable row level security;
alter table public.workspace_memberships enable row level security;
alter table public.workflows enable row level security;
alter table public.workflow_versions enable row level security;
alter table public.workflow_nodes enable row level security;
alter table public.workflow_connections enable row level security;
alter table public.credentials enable row level security;
alter table public.agents enable row level security;
alter table public.agent_tools enable row level security;
alter table public.agent_memories enable row level security;
alter table public.agent_conversations enable row level security;
alter table public.agent_messages enable row level security;
alter table public.agent_teams enable row level security;
alter table public.agent_executions enable row level security;
alter table public.workflow_executions enable row level security;
alter table public.execution_node_runs enable row level security;
alter table public.execution_logs enable row level security;
alter table public.webhook_registrations enable row level security;
alter table public.scheduled_jobs enable row level security;
alter table public.approval_requests enable row level security;
alter table public.audit_events enable row level security;
alter table public.usage_records enable row level security;
alter table public.oauth_states enable row level security;
alter table public.poll_jobs enable row level security;
alter table public.event_registrations enable row level security;
alter table public.event_records enable row level security;
alter table public.workspace_kv enable row level security;

create policy profiles_select_own on public.profiles
  for select to authenticated
  using (id = auth.uid());
create policy profiles_update_own on public.profiles
  for update to authenticated
  using (id = auth.uid())
  with check (id = auth.uid());

create policy workspaces_select_member on public.workspaces
  for select to authenticated
  using (public.is_workspace_member(id));
create policy workspaces_update_admin on public.workspaces
  for update to authenticated
  using (public.workspace_role(id) in ('owner', 'admin'))
  with check (public.workspace_role(id) in ('owner', 'admin'));

create policy memberships_select_member on public.workspace_memberships
  for select to authenticated
  using (public.is_workspace_member(workspace_id));
create policy memberships_write_admin on public.workspace_memberships
  for all to authenticated
  using (public.workspace_role(workspace_id) in ('owner', 'admin'))
  with check (public.workspace_role(workspace_id) in ('owner', 'admin'));

create policy workflows_select_member on public.workflows
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy workflows_write_editor on public.workflows
  for all to authenticated
  using (public.workspace_role(workspace_id) in ('owner', 'admin', 'editor'))
  with check (public.workspace_role(workspace_id) in ('owner', 'admin', 'editor'));

create policy workflow_versions_select_member on public.workflow_versions
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy workflow_versions_write_editor on public.workflow_versions
  for all to authenticated
  using (public.workspace_role(workspace_id) in ('owner', 'admin', 'editor'))
  with check (public.workspace_role(workspace_id) in ('owner', 'admin', 'editor'));

create policy workflow_nodes_select_member on public.workflow_nodes
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy workflow_nodes_write_editor on public.workflow_nodes
  for all to authenticated
  using (public.workspace_role(workspace_id) in ('owner', 'admin', 'editor'))
  with check (public.workspace_role(workspace_id) in ('owner', 'admin', 'editor'));

create policy workflow_connections_select_member on public.workflow_connections
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy workflow_connections_write_editor on public.workflow_connections
  for all to authenticated
  using (public.workspace_role(workspace_id) in ('owner', 'admin', 'editor'))
  with check (public.workspace_role(workspace_id) in ('owner', 'admin', 'editor'));

-- Credentials: authenticated clients cannot read ciphertext or write secrets.
-- No SELECT/INSERT/UPDATE/DELETE policies are granted to anon or authenticated.

create policy agents_select_member on public.agents
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy agents_write_editor on public.agents
  for all to authenticated
  using (public.workspace_role(workspace_id) in ('owner', 'admin', 'editor'))
  with check (public.workspace_role(workspace_id) in ('owner', 'admin', 'editor'));

create policy agent_tools_select_member on public.agent_tools
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy agent_tools_write_editor on public.agent_tools
  for all to authenticated
  using (public.workspace_role(workspace_id) in ('owner', 'admin', 'editor'))
  with check (public.workspace_role(workspace_id) in ('owner', 'admin', 'editor'));

create policy agent_memories_select_member on public.agent_memories
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy agent_conversations_select_member on public.agent_conversations
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy agent_messages_select_member on public.agent_messages
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy agent_teams_select_member on public.agent_teams
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy agent_executions_select_member on public.agent_executions
  for select to authenticated using (public.is_workspace_member(workspace_id));

create policy workflow_executions_select_member on public.workflow_executions
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy execution_node_runs_select_member on public.execution_node_runs
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy execution_logs_select_member on public.execution_logs
  for select to authenticated using (public.is_workspace_member(workspace_id));

-- Webhook secrets are not client-readable. Members may see registration metadata
-- only through the FastAPI vault. No authenticated policies.

create policy scheduled_jobs_select_member on public.scheduled_jobs
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy approval_requests_select_member on public.approval_requests
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy audit_events_select_member on public.audit_events
  for select to authenticated using (workspace_id is not null and public.is_workspace_member(workspace_id));
create policy usage_records_select_member on public.usage_records
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy poll_jobs_select_member on public.poll_jobs
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy event_registrations_select_member on public.event_registrations
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy event_records_select_member on public.event_records
  for select to authenticated using (public.is_workspace_member(workspace_id));
create policy workspace_kv_select_member on public.workspace_kv
  for select to authenticated using (public.is_workspace_member(workspace_id));

revoke all on public.credentials from anon, authenticated;
revoke all on public.webhook_registrations from anon, authenticated;
revoke all on public.oauth_states from anon, authenticated;

grant select, update on public.profiles to authenticated;
grant select, update on public.workspaces to authenticated;
grant select, insert, update, delete on public.workspace_memberships to authenticated;
grant select, insert, update, delete on public.workflows to authenticated;
grant select, insert, update, delete on public.workflow_versions to authenticated;
grant select, insert, update, delete on public.workflow_nodes to authenticated;
grant select, insert, update, delete on public.workflow_connections to authenticated;
grant select, insert, update, delete on public.agents to authenticated;
grant select on public.agent_tools to authenticated;
grant select on public.agent_memories to authenticated;
grant select on public.agent_conversations to authenticated;
grant select on public.agent_messages to authenticated;
grant select on public.agent_teams to authenticated;
grant select on public.agent_executions to authenticated;
grant select on public.workflow_executions to authenticated;
grant select on public.execution_node_runs to authenticated;
grant select on public.execution_logs to authenticated;
grant select on public.scheduled_jobs to authenticated;
grant select on public.approval_requests to authenticated;
grant select on public.audit_events to authenticated;
grant select on public.usage_records to authenticated;
grant select on public.poll_jobs to authenticated;
grant select on public.event_registrations to authenticated;
grant select on public.event_records to authenticated;
grant select on public.workspace_kv to authenticated;
