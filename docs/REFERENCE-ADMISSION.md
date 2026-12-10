# Reference admission policy (development)

`plane_reference_policy.py` is a dependency-free candidate for the provider-side external-reference admission layer. A trusted adapter must derive the authenticated actor, workspace and project from server-side authentication and authorization, load grants from trusted configuration, and pass the existing and effective proposed references on updates. Never derive grants or identity from a request body. The example namespace is fictional and not a deployment setting.

Ordinary reference operations and unchanged protected references remain subject to Plane's normal authorization. The module does not authorize editing other fields. Reserved creation requires an exact actor/workspace/project grant; noncanonical aliases, ordinary-row adoption and changes to existing reserved references are denied.

Run `python3 -B -m unittest -v` from the repository root. Tests are entirely synthetic and offline. This is not a wired provider patch. Database uniqueness, transaction-safe concurrent admission, delete/restore retention, all API/UI/bulk paths, real authentication, grant lifecycle and migration/rollback must be qualified before deployment. Do not enable production writes based on a passing policy test.

## Transaction invariant fixture

`plane_reference_transaction.py` uses an isolated SQLite fixture to demonstrate transactional grant lookup, workspace-wide uniqueness, exact actor/project/item replay, revocation and concurrent collision handling. This is not a second task store, an operational API, or an upstream migration. The production provider must enforce equivalent invariants within its own PostgreSQL transaction, including across all mutation entry points. Do not deploy the fixture or persist real records in it.

## PostgreSQL fixture

The files in `fixtures/postgres/` are a disposable synthetic schema and tests, not an upstream migration. Run only in a newly created isolated PostgreSQL 15 fixture database with no network or production credentials/data; the test runner uses the connection already configured for `psql` and is not an environment isolation tool. It creates a schema, uses typed UUIDs, a transaction-scoped grant row lock, unique indexes and conflict-safe insertion. Serial assertions and concurrent registration were exercised on PostgreSQL 15.7. The database owner can bypass the fixture function; no production permissions, provider adapter, real authentication, or migration is established. Use a bounded disposable container with no host mounts or exposed ports. Never run against a real service.

### Optional disposable privilege fixture

After the existing serial/concurrent fixture has passed, run `psql -X -v ON_ERROR_STOP=1 -f permissions.sql -f permissions-test.sql` from the fixture directory **only in the disposable cluster**. These files create cluster-wide NOLOGIN roles; never run in a real cluster. The security-definer function has a fixed search path, no public execution or table access, and a dedicated non-login owner. The synthetic adapter is granted only function execution and schema usage; the member cannot execute it. The adapter can still supply arbitrary actor arguments, so a trusted application boundary must derive identity from actual authentication and never expose this database role to users. This is not a production permission design, migration or an authentication mechanism.

## Candidate provider admission seam

`plane_provider_admission.evaluate` consumes the authenticated request user, server-resolved project, validated serializer data, independently trusted grants and, for updates, the same locked persisted instance supplied to the serializer. It ignores identity fields in the request body, evaluates source-only and ID-only updates against effective persisted values, rejects foreign instances, and fails closed on malformed inputs. The upstream create, upsert and patch paths must call it after authorization and serializer validation inside their transaction, before any save. The caller must enforce denials, lock the actual row, validate grant provenance and lifetime, and cover all other mutation paths. The fixture namespace is illustrative, not a live provider configuration. Eight isolated unit tests use synthetic request/serializer objects; actual Django API integration and PostgreSQL migration remain separate gates. No middleware or live deployment is provided.
