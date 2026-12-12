# Reference admission policy (development)

| Document control | Value |
| --- | --- |
| Internal document revision | rev.3 |
| External document version | Not assigned |
| Last edited | 2026-12-12T10:15:20+00:00 |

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

## Native Plane fixture (local, disposable)

`fixtures/native/` contains an isolated APIClient fixture against the reviewed local Plane v1.5.0 backend, PostgreSQL and Valkey images. No production service is contacted. The original policy and adapter modules are loaded from the repository root. `GC_FIXTURE_MODEL_SYNC=1 bash fixtures/native/run-native-fixture.sh` is the fast current-model qualification mode; the full historical migration mode is separate and not qualified for this revision. The runner requires exact pre-existing local image IDs, creates bounded disposable containers with loopback-only networking and no host mounts, and uses Bash pipefail. Require the final `NATIVE_PLANE_FIXTURE_PASSED` marker as well as exit zero. The test-only wrapper captures the authenticated API request in context, locks existing rows inside a transaction, and evaluates the candidate policy at the actual serializer save boundary. Grants are synthetic rows resolved and locked inside the same write transaction; no production grant authority is installed. POST/PATCH, native readback, ordinary member and forged actor denial, concurrent registration, and reference retention were tested. The current v1.5.0 work-item routes expose GET/POST and GET/PATCH/DELETE, not PUT; the wrapper for PUT is not route-qualified. UI, bulk paths, production migration/rollback, permissions and authentication integration remain open. The SQL is deliberately restricted to a marked synthetic database, never a production migration. Celery dispatch is mocked. No live HTTP listener is exercised.

### Migration replay and cleanup qualification

The first full historical replay exceeded a 120-second outer timeout after 91 applied migrations; the forced kill left three disposable containers, which were removed by verified IDs. Do not use a shorter external timeout that can kill the cleanup handler. The runner now owns the backend timeout (GC_FIXTURE_TIMEOUT_SECONDS, default 300, allowed 1–600 seconds), tracks all three container IDs, removes only those IDs on exit, and emits NATIVE_PLANE_FIXTURE_CLEANUP_PASSED after verifying removal. Require both completion and cleanup markers for success. A one-second injected timeout returned 124 and removed all three containers; current-model mode passed again with both markers. Full historical replay remains unqualified. An uncatchable host/process kill can still interrupt cleanup; inspect only the labelled disposable containers and verify identity before manual removal. Full migration mode now emits migration progress. No production credentials, data or service changes.

## Historical migration replay and namespace alias regression — December 11, 2026

The exact earlier revision 20c128eca82086f882409f74a1cd163b9efc2184 completed full native migration replay, synthetic API assertions and disposable-container cleanup, exit 0 (200.88 seconds). This closes the earlier replay failure for that revision only. The fixture still wraps the serializer and uses fixed synthetic grants; it is not provider deployment.

The candidate SQL previously recognized only exact case-folded source names, whereas the policy also trims whitespace. The fixture now shares a C-collated normalization predicate across its constraint, index and triggers, including the Unicode whitespace set, and rejects direct SQL adoption via ASCII-space, case and Unicode-space aliases. An owner without an exact project grant is denied reserved creation while ordinary creation still succeeds. The updated current-model run passed all native assertions and cleanup, exit 0 (12.02 seconds); 25 offline unit tests passed. Full historical replay of the modified revision remains outstanding. No production database or service mutation.

## Transactional grant lifecycle candidate

The native fixture now stores synthetic actor/workspace/project grants in a PostgreSQL table inside the guarded disposable database. Grant rows remain present when revoked, and admission takes a row lock in the same transaction as the native serializer save. A bounded concurrent test requires PostgreSQL to report the in-flight writer blocked by the revocation transaction, then verifies denial after commit, no reserved record persisted, a separate project grant unchanged, ordinary creation still possible, and explicit regrant accepted. This is a fixture-only integration, not a production role, grant API or provider patch. Existing ordinary provider authorization still applies. Direct ORM creation, UI/bulk paths, token-specific authority, role separation, lock ordering under broader production workloads and recovery remain unqualified. Full native testing of this candidate is pending at publication.

## Token-bound native fixture grant candidate

The isolated grant table now binds the exact native API token UUID, actor, workspace and project. At serializer admission, use only the authenticated request context, lock and revalidate the token row, require active/unexpired status and matching actor and any configured workspace, then lock the exact grant row within the same transaction. A different token for the same user cannot inherit the designated grant. Synthetic native cases cover the alternate key, ordinary write preservation, workspace-bound grant and wrong-workspace refusal. These are fixture-only changes: token/grant lifecycle, other API/UI/bulk routes, provider wiring and production migration/recovery remain unqualified. No production configuration or real token is included. Native test results must be recorded separately; passing offline tests does not establish write admission.

## Token lifecycle race candidate

Recheck token expiration after obtaining the grant-row lock, because waiting for that lock may consume the token lifetime even when the token row itself is locked. The native fixture exercises disable after successful authentication before token admission, denial while disabled, explicit reenable, and expiry during actual grant-lock contention with PostgreSQL blocking evidence. No unauthorized reserved row may persist. These are synthetic fixture changes, not production provider integration; native execution results must be recorded separately. Token lifecycle changes for ordinary writes and other entry points are not qualified by these tests.
