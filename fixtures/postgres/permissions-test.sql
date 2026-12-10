-- Synthetic privilege tests; adapter must be a trusted server process.
SET ROLE fixture_member;
DO $$ BEGIN
 BEGIN PERFORM fixture.register('00000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-000000000003','integration-managed','REF-ACL','00000000-0000-0000-0000-000000000030'); RAISE EXCEPTION 'member function allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
 BEGIN PERFORM count(*) FROM fixture.grants; RAISE EXCEPTION 'member grants readable';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $$;
RESET ROLE;
SET ROLE fixture_adapter;
DO $$ BEGIN
 BEGIN INSERT INTO fixture.grants VALUES ('00000000-0000-0000-0000-000000000030','00000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-000000000003'); RAISE EXCEPTION 'adapter grant write allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
 BEGIN DELETE FROM fixture.registrations; RAISE EXCEPTION 'adapter delete allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
 BEGIN PERFORM count(*) FROM fixture.registrations; RAISE EXCEPTION 'adapter direct read allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
 IF fixture.register('00000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-000000000003','integration-managed','REF-ACL','00000000-0000-0000-0000-000000000030') <> 'created' THEN RAISE EXCEPTION 'adapter register denied'; END IF;
 IF fixture.register('00000000-0000-0000-0000-000000000030','00000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-000000000003','integration-managed','REF-BAD','00000000-0000-0000-0000-000000000031') <> 'deny-missing-grant' THEN RAISE EXCEPTION 'ungranted actor allowed'; END IF;
END $$;
RESET ROLE;
DO $$ BEGIN
 IF (SELECT count(*) FROM fixture.registrations WHERE reference='REF-ACL') <> 1 THEN RAISE EXCEPTION 'row count'; END IF;
 RAISE NOTICE '8 privilege assertions passed';
END $$;
