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
DO $guard$
BEGIN
 IF EXISTS (SELECT 1 FROM public.issues WHERE lower(external_source COLLATE "C")='integration-managed') THEN
   RAISE EXCEPTION 'existing reserved references require reconciliation';
 END IF;
END
$guard$;
ALTER TABLE public.issues ADD CONSTRAINT gc_owned_reference_format CHECK (
 external_source IS NULL OR lower(external_source COLLATE "C") <> 'integration-managed'
 OR (external_source COLLATE "C" = 'integration-managed'
 AND external_id IS NOT NULL AND external_id COLLATE "C" ~ '^REF-[A-Z0-9][A-Z0-9-]{2,73}$')
);
CREATE UNIQUE INDEX gc_owned_reference_workspace_unique
 ON public.issues (workspace_id, external_id COLLATE "C")
 WHERE lower(external_source COLLATE "C") = 'integration-managed';
CREATE FUNCTION public.gc_owned_reference_immutable() RETURNS trigger
 LANGUAGE plpgsql SET search_path = pg_catalog, public AS $fn$
BEGIN
 IF TG_OP='DELETE' THEN
   IF lower(OLD.external_source COLLATE "C")='integration-managed' THEN
     RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='reserved reference cannot be hard deleted';
   END IF;
   RETURN OLD;
 END IF;
 IF lower(OLD.external_source COLLATE "C")='integration-managed' THEN
   IF ROW(NEW.id,NEW.workspace_id,NEW.project_id,NEW.external_source,NEW.external_id)
      IS DISTINCT FROM ROW(OLD.id,OLD.workspace_id,OLD.project_id,OLD.external_source,OLD.external_id) THEN
     RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='reserved reference identity is immutable';
   END IF;
 ELSIF lower(NEW.external_source COLLATE "C")='integration-managed' THEN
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
 IF EXISTS (SELECT 1 FROM public.issues WHERE lower(external_source COLLATE "C")='integration-managed') THEN
   RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='reserved references prevent truncation';
 END IF;
 RETURN NULL;
END
$fn$;
CREATE TRIGGER gc_owned_reference_no_truncate BEFORE TRUNCATE ON public.issues
 FOR EACH STATEMENT EXECUTE FUNCTION public.gc_owned_reference_no_truncate();
COMMIT;
