# Reference admission policy (development)

`plane_reference_policy.py` is a dependency-free candidate for the provider-side external-reference admission layer. A trusted adapter must derive the authenticated actor, workspace and project from server-side authentication and authorization, load grants from trusted configuration, and pass the existing and effective proposed references on updates. Never derive grants or identity from a request body. The example namespace is fictional and not a deployment setting.

Ordinary reference operations and unchanged protected references remain subject to Plane's normal authorization. The module does not authorize editing other fields. Reserved creation requires an exact actor/workspace/project grant; noncanonical aliases, ordinary-row adoption and changes to existing reserved references are denied.

Run `python3 -B -m unittest -v` from the repository root. Tests are entirely synthetic and offline. This is not a wired provider patch. Database uniqueness, transaction-safe concurrent admission, delete/restore retention, all API/UI/bulk paths, real authentication, grant lifecycle and migration/rollback must be qualified before deployment. Do not enable production writes based on a passing policy test.

## Transaction invariant fixture

`plane_reference_transaction.py` uses an isolated SQLite fixture to demonstrate transactional grant lookup, workspace-wide uniqueness, exact actor/project/item replay, revocation and concurrent collision handling. This is not a second task store, an operational API, or an upstream migration. The production provider must enforce equivalent invariants within its own PostgreSQL transaction, including across all mutation entry points. Do not deploy the fixture or persist real records in it.
