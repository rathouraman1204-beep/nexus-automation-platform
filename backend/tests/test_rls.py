import os
from pathlib import Path
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import create_engine, text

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
        connection.pgconn.exec_(sql.encode())


@pytest.fixture()
def rls_engine():
    url = _rls_url()
    if not url:
        pytest.skip("RLS tests require PostgreSQL")
    db_name = urlparse(url).path.lstrip("/")
    admin = _admin_url(url)
    try:
        with psycopg.connect(admin, autocommit=True) as connection:
            connection.execute(
                "select pg_terminate_backend(pid) from pg_stat_activity where datname = %s and pid <> pg_backend_pid()",
                (db_name,),
            )
            connection.execute(f'drop database if exists "{db_name}"')
            connection.execute(f'create database "{db_name}"')
    except Exception:
        pytest.skip("RLS tests need permission to create the isolated PostgreSQL database")

    setup = """
        drop schema if exists public cascade;
        create schema public;
        drop schema if exists auth cascade;
        create schema auth;
        create table auth.users (
          id uuid primary key,
          email text,
          email_confirmed_at timestamptz
        );
        create or replace function auth.uid() returns uuid
        language sql stable as $$
          select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid
        $$;
        do $$ begin create role authenticated nologin; exception when duplicate_object then null; end $$;
        do $$ begin create role anon nologin; exception when duplicate_object then null; end $$;
        grant usage on schema public to authenticated, anon;
        grant usage on schema auth to authenticated, anon;
    """
    _exec(url, setup)
    db_user = urlparse(url).username or "postgres"
    _exec(url, f'grant authenticated to "{db_user}"')
    _exec(url, MIGRATION.read_text())
    engine = create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))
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
                insert into workflows (id, workspace_id, name, created_by)
                values (:id, :ws, 'Private A', :user)
                """
            ),
            {"id": str(workflow_id), "ws": str(workspace_a), "user": str(user_a)},
        )
        connection.execute(
            text(
                """
                insert into credentials (workspace_id, name, integration_key, auth_type, encrypted_payload, created_by)
                values (:ws, 'Secret', 'telegram', 'bot_token', :payload, :user)
                """
            ),
            {"ws": str(workspace_a), "payload": b"cipher", "user": str(user_a)},
        )

    with rls_engine.connect() as connection:
        _as_user(connection, user_a)
        visible = connection.execute(text("select name from workflows")).scalars().all()
        assert visible == ["Private A"]
        with pytest.raises(Exception):
            connection.execute(text("select encrypted_payload from credentials")).all()

    with rls_engine.connect() as connection:
        _as_user(connection, user_b)
        leaked = connection.execute(text("select name from workflows")).scalars().all()
        assert leaked == []
        other_ws = connection.execute(text("select id from workspaces where id = :id"), {"id": str(workspace_a)}).scalars().all()
        assert other_ws == []
        profiles = connection.execute(text("select email from profiles")).scalars().all()
        assert profiles == ["b@example.com"]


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
