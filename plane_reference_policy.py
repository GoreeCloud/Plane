"""Pure reference admission policy for a future Plane provider integration.

No I/O, credentials, request parsing, or database mutation. The calling
provider must supply authenticated identity and effective persisted state.
"""
from dataclasses import dataclass
import re
from uuid import UUID

RESERVED_SOURCE = "integration-managed"
REFERENCE = re.compile(r"REF-[A-Z0-9][A-Z0-9-]{2,73}", re.ASCII)


def canonical_uuid(value):
    if not isinstance(value, str):
        raise ValueError("invalid identity")
    try:
        if str(UUID(value)) != value:
            raise ValueError("invalid identity")
    except ValueError:
        raise ValueError("invalid identity") from None
    return value


@dataclass(frozen=True)
class Scope:
    actor: str
    workspace: str
    project: str

    def __post_init__(self):
        for value in (self.actor, self.workspace, self.project):
            canonical_uuid(value)


@dataclass(frozen=True)
class Reference:
    source: str | None
    value: str | None

    def __post_init__(self):
        for field in (self.source, self.value):
            if field is not None and (not isinstance(field, str) or
                                      not field or len(field) > 255 or
                                      any(ord(c) < 32 or ord(c) == 127 for c in field)):
                raise ValueError("invalid reference field")

    @property
    def reserved(self):
        return self.source is not None and self.source.strip().casefold() == RESERVED_SOURCE

    @property
    def canonical(self):
        return self.source == RESERVED_SOURCE and isinstance(self.value, str) and bool(REFERENCE.fullmatch(self.value))


def authorize_reference(scope, grants, proposed, *, previous=None):
    """Return a stable decision for reference admission only.

    previous=None denotes create; updates MUST pass the actual persisted
    reference and the complete effective proposed reference. Grants are
    trusted server-side Scope values, never request-body values. No decision
    here grants permission for any other operation, including normal edits.
    """
    if not isinstance(scope, Scope) or not isinstance(proposed, Reference):
        raise ValueError("invalid admission input")
    if previous is not None and not isinstance(previous, Reference):
        raise ValueError("invalid previous reference")
    if not isinstance(grants, frozenset) or any(not isinstance(g, Scope) for g in grants):
        raise ValueError("invalid trusted grants")
    if previous is not None and previous.reserved:
        if not previous.canonical or proposed != previous:
            return "deny-immutable-reference"
        return "allow-unchanged-reference"
    if not proposed.reserved:
        return "allow-ordinary-reference"
    if not proposed.canonical:
        return "deny-noncanonical-reference"
    if previous is not None:
        return "deny-reference-adoption"
    if scope not in grants:
        return "deny-missing-grant"
    return "allow-reserved-create"
