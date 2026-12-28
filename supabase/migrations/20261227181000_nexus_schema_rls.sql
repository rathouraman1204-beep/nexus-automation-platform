-- NEXUS Supabase integration.
--
-- NEXUS has one database. Apply the Alembic migrations in backend/alembic to
-- this same PostgreSQL database first (alembic upgrade head). Alembic creates
-- the application tables and enables row-level security for the restricted
-- nexus_rls role that FastAPI uses for authenticated requests.
--
-- This file only adds the Supabase-specific pieces on top of those tables:
--   * a trigger that provisions confirmed Supabase users into public.users
--   * read-only, membership-scoped access for the authenticated role
--   * no client access to credentials, webhook secrets, event tokens, or OAuth state
--
-- Authorization uses auth.uid() mapped through users.supabase_user_id.
-- raw_user_meta_data is read only to seed the display name.

DO $$
BEGIN
  IF to_regclass('public.users') IS NULL
     OR to_regclass('public.profiles') IS NULL
     OR to_regnamespace('nexus_private') IS NULL THEN
    RAISE EXCEPTION 'Run backend Alembic migrations (alembic upgrade head) on this database before the Supabase migration';
  END IF;
END $$;

CREATE OR REPLACE FUNCTION nexus_private.supabase_user_id() RETURNS uuid
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  found_id uuid;
BEGIN
  SELECT u.id INTO found_id
  FROM public.users u
  WHERE u.supabase_user_id = auth.uid() AND u.is_active AND u.email_verified;
  RETURN found_id;
END $$;

CREATE OR REPLACE FUNCTION nexus_private.supabase_is_member(target uuid) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $$
BEGIN
  RETURN EXISTS (
    SELECT 1 FROM public.workspace_memberships m
    WHERE m.workspace_id = target AND m.user_id = nexus_private.supabase_user_id()
  );
END $$;

CREATE OR REPLACE FUNCTION nexus_private.handle_auth_user() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  normalized_email text;
  supplied_name text;
  new_workspace uuid;
BEGIN
  IF NEW.email IS NULL OR NEW.email_confirmed_at IS NULL THEN
    RETURN NEW;
  END IF;
  IF EXISTS (SELECT 1 FROM public.users u WHERE u.supabase_user_id = NEW.id) THEN
    RETURN NEW;
  END IF;
  normalized_email := lower(NEW.email);
  -- Never take over an existing account that shares the email address.
  IF EXISTS (SELECT 1 FROM public.users u WHERE u.email = normalized_email OR u.id = NEW.id) THEN
    RETURN NEW;
  END IF;

  supplied_name := left(btrim(regexp_replace(coalesce(NEW.raw_user_meta_data ->> 'display_name', ''), '[[:cntrl:]]', '', 'g')), 200);
  IF supplied_name = '' THEN
    supplied_name := left(coalesce(nullif(split_part(normalized_email, '@', 1), ''), 'NEXUS user'), 200);
  END IF;

  INSERT INTO public.users (id, email, password_hash, display_name, is_active, supabase_user_id, email_verified, created_at, updated_at)
  VALUES (NEW.id, normalized_email, '!supabase', supplied_name, true, NEW.id, true, now(), now());

  new_workspace := gen_random_uuid();
  INSERT INTO public.workspaces (id, name, slug, settings, created_at, updated_at)
  VALUES (
    new_workspace,
    left(supplied_name, 180) || '''s workspace',
    left(coalesce(nullif(btrim(regexp_replace(lower(supplied_name), '[^a-z0-9]+', '-', 'g'), '-'), ''), 'workspace'), 60)
      || '-' || substr(replace(new_workspace::text, '-', ''), 1, 12),
    '{}'::json,
    now(),
    now()
  );
  INSERT INTO public.workspace_memberships (id, workspace_id, user_id, role, created_at)
  VALUES (gen_random_uuid(), new_workspace, NEW.id, 'owner', now());
  RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS on_auth_user_created ON auth.users;
CREATE TRIGGER on_auth_user_created
  AFTER INSERT ON auth.users
  FOR EACH ROW EXECUTE FUNCTION nexus_private.handle_auth_user();

DROP TRIGGER IF EXISTS on_auth_user_confirmed ON auth.users;
CREATE TRIGGER on_auth_user_confirmed
  AFTER UPDATE OF email_confirmed_at ON auth.users
  FOR EACH ROW
  WHEN (OLD.email_confirmed_at IS NULL AND NEW.email_confirmed_at IS NOT NULL)
  EXECUTE FUNCTION nexus_private.handle_auth_user();

CREATE OR REPLACE FUNCTION nexus_private.apply_supabase_grants() RETURNS void
LANGUAGE plpgsql SET search_path = '' AS $$
DECLARE
  target text;
BEGIN
  GRANT USAGE ON SCHEMA nexus_private TO authenticated;
  GRANT EXECUTE ON FUNCTION nexus_private.supabase_user_id(), nexus_private.supabase_is_member(uuid) TO authenticated;
  GRANT SELECT ON public.profiles TO authenticated;
  GRANT UPDATE (display_name) ON public.profiles TO authenticated;
  GRANT SELECT ON public.workspaces, public.workspace_memberships TO authenticated;
  FOREACH target IN ARRAY ARRAY[
    'workflows', 'workflow_versions', 'workflow_nodes', 'workflow_connections',
    'agents', 'agent_tools', 'agent_memories', 'agent_conversations', 'agent_messages',
    'agent_teams', 'agent_executions', 'workflow_executions', 'execution_node_runs',
    'execution_logs', 'scheduled_jobs', 'approval_requests', 'usage_records',
    'poll_jobs', 'event_records', 'workspace_kv'
  ] LOOP
    EXECUTE format('GRANT SELECT ON public.%I TO authenticated', target);
  END LOOP;
END $$;

REVOKE ALL ON FUNCTION nexus_private.supabase_user_id(), nexus_private.supabase_is_member(uuid),
  nexus_private.handle_auth_user(), nexus_private.apply_supabase_grants() FROM PUBLIC, anon, authenticated;

DO $$
DECLARE
  target record;
  table_name text;
BEGIN
  FOR target IN
    SELECT c.relname AS tablename
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind = 'r'
      AND (c.relname = 'alembic_version' OR EXISTS (
        SELECT 1 FROM pg_policy pol WHERE pol.polrelid = c.oid AND pol.polname LIKE 'nexus\_%'
      ))
  LOOP
    EXECUTE format('REVOKE ALL ON public.%I FROM anon, authenticated', target.tablename);
  END LOOP;

  FOREACH table_name IN ARRAY ARRAY[
    'workflows', 'workflow_versions', 'workflow_nodes', 'workflow_connections',
    'agents', 'agent_tools', 'agent_memories', 'agent_conversations', 'agent_messages',
    'agent_teams', 'agent_executions', 'workflow_executions', 'execution_node_runs',
    'execution_logs', 'scheduled_jobs', 'approval_requests', 'usage_records',
    'poll_jobs', 'event_records', 'workspace_kv', 'workspace_memberships'
  ] LOOP
    EXECUTE format('DROP POLICY IF EXISTS supabase_member_select ON public.%I', table_name);
    EXECUTE format(
      'CREATE POLICY supabase_member_select ON public.%I FOR SELECT TO authenticated USING (nexus_private.supabase_is_member(workspace_id))',
      table_name
    );
  END LOOP;
END $$;

DROP POLICY IF EXISTS supabase_member_select ON public.workspaces;
CREATE POLICY supabase_member_select ON public.workspaces
  FOR SELECT TO authenticated USING (nexus_private.supabase_is_member(id));

DROP POLICY IF EXISTS supabase_profile_select ON public.profiles;
CREATE POLICY supabase_profile_select ON public.profiles
  FOR SELECT TO authenticated USING (id = nexus_private.supabase_user_id());

DROP POLICY IF EXISTS supabase_profile_update ON public.profiles;
CREATE POLICY supabase_profile_update ON public.profiles
  FOR UPDATE TO authenticated
  USING (id = nexus_private.supabase_user_id())
  WITH CHECK (id = nexus_private.supabase_user_id() AND length(btrim(display_name)) BETWEEN 1 AND 200);

SELECT nexus_private.apply_supabase_grants();
