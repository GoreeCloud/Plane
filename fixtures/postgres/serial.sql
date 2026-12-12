-- Run only in disposable synthetic fixture database, after schema.sql.
INSERT INTO fixture.grants VALUES
 ('00000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-000000000003'),
 ('00000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-000000000004'),
 ('00000000-0000-0000-0000-000000000007','00000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-000000000003'),
 ('00000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000005','00000000-0000-0000-0000-000000000006');
DO $$
DECLARE
 a uuid := '00000000-0000-0000-0000-000000000001';
 w uuid := '00000000-0000-0000-0000-000000000002';
 p uuid := '00000000-0000-0000-0000-000000000003';
 q uuid := '00000000-0000-0000-0000-000000000004';
 b uuid := '00000000-0000-0000-0000-000000000007';
 i uuid := '00000000-0000-0000-0000-000000000010';
 j uuid := '00000000-0000-0000-0000-000000000011';
 s text := 'integration-managed';
BEGIN
 IF fixture.register(a,w,p,s,'REF-ABC',i) <> 'created' THEN RAISE EXCEPTION 'create'; END IF;
 IF fixture.register(a,w,p,s,'REF-ABC',i) <> 'replay' THEN RAISE EXCEPTION 'replay'; END IF;
 IF fixture.register(b,w,p,s,'REF-ABC',i) <> 'conflict' THEN RAISE EXCEPTION 'actor replay'; END IF;
 IF fixture.register(a,w,q,s,'REF-ABC',j) <> 'conflict' THEN RAISE EXCEPTION 'cross-project'; END IF;
 IF fixture.register(a,w,p,s,'REF-XYZ',i) <> 'conflict' THEN RAISE EXCEPTION 'item uniqueness'; END IF;
 IF fixture.register(j,w,p,s,'REF-XYZ',j) <> 'deny-missing-grant' THEN RAISE EXCEPTION 'member'; END IF;
 IF fixture.register(a,w,p,s,E'REF-ABC\n',j) <> 'deny-invalid-reference' THEN RAISE EXCEPTION 'malformed'; END IF;
 IF fixture.register(a,w,p,upper(s),'REF-XYZ',j) <> 'deny-invalid-reference' THEN RAISE EXCEPTION 'alias'; END IF;
 IF fixture.register(a,'00000000-0000-0000-0000-000000000005','00000000-0000-0000-0000-000000000006',s,'REF-ABC',j) <> 'created' THEN RAISE EXCEPTION 'workspace'; END IF;
 DELETE FROM fixture.grants WHERE (actor,workspace,project)=(a,w,p);
 IF fixture.register(a,w,p,s,'REF-ABC',i) <> 'deny-missing-grant' THEN RAISE EXCEPTION 'revocation'; END IF;
 IF (SELECT count(*) FROM fixture.registrations) <> 2 THEN RAISE EXCEPTION 'row count'; END IF;
 INSERT INTO fixture.grants VALUES (a,w,p);
 RAISE NOTICE '11 serial assertions passed';
END $$;
