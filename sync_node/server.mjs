import { createServer } from "node:http";
import { pathToFileURL } from "node:url";
import {
  beginSetup, canAttemptLogin, completeSetup, createSession, credentials, currentUser,
  databasePath, deviceForLogin, hash, head, normalizeEmail, openStore, token, transaction,
  validPassword, verifyPassword, writeDataset,
} from "./store.mjs";

const MAX_DATA = 8 * 1024 * 1024;
const TABLES = ["customers", "employees", "periods", "entries", "time_records", "invoices", "payments",
  "salaries", "payroll_records", "employment_references", "applicants", "applicant_files"];
const SETTINGS = ["company", "address", "postcode", "city", "phone", "email", "website", "contact",
  "reminder_text_1", "reminder_text_2", "reminder_text_3", "reminder_text_4"];

class RequestError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

function send(response, status, data, type = "application/json") {
  const body = type === "application/json" ? JSON.stringify(data) : data;
  response.writeHead(status, {
    "Content-Type": type + "; charset=utf-8",
    "Content-Length": Buffer.byteLength(body),
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
  });
  response.end(body);
}

async function bodyText(request, limit) {
  if (Number(request.headers["content-length"]) > limit) {
    request.resume();
    throw new RequestError(413, "Die Anfrage ist zu gross.");
  }
  const parts = [];
  let length = 0;
  for await (const part of request.iterator({ destroyOnReturn: false })) {
    length += part.length;
    if (length > limit) {
      request.resume();
      throw new RequestError(413, "Die Anfrage ist zu gross.");
    }
    parts.push(part);
  }
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(Buffer.concat(parts, length));
  } catch {
    throw new RequestError(400, "Ungültige Zeichenkodierung.");
  }
}

async function body(request, limit, form = false) {
  const expected = form ? "application/x-www-form-urlencoded" : "application/json";
  if (request.headers["content-type"]?.split(";")[0].trim() !== expected) {
    throw new RequestError(415, "Ungültiges Anfrageformat.");
  }
  const raw = await bodyText(request, limit);
  try {
    return form ? Object.fromEntries(new URLSearchParams(raw)) : JSON.parse(raw);
  } catch {
    throw new RequestError(400, "Ungültige Anfrage.");
  }
}

const isObject = value => value !== null && typeof value === "object" && !Array.isArray(value);
const exactKeys = (value, keys) => isObject(value) && Object.keys(value).length === keys.length
  && keys.every(key => Object.hasOwn(value, key));

function validDataset(data) {
  if (!exactKeys(data, ["schema", "tables", "settings"]) || data.schema !== 18
      || !exactKeys(data.tables, TABLES) || !exactKeys(data.settings, SETTINGS)
      || !Object.values(data.settings).every(value => typeof value === "string")) return false;
  return TABLES.every(table => {
    const rows = data.tables[table];
    if (!Array.isArray(rows)) return false;
    let previous = 0;
    return rows.every(row => {
      if (!isObject(row) || !Number.isSafeInteger(row.id) || row.id <= previous) return false;
      previous = row.id;
      return Object.entries(row).every(([key, value]) => /^[a-z][a-z0-9_]*$/.test(key)
        && key !== "local_path" && (value === null || typeof value === "string" || Number.isSafeInteger(value)));
    });
  });
}

export function canonicalJson(value) {
  if (Array.isArray(value)) return "[" + value.map(canonicalJson).join(",") + "]";
  if (isObject(value)) {
    return "{" + Object.keys(value).sort().map(key => JSON.stringify(key) + ":" + canonicalJson(value[key])).join(",") + "}";
  }
  return JSON.stringify(value);
}

const page = (title, content) => '<!doctype html><html lang="de"><meta charset="utf-8">'
  + '<meta name="viewport" content="width=device-width, initial-scale=1">'
  + '<title>' + title + '</title><main><h1>' + title + '</h1>' + content + '</main></html>';

function formPage(setup, message = "") {
  const extra = setup
    ? '<p>Den einmaligen Code findest du in der Infomaniak-Startkonsole.</p>'
      + '<p><label>Einmaliger Code <input name="code" required autocomplete="one-time-code"></label></p>'
    : '<p><label>Admin-E-Mail <input name="admin" type="email" required autocomplete="username"></label></p>'
      + '<p><label>Admin-Kennwort <input name="adminPassword" type="password" required autocomplete="current-password"></label></p>';
  return page(setup ? "AST erstmals einrichten" : "AST-Konto hinzufügen",
    (message ? '<p role="status">' + message + '</p>' : '') + '<form method="post">' + extra
    + '<p><label>E-Mail des neuen Kontos <input name="email" type="email" required autocomplete="off"></label></p>'
    + '<p><label>Neues Kennwort, mindestens 14 Zeichen <input name="password" type="password" minlength="14" required autocomplete="new-password"></label></p>'
    + '<p><button type="submit">Konto anlegen</button></p></form>');
}

export function createApp(db, { requireHttps = true } = {}) {
  let pendingPasswordChecks = 0;
  async function checkPassword(work) {
    if (pendingPasswordChecks >= 4) throw new RequestError(429, "Bitte später erneut versuchen.");
    pendingPasswordChecks++;
    try {
      return await work();
    } finally {
      pendingPasswordChecks--;
    }
  }

  function account(email) {
    return db.prepare("SELECT * FROM users WHERE email=?").get(email);
  }

  function hasAccounts() {
    return Boolean(db.prepare("SELECT 1 FROM users LIMIT 1").get());
  }

  async function route(request, response) {
    const url = new URL(request.url, "http://localhost");
    const method = request.method;
    if (requireHttps && request.headers["x-forwarded-proto"] !== "https") {
      return send(response, 403, { error: "HTTPS erforderlich." });
    }
    if (url.pathname === "/" && method === "GET") {
      return send(response, 200, page("AST-Synchronisation",
        hasAccounts()
          ? '<p>Der Synchronisationsdienst ist eingerichtet.</p><p><a href="/konten">Konto hinzufügen</a> · <a href="/geraete">PC freigeben</a></p>'
          : '<p><a href="/setup">Erstes AST-Konto einrichten</a></p>'), "text/html");
    }
    if (url.pathname === "/setup" || url.pathname === "/konten") {
      const setup = url.pathname === "/setup";
      if (setup === hasAccounts()) throw new RequestError(404, "Diese Einrichtung ist nicht verfügbar.");
      if (method === "GET") return send(response, 200, formPage(setup), "text/html");
      if (method !== "POST") throw new RequestError(405, "Nur GET und POST sind erlaubt.");
      const form = await body(request, 4096, true);
      const email = normalizeEmail(form.email);
      if (!email || !validPassword(form.password, 14)) {
        return send(response, 400, formPage(setup, "Bitte E-Mail und Kennwort prüfen."), "text/html");
      }
      if (setup) {
        const pending = db.prepare("SELECT setup_hash FROM workspace WHERE id=1").get().setup_hash;
        if (!/^[a-f0-9]{32}$/.test(form.code || "") || hash(form.code) !== pending) {
          return send(response, 403, formPage(true, "Der einmalige Code ist ungültig."), "text/html");
        }
      } else {
        const admin = normalizeEmail(form.admin);
        if (!canAttemptLogin(db, request.socket.remoteAddress, admin)) throw new RequestError(429, "Zu viele Anmeldeversuche.");
        const verified = validPassword(form.adminPassword)
          && await checkPassword(() => verifyPassword(form.adminPassword, account(admin)));
        if (!verified || account(admin)?.role !== "admin") {
          return send(response, 403, formPage(false, "Die Admin-Anmeldung ist fehlgeschlagen."), "text/html");
        }
      }
      const record = await checkPassword(() => credentials(form.password));
      const added = setup ? completeSetup(db, email, record, form.code)
        : Boolean(db.prepare("INSERT OR IGNORE INTO users VALUES(?,?,?,'member')").run(email, ...record).changes);
      if (!added) return send(response, 409, formPage(setup, "Dieses Konto kann nicht angelegt werden."), "text/html");
      return send(response, 201, page("AST-Konto erstellt",
        '<p>Du kannst dich jetzt in AST unter «Gemeinsamer Datenstand» anmelden.</p>'
        + '<p><a href="/geraete">Ersten PC freigeben</a> · <a href="/konten">Weiteres Konto hinzufügen</a></p>'), "text/html");
    }
    if (url.pathname === "/geraete") {
      if (!hasAccounts()) throw new RequestError(404, "Bitte zuerst das AST-Konto einrichten.");
      if (method === "GET") {
        return send(response, 200, page("AST-PCs verwalten",
          '<form method="post"><p><label>Admin-E-Mail <input name="admin" type="email" required></label></p>'
          + '<p><label>Admin-Kennwort <input name="password" type="password" required></label></p>'
          + '<p><label>PC-Name <input name="name" maxlength="64" required></label></p>'
          + '<p><button name="action" value="add">PC freigeben</button> '
          + '<button name="action" value="revoke">PC sperren</button></p></form>'), "text/html");
      }
      if (method !== "POST") throw new RequestError(405, "Nur GET und POST sind erlaubt.");
      const form = await body(request, 4096, true);
      const admin = normalizeEmail(form.admin);
      const name = (form.name || "").trim();
      if (!name || name.length > 64 || !["add", "revoke"].includes(form.action)) {
        throw new RequestError(400, "Bitte PC-Namen und Aktion prüfen.");
      }
      if (!canAttemptLogin(db, request.socket.remoteAddress, admin)) throw new RequestError(429, "Zu viele Anmeldeversuche.");
      const record = account(admin);
      if (!validPassword(form.password) || !await checkPassword(() => verifyPassword(form.password, record))
          || record?.role !== "admin") throw new RequestError(403, "Die Admin-Anmeldung ist fehlgeschlagen.");
      if (form.action === "revoke") {
        const result = transaction(db, () => {
          const revoked = db.prepare("UPDATE devices SET active=0 WHERE name=? AND active=1 RETURNING device_hash").get(name);
          if (revoked) db.prepare("DELETE FROM sessions WHERE device_hash=?").run(revoked.device_hash);
          return revoked;
        });
        if (!result) throw new RequestError(404, "Kein freigegebener PC mit diesem Namen.");
        return send(response, 200, page("PC gesperrt", '<p><a href="/geraete">Zu den Geräten</a></p>'), "text/html");
      }
      const key = token();
      const added = db.prepare(`
        INSERT INTO devices(device_hash,name) VALUES(?,?)
        ON CONFLICT(name) DO UPDATE SET device_hash=excluded.device_hash, active=1 WHERE devices.active=0
      `).run(hash(key), name);
      if (!added.changes) throw new RequestError(409, "Dieser PC-Name ist bereits vergeben.");
      return send(response, 201, page("PC freigegeben",
        '<p>Kopiere den Geräteschlüssel jetzt in die AST-App dieses PCs. Er wird nur einmal angezeigt.</p>'
        + '<p><code>' + key + '</code></p><p><a href="/geraete">Weiteren PC freigeben</a></p>'), "text/html");
    }
    if (url.pathname !== "/sync.php" && url.pathname !== "/sync") {
      throw new RequestError(404, "Unbekannte Adresse.");
    }
    const action = url.searchParams.get("action");
    if (action === "health" && method === "GET") {
      const ready = hasAccounts();
      return send(response, ready ? 200 : 503, { service: "AST-Sync", protocol: 1, ready });
    }
    if (action === "login" && method === "POST") {
      const form = await body(request, 4096);
      const email = normalizeEmail(form?.email);
      if (!email || !validPassword(form?.password)) throw new RequestError(400, "Ungültige Anmeldung.");
      if (!canAttemptLogin(db, request.socket.remoteAddress, email)) throw new RequestError(429, "Zu viele Anmeldeversuche.");
      const candidate = account(email);
      if (!await checkPassword(() => verifyPassword(form.password, candidate))) {
        throw new RequestError(401, "Anmeldung fehlgeschlagen.");
      }
      const deviceHash = deviceForLogin(db, form.device_key);
      if (!deviceHash) throw new RequestError(403, "Dieser PC hat keinen gültigen Geräteschlüssel.");
      return send(response, 200, { token: createSession(db, email, deviceHash), expires_in: 3600 });
    }
    const rawToken = /^Bearer ([a-f0-9]{64})$/.exec(request.headers.authorization || "")?.[1];
    const user = currentUser(db, rawToken);
    if (!user) throw new RequestError(401, "Anmeldung erforderlich.");
    if (action === "logout" && method === "POST") {
      db.prepare("DELETE FROM sessions WHERE token_hash=?").run(hash(rawToken));
      return send(response, 200, { ok: true });
    }
    if (action === "status" && method === "GET") {
      const { revision } = head(db);
      return send(response, 200, { protocol: 1, schema: 1, revision, initialized: revision > 0, user });
    }
    if (action === "data-head" && method === "GET") return send(response, 200, head(db));
    if (action === "data-read" && method === "GET") {
      const { payload, ...current } = db.prepare("SELECT workspace,revision,digest,payload FROM workspace WHERE id=1").get();
      if (!current.revision) throw new RequestError(409, "Der zentrale Bestand ist leer.");
      return send(response, 200, { ...current, data: JSON.parse(payload) });
    }
    if (action === "data-write" && method === "POST") {
      const command = await body(request, MAX_DATA);
      if (!currentUser(db, rawToken)) throw new RequestError(401, "Anmeldung erforderlich.");
      if (!Number.isSafeInteger(command?.expected_revision) || command.expected_revision < 0
          || !/^[a-f0-9]{64}$/.test(command.digest || "") || !validDataset(command.data)) {
        throw new RequestError(400, "Ungültiger Datenstand.");
      }
      const payload = canonicalJson(command.data);
      if (hash(payload) !== command.digest) throw new RequestError(400, "Ungültige Prüfsumme.");
      const saved = writeDataset(db, user.role, command.expected_revision, command.digest, payload);
      if (saved.status === 403) throw new RequestError(403, "Nur die Administration kann den Bestand initialisieren.");
      if (saved.status === 409) throw new RequestError(409, "Der Server hat inzwischen einen neueren Stand.");
      return send(response, 200, saved.data);
    }
    throw new RequestError(404, "Unbekannte Funktion.");
  }

  return createServer({ requestTimeout: 20_000, headersTimeout: 10_000 }, (request, response) => {
    route(request, response).catch(error => {
      if (response.destroyed) return;
      if (error instanceof RequestError) {
        return send(response, error.status, { error: error.message });
      }
      console.error("AST-Sync: interner Fehler", error.code || error.name);
      send(response, 503, { error: "Der Synchronisationsdienst ist vorübergehend nicht verfügbar." });
    });
  });
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  const port = Number(process.env.PORT || 3000);
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error("Ungültiger PORT.");
  process.umask(0o077);
  const db = openStore(databasePath());
  const code = beginSetup(db);
  const app = createApp(db);
  const host = process.env.AST_SYNC_BIND || "0.0.0.0";
  app.listen(port, host, () => {
    console.log("AST-Sync bereit auf Port " + port);
    if (code) console.log("Einmaliger AST-Einrichtungscode: " + code);
  });
  for (const signal of ["SIGINT", "SIGTERM"]) {
    process.once(signal, () => app.close(() => db.close()));
  }
}
