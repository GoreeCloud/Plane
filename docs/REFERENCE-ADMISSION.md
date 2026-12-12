# Reference admission policy (development)

| Document control | Value |
| --- | --- |
| Internal document revision | rev.4 |
| External document version | Not assigned |
| Last edited | 2026-12-12T10:25:21+00:00 |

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

## Native project creation qualification candidate

Separate project POST/GET qualification exercises normalized identifiers, exact UUID readback, creator membership and default states, duplicate name/identifier conflicts, independent workspace reuse, actor permissions and concurrent insert collisions. It records native workspace-bound key behavior and the existing workspace-visible default. A test-only project admission wrapper locks and revalidates the exact authenticated token and eligible workspace membership before invoking native creation, and rejects a bound key outside its workspace or a membership revoked after the initial permission check. The native fixture must pass separately; this is not a production patch, project registration tool, new authorization grant, private-project policy, or deployment. Project deletion, uncertain-write recovery, visibility policy and production admission remain separate gates.


## Reserved work-item membership revalidation candidate

The native fixture now resolves the designated token, active eligible workspace and project membership, and exact grant under row locks within the same save transaction, in that order. A stale grant alone cannot authorize a reserved create after access removal or project role downgrade. The membership checks constrain reserved-reference grants, not ordinary write authorization. Token expiry is still rechecked after waiting for the grant. This adds a synthetic policy requirement for active workspace membership as well as native project membership; it is not a deployed provider permission.

Qualification: 25 offline tests and shell syntax passed. Exact fixture source SHA-256 07564af943daa52d01199fefbad4080725e8ac2bc8770b1b2449258ffd9336c7 completed current-model native API testing (exit 0, 17.70 seconds). Three paused-after-permission requests were refused with HTTP 403 after project membership removal, project role downgrade, and workspace membership removal; no reserved records persisted. Eligible grant before and restored membership after returned 201. Prior project creation, duplicate, token lifecycle and grant revocation assertions passed; completion and cleanup markers present, no labelled disposable containers remained. The native baseline also permitted a workspace-bound key to create a project in another workspace (201); the existing guarded candidate denied that route (403). No production data or service contacted. Full historical replay of this new revision, bounded lock timeout behavior, all mutation routes, provider wiring, and recovery remain open.


## Bounded admission lock contention candidate

The synthetic serializer transaction sets local PostgreSQL lock_timeout (6 seconds) and statement_timeout (15 seconds). The lock budget is per lock and the statement budget is per statement, not an end-to-end request deadline. After atomic rollback, SQLSTATE 55P03 and 57014 map to a generic HTTP 503 with instructions to verify outcome before a new write. Other errors propagate; no automatic retry. This is fixture-only behavior, not a production configuration change.

Exact fixture SHA-256 f0c5493e4cb34b1b33e4471d725d54383c4c99a0b40ece9b17458fe479ee6107: 25 offline tests passed, syntax checks passed, native current-model fixture exited 0 in 25.26 seconds with both completion and cleanup markers and zero labelled disposable containers remaining. Actual PostgreSQL blocker observed; held grant returned 503 in 6.07 seconds before release; no timed-out record persisted; a later distinct authorized write returned 201. Earlier assertions passed. Statement-timeout cancellation, cumulative transaction latency, other routes, historical replay of this revision and production integration/recovery remain unqualified.


## Native statement cancellation rollback

The current-model fixture now inserts a synthetic work item inside the actual serializer transaction and observes it before forcing a real PostgreSQL statement timeout. The configured 15-second limit cancels the statement; the native wrapper returns HTTP 503 after rollback. The UUID and reserved reference are absent in the database, independent API GET returns 404, and a distinct authorized write returns 201. No automatic retry occurs.

Exact fixture SHA-256 4c210104b230f1ef23fa0bbb19e3375dda0bb1021c008a2c710542f4bf37c2c4: 25 offline tests and syntax checks passed; complete current-model native fixture exit 0 in 40.08 seconds, statement cancellation 15.05 seconds, held grant lock refusal 6.07 seconds. Completion and cleanup markers observed; zero labelled fixtures remained. This is a test-only fault injection, not production wiring or a claim about external side effects; Celery is mocked. Historical replay of this revision, cumulative transaction deadline, all routes and production migration/recovery remain unqualified.
