from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from ast_app.database import Database
from ast_app.migration_review import build_candidate, compare, export_backup, read_backup, save_candidate


class MigrationReviewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def backup(self, name, employee_id, *, code="P1", minutes=510, duplicate=False):
        path = self.folder / f"{name}.sqlite3"
        with closing(Database(path)) as db:
            with db.conn:
                db.conn.execute(
                    "INSERT INTO employees(id,code,first_name,last_name,kind,hired) "
                    "VALUES (?,?,'Test','Person','employee','2025-05-01')", (employee_id, code))
                db.conn.execute(
                    "INSERT INTO time_records(employee_id,day,worked_minutes,rapport_number) "
                    "VALUES (?,'2026-11-30',?,'R-1')", (employee_id, minutes))
                db.conn.execute(
                    "INSERT INTO periods(employee_id,label,start,end,allowance) "
                    "VALUES (?,'2026','2026-01-01','2026-12-31',17300)", (employee_id,))
                for _ in range(2 if duplicate else 1):
                    db.conn.execute(
                        "INSERT INTO entries(period_id,day,kind,hours) VALUES "
                        "(1,'2026-11-30','overtime',100)")
            db.save_settings({"company": "Muster AG", "web_sync_password": "private"})
        return path

    def test_ids_differ_but_same_values_and_relationships_match(self):
        primary = read_backup(self.backup("primary", 12), self.folder)
        alternate_path = self.backup("alternate", 4)
        before = alternate_path.read_bytes()
        alternate = read_backup(alternate_path, self.folder)
        self.assertEqual(compare(primary, alternate), [])
        self.assertEqual(alternate_path.read_bytes(), before)
        self.assertEqual(alternate.tables["settings"], [{"key": "company", "value": "Muster AG"}])
        self.assertEqual(alternate.tables["time_records"][0]["rapport_number"], "R-1")

    def test_conflicts_and_duplicate_bookings_are_retained_for_review(self):
        primary = read_backup(self.backup("primary", 1), self.folder)
        alternate = read_backup(self.backup("alternate", 1, minutes=480, duplicate=True), self.folder)
        findings = {item.table: item for item in compare(primary, alternate)}
        self.assertEqual(findings["time_records"].status, "Unterschiedliche Werte")
        self.assertEqual(findings["time_records"].main[0]["worked_minutes"], 510)
        self.assertEqual(findings["time_records"].other[0]["worked_minutes"], 480)
        self.assertEqual(findings["entries"].status, "Mögliches Duplikat")
        self.assertEqual(len(findings["entries"].other), 2)

    def test_matching_local_ids_do_not_combine_distinct_employees(self):
        first = read_backup(self.backup("first", 1), self.folder)
        second = read_backup(self.backup("second", 1, code="P2"), self.folder)
        employee_findings = [item.status for item in compare(first, second) if item.table == "employees"]
        self.assertEqual(set(employee_findings), {"Nur im Hauptbestand", "Nur im Vergleichsbestand"})

    def test_identical_person_with_changed_personnel_code_needs_review(self):
        first = self.backup("first", 1)
        second = self.backup("second", 4, code="P2")
        for path in (first, second):
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute("UPDATE employees SET birth_date='1990-01-01'")
        primary, alternate = (read_backup(path, self.folder) for path in (first, second))
        item = next(item for item in compare(primary, alternate)
                    if item.table == "employees" and item.other)
        self.assertEqual(item.status, "Mögliches Duplikat")
        with self.assertRaises(ValueError):
            build_candidate(primary, [item])

    def test_export_cannot_replace_existing_backup(self):
        path = self.backup("primary", 1)
        existing = self.backup("existing", 2)
        before = existing.read_bytes()
        with closing(Database(path)) as db:
            with self.assertRaises(FileExistsError):
                export_backup(db, existing)
            exported = export_backup(db, self.folder / "exported.sqlite3")
        self.assertEqual(existing.read_bytes(), before)
        self.assertEqual(read_backup(exported, self.folder).tables["employees"][0]["id"], 1)

    def test_import_rejects_database_with_foreign_key_violation(self):
        path = self.backup("broken", 1)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("DELETE FROM employees")
        with self.assertRaisesRegex(ValueError, "Verknüpfungen"):
            read_backup(path, self.folder)

    def test_candidate_has_only_reviewed_changes_and_remaps_relationships(self):
        primary = read_backup(self.backup("primary", 12), self.folder)
        alternate = read_backup(self.backup("alternate", 4, code="P2", minutes=480), self.folder)
        findings = compare(primary, alternate)
        selections = [item for item in findings if item.other and item.table in
                      {"employees", "periods", "time_records"}]
        path = self.folder / "candidate.sqlite3"
        save_candidate(build_candidate(primary, selections), path)
        candidate = read_backup(path, self.folder)
        ids = {row["code"]: row["id"] for row in candidate.tables["employees"]}
        self.assertEqual({row["employee_id"]: row["worked_minutes"]
                          for row in candidate.tables["time_records"]},
                         {ids["P1"]: 510, ids["P2"]: 480})
        self.assertEqual(len(candidate.tables["entries"]), 1)
        self.assertEqual(len(primary.tables["employees"]), 1)

    def test_candidate_cannot_include_child_without_parent(self):
        primary = read_backup(self.backup("primary", 12), self.folder)
        alternate = read_backup(self.backup("alternate", 4, code="P2"), self.folder)
        day = next(item for item in compare(primary, alternate)
                   if item.table == "time_records" and item.other)
        path = self.folder / "candidate.sqlite3"
        with self.assertRaisesRegex(ValueError, "fehlt in der Auswahl"):
            save_candidate(build_candidate(primary, [day]), path)
        self.assertFalse(path.exists())
