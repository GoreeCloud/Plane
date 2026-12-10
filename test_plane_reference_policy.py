import unittest
from uuid import UUID
from plane_reference_policy import Scope, Reference, authorize_reference, RESERVED_SOURCE


def ident(n):
    return str(UUID(int=n))


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.scope = Scope(ident(1), ident(2), ident(3))
        self.grants = frozenset({self.scope})
        self.ref = Reference(RESERVED_SOURCE, "REF-ABC")
        self.ordinary = Reference(None, None)

    def decision(self, scope=None, ref=None, previous=None, grants=None):
        return authorize_reference(scope or self.scope,
                                   self.grants if grants is None else grants,
                                   ref or self.ref, previous=previous)

    def test_granted_create(self):
        self.assertEqual(self.decision(), "allow-reserved-create")

    def test_ordinary_member_without_grant(self):
        self.assertEqual(self.decision(grants=frozenset()), "deny-missing-grant")

    def test_scope_is_exact(self):
        for n in range(3):
            ids = [ident(1), ident(2), ident(3)]
            ids[n] = ident(9)
            with self.subTest(field=n):
                self.assertEqual(self.decision(scope=Scope(*ids)), "deny-missing-grant")

    def test_aliases_and_malformed_values(self):
        for ref in (Reference("INTEGRATION-MANAGED", "REF-ABC"),
                    Reference(" integration-managed ", "REF-ABC"),
                    Reference(RESERVED_SOURCE, "ref-abc"),
                    Reference(RESERVED_SOURCE, None)):
            with self.subTest(ref=ref):
                self.assertEqual(self.decision(ref=ref), "deny-noncanonical-reference")

    def test_no_adoption(self):
        self.assertEqual(self.decision(previous=self.ordinary), "deny-reference-adoption")

    def test_no_change_or_removal(self):
        for ref in (self.ordinary, Reference(RESERVED_SOURCE, "REF-XYZ"),
                    Reference("other", "REF-ABC")):
            self.assertEqual(self.decision(ref=ref, previous=self.ref), "deny-immutable-reference")

    def test_unchanged_reference(self):
        self.assertEqual(self.decision(previous=self.ref, grants=frozenset()), "allow-unchanged-reference")

    def test_ordinary_create(self):
        self.assertEqual(self.decision(ref=self.ordinary, grants=frozenset()), "allow-ordinary-reference")

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            Scope("not-uuid", ident(2), ident(3))
        with self.assertRaises(ValueError):
            self.decision(grants={self.scope})
        with self.assertRaises(ValueError):
            Reference(RESERVED_SOURCE, "REF-A\nB")


if __name__ == "__main__":
    unittest.main()
