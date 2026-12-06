import { createHash, randomBytes, scrypt, timingSafeEqual } from "node:crypto";
import { mkdirSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { promisify } from "node:util";

const derive = promisify(scrypt);
export const token = (bytes = 32) => randomBytes(bytes).toString("hex");
export const hash = value => createHash("sha256").update(value).digest("hex");
const SESSION_MS = 60 * 60_000;

export function databasePath() {
  return join(resolve(process.env.AST_SYNC_DATA_DIR || join(homedir(), ".ast-sync-node")), "ast-sync.sqlite3");
}

export function openStore(path) {
  const file = resolve(path);
  mkdirSync(join(file, ".."), { recursive: true, mode: 0o700 });
  const db = new DatabaseSync(file);
  db.exec(`
    PRAGMA busy_timeout=5000;
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS workspace (
      id INTEGER PRIMARY KEY CHECK(id=1), workspace TEXT NOT NULL, setup_hash TEXT NOT NULL DEFAULT '',
      revision INTEGER NOT NULL DEFAULT 0, digest TEXT NOT NULL DEFAULT '', payload TEXT
    ) STRICT;
    CREATE TABLE IF NOT EXISTS users (
      email TEXT PRIMARY KEY, salt TEXT NOT NULL, verifier TEXT NOT NULL,
      role TEXT NOT NULL CHECK(role IN ('admin','member'))
    ) STRICT;
    CREATE TABLE IF NOT EXISTS devices (
      device_hash TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
      active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))
    ) STRICT;
    CREATE TABLE IF NOT EXISTS sessions (
      token_hash TEXT PRIMARY KEY, email TEXT NOT NULL REFERENCES users(email) ON DELETE CASCADE,
      device_hash TEXT NOT NULL REFERENCES devices(device_hash),
      expires INTEGER NOT NULL
    ) STRICT;
    CREATE INDEX IF NOT EXISTS session_expiration ON sessions(expires);
    CREATE TABLE IF NOT EXISTS login_limits (
      key TEXT PRIMARY KEY, expires INTEGER NOT NULL, attempts INTEGER NOT NULL
    ) STRICT;
  `);
  db.prepare("INSERT OR IGNORE INTO workspace(id,workspace) VALUES(1,?)").run(token(16));
  return db;
}

export function transaction(db, work) {
  db.exec("BEGIN IMMEDIATE");
  try {
    const result = work();
    db.exec("COMMIT");
    return result;
  } catch (error) {
    db.exec("ROLLBACK");
    throw error;
  }
}

export function normalizeEmail(value) {
  const email = typeof value === "string" ? value.trim().toLowerCase() : "";
  return email.length <= 254 && /^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/.test(email) ? email : "";
}

export function validPassword(value, minimum = 1) {
  return typeof value === "string" && !value.includes("\0")
    && Buffer.byteLength(value) >= minimum && Buffer.byteLength(value) <= 256;
}

export async function credentials(password) {
  const salt = token(16);
  const verifier = (await derive(password, salt, 64)).toString("hex");
  return [salt, verifier];
}

export async function verifyPassword(password, record) {
  const salt = record?.salt || "0".repeat(32);
  const expected = Buffer.from(record?.verifier || "0".repeat(128), "hex");
  const actual = await derive(password, salt, 64);
  return timingSafeEqual(actual, expected) && Boolean(record);
}

export function beginSetup(db) {
  return transaction(db, () => {
    if (db.prepare("SELECT 1 FROM users LIMIT 1").get()) return null;
    const code = token(16);
    db.prepare("UPDATE workspace SET setup_hash=? WHERE id=1").run(hash(code));
    return code;
  });
}

export function completeSetup(db, email, passwordRecord, code) {
  return transaction(db, () => {
    const row = db.prepare("SELECT setup_hash FROM workspace WHERE id=1").get();
    if (!row.setup_hash || !timingSafeEqual(Buffer.from(row.setup_hash, "hex"), Buffer.from(hash(code), "hex"))) {
      return false;
    }
    db.prepare("INSERT INTO users VALUES(?,?,?,'admin')").run(email, ...passwordRecord);
    db.prepare("UPDATE workspace SET setup_hash='' WHERE id=1").run();
    return true;
  });
}

export function canAttemptLogin(db, address, email, now = Date.now()) {
  return transaction(db, () => {
    db.prepare("DELETE FROM login_limits WHERE expires<=?").run(now);
    const increment = db.prepare(`
      INSERT INTO login_limits VALUES(?,?,1)
      ON CONFLICT(key) DO UPDATE SET attempts=attempts+1
      RETURNING attempts
    `);
    const expiry = now + 5 * 60_000;
    if (increment.get(hash("ip:" + address), expiry).attempts > 80) return false;
    return increment.get(hash("email:" + email), expiry).attempts <= 12;
  });
}

export function deviceForLogin(db, key) {
  if (typeof key !== "string" || !/^[a-f0-9]{64}$/.test(key)) return null;
  const digest = hash(key);
  return db.prepare("SELECT device_hash FROM devices WHERE device_hash=? AND active=1").get(digest)?.device_hash;
}

export function createSession(db, email, deviceHash) {
  const raw = token();
  transaction(db, () => {
    db.prepare("DELETE FROM sessions WHERE expires<=?").run(Date.now());
    db.prepare("INSERT INTO sessions(token_hash,email,device_hash,expires) VALUES(?,?,?,?)").run(hash(raw), email, deviceHash, Date.now() + SESSION_MS);
  });
  return raw;
}

export function currentUser(db, raw) {
  if (!/^[a-f0-9]{64}$/.test(raw || "")) return null;
  return db.prepare(`
    SELECT users.email, users.role FROM users JOIN sessions ON sessions.email=users.email
    JOIN devices ON devices.device_hash=sessions.device_hash
    WHERE token_hash=? AND expires>? AND devices.active=1
  `).get(hash(raw), Date.now());
}

export function head(db) {
  return db.prepare("SELECT workspace,revision,digest FROM workspace WHERE id=1").get();
}

export function writeDataset(db, role, expectedRevision, digest, payload) {
  return transaction(db, () => {
    const current = head(db);
    if (!current.revision && role !== "admin") return { status: 403 };
    if (current.digest === digest) return { status: 200, data: current };
    if (current.revision !== expectedRevision) return { status: 409 };
    const revision = current.revision + 1;
    db.prepare("UPDATE workspace SET revision=?,digest=?,payload=? WHERE id=1").run(revision, digest, payload);
    return { status: 200, data: { workspace: current.workspace, revision, digest } };
  });
}
