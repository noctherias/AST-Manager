"""Shared desktop data and revision-checked synchronization."""
import hashlib
import json
import sqlite3

from .central_sync import CentralSyncConflict, CentralSyncError
from .database import SCHEMA_VERSION
from .web_sync import SYNC_SETTING_KEYS

# Parents precede dependent tables for applying a central snapshot.
BUSINESS_TABLES = (
    "customers", "employees", "periods", "entries", "time_records", "invoices", "payments",
    "salaries", "payroll_records", "employment_references", "applicants", "applicant_files",
)
MAX_DATA_BYTES = 8 * 1024 * 1024


def snapshot(db):
    tables = {table: db.rows(f"SELECT * FROM {table} ORDER BY id") for table in BUSINESS_TABLES}
    for record in tables["applicant_files"]:
        del record["local_path"]
    settings = db.settings()
    return {"schema": SCHEMA_VERSION, "tables": tables,
            "settings": {key: settings.get(key, "") for key in SYNC_SETTING_KEYS}}


def fingerprint(data):
    encoded = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def local_state(db):
    # Read revision metadata and all tables from one SQLite snapshot.
    with db.conn:
        db.conn.execute("BEGIN")
        settings = db.settings()
        data = snapshot(db)
    return settings, data


def is_empty(data):
    return not any(data["tables"].values()) and not any(data["settings"].values())


def validate_dataset(db, data):
    if (not isinstance(data, dict) or data.keys() != {"schema", "tables", "settings"}
            or data["schema"] != SCHEMA_VERSION or not isinstance(data["tables"], dict)
            or data["tables"].keys() != set(BUSINESS_TABLES)
            or not isinstance(data["settings"], dict) or data["settings"].keys() != set(SYNC_SETTING_KEYS)
            or any(not isinstance(value, str) for value in data["settings"].values())):
        raise CentralSyncError("Der zentrale Datenstand passt nicht zu dieser Programmversion.")
    for table in BUSINESS_TABLES:
        columns = {row["name"]: row["type"] for row in db.rows(f"PRAGMA table_info({table})")}
        if table == "applicant_files":
            del columns["local_path"]
        rows = data["tables"][table]
        if not isinstance(rows, list):
            raise CentralSyncError("Der zentrale Datenstand enthält ungültige Tabellen.")
        last = 0
        for row in rows:
            if (not isinstance(row, dict) or row.keys() != columns.keys()
                    or type(row["id"]) is not int or row["id"] <= last):
                raise CentralSyncError("Der zentrale Datenstand enthält ungültige Datensätze.")
            last = row["id"]
            for name, datatype in columns.items():
                value = row[name]
                expected = int if datatype == "INTEGER" else str
                if value is not None and type(value) is not expected:
                    raise CentralSyncError("Der zentrale Datenstand enthält ungültige Werte.")


def save_state(db, workspace, revision, digest):
    db.conn.executemany(
        "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (("central_data_workspace", workspace), ("central_data_revision", str(revision)),
         ("central_data_digest", digest)),
    )


def apply_remote(db, workspace, before, revision, data, digest):
    validate_dataset(db, data)
    if fingerprint(data) != digest:
        raise CentralSyncError("Der zentrale Datenstand wurde unvollständig übertragen.")
    try:
        with db.conn:
            db.conn.execute("BEGIN IMMEDIATE")
            if fingerprint(snapshot(db)) != before:
                raise CentralSyncConflict("Lokale Änderungen sind eingegangen. Der Abgleich wird erneut geprüft.")
            local_files = {
                (row["id"], row["applicant_id"], row["source_ref"], row["original_name"]): row["local_path"]
                for row in db.rows("SELECT * FROM applicant_files")
            }
            # Restore tables in foreign-key order, with one transaction for the
            # records and cursor. SQLite checks all constraints before commit.
            for table in reversed(BUSINESS_TABLES):
                db.conn.execute(f"DELETE FROM {table}")
            for table in BUSINESS_TABLES:
                for row in data["tables"][table]:
                    if table == "applicant_files":
                        key = (row["id"], row["applicant_id"], row["source_ref"], row["original_name"])
                        row = {**row, "local_path": local_files.get(key, "")}
                    db.conn.execute(
                        f"INSERT INTO {table}({','.join(row)}) VALUES({','.join('?' for _ in row)})",
                        tuple(row.values()),
                    )
            db.conn.executemany(
                "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                data["settings"].items(),
            )
            save_state(db, workspace, revision, digest)
    except sqlite3.Error as error:
        raise CentralSyncError("Der zentrale Datenstand konnte nicht vollständig übernommen werden.") from error


def synchronize(db, client, token, *, initialize=False, apply=apply_remote):
    settings, data = local_state(db)
    if settings.get("web_sync_enabled") == "1":
        raise CentralSyncError("Bitte zuerst die bisherige Web-Synchronisation ausschalten.")
    digest = fingerprint(data)
    head = client.data_head(token)
    workspace, revision, remote_digest = head["workspace"], head["revision"], head["digest"]
    if initialize and revision:
        raise CentralSyncError("Der zentrale Hauptbestand ist bereits eingerichtet.")
    previous_workspace = settings.get("central_data_workspace")
    if previous_workspace and previous_workspace != workspace:
        raise CentralSyncConflict("Dieser Arbeitsplatz gehört bereits zu einem anderen zentralen Datenbestand.")
    previous_digest = settings.get("central_data_digest")
    previous_revision = int(settings.get("central_data_revision", "0"))
    if previous_revision > revision:
        raise CentralSyncConflict("Der Server meldet einen älteren Stand als dieser Arbeitsplatz.")
    if not revision:
        if not initialize or previous_workspace:
            raise CentralSyncError("Der zentrale Bestand wartet auf die einmalige Initialisierung.")
        saved = client.data_write(token, revision, data, digest)
    elif digest == remote_digest:
        # Also covers retries if the server committed but its response was lost.
        saved = head
    elif previous_digest and previous_revision == revision and previous_digest == remote_digest:
        saved = client.data_write(token, revision, data, digest)
    elif (previous_digest == digest or (not previous_workspace and is_empty(data))):
        latest = client.data_read(token)
        if latest["workspace"] != workspace or latest["revision"] < revision:
            raise CentralSyncError("Der zentrale Datenstand hat sich beim Lesen geändert.")
        apply(db, workspace, digest, latest["revision"], latest.get("data"), latest["digest"])
        return latest["revision"], True
    else:
        raise CentralSyncConflict(
            "Server und Arbeitsplatz haben unterschiedliche Änderungen. Beide Datenstände bleiben erhalten.")
    if saved["workspace"] != workspace or saved["revision"] < revision or saved["digest"] != digest:
        raise CentralSyncError("Der Server hat den gespeicherten Datenstand nicht bestätigt.")
    with db.conn:
        save_state(db, workspace, saved["revision"], digest)
    return saved["revision"], False
