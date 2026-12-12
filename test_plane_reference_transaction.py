import concurrent.futures
from contextlib import closing
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from uuid import UUID

from plane_reference_policy import Scope, Reference, RESERVED_SOURCE
from plane_reference_transaction import SCHEMA, register


def ident(n):
    return str(UUID(int=n))


class TransactionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "fixture.sqlite"
        self.a = Scope(ident(1), ident(2), ident(3))
        self.b = Scope(ident(1), ident(2), ident(4))
        self.foreign = Scope(ident(1), ident(5), ident(6))
        self.member = Scope(ident(7), ident(2), ident(3))
        self.ref = Reference(RESERVED_SOURCE, "REF-ABC")
        with closing(self.connect()) as db, db:
            db.executescript(SCHEMA)
            db.executemany("INSERT INTO grants VALUES (?,?,?)",
                           [(s.actor, s.workspace, s.project) for s in (self.a, self.b, self.foreign)])

    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        return db

    def submit(self, scope, n, ref=None):
        with self.connect() as db:
            return register(db, scope, ref or self.ref, ident(n))

    def count(self):
        with self.connect() as db:
            return db.execute("SELECT count(*) FROM registrations").fetchone()[0]

    def test_member_denied(self):
        self.assertEqual(self.submit(self.member, 10), "deny-missing-grant")
        self.assertEqual(self.count(), 0)

    def test_replay_and_conflict(self):
        self.assertEqual(self.submit(self.a, 10), "created")
        self.assertEqual(self.submit(self.a, 10), "replay")
        self.assertEqual(self.submit(self.b, 11), "conflict")
        self.assertEqual(self.submit(self.a, 11), "conflict")
        self.assertEqual(self.count(), 1)

    def test_other_workspace(self):
        self.assertEqual(self.submit(self.a, 10), "created")
        self.assertEqual(self.submit(self.foreign, 11), "created")
        self.assertEqual(self.count(), 2)

    def test_revocation_denies_replay(self):
        self.assertEqual(self.submit(self.a, 10), "created")
        with self.connect() as db:
            db.execute("DELETE FROM grants WHERE project=?", (self.a.project,))
        self.assertEqual(self.submit(self.a, 10), "deny-missing-grant")
        self.assertEqual(self.count(), 1)

    def test_item_cannot_claim_second_reference(self):
        self.assertEqual(self.submit(self.a, 10), "created")
        self.assertEqual(self.submit(self.a, 10, Reference(RESERVED_SOURCE, "REF-XYZ")), "conflict")
        self.assertEqual(self.count(), 1)

    def test_concurrent_registration(self):
        barrier = threading.Barrier(2, timeout=5)
        def worker(scope, item):
            db = sqlite3.connect(self.path, timeout=5)
            try:
                barrier.wait()
                return register(db, scope, self.ref, ident(item))
            finally:
                db.close()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            one = pool.submit(worker, self.a, 10)
            two = pool.submit(worker, self.b, 11)
            self.assertEqual(sorted([one.result(10), two.result(10)]), ["conflict", "created"])
        self.assertEqual(self.count(), 1)

    def test_malformed_and_ordinary(self):
        self.assertEqual(self.submit(self.a, 10, Reference("INTEGRATION-MANAGED", "REF-ABC")), "deny-noncanonical-reference")
        self.assertEqual(self.submit(self.a, 10, Reference(None, None)), "deny-outside-namespace")
        self.assertEqual(self.count(), 0)

    def test_other_granted_actor_cannot_replay(self):
        self.assertEqual(self.submit(self.a, 10), "created")
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO grants VALUES (?,?,?)",
                       (self.member.actor, self.member.workspace, self.member.project))
        self.assertEqual(self.submit(self.member, 10), "conflict")
        self.assertEqual(self.count(), 1)
