"""Offline transactional reference-registration fixture; not a Plane migration.

SQLite models the admission invariant with synthetic records only. Production
requires the same invariant in Plane's own database transaction and API.
"""
import sqlite3
from plane_reference_policy import Scope, Reference, authorize_reference, canonical_uuid

SCHEMA = """
CREATE TABLE grants (
 actor TEXT NOT NULL, workspace TEXT NOT NULL, project TEXT NOT NULL,
 PRIMARY KEY (actor, workspace, project)
);
CREATE TABLE registrations (
 workspace TEXT NOT NULL, source TEXT NOT NULL, reference TEXT NOT NULL,
 project TEXT NOT NULL, actor TEXT NOT NULL, item TEXT NOT NULL UNIQUE,
 PRIMARY KEY (workspace, source, reference)
);
"""


def register(connection, scope, reference, item):
    """Return created, replay, conflict or a denial without disclosing a row.

    Scope and item are trusted provider-derived values, not raw request data.
    Grants must be provisioned independently. No update/delete operation is
    exposed. A replay is successful only for the exact existing item and scope.
    """
    if not isinstance(scope, Scope) or not isinstance(reference, Reference):
        raise ValueError("invalid registration input")
    canonical_uuid(item)
    if not reference.reserved:
        return "deny-outside-namespace"
    if connection.in_transaction:
        raise ValueError("fixture requires an idle connection")
    connection.execute("BEGIN IMMEDIATE")
    try:
        grant = connection.execute(
            "SELECT 1 FROM grants WHERE actor=? AND workspace=? AND project=?",
            (scope.actor, scope.workspace, scope.project)).fetchone()
        decision = authorize_reference(
            scope, frozenset({scope}) if grant else frozenset(), reference)
        if decision != "allow-reserved-create":
            connection.rollback()
            return decision
        existing = connection.execute(
            "SELECT project,actor,item FROM registrations WHERE workspace=? AND source=? AND reference=?",
            (scope.workspace, reference.source, reference.value)).fetchone()
        if existing is not None:
            connection.rollback()
            return "replay" if tuple(existing) == (scope.project, scope.actor, item) else "conflict"
        try:
            connection.execute(
                "INSERT INTO registrations(workspace,source,reference,project,actor,item) VALUES (?,?,?,?,?,?)",
                (scope.workspace, reference.source, reference.value, scope.project, scope.actor, item))
        except sqlite3.IntegrityError:
            connection.rollback()
            return "conflict"
        connection.commit()
        return "created"
    except BaseException:
        connection.rollback()
        raise
