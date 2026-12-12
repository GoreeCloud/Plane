-- DEVELOPMENT FIXTURE ONLY. Never apply to a live Plane database.
-- Tested against fresh synthetic Plane v1.5.0 migrations, not an upstream migration.
BEGIN;
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '15s';
DO $guard$
BEGIN
 IF current_database() <> 'plane_write_fixture'
 OR to_regclass('public.gc_synthetic_fixture_marker') IS NULL THEN
   RAISE EXCEPTION 'fixture database required';
 END IF;
 IF NOT EXISTS (SELECT 1 FROM public.gc_synthetic_fixture_marker WHERE marker='fresh-plane-synthetic-v1') THEN
   RAISE EXCEPTION 'fixture marker required';
 END IF;
END
$guard$;
LOCK TABLE public.issues IN ACCESS EXCLUSIVE MODE;
-- Synthetic grant authority; no credentials, no production installation.
-- Retain rows on revocation to serialize admission and revocation.
CREATE TABLE public.gc_fixture_reference_grants (
 token_id uuid NOT NULL,
 actor_id uuid NOT NULL,
 workspace_id uuid NOT NULL,
 project_id uuid NOT NULL,
 active boolean NOT NULL DEFAULT false,
 PRIMARY KEY (token_id, actor_id, workspace_id, project_id)
);
REVOKE ALL ON public.gc_fixture_reference_grants FROM PUBLIC;

-- Match the policy's Unicode whitespace trimming; use C collation for ASCII
-- namespace folding. The function is fixture-local, never deployed.
CREATE FUNCTION public.gc_fixture_is_reserved(source text) RETURNS boolean
 LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path = pg_catalog AS $fn$
 SELECT lower(btrim(source, chr(9)||chr(10)||chr(11)||chr(12)||chr(13)||
 chr(28)||chr(29)||chr(30)||chr(31)||chr(32)||chr(133)||chr(160)||chr(5760)||
 chr(8192)||chr(8193)||chr(8194)||chr(8195)||chr(8196)||chr(8197)||chr(8198)||
 chr(8199)||chr(8200)||chr(8201)||chr(8202)||chr(8232)||chr(8233)||chr(8239)||
 chr(8287)||chr(12288)) COLLATE "C") = 'integration-managed'
$fn$;

DO $guard$
BEGIN
 IF EXISTS (SELECT 1 FROM public.issues WHERE public.gc_fixture_is_reserved(external_source)) THEN
   RAISE EXCEPTION 'existing reserved references require reconciliation';
 END IF;
END
$guard$;
ALTER TABLE public.issues ADD CONSTRAINT gc_owned_reference_format CHECK (
 external_source IS NULL OR NOT public.gc_fixture_is_reserved(external_source)
 OR (external_source COLLATE "C" = 'integration-managed'
 AND external_id IS NOT NULL AND external_id COLLATE "C" ~ '^REF-[A-Z0-9][A-Z0-9-]{2,73}$')
);
CREATE UNIQUE INDEX gc_owned_reference_workspace_unique
 ON public.issues (workspace_id, external_id COLLATE "C")
 WHERE public.gc_fixture_is_reserved(external_source);
CREATE FUNCTION public.gc_owned_reference_immutable() RETURNS trigger
 LANGUAGE plpgsql SET search_path = pg_catalog, public AS $fn$
BEGIN
 IF TG_OP='DELETE' THEN
   IF public.gc_fixture_is_reserved(OLD.external_source) THEN
     RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='reserved reference cannot be hard deleted';
   END IF;
   RETURN OLD;
 END IF;
 IF public.gc_fixture_is_reserved(OLD.external_source) THEN
   IF ROW(NEW.id,NEW.workspace_id,NEW.project_id,NEW.external_source,NEW.external_id)
      IS DISTINCT FROM ROW(OLD.id,OLD.workspace_id,OLD.project_id,OLD.external_source,OLD.external_id) THEN
     RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='reserved reference identity is immutable';
   END IF;
 ELSIF public.gc_fixture_is_reserved(NEW.external_source) THEN
   RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='existing record cannot acquire reserved reference';
 END IF;
 RETURN NEW;
END
$fn$;
CREATE TRIGGER gc_owned_reference_immutable BEFORE UPDATE OR DELETE ON public.issues
 FOR EACH ROW EXECUTE FUNCTION public.gc_owned_reference_immutable();
CREATE FUNCTION public.gc_owned_reference_no_truncate() RETURNS trigger
 LANGUAGE plpgsql SET search_path = pg_catalog, public AS $fn$
BEGIN
 IF EXISTS (SELECT 1 FROM public.issues WHERE public.gc_fixture_is_reserved(external_source)) THEN
   RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='reserved references prevent truncation';
 END IF;
 RETURN NULL;
END
$fn$;
CREATE TRIGGER gc_owned_reference_no_truncate BEFORE TRUNCATE ON public.issues
 FOR EACH STATEMENT EXECUTE FUNCTION public.gc_owned_reference_no_truncate();
COMMIT;
