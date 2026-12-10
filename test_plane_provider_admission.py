import unittest
from types import SimpleNamespace as Obj
from uuid import UUID
from plane_reference_policy import Scope, RESERVED_SOURCE
from plane_provider_admission import evaluate

def uid(n):
    return UUID(int=n)

class ProviderAdmission(unittest.TestCase):
    def setUp(self):
        self.request = Obj(user=Obj(id=uid(1), is_authenticated=True),
                           data={"actor": str(uid(9))})
        self.project = Obj(pk=uid(3), workspace_id=uid(2))
        self.grants = frozenset({Scope(str(uid(1)), str(uid(2)), str(uid(3)))})
        self.fields = {"external_source": RESERVED_SOURCE, "external_id": "REF-ABC"}

    def decision(self, fields=None, instance=None):
        s = Obj(instance=instance, validated_data=self.fields if fields is None else fields)
        return evaluate(self.request, s, self.project, self.grants, locked_instance=instance)

    def instance(self, source=None, value=None):
        return Obj(workspace_id=uid(2), project_id=uid(3), external_source=source, external_id=value)

    def test_authenticated_create_ignores_payload_actor(self):
        self.assertEqual(self.decision(), "allow-reserved-create")
        self.request.user.id = uid(9)
        self.request.data["actor"] = str(uid(1))
        self.assertEqual(self.decision(), "deny-missing-grant")

    def test_anonymous(self):
        self.request.user.is_authenticated = False
        self.assertEqual(self.decision(), "deny-unauthenticated")

    def test_source_only_adoption(self):
        self.assertEqual(self.decision({"external_source": RESERVED_SOURCE}, self.instance("ordinary","REF-ABC")), "deny-reference-adoption")

    def test_source_only_removal(self):
        self.assertEqual(self.decision({"external_source": None}, self.instance(RESERVED_SOURCE,"REF-ABC")), "deny-immutable-reference")

    def test_partial_no_reference_change(self):
        self.assertEqual(self.decision({"name":"fictional"}, self.instance(RESERVED_SOURCE,"REF-ABC")), "allow-unchanged-reference")

    def test_foreign_instance(self):
        i = self.instance()
        i.project_id = uid(4)
        self.assertEqual(self.decision({}, i), "deny-instance-scope")

    def test_mismatched_serializer_instance(self):
        with self.assertRaises(ValueError):
            evaluate(self.request, Obj(instance=self.instance(),validated_data={}), self.project, self.grants)

    def test_invalid_validated_data(self):
        with self.assertRaises(ValueError):
            self.decision([])
