"""Candidate DRF serializer admission seam; requires trusted provider wiring.

Call after upstream permissions, inside the write transaction, with a locked
persisted instance (updates) and server-derived grants. No writes performed.
"""
from collections.abc import Mapping
from uuid import UUID
from plane_reference_policy import Scope, Reference, authorize_reference


def identity(value):
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, str):
        return value
    raise ValueError("invalid provider identity")


def evaluate(request, serializer, project, grants, *, locked_instance=None):
    """Return reference decision; caller must stop on denial or exception.

    Does not authenticate requests or acquire locks itself. A validated
    serializer and an independently authenticated, authorized request are
    required. Never expose this function as an authentication API.
    """
    if getattr(request.user, "is_authenticated", False) is not True:
        return "deny-unauthenticated"
    scope = Scope(identity(request.user.id), identity(project.workspace_id),
                  identity(project.pk))
    fields = serializer.validated_data
    if not isinstance(fields, Mapping):
        raise ValueError("validated serializer data required")
    if serializer.instance is not locked_instance:
        raise ValueError("serializer and locked instance differ")
    old = None
    if locked_instance is not None:
        if (identity(locked_instance.workspace_id), identity(locked_instance.project_id)) != (scope.workspace, scope.project):
            return "deny-instance-scope"
        old = Reference(locked_instance.external_source, locked_instance.external_id)
    proposed = Reference(fields.get("external_source", old.source if old else None),
                         fields.get("external_id", old.value if old else None))
    return authorize_reference(scope, grants, proposed, previous=old)
