import { webcrypto } from "node:crypto";
import {
  afterEach,
  beforeEach,
  describe,
  expect,
  test,
  vi,
} from "vitest";

import {
  BROWSER_BINDING_CREDENTIAL_SCHEMA,
  createBrowserBindingStore,
  createPendingBrowserBinding,
  decodeManagedRuntimeHoldRecord,
  decodeManagedRuntimeRecoveryNoticeRecord,
  type ActiveBrowserBindingRecord,
} from "./browserBindingStore";

const SHELL_ORIGIN = "http://127.0.0.1:49152";
const BINDING_ID = "10000000-0000-4000-8000-000000000001";
const REGISTRATION_ID = "10000000-0000-4000-8000-000000000002";
const INSTALLATION_ID = "10000000-0000-4000-8000-000000000003";
const HOLD_ID = "10000000-0000-4000-8000-000000000004";
const SUPERVISOR_LIFETIME_ID = "10000000-0000-4000-8000-000000000005";
const RUNTIME_GENERATION_ID = "10000000-0000-4000-8000-000000000006";
const CURRENT_SUPERVISOR_LIFETIME_ID =
  "10000000-0000-4000-8000-000000000007";
const NOTICE_ID = "10000000-0000-4000-8000-000000000008";
const OTHER_HOLD_ID = "10000000-0000-4000-8000-000000000009";
const OTHER_SUPERVISOR_LIFETIME_ID =
  "10000000-0000-4000-8000-00000000000a";
const OTHER_RUNTIME_GENERATION_ID =
  "10000000-0000-4000-8000-00000000000b";

let originalCrypto: Crypto;

describe("durable browser-binding key custody", () => {
  beforeEach(() => {
    originalCrypto = globalThis.crypto;
    Object.defineProperty(globalThis, "crypto", {
      configurable: true,
      value: webcrypto,
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    Object.defineProperty(globalThis, "crypto", {
      configurable: true,
      value: originalCrypto,
    });
  });

  test("creates one nonextractable P-256 key and canonical 91-byte SPKI", async () => {
    const identities = [BINDING_ID, REGISTRATION_ID][Symbol.iterator]();
    const pending = await createPendingBrowserBinding(
      SHELL_ORIGIN,
      () => identities.next().value ?? "",
    );

    expect(pending).toMatchObject({
      state: "pending",
      bindingId: BINDING_ID,
      registrationRequestId: REGISTRATION_ID,
      shellOrigin: SHELL_ORIGIN,
      credentialSchema: BROWSER_BINDING_CREDENTIAL_SCHEMA,
    });
    expect(pending.privateKey.extractable).toBe(false);
    expect(pending.privateKey.type).toBe("private");
    expect(pending.privateKey.usages).toEqual(["sign"]);
    await expect(
      crypto.subtle.exportKey("pkcs8", pending.privateKey),
    ).rejects.toThrow(/not extractable/i);
    expect(decodeBase64Url(pending.publicSpkiBase64url)).toHaveLength(91);
  });

  test("rejects non-loopback origins and colliding identities", async () => {
    await expect(
      createPendingBrowserBinding("http://localhost:49152"),
    ).rejects.toThrow("origin");
    await expect(
      createPendingBrowserBinding(SHELL_ORIGIN, () => BINDING_ID),
    ).rejects.toThrow("identities");
  });

  test("decodes one exact durable managed-runtime hold", () => {
    expect(decodeManagedRuntimeHoldRecord(persistedManagedRuntimeHold())).toEqual({
      holdId: HOLD_ID,
      bindingId: BINDING_ID,
      installationId: INSTALLATION_ID,
      shellOrigin: SHELL_ORIGIN,
      supervisorLifetimeId: SUPERVISOR_LIFETIME_ID,
      runtimeGenerationId: RUNTIME_GENERATION_ID,
      subject: {
        operation: "activate",
        pluginId: "ai.branespace.example",
        sourceDiscovered: true,
        sourceVersion: "1.0.0",
        sourceManifestDigest: `sha256:${"a".repeat(64)}`,
        installed: true,
        lifecycleVersion: "1.0.0",
        lifecycleState: "enabled",
        enabled: true,
        activated: false,
      },
    });
  });

  test.each([
    ["missing source version", { source_version: null }],
    ["missing source digest", { source_manifest_digest: null }],
    ["whitespace source version", { source_version: " 1.0.0" }],
    ["NUL lifecycle version", { lifecycle_version: "1.0.0\0" }],
    ["unknown lifecycle state", { lifecycle_state: "ready" }],
    ["incoherent activation", { enabled: false, activated: true }],
    ["non-canonical plugin identity", { plugin_id: "ai.branespace.bad-id" }],
    ["incomplete source identity", { source_discovered: false }],
    [
      "absent source for install",
      {
        operation: "install",
        source_discovered: false,
        source_version: null,
        source_manifest_digest: null,
      },
    ],
    [
      "absent source for activate",
      {
        source_discovered: false,
        source_version: null,
        source_manifest_digest: null,
      },
    ],
    [
      "non-v4 supervisor lifetime",
      { supervisor_lifetime_id: "10000000-0000-3000-8000-000000000005" },
    ],
    ["unknown field", { unexpected: true }],
  ])("rejects a corrupt persisted hold with %s", (_label, overrides) => {
    expect(() =>
      decodeManagedRuntimeHoldRecord({
        ...persistedManagedRuntimeHold(),
        ...overrides,
      }),
    ).toThrow();
  });

  test.each([
    ["same-release reinstall", { operation: "install" }],
    ["already-active activation", { activated: true }],
    [
      "disable from installed state",
      {
        operation: "disable",
        lifecycle_state: "installed",
        enabled: false,
      },
    ],
    [
      "enable with an exact absent-source identity",
      {
        operation: "enable",
        source_discovered: false,
        source_version: null,
        source_manifest_digest: null,
        lifecycle_state: "disabled",
        enabled: false,
      },
    ],
    [
      "disable with an exact absent-source identity",
      {
        operation: "disable",
        source_discovered: false,
        source_version: null,
        source_manifest_digest: null,
      },
    ],
  ])("accepts a coherent %s hold subject", (_label, overrides) => {
    expect(() =>
      decodeManagedRuntimeHoldRecord({
        ...persistedManagedRuntimeHold(),
        ...overrides,
      }),
    ).not.toThrow();
  });

  test.each(["enable", "uninstall"] as const)("persists and reads back an absent-source %s subject", async (operation) => {
    const binding = await activeBinding();
    const durable = managedRuntimeDatabase(binding, undefined);
    vi.stubGlobal("indexedDB", {
      open: () => immediateIdbRequest(durable.database),
    });
    const store = createBrowserBindingStore();

    const holdId = await store.armManagedRuntimeHold(
      binding,
      SUPERVISOR_LIFETIME_ID,
      RUNTIME_GENERATION_ID,
      {
        operation,
        pluginId: "ai.branespace.example",
        sourceDiscovered: false,
        sourceVersion: null,
        sourceManifestDigest: null,
        installed: true,
        lifecycleVersion: "1.0.0",
        lifecycleState: "disabled",
        enabled: false,
        activated: false,
      },
    );

    expect(durable.slot()).toMatchObject({
      hold_id: holdId,
      operation,
      source_discovered: false,
      source_version: null,
      source_manifest_digest: null,
      lifecycle_state: "disabled",
      enabled: false,
    });
    await expect(
      store.inspectManagedRuntimeHold(
        binding,
        SUPERVISOR_LIFETIME_ID,
        RUNTIME_GENERATION_ID,
      ),
    ).resolves.toMatchObject({
      state: "held_same_generation",
      hold: {
        holdId,
        subject: {
          operation,
          sourceDiscovered: false,
          sourceVersion: null,
          sourceManifestDigest: null,
        },
      },
    });
  });

  test("pins recovery before activation and only attaches a receipt to its exact hold and secret", async () => {
    const binding = await activeBinding();
    const durable = managedRuntimeDatabase(binding, undefined);
    vi.stubGlobal("indexedDB", { open: () => immediateIdbRequest(durable.database) });
    const store = createBrowserBindingStore();
    const { subject } = decodeManagedRuntimeHoldRecord(persistedManagedRuntimeHold());
    const monitorToken = "a".repeat(43);
    const receipt = { monitorToken, requestId: NOTICE_ID };
    const holdId = await store.armManagedRuntimeHold(binding, SUPERVISOR_LIFETIME_ID, RUNTIME_GENERATION_ID, subject, monitorToken);
    expect((await store.loadPreparationHold(binding))?.preparation?.monitorToken).toBe(monitorToken);
    await expect(store.retainPreparationReceipt(binding, OTHER_HOLD_ID, SUPERVISOR_LIFETIME_ID, RUNTIME_GENERATION_ID, receipt)).rejects.toThrow();
    await expect(store.retainPreparationReceipt(binding, holdId, SUPERVISOR_LIFETIME_ID, RUNTIME_GENERATION_ID, { ...receipt, monitorToken: "b".repeat(43) })).rejects.toThrow();
    await store.retainPreparationReceipt(binding, holdId, SUPERVISOR_LIFETIME_ID, RUNTIME_GENERATION_ID, receipt);
    expect((await store.loadPreparationHold(binding))?.preparation).toEqual(receipt);
    await expect(store.retainPreparationReceipt(binding, holdId, SUPERVISOR_LIFETIME_ID, RUNTIME_GENERATION_ID, { ...receipt, requestId: OTHER_HOLD_ID })).rejects.toThrow();
    await store.clearManagedRuntimeHold(binding, holdId, SUPERVISOR_LIFETIME_ID, RUNTIME_GENERATION_ID);
    expect(await store.loadPreparationHold(binding)).toBeUndefined();
  });

  test("decodes one exact durable full-restart recovery notice", () => {
    expect(
      decodeManagedRuntimeRecoveryNoticeRecord(
        persistedManagedRuntimeRecoveryNotice(),
      ),
    ).toEqual({
      noticeId: NOTICE_ID,
      bindingId: BINDING_ID,
      installationId: INSTALLATION_ID,
      shellOrigin: SHELL_ORIGIN,
      holdId: HOLD_ID,
      heldSupervisorLifetimeId: SUPERVISOR_LIFETIME_ID,
      heldRuntimeGenerationId: RUNTIME_GENERATION_ID,
      recoverySupervisorLifetimeId: CURRENT_SUPERVISOR_LIFETIME_ID,
    });
  });

  test.each([
    ["wrong schema", { schema: "shell.managed_runtime_reconciliation_hold.v1" }],
    ["wrong scope", { scope: "other" }],
    [
      "non-v4 notice identity",
      { notice_id: "10000000-0000-3000-8000-000000000008" },
    ],
    [
      "non-v4 held supervisor lifetime",
      {
        held_supervisor_lifetime_id:
          "10000000-0000-3000-8000-000000000005",
      },
    ],
    [
      "non-v4 recovery supervisor lifetime",
      {
        recovery_supervisor_lifetime_id:
          "10000000-0000-3000-8000-000000000007",
      },
    ],
    [
      "unchanged supervisor lifetime",
      { recovery_supervisor_lifetime_id: SUPERVISOR_LIFETIME_ID },
    ],
    ["non-loopback origin", { shell_origin: "http://localhost:49152" }],
    ["unknown field", { unexpected: true }],
  ])("rejects a corrupt recovery notice with %s", (_label, overrides) => {
    expect(() =>
      decodeManagedRuntimeRecoveryNoticeRecord({
        ...persistedManagedRuntimeRecoveryNotice(),
        ...overrides,
      }),
    ).toThrow();
  });

  test("rejects a recovery notice with a missing exact field", () => {
    const notice = persistedManagedRuntimeRecoveryNotice();
    delete notice.notice_id;
    expect(() => decodeManagedRuntimeRecoveryNoticeRecord(notice)).toThrow();
  });

  test("atomically replaces a hold with a durable notice and acknowledges it exactly", async () => {
    const binding = await activeBinding();
    const durable = managedRuntimeDatabase(
      binding,
      persistedManagedRuntimeHold(),
    );
    vi.stubGlobal("indexedDB", {
      open: () => immediateIdbRequest(durable.database),
    });
    const store = createBrowserBindingStore();

    const notice = await store.retireManagedRuntimeHoldAfterSupervisorRestart(
      binding,
      HOLD_ID,
      SUPERVISOR_LIFETIME_ID,
      RUNTIME_GENERATION_ID,
      CURRENT_SUPERVISOR_LIFETIME_ID,
    );

    expect(notice).toEqual({
      noticeId: expect.stringMatching(
        /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
      ),
      bindingId: BINDING_ID,
      installationId: INSTALLATION_ID,
      shellOrigin: SHELL_ORIGIN,
      holdId: HOLD_ID,
      heldSupervisorLifetimeId: SUPERVISOR_LIFETIME_ID,
      heldRuntimeGenerationId: RUNTIME_GENERATION_ID,
      recoverySupervisorLifetimeId: CURRENT_SUPERVISOR_LIFETIME_ID,
    });
    expect(durable.slot()).toEqual({
      schema: "shell.managed_runtime_full_restart_recovery_notice.v1",
      version: 1,
      scope: "active-installed-binding",
      binding_id: BINDING_ID,
      installation_id: INSTALLATION_ID,
      shell_origin: SHELL_ORIGIN,
      hold_id: HOLD_ID,
      held_supervisor_lifetime_id: SUPERVISOR_LIFETIME_ID,
      held_runtime_generation_id: RUNTIME_GENERATION_ID,
      notice_id: notice.noticeId,
      recovery_supervisor_lifetime_id: CURRENT_SUPERVISOR_LIFETIME_ID,
    });
    expect(durable.putCount()).toBe(1);

    const freshStore = createBrowserBindingStore();
    await expect(
      freshStore.inspectManagedRuntimeHold(
        binding,
        CURRENT_SUPERVISOR_LIFETIME_ID,
        OTHER_RUNTIME_GENERATION_ID,
      ),
    ).resolves.toEqual({
      state: "full_restart_recovery_notice_pending",
      notice,
    });

    await expect(
      freshStore.clearManagedRuntimeHold(
        binding,
        HOLD_ID,
        SUPERVISOR_LIFETIME_ID,
        RUNTIME_GENERATION_ID,
      ),
    ).rejects.toThrow("conflicting custody");
    await expect(
      freshStore.armManagedRuntimeHold(
        binding,
        CURRENT_SUPERVISOR_LIFETIME_ID,
        OTHER_RUNTIME_GENERATION_ID,
        decodeManagedRuntimeHoldRecord(persistedManagedRuntimeHold()).subject,
      ),
    ).rejects.toThrow("already pending");
    expect(durable.slot()).toMatchObject({ notice_id: notice.noticeId });

    for (const [holdId, noticeId, supervisorLifetimeId] of [
      [OTHER_HOLD_ID, notice.noticeId, CURRENT_SUPERVISOR_LIFETIME_ID],
      [HOLD_ID, NOTICE_ID, CURRENT_SUPERVISOR_LIFETIME_ID],
      [HOLD_ID, notice.noticeId, OTHER_SUPERVISOR_LIFETIME_ID],
    ] as const) {
      await expect(
        freshStore.acknowledgeFullRestartRecoveryNotice(
          binding,
          holdId,
          noticeId,
          supervisorLifetimeId,
        ),
      ).rejects.toThrow("conflicting custody");
      expect(durable.slot()).toMatchObject({ notice_id: notice.noticeId });
    }

    const staleBinding = Object.freeze({
      ...binding,
      activatedAt: "2026-09-06T00:00:01.000Z",
    });
    await expect(
      freshStore.acknowledgeFullRestartRecoveryNotice(
        staleBinding,
        HOLD_ID,
        notice.noticeId,
        CURRENT_SUPERVISOR_LIFETIME_ID,
      ),
    ).rejects.toThrow("active custody changed");
    expect(durable.slot()).toMatchObject({ notice_id: notice.noticeId });

    await expect(
      freshStore.acknowledgeFullRestartRecoveryNotice(
        binding,
        HOLD_ID,
        notice.noticeId,
        CURRENT_SUPERVISOR_LIFETIME_ID,
      ),
    ).resolves.toBeUndefined();
    expect(durable.slot()).toBeUndefined();
    await expect(
      freshStore.acknowledgeFullRestartRecoveryNotice(
        binding,
        HOLD_ID,
        notice.noticeId,
        CURRENT_SUPERVISOR_LIFETIME_ID,
      ),
    ).resolves.toBeUndefined();
  });

  test("makes retirement idempotent only for the exact durable notice", async () => {
    const binding = await activeBinding();
    const durable = managedRuntimeDatabase(
      binding,
      persistedManagedRuntimeRecoveryNotice(),
    );
    vi.stubGlobal("indexedDB", {
      open: () => immediateIdbRequest(durable.database),
    });
    const store = createBrowserBindingStore();

    await expect(
      store.retireManagedRuntimeHoldAfterSupervisorRestart(
        binding,
        HOLD_ID,
        SUPERVISOR_LIFETIME_ID,
        RUNTIME_GENERATION_ID,
        CURRENT_SUPERVISOR_LIFETIME_ID,
      ),
    ).resolves.toEqual(
      decodeManagedRuntimeRecoveryNoticeRecord(
        persistedManagedRuntimeRecoveryNotice(),
      ),
    );
    expect(durable.putCount()).toBe(0);

    for (const args of [
      [
        OTHER_HOLD_ID,
        SUPERVISOR_LIFETIME_ID,
        RUNTIME_GENERATION_ID,
        CURRENT_SUPERVISOR_LIFETIME_ID,
      ],
      [
        HOLD_ID,
        OTHER_SUPERVISOR_LIFETIME_ID,
        RUNTIME_GENERATION_ID,
        CURRENT_SUPERVISOR_LIFETIME_ID,
      ],
      [
        HOLD_ID,
        SUPERVISOR_LIFETIME_ID,
        OTHER_RUNTIME_GENERATION_ID,
        CURRENT_SUPERVISOR_LIFETIME_ID,
      ],
      [
        HOLD_ID,
        SUPERVISOR_LIFETIME_ID,
        RUNTIME_GENERATION_ID,
        OTHER_SUPERVISOR_LIFETIME_ID,
      ],
    ] as const) {
      await expect(
        store.retireManagedRuntimeHoldAfterSupervisorRestart(
          binding,
          args[0],
          args[1],
          args[2],
          args[3],
        ),
      ).rejects.toThrow("conflicting custody");
      expect(durable.slot()).toEqual(
        persistedManagedRuntimeRecoveryNotice(),
      );
    }

    const absent = managedRuntimeDatabase(binding, undefined);
    vi.stubGlobal("indexedDB", {
      open: () => immediateIdbRequest(absent.database),
    });
    await expect(
      createBrowserBindingStore().retireManagedRuntimeHoldAfterSupervisorRestart(
        binding,
        HOLD_ID,
        SUPERVISOR_LIFETIME_ID,
        RUNTIME_GENERATION_ID,
        CURRENT_SUPERVISOR_LIFETIME_ID,
      ),
    ).rejects.toThrow("hold is unavailable");
  });

  test("preserves historical binding custody while recovering under the current active binding", async () => {
    const binding = await activeBinding();
    const historicalBindingId = OTHER_HOLD_ID;
    const historicalInstallationId = OTHER_RUNTIME_GENERATION_ID;
    const durable = managedRuntimeDatabase(binding, {
      ...persistedManagedRuntimeHold(),
      binding_id: historicalBindingId,
      installation_id: historicalInstallationId,
    });
    vi.stubGlobal("indexedDB", {
      open: () => immediateIdbRequest(durable.database),
    });
    const store = createBrowserBindingStore();

    const notice = await store.retireManagedRuntimeHoldAfterSupervisorRestart(
      binding,
      HOLD_ID,
      SUPERVISOR_LIFETIME_ID,
      RUNTIME_GENERATION_ID,
      CURRENT_SUPERVISOR_LIFETIME_ID,
    );
    expect(notice).toMatchObject({
      bindingId: historicalBindingId,
      installationId: historicalInstallationId,
    });
    await expect(
      store.acknowledgeFullRestartRecoveryNotice(
        binding,
        HOLD_ID,
        notice.noticeId,
        CURRENT_SUPERVISOR_LIFETIME_ID,
      ),
    ).resolves.toBeUndefined();
    expect(durable.slot()).toBeUndefined();
  });

  test("a stale acknowledgement cannot erase a newer hold", async () => {
    const binding = await activeBinding();
    const durable = managedRuntimeDatabase(binding, undefined);
    vi.stubGlobal("indexedDB", {
      open: () => immediateIdbRequest(durable.database),
    });
    const store = createBrowserBindingStore();

    await store.armManagedRuntimeHold(
      binding,
      CURRENT_SUPERVISOR_LIFETIME_ID,
      OTHER_RUNTIME_GENERATION_ID,
      decodeManagedRuntimeHoldRecord(persistedManagedRuntimeHold()).subject,
    );
    await expect(
      store.acknowledgeFullRestartRecoveryNotice(
        binding,
        HOLD_ID,
        NOTICE_ID,
        CURRENT_SUPERVISOR_LIFETIME_ID,
      ),
    ).rejects.toThrow("conflicting custody");
    expect(durable.slot()).toMatchObject({
      schema: "shell.managed_runtime_reconciliation_hold.v1",
      supervisor_lifetime_id: CURRENT_SUPERVISOR_LIFETIME_ID,
      runtime_generation_id: OTHER_RUNTIME_GENERATION_ID,
    });
  });

  test("aborts a delayed full-restart retirement before it can commit late", async () => {
    vi.useFakeTimers();
    const binding = await activeBinding();
    const delayed = delayedRetirementDatabase(binding);
    vi.stubGlobal("indexedDB", {
      open: () => immediateIdbRequest(delayed.database),
    });

    const retirement = createBrowserBindingStore()
      .retireManagedRuntimeHoldAfterSupervisorRestart(
        binding,
        HOLD_ID,
        SUPERVISOR_LIFETIME_ID,
        RUNTIME_GENERATION_ID,
        CURRENT_SUPERVISOR_LIFETIME_ID,
      );
    await delayed.transitionRequested;
    const rejection = expect(retirement).rejects.toThrow(
      "Browser-binding storage timed out.",
    );

    await vi.advanceTimersByTimeAsync(2_000);
    await rejection;
    expect(delayed.abort).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1_000);
    expect(delayed.slot()).toEqual(persistedManagedRuntimeHold());
  });

  test("awaits committed retirement when the deadline can no longer abort it", async () => {
    vi.useFakeTimers();
    const binding = await activeBinding();
    const delayed = delayedRetirementDatabase(binding, {
      commitAfterMs: 1_500,
      completeAfterMs: 2_500,
    });
    vi.stubGlobal("indexedDB", {
      open: () => immediateIdbRequest(delayed.database),
    });

    let settled = false;
    const retirement = createBrowserBindingStore()
      .retireManagedRuntimeHoldAfterSupervisorRestart(
        binding,
        HOLD_ID,
        SUPERVISOR_LIFETIME_ID,
        RUNTIME_GENERATION_ID,
        CURRENT_SUPERVISOR_LIFETIME_ID,
      )
      .finally(() => {
        settled = true;
      });
    await delayed.transitionRequested;

    await vi.advanceTimersByTimeAsync(2_000);
    expect(delayed.abort).toHaveBeenCalledTimes(1);
    expect(delayed.slot()).toMatchObject({
      schema: "shell.managed_runtime_full_restart_recovery_notice.v1",
      recovery_supervisor_lifetime_id: CURRENT_SUPERVISOR_LIFETIME_ID,
    });
    expect(settled).toBe(false);

    await vi.advanceTimersByTimeAsync(500);
    await expect(retirement).resolves.toMatchObject({
      holdId: HOLD_ID,
      recoverySupervisorLifetimeId: CURRENT_SUPERVISOR_LIFETIME_ID,
    });
    expect(settled).toBe(true);
  });
});

async function activeBinding(): Promise<ActiveBrowserBindingRecord> {
  const identities = [BINDING_ID, REGISTRATION_ID][Symbol.iterator]();
  const pending = await createPendingBrowserBinding(
    SHELL_ORIGIN,
    () => identities.next().value ?? "",
  );
  return Object.freeze({
    ...pending,
    state: "active",
    installationId: INSTALLATION_ID,
    activatedAt: "2026-09-06T00:00:00.000Z",
  });
}

function managedRuntimeDatabase(
  binding: ActiveBrowserBindingRecord,
  initialSlot: Record<string, unknown> | undefined,
): {
  readonly database: IDBDatabase;
  readonly slot: () => Record<string, unknown> | undefined;
  readonly putCount: () => number;
} {
  const unchanged = Symbol("unchanged");
  let runtimeSlot = initialSlot;
  let puts = 0;
  const database = {
    transaction: () => {
      let staged: Record<string, unknown> | undefined | typeof unchanged =
        unchanged;
      let aborted = false;
      let finished = false;
      let completionScheduled = false;
      let oncomplete: ((event: Event) => void) | null = null;
      const transaction = {
        onabort: null as ((event: Event) => void) | null,
        onerror: null as ((event: Event) => void) | null,
        objectStore(name: string) {
          if (name === "active-binding") {
            return {
              get: (key: unknown) =>
                immediateIdbRequest(
                  key === binding.installationId
                    ? persistedActiveBinding(binding)
                    : undefined,
                ),
            };
          }
          if (name !== "managed-runtime-hold") {
            throw new Error(`Unexpected object store ${name}.`);
          }
          return {
            get: () => immediateIdbRequest(runtimeSlot),
            put: (value: unknown) => {
              puts += 1;
              staged = value as Record<string, unknown>;
            },
            delete: () => {
              staged = undefined;
            },
          };
        },
        abort: vi.fn(() => {
          if (finished) {
            throw new DOMException(
              "The transaction already completed.",
              "InvalidStateError",
            );
          }
          aborted = true;
          transaction.onabort?.(new Event("abort"));
        }),
      };
      Object.defineProperty(transaction, "oncomplete", {
        configurable: true,
        get: () => oncomplete,
        set: (handler: ((event: Event) => void) | null) => {
          oncomplete = handler;
          if (completionScheduled) return;
          completionScheduled = true;
          queueMicrotask(() => {
            if (aborted) return;
            if (staged !== unchanged) runtimeSlot = staged;
            finished = true;
            oncomplete?.(new Event("complete"));
          });
        },
      });
      return transaction;
    },
    close: vi.fn(),
  } as unknown as IDBDatabase;
  return {
    database,
    slot: () => runtimeSlot,
    putCount: () => puts,
  };
}

function delayedRetirementDatabase(
  binding: ActiveBrowserBindingRecord,
  timing: {
    readonly commitAfterMs: number;
    readonly completeAfterMs: number;
  } = { commitAfterMs: 2_500, completeAfterMs: 2_500 },
): {
  readonly database: IDBDatabase;
  readonly transitionRequested: Promise<void>;
  readonly abort: ReturnType<typeof vi.fn>;
  readonly slot: () => Record<string, unknown> | undefined;
} {
  let runtimeSlot: Record<string, unknown> | undefined =
    persistedManagedRuntimeHold();
  let transactionAborted = false;
  let transactionCommitted = false;
  let resolveTransitionRequested: () => void = () => {};
  const transitionRequested = new Promise<void>((resolve) => {
    resolveTransitionRequested = resolve;
  });
  const transaction = {
    onabort: null as ((event: Event) => void) | null,
    oncomplete: null as ((event: Event) => void) | null,
    onerror: null as ((event: Event) => void) | null,
    objectStore(name: string) {
      if (name === "active-binding") {
        return {
          get: () => immediateIdbRequest(persistedActiveBinding(binding)),
        };
      }
      if (name !== "managed-runtime-hold") {
        throw new Error(`Unexpected object store ${name}.`);
      }
      return {
        get: () => immediateIdbRequest(runtimeSlot),
        put: (value: unknown) => {
          resolveTransitionRequested();
          window.setTimeout(() => {
            if (transactionAborted) return;
            runtimeSlot = value as Record<string, unknown>;
            transactionCommitted = true;
          }, timing.commitAfterMs);
          window.setTimeout(() => {
            if (transactionAborted) return;
            transaction.oncomplete?.(new Event("complete"));
          }, timing.completeAfterMs);
        },
      };
    },
    abort: vi.fn(() => {
      if (transactionCommitted) {
        throw new DOMException(
          "The transaction already committed.",
          "InvalidStateError",
        );
      }
      transactionAborted = true;
      transaction.onabort?.(new Event("abort"));
    }),
  };
  const database = {
    transaction: () => transaction,
    close: vi.fn(),
  } as unknown as IDBDatabase;
  return {
    database,
    transitionRequested,
    abort: transaction.abort,
    slot: () => runtimeSlot,
  };
}

function immediateIdbRequest<T>(result: T): IDBRequest<T> {
  const request = { result } as { result: T; onsuccess?: unknown };
  Object.defineProperty(request, "onsuccess", {
    configurable: true,
    set(handler: ((this: IDBRequest<T>, event: Event) => void) | null) {
      handler?.call(request as unknown as IDBRequest<T>, new Event("success"));
    },
  });
  return request as unknown as IDBRequest<T>;
}

function persistedActiveBinding(
  binding: ActiveBrowserBindingRecord,
): Record<string, unknown> {
  return {
    schema: "shell.browser_binding_private_key.v2",
    version: 2,
    state: "active",
    binding_id: binding.bindingId,
    registration_request_id: binding.registrationRequestId,
    shell_origin: binding.shellOrigin,
    credential_schema: binding.credentialSchema,
    public_spki_base64url: binding.publicSpkiBase64url,
    private_key: binding.privateKey,
    created_at: binding.createdAt,
    installation_id: binding.installationId,
    activated_at: binding.activatedAt,
  };
}

function persistedManagedRuntimeHold(): Record<string, unknown> {
  return {
    schema: "shell.managed_runtime_reconciliation_hold.v1",
    version: 1,
    scope: "active-installed-binding",
    binding_id: BINDING_ID,
    installation_id: INSTALLATION_ID,
    shell_origin: SHELL_ORIGIN,
    hold_id: HOLD_ID,
    supervisor_lifetime_id: SUPERVISOR_LIFETIME_ID,
    runtime_generation_id: RUNTIME_GENERATION_ID,
    operation: "activate",
    plugin_id: "ai.branespace.example",
    source_discovered: true,
    source_version: "1.0.0",
    source_manifest_digest: `sha256:${"a".repeat(64)}`,
    installed: true,
    lifecycle_version: "1.0.0",
    lifecycle_state: "enabled",
    enabled: true,
    activated: false,
  };
}

function persistedManagedRuntimeRecoveryNotice(): Record<string, unknown> {
  return {
    schema: "shell.managed_runtime_full_restart_recovery_notice.v1",
    version: 1,
    scope: "active-installed-binding",
    binding_id: BINDING_ID,
    installation_id: INSTALLATION_ID,
    shell_origin: SHELL_ORIGIN,
    hold_id: HOLD_ID,
    held_supervisor_lifetime_id: SUPERVISOR_LIFETIME_ID,
    held_runtime_generation_id: RUNTIME_GENERATION_ID,
    notice_id: NOTICE_ID,
    recovery_supervisor_lifetime_id: CURRENT_SUPERVISOR_LIFETIME_ID,
  };
}

function decodeBase64Url(value: string): Uint8Array {
  const remainder = value.length % 4;
  const decoded = atob(
    value.replace(/-/g, "+").replace(/_/g, "/") +
      (remainder === 0 ? "" : "=".repeat(4 - remainder)),
  );
  return Uint8Array.from(decoded, (character) => character.charCodeAt(0));
}
