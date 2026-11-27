import { preparationReceipt, type RecordPreparationReceipt } from "../contracts/plugins/recordPreparation";
import {
  ActiveBrowserBindingRecord,
  BROWSER_BINDING_CREDENTIAL_SCHEMA,
  BrowserBindingStore,
  CANONICAL_UUID,
  encodeBase64Url,
  isCryptoKeyPair,
  localTimestamp,
  MANAGED_RUNTIME_HOLD_SCOPE,
  managedRuntimeHoldFromPersisted,
  managedRuntimeRecoveryNoticeFromPersisted,
  ManagedRuntimeRecoveryNoticeRecord,
  oneActive,
  onePending,
  parseManagedRuntimeState,
  parsePending,
  PendingBrowserBindingRecord,
  requireCanonicalNoticeId,
  requireCanonicalUuid,
  requireCanonicalUuidV4,
  requireManagedRuntimeVerificationSubject,
  requireMatchingActiveCustody,
  requirePrivateKey,
  requireRecord,
  requireShellOrigin,
  sameBindingMaterial,
  toPersistedActive,
  toPersistedManagedRuntimeHold,
  toPersistedManagedRuntimeRecoveryNotice,
  toPersistedPending,
} from "./browserBindingRecords";
export {
  type ActiveBrowserBindingRecord,
  BROWSER_BINDING_CREDENTIAL_SCHEMA,
  type BrowserBindingRecord,
  type BrowserBindingStore,
  decodeManagedRuntimeHoldRecord,
  decodeManagedRuntimeRecoveryNoticeRecord,
  type ManagedRuntimeHoldInspection,
  type ManagedRuntimeHoldRecord,
  type ManagedRuntimeRecoveryNoticeRecord,
  type PendingBrowserBindingRecord,
} from "./browserBindingRecords";

const DATABASE_NAME = "branespace-shell-browser-bindings-v2";

const DATABASE_VERSION = 2;

const ACTIVE_STORE_NAME = "active-binding";

const PENDING_STORE_NAME = "pending-binding";

const MANAGED_RUNTIME_HOLD_STORE_NAME = "managed-runtime-hold";

const STORAGE_DEADLINE_MS = 2_000;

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

    async armManagedRuntimeHold(
      binding,
      supervisorLifetimeId,
      runtimeGenerationId,
      subject,
      preparationToken,
    ) {
      requireRecord(binding, binding.shellOrigin);
      const exactSupervisorLifetimeId = requireCanonicalUuidV4(
        supervisorLifetimeId,
      );
      const exactRuntimeGenerationId = requireCanonicalUuid(runtimeGenerationId);
      const exactSubject = requireManagedRuntimeVerificationSubject(subject);
      const holdId = requireCanonicalUuid(crypto.randomUUID());
      return await withAbortableStorageDeadline(
        async (registerTransaction) => {
          const database = await openDatabase();
          try {
            const transaction = database.transaction(
              [ACTIVE_STORE_NAME, MANAGED_RUNTIME_HOLD_STORE_NAME],
              "readwrite",
            );
            registerTransaction(transaction);
            const activeStore = transaction.objectStore(ACTIVE_STORE_NAME);
            const holdStore = transaction.objectStore(
              MANAGED_RUNTIME_HOLD_STORE_NAME,
            );
            const [activeValue, holdValue] = await Promise.all([
              requestResult(activeStore.get(binding.installationId)),
              requestResult(holdStore.get(MANAGED_RUNTIME_HOLD_SCOPE)),
            ]);
            requireMatchingActiveCustody(activeValue, binding);
            if (holdValue !== undefined) {
              parseManagedRuntimeState(holdValue);
              transaction.abort();
              throw new Error(
                "Managed runtime reconciliation hold or recovery notice is already pending.",
              );
            } else {
              holdStore.put(
                toPersistedManagedRuntimeHold(
                  binding,
                  holdId,
                  exactSupervisorLifetimeId,
                  exactRuntimeGenerationId,
                  exactSubject,
                  preparationToken,
                ),
              );
            }
            await transactionComplete(transaction);
            return holdId;
          } finally {
            database.close();
          }
        },
      );
    },

    clearManagedRuntimeHold: (binding, holdId, supervisor, generation) =>
      updateOwnedHold(binding, holdId, supervisor, generation),
    retainPreparationReceipt: (binding, holdId, supervisor, generation, receipt) =>
      updateOwnedHold(binding, holdId, supervisor, generation, receipt),
    async loadPreparationHold(binding) {
      requireRecord(binding, binding.shellOrigin);
      return withStorageDeadline((async () => {
        const database = await openDatabase();
        try {
          const transaction = database.transaction([ACTIVE_STORE_NAME, MANAGED_RUNTIME_HOLD_STORE_NAME], "readonly");
          const [active, value] = await Promise.all([
            requestResult(transaction.objectStore(ACTIVE_STORE_NAME).get(binding.installationId)),
            requestResult(transaction.objectStore(MANAGED_RUNTIME_HOLD_STORE_NAME).get(MANAGED_RUNTIME_HOLD_SCOPE)),
          ]);
          requireMatchingActiveCustody(active, binding);
          if (value === undefined) return;
          const state = parseManagedRuntimeState(value);
          if (state.kind !== "hold" || !state.record.preparation_token ||
            state.record.binding_id !== binding.bindingId || state.record.installation_id !== binding.installationId ||
            state.record.shell_origin !== binding.shellOrigin) return;
          return managedRuntimeHoldFromPersisted(state.record);
        } finally {
          database.close();
        }
      })());
    },

    async inspectManagedRuntimeHold(
      binding,
      supervisorLifetimeId,
      runtimeGenerationId,
    ) {
      requireRecord(binding, binding.shellOrigin);
      const exactSupervisorLifetimeId = requireCanonicalUuidV4(
        supervisorLifetimeId,
      );
      const exactRuntimeGenerationId = requireCanonicalUuid(runtimeGenerationId);
      return await withStorageDeadline(
        (async () => {
          const database = await openDatabase();
          try {
            const transaction = database.transaction(
              [ACTIVE_STORE_NAME, MANAGED_RUNTIME_HOLD_STORE_NAME],
              "readonly",
            );
            const activeStore = transaction.objectStore(ACTIVE_STORE_NAME);
            const holdStore = transaction.objectStore(
              MANAGED_RUNTIME_HOLD_STORE_NAME,
            );
            const [activeValue, holdValue] = await Promise.all([
              requestResult(activeStore.get(binding.installationId)),
              requestResult(holdStore.get(MANAGED_RUNTIME_HOLD_SCOPE)),
            ]);
            requireMatchingActiveCustody(activeValue, binding);
            if (holdValue === undefined) {
              await transactionComplete(transaction);
              return { state: "not_held" };
            }
            const state = parseManagedRuntimeState(holdValue);
            if (state.record.shell_origin !== binding.shellOrigin) {
              throw new Error(
                "Managed runtime reconciliation state has invalid custody.",
              );
            }
            await transactionComplete(transaction);
            if (state.kind === "notice") {
              return {
                state: "full_restart_recovery_notice_pending",
                notice: managedRuntimeRecoveryNoticeFromPersisted(state.record),
              };
            }
            const existing = state.record;
            const hold = managedRuntimeHoldFromPersisted(existing);
            if (
              existing.supervisor_lifetime_id !== exactSupervisorLifetimeId
            ) {
              return { state: "supervisor_restarted", hold };
            }
            if (
              existing.binding_id !== binding.bindingId ||
              existing.installation_id !== binding.installationId
            ) {
              return { state: "stale_binding_held", hold };
            }
            if (existing.runtime_generation_id === exactRuntimeGenerationId) {
              return { state: "held_same_generation", hold };
            }
            return { state: "verification_required", hold };
          } finally {
            database.close();
          }
        })(),
      );
    },

    async retireManagedRuntimeHoldAfterSupervisorRestart(
      binding,
      holdId,
      heldSupervisorLifetimeId,
      heldRuntimeGenerationId,
      currentSupervisorLifetimeId,
    ) {
      requireRecord(binding, binding.shellOrigin);
      const exactHoldId = requireCanonicalUuid(holdId);
      const exactHeldSupervisorLifetimeId = requireCanonicalUuidV4(
        heldSupervisorLifetimeId,
      );
      const exactHeldRuntimeGenerationId = requireCanonicalUuid(
        heldRuntimeGenerationId,
      );
      const exactCurrentSupervisorLifetimeId = requireCanonicalUuidV4(
        currentSupervisorLifetimeId,
      );
      if (
        exactHeldSupervisorLifetimeId === exactCurrentSupervisorLifetimeId
      ) {
        throw new Error(
          "Managed runtime hold requires a different supervisor lifetime.",
        );
      }
      return await withAbortableStorageDeadline(
        async (registerTransaction) => {
          const database = await openDatabase();
          try {
            const transaction = database.transaction(
              [ACTIVE_STORE_NAME, MANAGED_RUNTIME_HOLD_STORE_NAME],
              "readwrite",
            );
            registerTransaction(transaction);
            const activeStore = transaction.objectStore(ACTIVE_STORE_NAME);
            const holdStore = transaction.objectStore(
              MANAGED_RUNTIME_HOLD_STORE_NAME,
            );
            const [activeValue, holdValue] = await Promise.all([
              requestResult(activeStore.get(binding.installationId)),
              requestResult(holdStore.get(MANAGED_RUNTIME_HOLD_SCOPE)),
            ]);
            requireMatchingActiveCustody(activeValue, binding);
            if (holdValue === undefined) {
              transaction.abort();
              throw new Error(
                "Managed runtime reconciliation hold is unavailable.",
              );
            }
            const state = parseManagedRuntimeState(holdValue);
            let notice: ManagedRuntimeRecoveryNoticeRecord;
            if (state.kind === "notice") {
              const existing = state.record;
              if (
                existing.shell_origin !== binding.shellOrigin ||
                existing.hold_id !== exactHoldId ||
                existing.held_supervisor_lifetime_id !==
                  exactHeldSupervisorLifetimeId ||
                existing.held_runtime_generation_id !==
                  exactHeldRuntimeGenerationId ||
                existing.recovery_supervisor_lifetime_id !==
                  exactCurrentSupervisorLifetimeId
              ) {
                transaction.abort();
                throw new Error(
                  "Managed runtime full-restart recovery notice has conflicting custody.",
                );
              }
              notice = managedRuntimeRecoveryNoticeFromPersisted(existing);
            } else {
              const existing = state.record;
              if (
                existing.shell_origin !== binding.shellOrigin ||
                existing.hold_id !== exactHoldId ||
                existing.supervisor_lifetime_id !==
                  exactHeldSupervisorLifetimeId ||
                existing.runtime_generation_id !==
                  exactHeldRuntimeGenerationId
              ) {
                transaction.abort();
                throw new Error(
                  "Managed runtime reconciliation hold has conflicting custody.",
                );
              }
              const noticeId = requireCanonicalNoticeId(crypto.randomUUID());
              const persistedNotice = toPersistedManagedRuntimeRecoveryNotice(
                existing,
                noticeId,
                exactCurrentSupervisorLifetimeId,
              );
              holdStore.put(persistedNotice);
              notice =
                managedRuntimeRecoveryNoticeFromPersisted(persistedNotice);
            }
            await transactionComplete(transaction);
            return notice;
          } finally {
            database.close();
          }
        },
      );
    },

    async acknowledgeFullRestartRecoveryNotice(
      binding,
      holdId,
      noticeId,
      recoverySupervisorLifetimeId,
    ) {
      requireRecord(binding, binding.shellOrigin);
      const exactHoldId = requireCanonicalUuid(holdId);
      const exactNoticeId = requireCanonicalNoticeId(noticeId);
      const exactRecoverySupervisorLifetimeId = requireCanonicalUuidV4(
        recoverySupervisorLifetimeId,
      );
      await withAbortableStorageDeadline(
        async (registerTransaction) => {
          const database = await openDatabase();
          try {
            const transaction = database.transaction(
              [ACTIVE_STORE_NAME, MANAGED_RUNTIME_HOLD_STORE_NAME],
              "readwrite",
            );
            registerTransaction(transaction);
            const activeStore = transaction.objectStore(ACTIVE_STORE_NAME);
            const holdStore = transaction.objectStore(
              MANAGED_RUNTIME_HOLD_STORE_NAME,
            );
            const [activeValue, holdValue] = await Promise.all([
              requestResult(activeStore.get(binding.installationId)),
              requestResult(holdStore.get(MANAGED_RUNTIME_HOLD_SCOPE)),
            ]);
            requireMatchingActiveCustody(activeValue, binding);
            if (holdValue === undefined) {
              await transactionComplete(transaction);
              return;
            }
            const state = parseManagedRuntimeState(holdValue);
            if (
              state.kind !== "notice" ||
              state.record.shell_origin !== binding.shellOrigin ||
              state.record.hold_id !== exactHoldId ||
              state.record.notice_id !== exactNoticeId ||
              state.record.recovery_supervisor_lifetime_id !==
                exactRecoverySupervisorLifetimeId
            ) {
              transaction.abort();
              throw new Error(
                "Managed runtime full-restart recovery notice has conflicting custody.",
              );
            }
            holdStore.delete(MANAGED_RUNTIME_HOLD_SCOPE);
            await transactionComplete(transaction);
          } finally {
            database.close();
          }
        },
      );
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
  } satisfies BrowserBindingStore);
}

async function updateOwnedHold(
  binding: ActiveBrowserBindingRecord, holdId: string, supervisorLifetimeId: string, runtimeGenerationId: string,
  receipt?: RecordPreparationReceipt,
): Promise<void> {
  requireRecord(binding, binding.shellOrigin);
  const exactHoldId = requireCanonicalUuid(holdId);
  const exactSupervisorLifetimeId = requireCanonicalUuidV4(
    supervisorLifetimeId,
  );
  const exactRuntimeGenerationId = requireCanonicalUuid(runtimeGenerationId);
  return await withAbortableStorageDeadline(
    async (registerTransaction) => {
      const database = await openDatabase();
      try {
        const transaction = database.transaction(
          [ACTIVE_STORE_NAME, MANAGED_RUNTIME_HOLD_STORE_NAME],
          "readwrite",
        );
        registerTransaction(transaction);
        const activeStore = transaction.objectStore(ACTIVE_STORE_NAME);
        const holdStore = transaction.objectStore(
          MANAGED_RUNTIME_HOLD_STORE_NAME,
        );
        const [activeValue, holdValue] = await Promise.all([
          requestResult(activeStore.get(binding.installationId)),
          requestResult(holdStore.get(MANAGED_RUNTIME_HOLD_SCOPE)),
        ]);
        requireMatchingActiveCustody(activeValue, binding);
        if (holdValue !== undefined) {
          const state = parseManagedRuntimeState(holdValue);
          if (
            state.kind !== "hold" ||
            state.record.binding_id !== binding.bindingId ||
            state.record.installation_id !== binding.installationId ||
            state.record.shell_origin !== binding.shellOrigin ||
            state.record.hold_id !== exactHoldId ||
            state.record.supervisor_lifetime_id !==
              exactSupervisorLifetimeId ||
            state.record.runtime_generation_id !== exactRuntimeGenerationId
          ) {
            transaction.abort();
            throw new Error(
              "Managed runtime reconciliation hold has conflicting custody.",
            );
          }
          if (receipt) {
            if (state.record.operation !== "activate" || state.record.preparation_token !== receipt.monitorToken
              || (state.record.preparation_request_id !== undefined && state.record.preparation_request_id !== receipt.requestId)) {
              transaction.abort();
              throw new Error("Database preparation does not match the stored activation.");
            }
            holdStore.put({ ...state.record, preparation_request_id: preparationReceipt(receipt.requestId, receipt.monitorToken).requestId });
          } else {
            holdStore.delete(MANAGED_RUNTIME_HOLD_SCOPE);
          }
        }
        if (receipt && holdValue === undefined) {
          transaction.abort();
          throw new Error("Database preparation has no current activation hold.");
        }
        await transactionComplete(transaction);
      } finally {
        database.close();
      }
    },
  );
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
      if (!database.objectStoreNames.contains(MANAGED_RUNTIME_HOLD_STORE_NAME)) {
        database.createObjectStore(MANAGED_RUNTIME_HOLD_STORE_NAME, {
          keyPath: "scope",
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

async function withAbortableStorageDeadline<T>(
  operation: (
    registerTransaction: (transaction: IDBTransaction) => void,
  ) => Promise<T>,
): Promise<T> {
  let timeout: number | undefined;
  let timedOut = false;
  let transaction: IDBTransaction | undefined;
  return await new Promise<T>((resolve, reject) => {
    const timedOutError = () =>
      new Error("Browser-binding storage timed out.");
    const abortTransaction = (candidate: IDBTransaction): boolean => {
      try {
        candidate.abort();
        return true;
      } catch {
        // A transaction that completed before its deadline cannot commit late.
        return false;
      }
    };
    timeout = window.setTimeout(() => {
      if (transaction === undefined) {
        timedOut = true;
        reject(timedOutError());
        return;
      }
      if (!abortTransaction(transaction)) {
        // Committing/finished transactions are already past the abort boundary.
        // Their completion event must classify the durable write truthfully.
        return;
      }
      timedOut = true;
      reject(timedOutError());
    }, STORAGE_DEADLINE_MS);

    void operation((candidate) => {
      if (transaction !== undefined) {
        abortTransaction(candidate);
        throw new Error("Browser-binding storage transaction is invalid.");
      }
      transaction = candidate;
      if (timedOut) {
        abortTransaction(candidate);
        throw timedOutError();
      }
    }).then(
      (value) => {
        if (!timedOut) resolve(value);
      },
      (error: unknown) => {
        if (!timedOut) reject(error);
      },
    ).finally(() => {
      if (timeout !== undefined) window.clearTimeout(timeout);
    });
  });
}
