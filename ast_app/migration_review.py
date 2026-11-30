"""Offline review of independent AST databases before any central cutover."""
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from .database import Database, SCHEMA_VERSION
from .web_sync import SYNC_SETTING_KEYS

# Keys identify review candidates, never prove that two records are identical.
# Include relationships by business key, not by the originating PC's row ID.
TABLES = {
    "customers": ("customer_number",),
    "employees": ("code",),
    "periods": ("employee_id", "start"),
    "entries": ("period_id", "day", "kind"),
    "time_records": ("employee_id", "day"),
    "invoices": ("number",),
    "payments": ("invoice_id", "day", "amount"),
    "salaries": ("employee_id", "year"),
    "payroll_records": ("employee_id", "year", "month"),
    "employment_references": ("employee_id", "reference_type", "issue_date"),
    "applicants": ("source_id",),
    "applicant_files": ("applicant_id", "source_ref", "original_name"),
    "settings": ("key",),
}
REFERENCES = {
    "employee_id": "employees", "customer_id": "customers",
    "period_id": "periods", "invoice_id": "invoices", "applicant_id": "applicants",
}
AMBIGUOUS_TABLES = {"entries", "payments", "employment_references", "applicant_files"}


def read_backup(path, scratch):
    """Normalise a private copy via AST's existing schema migrations."""
    path = Path(path).resolve(strict=True)
    with TemporaryDirectory(prefix="ast-review-", dir=scratch) as folder:
        copy = Path(folder) / "review.sqlite3"
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source:
            source.execute("PRAGMA trusted_schema=OFF")
            version = source.execute("PRAGMA user_version").fetchone()[0]
            tables = {row[0] for row in source.execute(
                "SELECT name FROM sqlite_schema WHERE type='table'"
            )}
            required = {"settings", "customers", "employees", "periods", "entries",
                        "invoices", "payments", "salaries", "audit_log"}
            if not 1 <= version <= SCHEMA_VERSION or not required <= tables:
                raise ValueError("Die Datei ist keine unterstützte AST-Sicherung.")
            if source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Die AST-Sicherung ist beschädigt.")
            if source.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("Die AST-Sicherung enthält ungültige Verknüpfungen.")
            # Database runs its normal migrations on the copy. Never execute
            # triggers or virtual tables supplied by an imported database.
            if source.execute(
                "SELECT 1 FROM sqlite_schema WHERE type IN ('trigger','view') "
                "OR sql LIKE 'CREATE VIRTUAL TABLE%'"
            ).fetchone():
                raise ValueError("Die Sicherung enthält unbekannte Datenbankobjekte.")
            with closing(sqlite3.connect(copy)) as destination:
                source.backup(destination)
        db = Database(copy)
        try:
            data = {table: db.rows(f"SELECT * FROM {table}") for table in TABLES}
            data["settings"] = [row for row in data["settings"] if row["key"] in SYNC_SETTING_KEYS]
            recent = db.one("SELECT MAX(at) AS at FROM audit_log")
            return Backup(path.name, version, recent["at"], data)
        finally:
            db.close()


@dataclass(frozen=True)
class Backup:
    name: str
    schema: int
    last_audit_at: str | None
    tables: dict


@dataclass(frozen=True)
class Difference:
    table: str
    key: tuple
    status: str
    main: tuple
    other: tuple


def _index(backup):
    ids = {}
    indexed = {}
    for table, fields in TABLES.items():
        groups = defaultdict(list)
        for source in backup.tables[table]:
            row = {field: ids[REFERENCES[field]][value] if field in REFERENCES else value
                   for field, value in source.items() if field not in ("id", "local_path")}
            if table == "customers" and not row["customer_number"].strip():
                key = ("name", row["name"].strip().casefold())
            else:
                key = tuple(row[field].strip().casefold() if isinstance(row[field], str)
                            else row[field] for field in fields)
            if "id" in source:
                ids.setdefault(table, {})[source["id"]] = key
            groups[key].append(row)
        indexed[table] = groups
    return indexed


def compare(main, other):
    """Compare every shared table against the explicitly selected main source."""
    baseline, incoming = _index(main), _index(other)
    differences = []
    for table in TABLES:
        possible_duplicates = _possible_employee_duplicates(baseline[table], incoming[table]) if table == "employees" else set()
        for key in sorted(baseline[table].keys() | incoming[table].keys(), key=repr):
            left = tuple(baseline[table].get(key, ()))
            right = tuple(incoming[table].get(key, ()))
            if len(left) > 1 or len(right) > 1 or key in possible_duplicates:
                status = "Mögliches Duplikat"
            elif left and right:
                ignored = {"updated"}  # Clocks cannot determine which values win.
                if {k: v for k, v in left[0].items() if k not in ignored} == {
                    k: v for k, v in right[0].items() if k not in ignored
                }:
                    continue
                status = "Unterschiedliche Werte"
            else:
                status = "Nur im Hauptbestand" if left else "Nur im Vergleichsbestand"
            if table in AMBIGUOUS_TABLES and right and not left and len(right) == 1:
                status = "Mögliche zusätzliche Buchung oder Dokumentreferenz"
            differences.append(Difference(table, key, status, left, right))
    return differences


def _possible_employee_duplicates(baseline, incoming):
    def fingerprints(row):
        ahv = "".join(filter(str.isdecimal, row["ahv"]))
        if len(ahv) == 13:
            yield ("ahv", ahv)
        if row["birth_date"]:
            yield ("person", row["first_name"].strip().casefold(),
                   row["last_name"].strip().casefold(), row["birth_date"])

    primary_keys = defaultdict(set)
    for key, rows in baseline.items():
        for row in rows:
            for fingerprint in fingerprints(row):
                primary_keys[fingerprint].add(key)
    return {key for key, rows in incoming.items() for row in rows
            if any(primary_keys[fingerprint] - {key} for fingerprint in fingerprints(row))}


def export_backup(db, path):
    """Reserve a new filename so an existing backup cannot be overwritten."""
    target = Path(path).resolve()
    with target.open("xb"):
        pass
    try:
        return db.backup(target)
    except Exception:
        target.unlink()
        raise


def can_adopt(difference):
    return (difference.table not in AMBIGUOUS_TABLES and len(difference.other) == 1
            and difference.status in {"Nur im Vergleichsbestand", "Unterschiedliche Werte"})


def build_candidate(main, selections):
    """Build a proposed dataset from explicitly selected, unambiguous differences."""
    tables = _index(main)
    adopted = set()
    for item in selections:
        identity = (item.table, item.key)
        if not can_adopt(item) or identity in adopted:
            raise ValueError("Ein Datensatz darf nur aus einer eindeutigen Quelle übernommen werden.")
        if tuple(tables[item.table].get(item.key, ())) != item.main:
            raise ValueError("Die Freigabe gehört zu einem anderen Hauptbestand.")
        tables[item.table][item.key] = list(item.other)
        adopted.add(identity)
    _validate_candidate(tables)
    return tables


def _validate_candidate(tables):
    keys_by_person = defaultdict(list)
    for group in tables["periods"].values():
        for row in group:
            keys_by_person[row["employee_id"]].append(row)
    for periods in keys_by_person.values():
        periods.sort(key=lambda row: row["start"])
        for earlier, later in zip(periods, periods[1:]):
            if earlier["end"] >= later["start"]:
                raise ValueError("Der Entwurf enthält überlappende Arbeitsperioden.")
            if any(later[field] for field in ("opening", "opening_sick", "opening_accident")):
                raise ValueError("Nur die erste Arbeitsperiode darf Startsalden enthalten.")
    for entries in tables["entries"].values():
        for record in entries:
            group = tables["periods"].get(record["period_id"], [])
            if len(group) != 1 or not group[0]["start"] <= record["day"] <= group[0]["end"]:
                raise ValueError("Eine Buchung liegt ausserhalb ihrer Arbeitsperiode.")
    paid = defaultdict(int)
    for payments in tables["payments"].values():
        for payment in payments:
            paid[payment["invoice_id"]] += payment["amount"]
    for key, invoices in tables["invoices"].items():
        if len(invoices) == 1 and paid[key] > invoices[0]["amount"]:
            raise ValueError("Eine Rechnung ist kleiner als die Summe ihrer Zahlungen.")


def save_candidate(tables, path):
    """Write a standalone SQLite candidate. Existing files are never replaced."""
    target = Path(path).resolve()
    with target.open("xb"):
        pass
    try:
        with closing(Database(target)) as db, db.conn:
            ids = {}
            for table, groups in tables.items():
                for key, rows in groups.items():
                    if len(rows) != 1 and table in REFERENCES.values():
                        raise ValueError(f"Der Bereich {table} enthält mehrdeutige Zuordnungen.")
                    for row in rows:
                        values = {}
                        for field, value in row.items():
                            if field in REFERENCES:
                                try:
                                    value = ids[REFERENCES[field]][value]
                                except KeyError as exc:
                                    raise ValueError("Eine verknüpfte Person, Periode oder Rechnung "
                                                     "fehlt in der Auswahl.") from exc
                            values[field] = value
                        if table == "applicant_files":
                            values["local_path"] = ""
                        columns = ",".join(values)
                        placeholders = ",".join("?" for _ in values)
                        result = db.conn.execute(
                            f"INSERT INTO {table} ({columns}) VALUES ({placeholders})",
                            tuple(values.values()),
                        )
                        ids.setdefault(table, {})[key] = result.lastrowid
    except Exception:
        target.unlink()
        raise
    return target
