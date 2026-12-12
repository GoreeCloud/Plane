-- Synthetic PostgreSQL fixture, NOT a production migration.
-- Caller must supply trusted actor/project/workspace identity.
CREATE SCHEMA fixture;
CREATE TABLE fixture.grants (
 actor uuid NOT NULL, workspace uuid NOT NULL, project uuid NOT NULL,
 PRIMARY KEY (actor, workspace, project)
);
CREATE TABLE fixture.registrations (
 workspace uuid NOT NULL, source text NOT NULL, reference text NOT NULL,
 project uuid NOT NULL, actor uuid NOT NULL, item uuid NOT NULL UNIQUE,
 PRIMARY KEY (workspace, source, reference),
 CHECK (source = 'integration-managed' AND reference COLLATE "C" ~ '^REF-[A-Z0-9][A-Z0-9-]{2,73}$')
);
CREATE FUNCTION fixture.register(a uuid,w uuid,p uuid,s text,r text,i uuid)
RETURNS text LANGUAGE plpgsql SECURITY INVOKER
SET search_path = pg_catalog, fixture AS $$
DECLARE prior fixture.registrations%ROWTYPE;
BEGIN
 IF a IS NULL OR w IS NULL OR p IS NULL OR i IS NULL OR s IS NULL OR r IS NULL
    OR s <> 'integration-managed' OR r COLLATE "C" !~ '^REF-[A-Z0-9][A-Z0-9-]{2,73}$'
    OR r COLLATE "C" ~ '[^A-Z0-9-]' THEN
   RETURN 'deny-invalid-reference';
 END IF;
 -- Lock the grant through commit, serializing against deletion/key changes.
 PERFORM 1 FROM fixture.grants WHERE (actor,workspace,project)=(a,w,p) FOR KEY SHARE;
 IF NOT FOUND THEN RETURN 'deny-missing-grant'; END IF;
 INSERT INTO fixture.registrations(workspace,source,reference,project,actor,item)
 VALUES(w,s,r,p,a,i) ON CONFLICT DO NOTHING;
 IF FOUND THEN RETURN 'created'; END IF;
 SELECT * INTO prior FROM fixture.registrations WHERE (workspace,source,reference)=(w,s,r);
 IF FOUND AND (prior.project,prior.actor,prior.item)=(p,a,i) THEN RETURN 'replay'; END IF;
 RETURN 'conflict';
END;
$$;
