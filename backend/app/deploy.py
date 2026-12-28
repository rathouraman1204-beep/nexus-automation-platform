"""Deployment checks and the non-destructive migration procedure.

    python -m app.deploy preflight
    python -m app.deploy migrate --supabase-sql ../supabase/migrations/20261227181000_nexus_schema_rls.sql
    python -m app.deploy verify
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app import db as db_module
from app.config import get_settings
from app.rls import ALL_TABLES, RLS_ROLE, WORKSPACE_TABLES

BACKEND_DIR = Path(__file__).resolve().parents[1]
PRIVATE_TABLES = ("users", "credentials", "webhook_registrations", "event_registrations", "oauth_states", "audit_events")


def alembic_config() -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return config


def head_revision() -> str:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def config_errors() -> list[str]:
    settings = get_settings()
    if not settings.is_production:
        return ["NEXUS_ENV must be production for hosted deployment"]
    return settings.auth_config_errors() + settings.production_config_errors()


def database_errors(bind: Engine | Connection, require_supabase: bool = True) -> list[str]:
    """Read-only checks of the schema, the RLS role, grants, and policies."""
    if bind.dialect.name != "postgresql":
        return ["PostgreSQL is required"]
    if isinstance(bind, Connection):
        return _database_errors(bind, require_supabase)
    with bind.connect() as connection:
        errors = _database_errors(connection, require_supabase)
        connection.rollback()
        return errors


def _database_errors(connection: Connection, require_supabase: bool) -> list[str]:
    errors: list[str] = []

    def scalar(sql: str, **params):
        return connection.execute(text(sql), params).scalar()

    tables = {
        row.relname: row.relrowsecurity
        for row in connection.execute(text(
            "SELECT c.relname, c.relrowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r'"
        ))
    }
    if "alembic_version" not in tables:
        return ["Alembic migrations have not been applied"]
    current = scalar("SELECT version_num FROM public.alembic_version")
    if current != head_revision():
        errors.append(f"Database revision {current} does not match {head_revision()}")
    for table in ALL_TABLES:
        if table not in tables:
            errors.append(f"Missing table {table}")
        elif not tables[table]:
            errors.append(f"RLS is disabled on {table}")
    if any(table not in tables for table in ALL_TABLES):
        return errors

    role = connection.execute(text(
        "SELECT rolsuper, rolbypassrls, rolcanlogin FROM pg_roles WHERE rolname = :role"
    ), {"role": RLS_ROLE}).one_or_none()
    if role is None:
        return errors + [f"Missing role {RLS_ROLE}"]
    if any(role):
        errors.append(f"{RLS_ROLE} has unexpected privileges")
    version = int(scalar("SHOW server_version_num"))
    privilege = "SET" if version >= 160000 else "MEMBER"
    if not scalar(f"SELECT pg_has_role(current_user, :role, '{privilege}')", role=RLS_ROLE):
        errors.append(f"The connected database user cannot switch to {RLS_ROLE}")

    policies = {
        (row.tablename, row.policyname)
        for row in connection.execute(text("SELECT tablename, policyname FROM pg_policies WHERE schemaname = 'public'"))
    }
    covered = {table for table, name in policies if name.startswith("nexus_")}
    for table in ALL_TABLES:
        if table not in covered:
            errors.append(f"Missing NEXUS RLS policy on {table}")
    for table in WORKSPACE_TABLES:
        if not all(
            scalar("SELECT has_table_privilege(:role, :table, :privilege)", role=RLS_ROLE, table=f"public.{table}", privilege=name)
            for name in ("SELECT", "INSERT", "UPDATE", "DELETE")
        ):
            errors.append(f"{RLS_ROLE} lacks grants on {table}")

    for client_role in ("anon", "authenticated"):
        if not scalar("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :role)", role=client_role):
            continue
        for table in ALL_TABLES:
            if scalar("SELECT has_table_privilege(:role, :table, 'INSERT, UPDATE, DELETE, TRUNCATE')", role=client_role, table=f"public.{table}"):
                errors.append(f"{client_role} can write {table}")
            if (client_role == "anon" or table in PRIVATE_TABLES) and scalar(
                "SELECT has_table_privilege(:role, :table, 'SELECT')", role=client_role, table=f"public.{table}"
            ):
                errors.append(f"{client_role} can read {table}")

    if require_supabase:
        if scalar("SELECT to_regprocedure('nexus_private.apply_supabase_grants()')") is None:
            errors.append("The Supabase migration has not been applied")
        triggers = scalar(
            "SELECT count(*) FROM pg_trigger WHERE tgrelid = to_regclass('auth.users') "
            "AND tgname IN ('on_auth_user_created', 'on_auth_user_confirmed')"
        )
        if triggers != 2:
            errors.append("Supabase auth.users provisioning triggers are missing")

    if not errors:
        # Exercise the same transaction-local role switch used by requests.
        savepoint = connection.begin_nested()
        try:
            connection.execute(text("SELECT set_config('role', :role, true)"), {"role": RLS_ROLE})
            if scalar("SELECT current_user") != RLS_ROLE:
                errors.append("RLS role switch failed")
            if scalar("SELECT count(*) FROM public.workspaces") != 0:
                errors.append("RLS exposed workspaces without a user context")
        finally:
            savepoint.rollback()
    return errors


def encryption_key_errors(engine: Engine) -> list[str]:
    """Confirm the configured key can decrypt data that is already stored."""
    from app.security import decrypt_payload

    with engine.connect() as connection:
        samples = connection.execute(text(
            "(SELECT encrypted_payload FROM public.credentials LIMIT 1) "
            "UNION ALL (SELECT encrypted_secret FROM public.webhook_registrations WHERE encrypted_secret IS NOT NULL LIMIT 1)"
        )).scalars().all()
        connection.rollback()
    for sample in samples:
        try:
            decrypt_payload(bytes(sample))
        except ValueError:
            return ["NEXUS_ENCRYPTION_KEY cannot decrypt existing stored credentials"]
    return []


def runtime_errors(engine: Engine) -> list[str]:
    errors = database_errors(engine)
    return errors or encryption_key_errors(engine)


def preflight_errors(engine: Engine) -> list[str]:
    """Refuse to migrate a database that already has unrelated tables with NEXUS names."""
    if engine.dialect.name != "postgresql":
        return ["PostgreSQL is required"]
    if engine.url.port == 6543:
        return ["Use the session pooler or direct connection on port 5432"]
    errors: list[str] = []
    with engine.connect() as connection:
        existing = set(connection.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")).scalars())
        if "alembic_version" not in existing:
            clashes = sorted(existing & set(ALL_TABLES))
            if clashes:
                errors.append(f"Existing tables conflict with NEXUS: {', '.join(clashes)}")
        else:
            known = {rev.revision for rev in ScriptDirectory.from_config(alembic_config()).walk_revisions()}
            current = list(connection.execute(text("SELECT version_num FROM public.alembic_version")).scalars())
            if any(rev not in known for rev in current):
                errors.append("alembic_version contains a revision that does not belong to this NEXUS release")
        if not connection.execute(text("SELECT rolsuper OR rolcreaterole FROM pg_roles WHERE rolname = current_user")).scalar():
            errors.append("The migration user needs CREATEROLE to create nexus_rls")
        if connection.execute(text("SELECT to_regclass('auth.users')")).scalar() is None:
            errors.append("auth.users was not found; DATABASE_URL must point at the Supabase database")
        else:
            foreign = connection.execute(text(
                "SELECT t.tgname FROM pg_trigger t JOIN pg_proc p ON p.oid = t.tgfoid "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE t.tgrelid = 'auth.users'::regclass AND t.tgname IN ('on_auth_user_created', 'on_auth_user_confirmed') "
                "AND n.nspname <> 'nexus_private'"
            )).scalars().all()
            if foreign:
                errors.append(f"Existing auth.users triggers would be replaced: {', '.join(foreign)}")
        roles = connection.execute(text("SELECT count(*) FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")).scalar()
        if roles != 2:
            errors.append("Supabase roles anon and authenticated were not found")
    return errors


class MigrationFailed(RuntimeError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def migrate(supabase_sql: Path) -> list[str]:
    """Apply Alembic and the Supabase SQL in one transaction, then verify before committing."""
    engine = db_module.engine
    if not supabase_sql.is_file():
        return [f"Supabase migration file not found: {supabase_sql}"]
    sql = supabase_sql.read_text()
    errors = preflight_errors(engine)
    if errors:
        return errors
    try:
        with engine.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout = '30s'"))
            connection.execute(text("SELECT pg_advisory_xact_lock(724002)"))
            config = alembic_config()
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            with connection.connection.dbapi_connection.cursor() as cursor:
                cursor.execute(sql)
            errors = database_errors(connection)
            if errors:
                raise MigrationFailed(errors)
    except MigrationFailed as exc:
        return exc.errors
    return []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("preflight")
    sub.add_parser("verify")
    migrate_parser = sub.add_parser("migrate")
    migrate_parser.add_argument("--supabase-sql", type=Path, required=True)
    args = parser.parse_args(argv)

    engine = db_module.engine
    if args.action == "preflight":
        errors = preflight_errors(engine)
    elif args.action == "migrate":
        try:
            errors = migrate(args.supabase_sql)
        except Exception as exc:
            cause = getattr(exc, "orig", exc)
            detail = getattr(getattr(cause, "diag", None), "message_primary", None) or type(cause).__name__
            errors = [f"Migration failed and was not committed: {detail}. Fix the cause and rerun the same command."]
    else:
        errors = config_errors() or runtime_errors(engine)
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if not errors:
        print(f"{args.action} ok")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
