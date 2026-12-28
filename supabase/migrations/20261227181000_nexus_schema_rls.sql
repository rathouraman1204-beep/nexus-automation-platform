-- NEXUS Supabase integration.
--
-- NEXUS has one database. Apply the Alembic migrations in backend/alembic to
-- this same PostgreSQL database first (alembic upgrade head). Alembic creates
-- the application tables and enables row-level security for the restricted
-- nexus_rls role that FastAPI uses for authenticated requests.
--
-- This file only adds the Supabase-specific pieces on top of those tables:
--   * a trigger that provisions confirmed Supabase users into public.users
--   * no direct table access for the anon and authenticated roles
--
-- The browser uses Supabase only for sign-in. All reads and writes go through
-- FastAPI, so the Supabase data API can reach no NEXUS table. Row-level security
-- stays enabled with no policy for these roles, which denies access even if a
-- table is granted to them later.
--
-- raw_user_meta_data is read only to seed the display name.

DO $$
BEGIN
  IF to_regclass('public.users') IS NULL
     OR to_regclass('public.profiles') IS NULL
     OR to_regnamespace('nexus_private') IS NULL THEN
    RAISE EXCEPTION 'Run backend Alembic migrations (alembic upgrade head) on this database before the Supabase migration';
  END IF;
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

REVOKE ALL ON FUNCTION nexus_private.handle_auth_user() FROM PUBLIC, anon, authenticated;
REVOKE ALL ON SCHEMA nexus_private FROM PUBLIC, anon, authenticated;

-- Remove client access, including grants and policies from earlier versions of this file.
DO $$
DECLARE
  target record;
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
    EXECUTE format('DROP POLICY IF EXISTS supabase_member_select ON public.%I', target.tablename);
  END LOOP;
END $$;

DROP POLICY IF EXISTS supabase_profile_select ON public.profiles;
DROP POLICY IF EXISTS supabase_profile_update ON public.profiles;
DROP FUNCTION IF EXISTS nexus_private.apply_supabase_grants();
DROP FUNCTION IF EXISTS nexus_private.supabase_is_member(uuid);
DROP FUNCTION IF EXISTS nexus_private.supabase_user_id();
