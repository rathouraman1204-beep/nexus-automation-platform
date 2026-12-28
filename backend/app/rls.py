"""PostgreSQL row-level security for the NEXUS application tables.

FastAPI connects with the schema owner role. Authenticated requests then switch
to the restricted ``nexus_rls`` role for every transaction, so the policies
below apply to the same rows the API reads and writes.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import event, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

RLS_ROLE = "nexus_rls"
_CONTEXT_KEY = "nexus_rls"

WORKSPACE_TABLES = (
    "workflows",
    "workflow_versions",
    "workflow_nodes",
    "workflow_connections",
    "credentials",
    "agents",
    "agent_tools",
    "agent_memories",
    "agent_conversations",
    "agent_messages",
    "agent_teams",
    "agent_executions",
    "workflow_executions",
    "execution_node_runs",
    "execution_logs",
    "webhook_registrations",
    "scheduled_jobs",
    "approval_requests",
    "usage_records",
    "oauth_states",
    "poll_jobs",
    "event_registrations",
    "event_records",
    "workspace_kv",
)

IDENTITY_TABLES = ("users", "profiles", "workspaces", "workspace_memberships", "audit_events")
CATALOG_TABLES = ("integrations",)
ALL_TABLES = IDENTITY_TABLES + WORKSPACE_TABLES + CATALOG_TABLES


def _policy(table: str, name: str, command: str, using: str | None = None, check: str | None = None) -> str:
    parts = [f"DROP POLICY IF EXISTS {name} ON public.{table};", f"CREATE POLICY {name} ON public.{table} FOR {command} TO {RLS_ROLE}"]
    if using:
        parts.append(f"USING ({using})")
    if check:
        parts.append(f"WITH CHECK ({check})")
    return "\n".join(parts) + ";"


def rls_statements() -> str:
    me = "nexus_private.current_user_id()"
    ws = "nexus_private.current_workspace_id()"
    statements = [
        f"""
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{RLS_ROLE}') THEN
    CREATE ROLE {RLS_ROLE} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{RLS_ROLE}' AND (rolsuper OR rolbypassrls OR rolcanlogin)) THEN
    RAISE EXCEPTION '{RLS_ROLE} must be a NOLOGIN role without SUPERUSER or BYPASSRLS';
  END IF;
  IF current_setting('server_version_num')::int >= 160000 THEN
    IF NOT pg_has_role(current_user, '{RLS_ROLE}', 'SET') THEN
      EXECUTE format('GRANT {RLS_ROLE} TO %I WITH INHERIT FALSE, SET TRUE', current_user);
    END IF;
  ELSIF NOT pg_has_role(current_user, '{RLS_ROLE}', 'MEMBER') THEN
    EXECUTE format('GRANT {RLS_ROLE} TO %I', current_user);
  END IF;
END $$;

CREATE SCHEMA IF NOT EXISTS nexus_private;
REVOKE ALL ON SCHEMA nexus_private FROM PUBLIC;
GRANT USAGE ON SCHEMA nexus_private TO {RLS_ROLE};
GRANT USAGE ON SCHEMA public TO {RLS_ROLE};

CREATE OR REPLACE FUNCTION nexus_private.current_user_id() RETURNS uuid
LANGUAGE sql STABLE SET search_path = '' AS $$
  SELECT nullif(current_setting('nexus.user_id', true), '')::uuid
$$;

CREATE OR REPLACE FUNCTION nexus_private.current_workspace_id() RETURNS uuid
LANGUAGE sql STABLE SET search_path = '' AS $$
  SELECT nullif(current_setting('nexus.workspace_id', true), '')::uuid
$$;

CREATE OR REPLACE FUNCTION nexus_private.is_system() RETURNS boolean
LANGUAGE sql STABLE SET search_path = '' AS $$
  SELECT coalesce(current_setting('nexus.scope', true), '') = 'system'
$$;

CREATE OR REPLACE FUNCTION nexus_private.member_role(target uuid) RETURNS text
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  found_role text;
BEGIN
  SELECT m.role INTO found_role
  FROM public.workspace_memberships m
  JOIN public.users u ON u.id = m.user_id
  WHERE m.workspace_id = target
    AND m.user_id = nexus_private.current_user_id()
    AND u.is_active;
  RETURN found_role;
END $$;

CREATE OR REPLACE FUNCTION nexus_private.can_access(target uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = '' AS $$
  SELECT target IS NOT NULL
    AND target = nexus_private.current_workspace_id()
    AND (nexus_private.is_system() OR nexus_private.member_role(target) IS NOT NULL)
$$;

CREATE OR REPLACE FUNCTION nexus_private.shares_workspace(other uuid) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $$
BEGIN
  IF NOT nexus_private.can_access(nexus_private.current_workspace_id()) THEN
    RETURN false;
  END IF;
  RETURN EXISTS (
    SELECT 1 FROM public.workspace_memberships m
    WHERE m.workspace_id = nexus_private.current_workspace_id() AND m.user_id = other
  );
END $$;

CREATE OR REPLACE FUNCTION nexus_private.find_user_by_email(lookup text) RETURNS uuid
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  found_id uuid;
BEGIN
  IF coalesce(nexus_private.member_role(nexus_private.current_workspace_id()), '') NOT IN ('owner', 'admin') THEN
    RETURN NULL;
  END IF;
  SELECT u.id INTO found_id FROM public.users u WHERE u.email = lower(lookup) AND u.is_active;
  RETURN found_id;
END $$;

CREATE OR REPLACE FUNCTION nexus_private.sync_profile() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
BEGIN
  INSERT INTO public.profiles (id, email, display_name, created_at, updated_at)
  VALUES (NEW.id, NEW.email, NEW.display_name, NEW.created_at, NEW.updated_at)
  ON CONFLICT (id) DO UPDATE
    SET email = EXCLUDED.email, display_name = EXCLUDED.display_name, updated_at = EXCLUDED.updated_at
    WHERE public.profiles.email IS DISTINCT FROM EXCLUDED.email
       OR public.profiles.display_name IS DISTINCT FROM EXCLUDED.display_name;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION nexus_private.sync_user_display_name() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
BEGIN
  IF pg_trigger_depth() > 1 THEN
    RETURN NEW;
  END IF;
  UPDATE public.users SET display_name = NEW.display_name, updated_at = now()
  WHERE id = NEW.id AND display_name IS DISTINCT FROM NEW.display_name;
  RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS nexus_sync_profile ON public.users;
CREATE TRIGGER nexus_sync_profile AFTER INSERT OR UPDATE OF email, display_name ON public.users
  FOR EACH ROW EXECUTE FUNCTION nexus_private.sync_profile();
DROP TRIGGER IF EXISTS nexus_sync_user_display_name ON public.profiles;
CREATE TRIGGER nexus_sync_user_display_name AFTER UPDATE OF display_name ON public.profiles
  FOR EACH ROW EXECUTE FUNCTION nexus_private.sync_user_display_name();

INSERT INTO public.profiles (id, email, display_name, created_at, updated_at)
SELECT u.id, u.email, u.display_name, u.created_at, u.updated_at FROM public.users u
ON CONFLICT (id) DO NOTHING;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA nexus_private FROM PUBLIC;
GRANT EXECUTE ON FUNCTION nexus_private.current_user_id(), nexus_private.current_workspace_id(),
  nexus_private.is_system(), nexus_private.member_role(uuid), nexus_private.can_access(uuid),
  nexus_private.shares_workspace(uuid), nexus_private.find_user_by_email(text) TO {RLS_ROLE};
"""
    ]

    for table in ALL_TABLES:
        statements.append(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;")
        statements.append(f"REVOKE ALL ON public.{table} FROM {RLS_ROLE};")

    for table in WORKSPACE_TABLES:
        statements.append(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO {RLS_ROLE};")
        statements.append(
            _policy(table, "nexus_workspace_scope", "ALL", "nexus_private.can_access(workspace_id)", "nexus_private.can_access(workspace_id)")
        )

    statements += [
        f"GRANT SELECT ON public.users TO {RLS_ROLE};",
        f"GRANT UPDATE (display_name, updated_at) ON public.users TO {RLS_ROLE};",
        _policy("users", "nexus_users_select", "SELECT", f"id = {me} OR nexus_private.shares_workspace(id)"),
        _policy("users", "nexus_users_update", "UPDATE", f"id = {me}", f"id = {me}"),
        f"GRANT SELECT ON public.profiles TO {RLS_ROLE};",
        _policy("profiles", "nexus_profiles_select", "SELECT", f"id = {me} OR nexus_private.shares_workspace(id)"),
        f"GRANT SELECT ON public.workspaces TO {RLS_ROLE};",
        f"GRANT UPDATE (name, settings, updated_at) ON public.workspaces TO {RLS_ROLE};",
        _policy(
            "workspaces",
            "nexus_workspaces_select",
            "SELECT",
            "nexus_private.member_role(id) IS NOT NULL OR nexus_private.can_access(id)",
        ),
        _policy(
            "workspaces",
            "nexus_workspaces_update",
            "UPDATE",
            f"id = {ws} AND nexus_private.member_role(id) IN ('owner', 'admin')",
            f"id = {ws} AND nexus_private.member_role(id) IN ('owner', 'admin')",
        ),
        f"GRANT SELECT, INSERT ON public.workspace_memberships TO {RLS_ROLE};",
        f"GRANT UPDATE (role) ON public.workspace_memberships TO {RLS_ROLE};",
        _policy(
            "workspace_memberships",
            "nexus_memberships_select",
            "SELECT",
            f"user_id = {me} OR nexus_private.can_access(workspace_id)",
        ),
        _policy(
            "workspace_memberships",
            "nexus_memberships_insert",
            "INSERT",
            check=f"workspace_id = {ws} AND nexus_private.member_role(workspace_id) IN ('owner', 'admin') AND role IN ('admin', 'editor', 'viewer')",
        ),
        _policy(
            "workspace_memberships",
            "nexus_memberships_update",
            "UPDATE",
            f"workspace_id = {ws} AND nexus_private.member_role(workspace_id) IN ('owner', 'admin') AND role <> 'owner'",
            f"workspace_id = {ws} AND nexus_private.member_role(workspace_id) IN ('owner', 'admin') AND role IN ('admin', 'editor', 'viewer')",
        ),
        f"GRANT SELECT, INSERT ON public.audit_events TO {RLS_ROLE};",
        _policy(
            "audit_events",
            "nexus_audit_select",
            "SELECT",
            f"nexus_private.can_access(workspace_id) OR (workspace_id IS NULL AND actor_user_id = {me})",
        ),
        _policy(
            "audit_events",
            "nexus_audit_insert",
            "INSERT",
            check=f"nexus_private.can_access(workspace_id) OR (workspace_id IS NULL AND actor_user_id = {me})",
        ),
        f"GRANT SELECT ON public.integrations TO {RLS_ROLE};",
        _policy("integrations", "nexus_integrations_select", "SELECT", "true"),
    ]

    tables = ", ".join(f"public.{table}" for table in ALL_TABLES)
    statements.append(
        f"""
DO $$
DECLARE
  client_role text;
BEGIN
  FOREACH client_role IN ARRAY ARRAY['anon', 'authenticated'] LOOP
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = client_role) THEN
      EXECUTE format('REVOKE ALL ON {tables} FROM %I', client_role);
      EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM %I', client_role);
      EXECUTE format('REVOKE ALL ON SCHEMA nexus_private FROM %I', client_role);
      EXECUTE format('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA nexus_private FROM %I', client_role);
      IF to_regclass('public.alembic_version') IS NOT NULL THEN
        EXECUTE format('REVOKE ALL ON public.alembic_version FROM %I', client_role);
      END IF;
    END IF;
  END LOOP;
  IF to_regclass('public.alembic_version') IS NOT NULL THEN
    ALTER TABLE public.alembic_version ENABLE ROW LEVEL SECURITY;
  END IF;
  IF to_regprocedure('nexus_private.apply_supabase_grants()') IS NOT NULL THEN
    EXECUTE 'SELECT nexus_private.apply_supabase_grants()';
  END IF;
END $$;
"""
    )
    return "\n".join(statements)


def install_rls(connection: Connection) -> None:
    if connection.dialect.name != "postgresql":
        return
    raw = connection.connection.dbapi_connection
    with raw.cursor() as cursor:
        cursor.execute(rls_statements())


def ensure_rls(engine: Engine) -> None:
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(724001)"))
        install_rls(connection)


def remove_rls(connection: Connection) -> None:
    if connection.dialect.name != "postgresql":
        return
    raw = connection.connection.dbapi_connection
    with raw.cursor() as cursor:
        cursor.execute("DROP SCHEMA IF EXISTS nexus_private CASCADE")
        for table in ALL_TABLES:
            cursor.execute(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
            cursor.execute(f"REVOKE ALL ON public.{table} FROM {RLS_ROLE}")


@dataclass(frozen=True)
class RlsContext:
    user_id: UUID | None
    workspace_id: UUID | None
    system: bool = False


def _apply(connection: Connection, context: RlsContext) -> None:
    connection.exec_driver_sql(
        "SELECT set_config('nexus.user_id', %s, true), set_config('nexus.workspace_id', %s, true), "
        "set_config('nexus.scope', %s, true), set_config('role', %s, true)",
        (
            str(context.user_id) if context.user_id else "",
            str(context.workspace_id) if context.workspace_id else "",
            "system" if context.system else "user",
            RLS_ROLE,
        ),
    )


@event.listens_for(Session, "after_begin")
def _apply_on_begin(session: Session, transaction, connection: Connection) -> None:
    context = session.info.get(_CONTEXT_KEY)
    if context is None or transaction.nested or connection.dialect.name != "postgresql":
        return
    _apply(connection, context)


def bind_context(db: Session, context: RlsContext) -> None:
    if db.get_bind().dialect.name != "postgresql":
        return
    db.flush()
    db.info[_CONTEXT_KEY] = context
    _apply(db.connection(), context)


def bind_user(db: Session, user_id: UUID) -> None:
    bind_context(db, RlsContext(user_id=user_id, workspace_id=None))


def bind_workspace(db: Session, user_id: UUID, workspace_id: UUID) -> None:
    bind_context(db, RlsContext(user_id=user_id, workspace_id=workspace_id))


def bind_system_workspace(db: Session, workspace_id: UUID) -> None:
    bind_context(db, RlsContext(user_id=None, workspace_id=workspace_id, system=True))


def current_context(db: Session) -> RlsContext | None:
    return db.info.get(_CONTEXT_KEY)
