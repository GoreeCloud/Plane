-- Disposable fixture only: roles are cluster-wide, never run in production.
CREATE ROLE fixture_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
CREATE ROLE fixture_adapter NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
CREATE ROLE fixture_member NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
ALTER SCHEMA fixture OWNER TO fixture_owner;
ALTER TABLE fixture.grants OWNER TO fixture_owner;
ALTER TABLE fixture.registrations OWNER TO fixture_owner;
ALTER FUNCTION fixture.register(uuid,uuid,uuid,text,text,uuid) OWNER TO fixture_owner;
ALTER FUNCTION fixture.register(uuid,uuid,uuid,text,text,uuid) SECURITY DEFINER;
REVOKE ALL ON SCHEMA fixture FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA fixture FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA fixture FROM PUBLIC;
GRANT USAGE ON SCHEMA fixture TO fixture_adapter,fixture_member;
GRANT EXECUTE ON FUNCTION fixture.register(uuid,uuid,uuid,text,text,uuid) TO fixture_adapter;
