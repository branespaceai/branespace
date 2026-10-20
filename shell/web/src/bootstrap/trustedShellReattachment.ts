import type { ShellSessionReattachmentMaterialResponse } from "../contracts/governance/authority/shellAuthority";
import type { ShellSessionReattachmentProof } from "../contracts/governance/authority/shellAuthority";
import {
  canonicalJsonV1Bytes,
  type CanonicalJsonValue,
} from "../presenter/canonicalJson";

const DATABASE_NAME = "branespace.trusted-shell.v1";
const DATABASE_VERSION = 1;
const OBJECT_STORE_NAME = "session-reattachment";
const ACTIVE_RECORD_KEY = "active";
const STORAGE_DEADLINE_MS = 2_000;
const PROOF_LIFETIME_MS = 30_000;
const CANONICAL_UUID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const CANONICAL_TIMESTAMP = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/;

export interface TrustedShellReattachmentRecord {
  readonly reattachmentId: string;
  readonly reattachmentKey: CryptoKey;
  readonly shellOrigin: string;
  readonly issuedAt: string;
  readonly expiresAt: string;
}

export interface TrustedShellReattachmentStore {
  load(shellOrigin: string): Promise<TrustedShellReattachmentRecord | undefined>;
  replace(record: TrustedShellReattachmentRecord): Promise<void>;
  clearIfMatches(reattachmentId: string): Promise<void>;
}

interface PersistedReattachmentRecord extends TrustedShellReattachmentRecord {
  readonly slot: typeof ACTIVE_RECORD_KEY;
}

export function createBrowserTrustedShellReattachmentStore(): TrustedShellReattachmentStore {
  return Object.freeze({
    async load(shellOrigin: string) {
      if (typeof indexedDB === "undefined") {
        return undefined;
      }
      const database = await withStorageDeadline(openDatabase());
      try {
        const transaction = database.transaction(OBJECT_STORE_NAME, "readonly");
        const value = await requestResult(
          transaction.objectStore(OBJECT_STORE_NAME).get(ACTIVE_RECORD_KEY),
        );
        await transactionComplete(transaction);
        if (!isValidPersistedRecord(value, shellOrigin)) {
          return undefined;
        }
        if (Date.parse(value.expiresAt) <= Date.now()) {
          return undefined;
        }
        return {
          reattachmentId: value.reattachmentId,
          reattachmentKey: value.reattachmentKey,
          shellOrigin: value.shellOrigin,
          issuedAt: value.issuedAt,
          expiresAt: value.expiresAt,
        };
      } finally {
        database.close();
      }
    },
    async replace(record: TrustedShellReattachmentRecord) {
      requireRecord(record, record.shellOrigin);
      const database = await withStorageDeadline(openDatabase());
      try {
        const transaction = database.transaction(OBJECT_STORE_NAME, "readwrite");
        const persisted: PersistedReattachmentRecord = {
          slot: ACTIVE_RECORD_KEY,
          ...record,
        };
        transaction.objectStore(OBJECT_STORE_NAME).put(persisted);
        await transactionComplete(transaction);
      } finally {
        database.close();
      }
    },
    async clearIfMatches(reattachmentId: string) {
      if (typeof indexedDB === "undefined" || !CANONICAL_UUID.test(reattachmentId)) {
        return;
      }
      const database = await withStorageDeadline(openDatabase());
      try {
        const transaction = database.transaction(OBJECT_STORE_NAME, "readwrite");
        const store = transaction.objectStore(OBJECT_STORE_NAME);
        const current = await requestResult(store.get(ACTIVE_RECORD_KEY));
        if (
          typeof current === "object" &&
          current !== null &&
          (current as { reattachmentId?: unknown }).reattachmentId === reattachmentId
        ) {
          store.delete(ACTIVE_RECORD_KEY);
        }
        await transactionComplete(transaction);
      } finally {
        database.close();
      }
    },
  });
}

export async function reattachmentRecordFromMaterial(
  material: ShellSessionReattachmentMaterialResponse,
): Promise<TrustedShellReattachmentRecord> {
  let rawKey: string | undefined = material.reattachmentKey;
  material.reattachmentKey = "";
  try {
    const keyBytes = decodeCanonicalBase64Url32(rawKey);
    rawKey = undefined;
    let key: CryptoKey;
    try {
      key = await crypto.subtle.importKey(
        "raw",
        keyBytes,
        { name: "HMAC", hash: "SHA-256" },
        false,
        ["sign"],
      );
      requireNonExtractableHmacKey(key);
    } finally {
      keyBytes.fill(0);
    }
    return requireRecord(
      {
        reattachmentId: material.reattachmentId,
        reattachmentKey: key,
        shellOrigin: material.shellOrigin,
        issuedAt: material.issuedAt,
        expiresAt: material.expiresAt,
      },
      material.shellOrigin,
    );
  } finally {
    rawKey = undefined;
  }
}

export async function signShellSessionReattachmentProof(
  record: TrustedShellReattachmentRecord,
  shellOrigin: string,
  now: Date = new Date(),
): Promise<ShellSessionReattachmentProof> {
  requireRecord(record, shellOrigin);
  if (!(now instanceof Date) || !Number.isFinite(now.getTime())) {
    throw new Error("Shell reattachment clock is invalid.");
  }
  const issuedEpoch = Math.floor(now.getTime() / 1_000) * 1_000;
  const unsigned = {
    schema_id: "shell.session_reattachment_proof.v1" as const,
    schema_version: 1 as const,
    reattachment_id: record.reattachmentId,
    shell_origin: shellOrigin,
    nonce: randomBase64Url32(),
    issued_at: canonicalTimestamp(issuedEpoch),
    expires_at: canonicalTimestamp(issuedEpoch + PROOF_LIFETIME_MS),
  };
  const signature = await crypto.subtle.sign(
    "HMAC",
    record.reattachmentKey,
    canonicalJsonV1Bytes(unsigned as unknown as CanonicalJsonValue),
  );
  return {
    ...unsigned,
    mac: `hmac-sha256:${lowercaseHex(new Uint8Array(signature))}`,
  };
}

function openDatabase(): Promise<IDBDatabase> {
  if (typeof indexedDB === "undefined") {
    return Promise.reject(new Error("Origin-scoped Shell reattachment storage is unavailable."));
  }
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DATABASE_NAME, DATABASE_VERSION);
    request.onupgradeneeded = () => {
      const database = request.result;
      if (!database.objectStoreNames.contains(OBJECT_STORE_NAME)) {
        database.createObjectStore(OBJECT_STORE_NAME, { keyPath: "slot" });
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(new Error("Shell reattachment storage is unavailable."));
    request.onblocked = () => reject(new Error("Shell reattachment storage is blocked."));
  });
}

function requestResult(request: IDBRequest): Promise<unknown> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(new Error("Shell reattachment storage request failed."));
  });
}

function transactionComplete(transaction: IDBTransaction): Promise<void> {
  return new Promise((resolve, reject) => {
    transaction.oncomplete = () => resolve();
    transaction.onerror = () => reject(new Error("Shell reattachment storage failed."));
    transaction.onabort = () => reject(new Error("Shell reattachment storage was aborted."));
  });
}

async function withStorageDeadline<T>(operation: Promise<T>): Promise<T> {
  let timeout: number | undefined;
  try {
    return await Promise.race([
      operation,
      new Promise<T>((_resolve, reject) => {
        timeout = window.setTimeout(
          () => reject(new Error("Shell reattachment storage timed out.")),
          STORAGE_DEADLINE_MS,
        );
      }),
    ]);
  } finally {
    if (timeout !== undefined) {
      window.clearTimeout(timeout);
    }
  }
}

function isValidPersistedRecord(
  value: unknown,
  shellOrigin: string,
): value is PersistedReattachmentRecord {
  try {
    if (
      typeof value !== "object" ||
      value === null ||
      Object.keys(value).length !== 6 ||
      (value as { slot?: unknown }).slot !== ACTIVE_RECORD_KEY
    ) {
      return false;
    }
    requireRecord(value as TrustedShellReattachmentRecord, shellOrigin);
    return true;
  } catch {
    return false;
  }
}

function requireRecord(
  record: TrustedShellReattachmentRecord,
  shellOrigin: string,
): TrustedShellReattachmentRecord {
  if (
    typeof record !== "object" ||
    record === null ||
    !CANONICAL_UUID.test(record.reattachmentId) ||
    record.shellOrigin !== shellOrigin ||
    !isCanonicalTimestamp(record.issuedAt) ||
    !isCanonicalTimestamp(record.expiresAt) ||
    Date.parse(record.expiresAt) <= Date.parse(record.issuedAt)
  ) {
    throw new Error("Stored Shell reattachment is invalid.");
  }
  requireNonExtractableHmacKey(record.reattachmentKey);
  return record;
}

function requireNonExtractableHmacKey(key: CryptoKey): void {
  if (
    typeof key !== "object" ||
    key === null ||
    key.type !== "secret" ||
    key.extractable ||
    key.usages.length !== 1 ||
    key.usages[0] !== "sign"
  ) {
    throw new Error("Shell reattachment key custody is invalid.");
  }
  const algorithm = key.algorithm as HmacKeyAlgorithm;
  if (algorithm.name !== "HMAC" || algorithm.hash.name !== "SHA-256") {
    throw new Error("Shell reattachment key custody is invalid.");
  }
}

function randomBase64Url32(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(32));
  try {
    let binary = "";
    for (const byte of bytes) {
      binary += String.fromCharCode(byte);
    }
    return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  } finally {
    bytes.fill(0);
  }
}

function decodeCanonicalBase64Url32(value: string): Uint8Array<ArrayBuffer> {
  const decoded = atob(value.replace(/-/g, "+").replace(/_/g, "/") + "=");
  if (decoded.length !== 32) {
    throw new Error("Shell reattachment key is invalid.");
  }
  const bytes = new Uint8Array(new ArrayBuffer(32));
  for (let index = 0; index < decoded.length; index += 1) {
    bytes[index] = decoded.charCodeAt(index);
  }
  return bytes;
}

function canonicalTimestamp(epochMilliseconds: number): string {
  return new Date(epochMilliseconds).toISOString().replace(".000Z", "Z");
}

function isCanonicalTimestamp(value: string): boolean {
  if (!CANONICAL_TIMESTAMP.test(value)) {
    return false;
  }
  const epoch = Date.parse(value);
  return (
    Number.isFinite(epoch) &&
    new Date(epoch).toISOString().replace(".000Z", "Z") === value
  );
}

function lowercaseHex(bytes: Uint8Array): string {
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}
