import { strict as assert } from "node:assert";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { beginSetup, hash, head, openStore } from "./store.mjs";
import { canonicalJson, createApp } from "./server.mjs";

const admin = "admin@example.test";
const member = "person@example.test";
const password = "Nur lokale Testdaten!";

function dataset(company) {
  const tables = Object.fromEntries(["customers", "employees", "periods", "entries", "time_records",
    "invoices", "payments", "salaries", "payroll_records", "employment_references", "applicants",
    "applicant_files"].map(key => [key, []]));
  const settings = Object.fromEntries(["company", "address", "postcode", "city", "phone", "email", "website",
    "contact", "reminder_text_1", "reminder_text_2", "reminder_text_3", "reminder_text_4"].map(key => [key, ""]));
  settings.company = company;
  return { schema: 18, tables, settings };
}

test("Ersteinrichtung, PC-Freigaben, zwei Konten und revisionssicherer Abgleich", async t => {
  const dir = await mkdtemp(join(tmpdir(), "ast-sync-node-"));
  const path = join(dir, "test.sqlite3");
  const store = openStore(path);
  const server = createApp(store);
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  t.after(async () => {
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
    store.close();
    await rm(dir, { recursive: true, force: true });
  });
  const base = "http://127.0.0.1:" + server.address().port;
  const request = (url, options = {}) => fetch(base + url, {
    ...options,
    headers: { "x-forwarded-proto": "https", ...options.headers },
  });
  const form = (url, fields) => request(url, { method: "POST", body: new URLSearchParams(fields) });
  const api = (action, payload, session) => request("/sync.php?action=" + action, {
    method: payload === undefined ? "GET" : "POST",
    headers: { ...(payload === undefined ? {} : { "Content-Type": "application/json" }),
      ...(session ? { Authorization: "Bearer " + session } : {}) },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  assert.equal((await fetch(base + "/setup")).status, 403);
  assert.equal((await api("health")).status, 503);
  const expiredCode = beginSetup(store);
  const code = beginSetup(store);
  assert.equal((await form("/setup", { code: expiredCode, email: admin, password })).status, 403);
  assert.equal((await form("/setup", { code, email: admin, password })).status, 201);
  assert.equal((await form("/setup", { code, email: admin, password })).status, 404);
  assert.equal((await api("data-head")).status, 401);

  const add = name => form("/geraete", { admin, password, name, action: "add" });
  const keys = [];
  for (const name of ["PC A", "PC B"]) {
    const response = await add(name);
    assert.equal(response.status, 201);
    keys.push(/<code>([a-f0-9]{64})<\/code>/.exec(await response.text())[1]);
  }
  assert.equal((await api("health")).status, 200);
  assert.equal((await api("login", { email: admin, password })).status, 403);
  assert.equal((await form("/konten", { admin, adminPassword: password, email: member, password })).status, 201);
  const sessions = [];
  for (const [index, email] of [admin, member].entries()) {
    const response = await api("login", { email, password, device_key: keys[index] });
    assert.equal(response.status, 200);
    sessions.push((await response.json()).token);
  }
  const write = (session, expected_revision, data) => api("data-write", {
    expected_revision, data, digest: hash(canonicalJson(data)),
  }, session);

  const initial = dataset("Muster AG · Zürich / Test");
  assert.equal((await write(sessions[1], 0, initial)).status, 403);
  assert.equal((await write(sessions[0], 0, initial)).status, 200);
  const read = await api("data-read", undefined, sessions[1]);
  assert.deepEqual((await read.json()).data, initial);
  const changes = await Promise.all([
    write(sessions[0], 1, dataset("PC A")),
    write(sessions[1], 1, dataset("PC B")),
  ]);
  assert.deepEqual(changes.map(result => result.status).sort(), [200, 409]);
  assert.equal((await write(sessions[0], 0, initial)).status, 409);
  const observed = await (await api("data-read", undefined, sessions[0])).json();
  assert.equal((await write(sessions[0], 1, observed.data)).status, 200);
  assert.equal(observed.revision, 2);
  assert.equal((await form("/geraete", { admin, password, name: "PC B", action: "revoke" })).status, 200);
  assert.equal((await api("data-read", undefined, sessions[1])).status, 401);
  assert.equal((await api("login", { email: member, password, device_key: keys[1] })).status, 403);
  assert.equal((await add("PC B")).status, 201);
  assert.equal((await api("data-read", undefined, sessions[1])).status, 401);
  const reopened = openStore(path);
  try {
    assert.deepEqual({ ...head(reopened) }, { ...head(store) });
    assert.equal(beginSetup(reopened), null);
  } finally {
    reopened.close();
  }
});
