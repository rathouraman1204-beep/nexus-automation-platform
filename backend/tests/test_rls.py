import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.rls import bind_workspace

MIGRATION = Path(__file__).resolve().parents[2] / "supabase" / "migrations" / "20261227181000_nexus_schema_rls.sql"


def _plain_url(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


def _rls_url() -> str | None:
    explicit = os.environ.get("NEXUS_RLS_DATABASE_URL")
    if explicit:
        return _plain_url(explicit)
    configured = os.environ.get("NEXUS_TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
    if configured.startswith("postgresql"):
        parsed = urlparse(_plain_url(configured))
        return urlunparse(parsed._replace(path="/nexus_rls_test"))
    return None


def _admin_url(rls_url: str) -> str:
    parsed = urlparse(rls_url)
    return urlunparse(parsed._replace(path="/postgres"))


def _exec(url: str, sql: str) -> None:
    with psycopg.connect(url, autocommit=True) as connection:
        with connection.cursor() as cursor:
            cursor.execute(sql)


@pytest.fixture()
def rls_engine():
    url = _rls_url()
    if not url:
        pytest.skip("RLS tests require PostgreSQL")
    db_name = urlparse(url).path.lstrip("/")
    admin = _admin_url(url)
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(
            "select pg_terminate_backend(pid) from pg_stat_activity where datname = %s and pid <> pg_backend_pid()",
            (db_name,),
        )
        connection.execute(f'drop database if exists "{db_name}"')
        connection.execute(f'create database "{db_name}"')

    setup = """
        create schema auth;
        create table auth.users (
          id uuid primary key,
          email text,
          email_confirmed_at timestamptz,
          raw_user_meta_data jsonb not null default '{}'::jsonb
        );
        create or replace function auth.uid() returns uuid
        language sql stable as $$
          select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid
        $$;
        do $$ begin create role authenticated nologin; exception when duplicate_object then null; end $$;
        do $$ begin create role anon nologin; exception when duplicate_object then null; end $$;
        grant usage on schema public to authenticated, anon;
        grant usage on schema auth to authenticated, anon;
        alter default privileges in schema public grant all on tables to anon, authenticated;
    """
    _exec(url, setup)
    db_user = urlparse(url).username or "postgres"
    _exec(url, f'grant authenticated to "{db_user}"')
    sqlalchemy_url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "DATABASE_URL": sqlalchemy_url},
        check=True,
        capture_output=True,
    )
    _exec(url, MIGRATION.read_text())
    engine = create_engine(sqlalchemy_url)
    yield engine
    engine.dispose()


def _as_user(connection, user_id):
    connection.execute(text("set role authenticated"))
    connection.execute(text("select set_config('request.jwt.claim.sub', :sub, false)"), {"sub": str(user_id)})


def test_rls_blocks_cross_user_workflow_and_credential_reads(rls_engine):
    user_a = uuid4()
    user_b = uuid4()
    with rls_engine.begin() as connection:
        connection.execute(text("reset role"))
        connection.execute(
            text("insert into auth.users (id, email, email_confirmed_at) values (:id, :email, now())"),
            {"id": str(user_a), "email": "a@example.com"},
        )
        connection.execute(
            text("insert into auth.users (id, email, email_confirmed_at) values (:id, :email, now())"),
            {"id": str(user_b), "email": "b@example.com"},
        )
        workspace_a = connection.execute(text("select workspace_id from workspace_memberships where user_id = :id"), {"id": str(user_a)}).scalar()
        workspace_b = connection.execute(text("select workspace_id from workspace_memberships where user_id = :id"), {"id": str(user_b)}).scalar()
        assert workspace_a and workspace_b and workspace_a != workspace_b
        workflow_id = uuid4()
        connection.execute(
            text(
                """
                insert into workflows (id, workspace_id, name, description, status, created_by, created_at, updated_at)
                values (:id, :ws, 'Private A', '', 'draft', :user, now(), now())
                """
            ),
            {"id": str(workflow_id), "ws": str(workspace_a), "user": str(user_a)},
        )
        connection.execute(
            text(
                """
                insert into credentials (id, workspace_id, name, integration_key, auth_type, encrypted_payload, metadata, status, created_by, created_at, updated_at)
                values (gen_random_uuid(), :ws, 'Secret', 'telegram', 'bot_token', :payload, '{}', 'untested', :user, now(), now())
                """
            ),
            {"ws": str(workspace_a), "payload": b"cipher", "user": str(user_a)},
        )

    readable = {
        "workflows": "select name from workflows",
        "credentials": "select encrypted_payload from credentials",
        "workspaces": "select id from workspaces",
        "profiles": "select email from profiles",
    }
    for user in (user_a, user_b):
        for statement in readable.values():
            with rls_engine.connect() as connection:
                _as_user(connection, user)
                with pytest.raises(Exception, match="permission denied"):
                    connection.execute(text(statement))

    # RLS still denies every row if someone grants the tables back later.
    with rls_engine.begin() as connection:
        for table in readable:
            connection.execute(text(f"grant select on {table} to authenticated"))
    for user in (user_a, user_b):
        with rls_engine.connect() as connection:
            _as_user(connection, user)
            for statement in readable.values():
                assert connection.execute(text(statement)).all() == []

    # The API role sees only the selected workspace of a current member.
    for user, workspace, expected in ((user_a, workspace_a, ["Private A"]), (user_b, workspace_b, []), (user_b, workspace_a, [])):
        with Session(rls_engine) as db:
            bind_workspace(db, user, workspace)
            assert db.execute(text("select name from workflows")).scalars().all() == expected


def test_rls_enabled_on_every_user_data_table(rls_engine):
    tables = [
        "profiles",
        "workspaces",
        "workspace_memberships",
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
        "audit_events",
        "usage_records",
        "oauth_states",
        "poll_jobs",
        "event_registrations",
        "event_records",
        "workspace_kv",
    ]
    with rls_engine.connect() as connection:
        connection.execute(text("reset role"))
        for table in tables:
            enabled = connection.execute(
                text("select relrowsecurity from pg_class c join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'public' and c.relname = :name"),
                {"name": table},
            ).scalar()
            assert enabled is True, table


def test_supabase_overlay_provisions_into_the_application_tables(rls_engine):
    from app.rls import ensure_rls

    ensure_rls(rls_engine)
    user_id = uuid4()
    with rls_engine.begin() as connection:
        connection.execute(
            text("insert into auth.users (id, email, raw_user_meta_data) values (:id, 'new@example.com', '{\"display_name\": \"Ada Lovelace\"}')"),
            {"id": str(user_id)},
        )
        assert connection.execute(text("select count(*) from users")).scalar() == 0
        connection.execute(text("update auth.users set email_confirmed_at = now() where id = :id"), {"id": str(user_id)})
        row = connection.execute(text("select id, supabase_user_id, display_name from users")).one()
        assert (row.id, row.supabase_user_id, row.display_name) == (user_id, user_id, "Ada Lovelace")
        assert connection.execute(text("select role from workspace_memberships where user_id = :id"), {"id": str(user_id)}).scalar() == "owner"

    with rls_engine.begin() as connection:
        connection.execute(text("update profiles set display_name = 'Countess' where id = :id"), {"id": str(user_id)})
    with rls_engine.connect() as connection:
        connection.execute(text("reset role"))
        assert connection.execute(text("select display_name from users")).scalar() == "Countess"

    for statement in (
        "select * from users",
        "select * from credentials",
        "select * from webhook_registrations",
        "select * from event_registrations",
        "select * from oauth_states",
        "select * from audit_events",
        "select * from workflows",
        "select * from workspaces",
        "select * from profiles",
        "update profiles set display_name = 'x'",
        "update workspace_memberships set role = 'owner'",
        "update profiles set email = 'x@example.com'",
        "delete from workflows",
    ):
        with rls_engine.connect() as connection:
            _as_user(connection, user_id)
            with pytest.raises(Exception, match="permission denied"):
                connection.execute(text(statement))

    with rls_engine.connect() as connection:
        connection.execute(text("reset role"))
        leaked = connection.execute(text(
            "select count(*) from information_schema.role_column_grants where grantee in ('anon', 'authenticated') and table_schema = 'public'"
        )).scalar()
        assert leaked == 0


def test_supabase_overlay_removes_access_granted_by_its_earlier_version(rls_engine):
    from app.deploy import database_errors

    with rls_engine.begin() as connection:
        connection.execute(text("""
            create function nexus_private.supabase_is_member(target uuid) returns boolean language sql as 'select true';
            create function nexus_private.supabase_user_id() returns uuid language sql as 'select auth.uid()';
            create function nexus_private.apply_supabase_grants() returns void language sql as 'grant select on public.workflows to authenticated';
            grant usage on schema nexus_private to authenticated;
            grant execute on function nexus_private.supabase_is_member(uuid) to authenticated;
            grant select on workflows, workspaces, profiles to authenticated;
            grant update (display_name) on profiles to authenticated;
            create policy supabase_member_select on workflows for select to authenticated using (nexus_private.supabase_is_member(workspace_id));
            create policy supabase_profile_select on profiles for select to authenticated using (true);
            create policy supabase_profile_update on profiles for update to authenticated using (true);
        """))
    errors = database_errors(rls_engine)
    assert {"authenticated can read workflows", "authenticated can write profiles"} <= set(errors)

    _exec(rls_engine.url.set(drivername="postgresql").render_as_string(hide_password=False), MIGRATION.read_text())
    assert database_errors(rls_engine) == []
    with rls_engine.connect() as connection:
        assert connection.execute(text("select count(*) from pg_policies where policyname like 'supabase%'")).scalar() == 0
        assert connection.execute(text("select has_schema_privilege('authenticated', 'nexus_private', 'usage')")).scalar() is False


def test_models_match_the_migrated_schema(rls_engine):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app.db import Base

    with rls_engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
