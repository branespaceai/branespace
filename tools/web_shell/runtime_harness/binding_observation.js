// WebDriver async script. Only shape, counts and a per-phase comparison digest leave the page.
const salt = arguments[0];
const done = arguments[arguments.length - 1];
const name = "branespace-shell-browser-bindings-v2";
const stores = {
  "active-binding": "installation_id",
  "pending-binding": "registration_request_id",
  "managed-runtime-hold": "scope",
};

async function observe() {
  const databases = await indexedDB.databases();
  const named = databases.filter(entry => entry.name === name);
  const result = {
    databaseCount: databases.length, namedDatabaseCount: named.length,
    namedDatabaseVersion: named[0]?.version ?? null, storeCount: -1,
    storesExact: false, activeCount: -1, pendingCount: -1, holdCount: -1,
    recordExact: false, keyValid: false, bindingDigest: null,
    localCount: localStorage.length, sessionCount: sessionStorage.length,
    cookieEmpty: document.cookie === "", cacheCount: (await caches.keys()).length,
    serviceWorkerCount: (await navigator.serviceWorker.getRegistrations()).length,
  };
  if (databases.length !== 1 || named.length !== 1 || ![2, 3].includes(named[0].version)) return result;
  const database = await new Promise((resolve, reject) => {
    const request = indexedDB.open(name, named[0].version);
    request.onupgradeneeded = () => request.transaction.abort();
    request.onsuccess = () => resolve(request.result);
    request.onerror = request.onblocked = () => reject(new Error("open"));
  });
  let record;
  try {
    const names = Object.keys(stores);
    result.storeCount = database.objectStoreNames.length;
    // The deliberately incompatible fixture admits only an empty version 3 schema.
    if (database.version !== 2) return result;
    if (result.storeCount !== names.length || !names.every(key => database.objectStoreNames.contains(key))) return result;
    const transaction = database.transaction(names, "readonly");
    const active = transaction.objectStore("active-binding");
    result.storesExact = names.every(key => {
      const store = transaction.objectStore(key);
      return store.keyPath === stores[key] && !store.autoIncrement && store.indexNames.length === 0;
    });
    if (!result.storesExact) return result;
    const counts = names.map(key => transaction.objectStore(key).count());
    const records = active.getAll(undefined, 1);
    await new Promise((resolve, reject) => {
      transaction.oncomplete = resolve;
      transaction.onabort = transaction.onerror = () => reject(new Error("read"));
    });
    [result.activeCount, result.pendingCount, result.holdCount] = counts.map(request => request.result);
    if (result.activeCount !== 1 || result.pendingCount !== 0 || result.holdCount !== 0) return result;
    record = records.result[0];
  } finally {
    database.close();
  }
  const fields = ["activated_at", "binding_id", "created_at", "credential_schema",
    "installation_id", "private_key", "public_spki_base64url", "registration_request_id",
    "schema", "shell_origin", "state", "version"];
  const uuid = value => typeof value === "string" &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(value);
  const timestamp = value => typeof value === "string" &&
    /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(value) &&
    Number.isFinite(Date.parse(value)) && new Date(value).toISOString() === value;
  if (!record || Object.keys(record).sort().join() !== fields.join() ||
      record.schema !== "shell.browser_binding_private_key.v2" || record.state !== "active" ||
      record.version !== 2 || record.credential_schema !== "shell.browser_binding_credential.ecdsa_p256.v2" ||
      record.shell_origin !== location.origin ||
      ![record.binding_id, record.registration_request_id, record.installation_id].every(uuid) ||
      record.binding_id === record.registration_request_id ||
      ![record.created_at, record.activated_at].every(timestamp)) return result;
  const spki = record.public_spki_base64url;
  if (typeof spki !== "string" || !/^[A-Za-z0-9_-]{122}$/.test(spki)) return result;
  const raw = atob(spki.replace(/-/g, "+").replace(/_/g, "/") + "==");
  if (raw.length !== 91 || btoa(raw).slice(0, -2).replace(/\+/g, "-").replace(/\//g, "_") !== spki) return result;
  try {
    await crypto.subtle.importKey("spki", Uint8Array.from(raw, char => char.charCodeAt(0)),
      {name: "ECDSA", namedCurve: "P-256"}, false, ["verify"]);
  } catch {
    return result;
  }
  result.recordExact = true;
  const key = record.private_key;
  result.keyValid = key instanceof CryptoKey && key.type === "private" && !key.extractable &&
    key.usages.length === 1 && key.usages[0] === "sign" &&
    key.algorithm.name === "ECDSA" && key.algorithm.namedCurve === "P-256";
  if (result.keyValid) {
    if (typeof salt !== "string" || !/^[0-9a-f]{64}$/.test(salt)) throw new Error("salt");
    const publicFields = fields.filter(field => field !== "private_key").map(field => record[field]);
    const bytes = new TextEncoder().encode(JSON.stringify([salt, ...publicFields]));
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
    result.bindingDigest = "sha256:" + Array.from(digest, byte => byte.toString(16).padStart(2, "0")).join("");
  }
  return result;
}
observe().then(done, () => done({failed: true}));
