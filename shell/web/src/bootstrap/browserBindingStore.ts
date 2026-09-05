const DATABASE_NAME = "branespace-shell-browser-bindings-v2";
const DATABASE_VERSION = 1;
const ACTIVE_STORE_NAME = "active-binding";
const PENDING_STORE_NAME = "pending-binding";
const STORAGE_DEADLINE_MS = 2_000;

export const BROWSER_BINDING_CREDENTIAL_SCHEMA =
  "shell.browser_binding_credential.ecdsa_p256.v2" as const;

const RECORD_SCHEMA = "shell.browser_binding_private_key.v2";
const CANONICAL_UUID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const CANONICAL_BASE64URL = /^[A-Za-z0-9_-]+$/;
const CANONICAL_LOCAL_TIMESTAMP =
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/;

interface BrowserBindingRecordBase {
  readonly bindingId: string;
  readonly registrationRequestId: string;
  readonly shellOrigin: string;
  readonly credentialSchema: typeof BROWSER_BINDING_CREDENTIAL_SCHEMA;
  readonly publicSpkiBase64url: string;
  readonly privateKey: CryptoKey;
  readonly createdAt: string;
}

export interface PendingBrowserBindingRecord extends BrowserBindingRecordBase {
  readonly state: "pending";
}

export interface ActiveBrowserBindingRecord extends BrowserBindingRecordBase {
  readonly state: "active";
  readonly installationId: string;
  readonly activatedAt: string;
}

export type BrowserBindingRecord =
  | PendingBrowserBindingRecord
  | ActiveBrowserBindingRecord;

export interface BrowserBindingStore {
  load(shellOrigin: string): Promise<BrowserBindingRecord | undefined>;
  claimPending(
    proposed: PendingBrowserBindingRecord,
  ): Promise<BrowserBindingRecord>;
  promote(
    pending: PendingBrowserBindingRecord,
    installationId: string,
  ): Promise<ActiveBrowserBindingRecord>;
  clearIfMatches(bindingId: string): Promise<void>;
}

interface PersistedBase {
  readonly schema: typeof RECORD_SCHEMA;
  readonly version: 2;
  readonly binding_id: string;
  readonly registration_request_id: string;
  readonly shell_origin: string;
  readonly credential_schema: typeof BROWSER_BINDING_CREDENTIAL_SCHEMA;
  readonly public_spki_base64url: string;
  readonly private_key: CryptoKey;
  readonly created_at: string;
}

interface PersistedPending extends PersistedBase {
  readonly state: "pending";
}

interface PersistedActive extends PersistedBase {
  readonly state: "active";
  readonly installation_id: string;
  readonly activated_at: string;
}

export async function createPendingBrowserBinding(
  shellOrigin: string,
  randomUuid: () => string = () => crypto.randomUUID(),
  now: () => Date = () => new Date(),
): Promise<PendingBrowserBindingRecord> {
  requireShellOrigin(shellOrigin);
  if (typeof randomUuid !== "function" || typeof now !== "function") {
    throw new Error("Browser-binding creation dependencies are invalid.");
  }
  const bindingId = requireCanonicalUuid(randomUuid());
  const registrationRequestId = requireCanonicalUuid(randomUuid());
  if (bindingId === registrationRequestId) {
    throw new Error("Browser-binding identities are invalid.");
  }
  const createdAt = localTimestamp(now());
  const generated = await crypto.subtle.generateKey(
    { name: "ECDSA", namedCurve: "P-256" },
    false,
    ["sign", "verify"],
  );
  if (!isCryptoKeyPair(generated)) {
    throw new Error("Browser-binding key generation failed.");
  }
  requirePrivateKey(generated.privateKey);
  const spki = new Uint8Array(
    await crypto.subtle.exportKey("spki", generated.publicKey),
  );
  if (spki.byteLength !== 91) {
    throw new Error("Browser-binding public key is invalid.");
  }
  return Object.freeze({
    state: "pending",
    bindingId,
    registrationRequestId,
    shellOrigin,
    credentialSchema: BROWSER_BINDING_CREDENTIAL_SCHEMA,
    publicSpkiBase64url: encodeBase64Url(spki),
    privateKey: generated.privateKey,
    createdAt,
  });
}

export function createBrowserBindingStore(): BrowserBindingStore {
  return Object.freeze({
    async load(shellOrigin: string) {
      requireShellOrigin(shellOrigin);
      if (typeof indexedDB === "undefined") return undefined;
      const database = await withStorageDeadline(openDatabase());
      try {
        const transaction = database.transaction(
          [ACTIVE_STORE_NAME, PENDING_STORE_NAME],
          "readonly",
        );
        const [activeValues, pendingValues] = await Promise.all([
          requestValues(
            transaction.objectStore(ACTIVE_STORE_NAME).getAll(undefined, 2),
          ),
          requestValues(
            transaction.objectStore(PENDING_STORE_NAME).getAll(undefined, 2),
          ),
        ]);
        await transactionComplete(transaction);
        const active = oneActive(activeValues, shellOrigin);
        const pending = onePending(pendingValues, shellOrigin);
        if (active !== undefined && pending !== undefined) {
          throw new Error("Browser-binding custody has conflicting records.");
        }
        return active ?? pending;
      } finally {
        database.close();
      }
    },

    async claimPending(proposed: PendingBrowserBindingRecord) {
      requireRecord(proposed, proposed.shellOrigin);
      const database = await withStorageDeadline(openDatabase());
      try {
        const transaction = database.transaction(
          [ACTIVE_STORE_NAME, PENDING_STORE_NAME],
          "readwrite",
        );
        const activeStore = transaction.objectStore(ACTIVE_STORE_NAME);
        const pendingStore = transaction.objectStore(PENDING_STORE_NAME);
        const [activeValues, pendingValues] = await Promise.all([
          requestValues(activeStore.getAll(undefined, 2)),
          requestValues(pendingStore.getAll(undefined, 2)),
        ]);
        const active = oneActive(activeValues, proposed.shellOrigin);
        const pending = onePending(pendingValues, proposed.shellOrigin);
        if (active !== undefined && pending !== undefined) {
          transaction.abort();
          throw new Error("Browser-binding custody has conflicting records.");
        }
        if (active !== undefined || pending !== undefined) {
          await transactionComplete(transaction);
          if (active !== undefined) return active;
          if (pending !== undefined) return pending;
        }
        pendingStore.put(toPersistedPending(proposed));
        await transactionComplete(transaction);
        return proposed;
      } finally {
        database.close();
      }
    },

    async promote(
      pending: PendingBrowserBindingRecord,
      installationId: string,
    ) {
      requireRecord(pending, pending.shellOrigin);
      const exactInstallationId = requireCanonicalUuid(installationId);
      const database = await withStorageDeadline(openDatabase());
      try {
        const transaction = database.transaction(
          [ACTIVE_STORE_NAME, PENDING_STORE_NAME],
          "readwrite",
        );
        const activeStore = transaction.objectStore(ACTIVE_STORE_NAME);
        const pendingStore = transaction.objectStore(PENDING_STORE_NAME);
        const [activeValues, pendingValue] = await Promise.all([
          requestValues(activeStore.getAll(undefined, 2)),
          requestResult(pendingStore.get(pending.registrationRequestId)),
        ]);
        const existingActive = oneActive(activeValues, pending.shellOrigin);
        if (existingActive !== undefined) {
          if (
            !sameBindingMaterial(existingActive, pending) ||
            existingActive.installationId !== exactInstallationId
          ) {
            transaction.abort();
            throw new Error("Browser-binding active custody changed.");
          }
          pendingStore.delete(pending.registrationRequestId);
          await transactionComplete(transaction);
          return existingActive;
        }
        const existingPending = parsePending(pendingValue, pending.shellOrigin);
        if (!sameBindingMaterial(existingPending, pending)) {
          transaction.abort();
          throw new Error("Pending browser-binding custody changed.");
        }
        const active: ActiveBrowserBindingRecord = Object.freeze({
          ...pending,
          state: "active",
          installationId: exactInstallationId,
          activatedAt: localTimestamp(new Date()),
        });
        activeStore.put(toPersistedActive(active));
        pendingStore.delete(pending.registrationRequestId);
        await transactionComplete(transaction);
        return active;
      } finally {
        database.close();
      }
    },

    async clearIfMatches(bindingId: string) {
      if (typeof indexedDB === "undefined" || !CANONICAL_UUID.test(bindingId)) {
        return;
      }
      const database = await withStorageDeadline(openDatabase());
      try {
        const transaction = database.transaction(
          [ACTIVE_STORE_NAME, PENDING_STORE_NAME],
          "readwrite",
        );
        for (const storeName of [ACTIVE_STORE_NAME, PENDING_STORE_NAME]) {
          const store = transaction.objectStore(storeName);
          const values = await requestValues(store.getAll(undefined, 17));
          if (values.length > 16) {
            transaction.abort();
            throw new Error("Browser-binding custody exceeds its bound.");
          }
          for (const value of values) {
            if (
              typeof value === "object" &&
              value !== null &&
              (value as { binding_id?: unknown }).binding_id === bindingId
            ) {
              const key =
                storeName === ACTIVE_STORE_NAME
                  ? (value as { installation_id?: unknown }).installation_id
                  : (value as { registration_request_id?: unknown })
                      .registration_request_id;
              if (typeof key === "string") store.delete(key);
            }
          }
        }
        await transactionComplete(transaction);
      } finally {
        database.close();
      }
    },
  });
}

function openDatabase(): Promise<IDBDatabase> {
  if (typeof indexedDB === "undefined") {
    return Promise.reject(
      new Error("Origin-scoped browser-binding storage is unavailable."),
    );
  }
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DATABASE_NAME, DATABASE_VERSION);
    request.onupgradeneeded = () => {
      const database = request.result;
      if (!database.objectStoreNames.contains(ACTIVE_STORE_NAME)) {
        database.createObjectStore(ACTIVE_STORE_NAME, {
          keyPath: "installation_id",
        });
      }
      if (!database.objectStoreNames.contains(PENDING_STORE_NAME)) {
        database.createObjectStore(PENDING_STORE_NAME, {
          keyPath: "registration_request_id",
        });
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () =>
      reject(new Error("Browser-binding storage is unavailable."));
    request.onblocked = () =>
      reject(new Error("Browser-binding storage is blocked."));
  });
}

function requestResult(request: IDBRequest): Promise<unknown> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () =>
      reject(new Error("Browser-binding storage request failed."));
  });
}

async function requestValues(request: IDBRequest): Promise<unknown[]> {
  const result = await requestResult(request);
  if (!Array.isArray(result)) {
    throw new Error("Browser-binding storage result is invalid.");
  }
  return result;
}

function transactionComplete(transaction: IDBTransaction): Promise<void> {
  return new Promise((resolve, reject) => {
    transaction.oncomplete = () => resolve();
    transaction.onerror = () =>
      reject(new Error("Browser-binding storage failed."));
    transaction.onabort = () =>
      reject(new Error("Browser-binding storage was aborted."));
  });
}

async function withStorageDeadline<T>(operation: Promise<T>): Promise<T> {
  let timeout: number | undefined;
  try {
    return await Promise.race([
      operation,
      new Promise<T>((_resolve, reject) => {
        timeout = window.setTimeout(
          () => reject(new Error("Browser-binding storage timed out.")),
          STORAGE_DEADLINE_MS,
        );
      }),
    ]);
  } finally {
    if (timeout !== undefined) window.clearTimeout(timeout);
  }
}

function oneActive(
  values: unknown[],
  shellOrigin: string,
): ActiveBrowserBindingRecord | undefined {
  if (values.length > 1) {
    throw new Error("Browser-binding active custody is ambiguous.");
  }
  return values.length === 0 ? undefined : parseActive(values[0], shellOrigin);
}

function onePending(
  values: unknown[],
  shellOrigin: string,
): PendingBrowserBindingRecord | undefined {
  if (values.length > 1) {
    throw new Error("Browser-binding pending custody is ambiguous.");
  }
  return values.length === 0 ? undefined : parsePending(values[0], shellOrigin);
}

function parsePending(
  value: unknown,
  shellOrigin: string,
): PendingBrowserBindingRecord {
  if (
    !hasExactFields(value, [
      "binding_id",
      "created_at",
      "credential_schema",
      "private_key",
      "public_spki_base64url",
      "registration_request_id",
      "schema",
      "shell_origin",
      "state",
      "version",
    ]) ||
    value.schema !== RECORD_SCHEMA ||
    value.version !== 2 ||
    value.state !== "pending"
  ) {
    throw new Error("Stored pending browser binding is invalid.");
  }
  return requireRecord(
    {
      state: "pending",
      bindingId: requireString(value.binding_id),
      registrationRequestId: requireString(value.registration_request_id),
      shellOrigin: requireString(value.shell_origin),
      credentialSchema: value.credential_schema as typeof BROWSER_BINDING_CREDENTIAL_SCHEMA,
      publicSpkiBase64url: requireString(value.public_spki_base64url),
      privateKey: value.private_key as CryptoKey,
      createdAt: requireString(value.created_at),
    },
    shellOrigin,
  );
}

function parseActive(
  value: unknown,
  shellOrigin: string,
): ActiveBrowserBindingRecord {
  if (
    !hasExactFields(value, [
      "activated_at",
      "binding_id",
      "created_at",
      "credential_schema",
      "installation_id",
      "private_key",
      "public_spki_base64url",
      "registration_request_id",
      "schema",
      "shell_origin",
      "state",
      "version",
    ]) ||
    value.schema !== RECORD_SCHEMA ||
    value.version !== 2 ||
    value.state !== "active"
  ) {
    throw new Error("Stored active browser binding is invalid.");
  }
  return requireRecord(
    {
      state: "active",
      bindingId: requireString(value.binding_id),
      registrationRequestId: requireString(value.registration_request_id),
      shellOrigin: requireString(value.shell_origin),
      credentialSchema: value.credential_schema as typeof BROWSER_BINDING_CREDENTIAL_SCHEMA,
      publicSpkiBase64url: requireString(value.public_spki_base64url),
      privateKey: value.private_key as CryptoKey,
      createdAt: requireString(value.created_at),
      installationId: requireString(value.installation_id),
      activatedAt: requireString(value.activated_at),
    },
    shellOrigin,
  );
}

function toPersistedPending(
  record: PendingBrowserBindingRecord,
): PersistedPending {
  return {
    schema: RECORD_SCHEMA,
    version: 2,
    state: "pending",
    binding_id: record.bindingId,
    registration_request_id: record.registrationRequestId,
    shell_origin: record.shellOrigin,
    credential_schema: record.credentialSchema,
    public_spki_base64url: record.publicSpkiBase64url,
    private_key: record.privateKey,
    created_at: record.createdAt,
  };
}

function toPersistedActive(record: ActiveBrowserBindingRecord): PersistedActive {
  return {
    ...toPersistedPending({ ...record, state: "pending" }),
    state: "active",
    installation_id: record.installationId,
    activated_at: record.activatedAt,
  };
}

function requireRecord<T extends BrowserBindingRecord>(
  record: T,
  shellOrigin: string,
): T {
  if (
    typeof record !== "object" ||
    record === null ||
    (record.state !== "pending" && record.state !== "active") ||
    !CANONICAL_UUID.test(record.bindingId) ||
    !CANONICAL_UUID.test(record.registrationRequestId) ||
    record.bindingId === record.registrationRequestId ||
    record.shellOrigin !== shellOrigin ||
    record.credentialSchema !== BROWSER_BINDING_CREDENTIAL_SCHEMA ||
    !isCanonicalBase64Url(record.publicSpkiBase64url, 91) ||
    !isLocalTimestamp(record.createdAt) ||
    (record.state === "active" &&
      (!CANONICAL_UUID.test(record.installationId) ||
        !isLocalTimestamp(record.activatedAt)))
  ) {
    throw new Error("Stored browser binding is invalid.");
  }
  requireShellOrigin(record.shellOrigin);
  requirePrivateKey(record.privateKey);
  return record;
}

function sameBindingMaterial(
  existing: BrowserBindingRecord,
  pending: PendingBrowserBindingRecord,
): boolean {
  return (
    existing.bindingId === pending.bindingId &&
    existing.registrationRequestId === pending.registrationRequestId &&
    existing.shellOrigin === pending.shellOrigin &&
    existing.credentialSchema === pending.credentialSchema &&
    existing.publicSpkiBase64url === pending.publicSpkiBase64url &&
    existing.createdAt === pending.createdAt
  );
}

function requirePrivateKey(key: CryptoKey): void {
  if (
    typeof key !== "object" ||
    key === null ||
    key.type !== "private" ||
    key.extractable ||
    key.usages.length !== 1 ||
    key.usages[0] !== "sign"
  ) {
    throw new Error("Browser-binding private-key custody is invalid.");
  }
  const algorithm = key.algorithm as EcKeyAlgorithm;
  if (algorithm.name !== "ECDSA" || algorithm.namedCurve !== "P-256") {
    throw new Error("Browser-binding private-key custody is invalid.");
  }
}

function requireShellOrigin(value: string): void {
  try {
    const parsed = new URL(value);
    const port = Number(parsed.port);
    if (
      parsed.protocol !== "http:" ||
      parsed.hostname !== "127.0.0.1" ||
      parsed.username !== "" ||
      parsed.password !== "" ||
      parsed.pathname !== "/" ||
      parsed.search !== "" ||
      parsed.hash !== "" ||
      parsed.origin !== value ||
      !Number.isInteger(port) ||
      port < 1 ||
      port > 65_535
    ) {
      throw new Error();
    }
  } catch {
    throw new Error("Browser-binding Shell origin is invalid.");
  }
}

function localTimestamp(value: Date): string {
  if (!(value instanceof Date) || !Number.isFinite(value.getTime())) {
    throw new Error("Browser-binding custody clock is invalid.");
  }
  return value.toISOString();
}

function isLocalTimestamp(value: string): boolean {
  return (
    CANONICAL_LOCAL_TIMESTAMP.test(value) &&
    Number.isFinite(Date.parse(value)) &&
    new Date(Date.parse(value)).toISOString() === value
  );
}

function requireCanonicalUuid(value: string): string {
  if (!CANONICAL_UUID.test(value)) {
    throw new Error("Browser-binding identity is invalid.");
  }
  return value;
}

function isCryptoKeyPair(value: CryptoKey | CryptoKeyPair): value is CryptoKeyPair {
  return "privateKey" in value && "publicKey" in value;
}

function isCanonicalBase64Url(value: string, expectedBytes: number): boolean {
  if (!CANONICAL_BASE64URL.test(value) || value.includes("=")) return false;
  try {
    const bytes = decodeBase64Url(value);
    return bytes.byteLength === expectedBytes && encodeBase64Url(bytes) === value;
  } catch {
    return false;
  }
}

function encodeBase64Url(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary)
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

function decodeBase64Url(value: string): Uint8Array {
  const remainder = value.length % 4;
  if (remainder === 1) throw new Error("invalid base64url");
  const decoded = atob(
    value.replace(/-/g, "+").replace(/_/g, "/") +
      (remainder === 0 ? "" : "=".repeat(4 - remainder)),
  );
  return Uint8Array.from(decoded, (character) => character.charCodeAt(0));
}

function requireString(value: unknown): string {
  if (typeof value !== "string") {
    throw new Error("Stored browser-binding text is invalid.");
  }
  return value;
}

function hasExactFields(
  value: unknown,
  fields: readonly string[],
): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return false;
  }
  const keys = Object.keys(value).sort();
  const expected = [...fields].sort();
  return (
    keys.length === expected.length &&
    keys.every((key, index) => key === expected[index])
  );
}
