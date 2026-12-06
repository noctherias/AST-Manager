from contextlib import closing
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from ast_app.central_sync import CentralSyncConflict, CentralSyncError
from ast_app.database import Database
from ast_app.shared_data import fingerprint, snapshot, synchronize


class LocalServer:
    def __init__(self):
        self.head = {"workspace": "a" * 32, "revision": 0, "digest": ""}
        self.data = None

    def data_head(self, token):
        return self.head.copy()

    def data_read(self, token):
        return {**self.head, "data": deepcopy(self.data)}

    def data_write(self, token, revision, data, digest):
        if revision != self.head["revision"]:
            raise CentralSyncConflict("Stale revision")
        self.data = deepcopy(data)
        self.head.update(revision=revision + 1, digest=digest)
        return self.head.copy()


class SharedDataTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.first = self.enterContext(closing(Database(Path(directory) / "a.db")))
        self.second = self.enterContext(closing(Database(Path(directory) / "b.db")))
        self.server = LocalServer()
        with self.first.conn:
            self.first.conn.execute(
                "INSERT INTO employees(code,first_name,last_name,kind,hired) "
                "VALUES ('TEST-1','Mia','Test','employee','2025-05-01')"
            )
            self.first.conn.execute(
                "INSERT INTO time_records(employee_id,day,worked_minutes,code,rapport_number) "
                "VALUES (1,'2026-11-30',60,'Z','R-123')"
            )
            self.first.conn.execute(
                "INSERT INTO payroll_records(employee_id,year,month,gross,bvg_mode,bvg_amount,updated) "
                "VALUES (1,2026,11,500000,'fixed',23800,'2026-11-30')"
            )
        self.first.save_settings({"company": "Muster AG", "web_sync_password": "first-secret"})
        self.second.save_settings({"web_sync_password": "second-secret"})

    def sync(self, db, **options):
        return synchronize(db, self.server, "token", **options)

    def test_initialization_then_automatic_changes_on_two_workplaces(self):
        with self.assertRaises(CentralSyncError):
            self.sync(self.first)
        self.assertEqual(self.sync(self.first, initialize=True), (1, False))
        self.assertEqual(self.sync(self.second), (1, True))
        self.assertEqual(snapshot(self.first), snapshot(self.second))
        self.assertEqual(self.second.settings()["web_sync_password"], "second-secret")
        self.assertNotIn("secret", str(self.server.data))
        with self.second.conn:
            self.second.conn.execute("DELETE FROM time_records")
        self.assertEqual(self.sync(self.second), (2, False))
        self.assertEqual(self.sync(self.first), (2, True))
        self.assertEqual(self.first.rows("SELECT * FROM time_records"), [])

    def test_simultaneous_changes_are_preserved_and_independent_database_cannot_join(self):
        self.sync(self.first, initialize=True)
        self.second.save_settings({"company": "Andere AG"})
        with self.assertRaises(CentralSyncConflict):
            self.sync(self.second)
        self.second.save_settings({"company": ""})
        self.sync(self.second)
        self.first.save_settings({"company": "Erster Stand AG"})
        self.second.save_settings({"company": "Zweiter Stand AG"})
        self.sync(self.first)
        with self.assertRaises(CentralSyncConflict):
            self.sync(self.second)
        self.assertEqual(self.second.settings()["company"], "Zweiter Stand AG")
        self.assertEqual(self.server.data["settings"]["company"], "Erster Stand AG")

    def test_invalid_incoming_records_rollback_including_revision(self):
        self.sync(self.first, initialize=True)
        self.sync(self.second)
        self.server.data["tables"]["time_records"][0]["employee_id"] = 9
        self.server.head.update(revision=2, digest=fingerprint(self.server.data))
        with self.assertRaises(CentralSyncError):
            self.sync(self.second)
        self.assertEqual(self.second.settings()["central_data_revision"], "1")
        self.assertEqual(self.second.one("SELECT employee_id FROM time_records")["employee_id"], 1)
