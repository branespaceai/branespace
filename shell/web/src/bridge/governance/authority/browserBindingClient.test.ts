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
  createPendingBrowserBinding,
  type ActiveBrowserBindingRecord,
  type BrowserBindingStore,
  type ManagedRuntimeHoldInspection,
  type ManagedRuntimeHoldRecord,
  type ManagedRuntimeRecoveryNoticeRecord,
} from "../../../browserBindings/browserBindingStore";
import {
  BrowserBindingClientError,
  createBrowserBindingOperations,
  registerBrowserBinding,
  renewBrowserBinding,
} from "./browserBindingClient";
import { createBrowserBindingRecovery } from "./browserBindingRecovery";

const SHELL_ORIGIN = "http://127.0.0.1:49152";
const BINDING_ID = "10000000-0000-4000-8000-000000000001";
const REGISTRATION_ID = "10000000-0000-4000-8000-000000000002";
const LAUNCH_PRESENTER_ID = "10000000-0000-4000-8000-000000000003";
const REGISTRATION_CHALLENGE_ID = "10000000-0000-4000-8000-000000000004";
const PAGE_ID = "10000000-0000-4000-8000-000000000005";
const RENEWAL_ID = "10000000-0000-4000-8000-000000000006";
const RENEWAL_CHALLENGE_ID = "10000000-0000-4000-8000-000000000007";
const INSTALLATION_ID = "10000000-0000-4000-8000-000000000008";
const GENERATION_ID = "10000000-0000-4000-8000-000000000009";
const SUPERVISOR_LIFETIME_ID = "30000000-0000-4000-8000-000000000003";
const PRESENTER_ID = "10000000-0000-4000-8000-00000000000a";
const PAIRING_REQUEST_ID = "10000000-0000-4000-8000-00000000000b";
const PAIRING_CHALLENGE_ID = "10000000-0000-4000-8000-00000000000c";
const PAIRING_LAUNCH_ID = "10000000-0000-4000-8000-00000000000d";
const INVENTORY_REQUEST_ID = "10000000-0000-4000-8000-00000000000e";
const INVENTORY_CHALLENGE_ID = "10000000-0000-4000-8000-00000000000f";
const REVOCATION_REQUEST_ID = "20000000-0000-4000-8000-000000000001";
const REVOCATION_CHALLENGE_ID = "20000000-0000-4000-8000-000000000002";
const TARGET_BINDING_ID = "20000000-0000-4000-8000-000000000003";
const AUTHORITY_TOKEN = "current.process-bearer";
const ISSUED = "2099-09-05T12:00:00.123456Z";
const CHALLENGE_EXPIRES = "2099-09-05T12:00:30.123456Z";
const PRESENTER_EXPIRES = "2099-09-05T20:00:00.123456Z";

let originalCrypto: Crypto;

describe("browser-binding v2 client", () => {
  beforeEach(() => {
    originalCrypto = globalThis.crypto;
    Object.defineProperty(globalThis, "crypto", {
      configurable: true,
      value: webcrypto,
    });
    vi.stubGlobal("window", {
      setTimeout: globalThis.setTimeout.bind(globalThis),
      clearTimeout: globalThis.clearTimeout.bind(globalThis),
    });
  });

  afterEach(() => {
    Object.defineProperty(globalThis, "crypto", {
      configurable: true,
      value: originalCrypto,
    });
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  test("dual-proves registration then renews without an old bearer", async () => {
    const pending = await pendingBinding();
    const launchKeyBytes = new Uint8Array(32).fill(0x5a);
    const launchKey = await crypto.subtle.importKey(
      "raw",
      launchKeyBytes,
      { name: "HMAC", hash: "SHA-256" },
      false,
      ["sign"],
    );
    const registrationInput = new Uint8Array([1, 3, 5, 7, 9]);
    const renewalInput = new Uint8Array([2, 4, 6, 8, 10]);
    const publicKey = await crypto.subtle.importKey(
      "spki",
      decodeBase64Url(pending.publicSpkiBase64url),
      { name: "ECDSA", namedCurve: "P-256" },
      false,
      ["verify"],
    );
    const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      const headers = new Headers(init?.headers);
      const request = JSON.parse(String(init?.body)) as Record<string, unknown>;
      if (path.endsWith("/registration-challenges")) {
        expect(headers.get("Authorization")).toBe(`Bearer ${AUTHORITY_TOKEN}`);
        expect(request).toMatchObject({
          binding_id: BINDING_ID,
          registration_request_id: REGISTRATION_ID,
          launch_presenter_session_id: LAUNCH_PRESENTER_ID,
          public_spki_base64url: pending.publicSpkiBase64url,
        });
        return jsonResponse(
          challengeResponse(
            "registration",
            REGISTRATION_CHALLENGE_ID,
            REGISTRATION_ID,
            registrationInput,
          ),
          201,
        );
      }
      if (path.endsWith("/registrations")) {
        expect(headers.get("Authorization")).toBe(`Bearer ${AUTHORITY_TOKEN}`);
        expect(
          await crypto.subtle.verify(
            { name: "ECDSA", hash: "SHA-256" },
            publicKey,
            decodeBase64Url(String(request.ecdsa_signature_base64url)),
            registrationInput,
          ),
        ).toBe(true);
        const expectedMac = new Uint8Array(
          await crypto.subtle.sign("HMAC", launchKey, registrationInput),
        );
        expect(request.launch_presenter_mac).toBe(
          `hmac-sha256:${hex(expectedMac)}`,
        );
        return jsonResponse(registrationResponse(), 201);
      }
      if (path.endsWith("/renewal-challenges")) {
        expect(headers.has("Authorization")).toBe(false);
        expect(request).toMatchObject({
          binding_id: BINDING_ID,
          page_instance_id: PAGE_ID,
          renewal_request_id: RENEWAL_ID,
        });
        return jsonResponse(
          challengeResponse(
            "renewal",
            RENEWAL_CHALLENGE_ID,
            RENEWAL_ID,
            renewalInput,
          ),
          201,
        );
      }
      if (path.endsWith("/renewals")) {
        expect(headers.has("Authorization")).toBe(false);
        expect(
          await crypto.subtle.verify(
            { name: "ECDSA", hash: "SHA-256" },
            publicKey,
            decodeBase64Url(String(request.ecdsa_signature_base64url)),
            renewalInput,
          ),
        ).toBe(true);
        return jsonResponse(renewalResponse(), 201);
      }
      return jsonResponse(errorResponse("not_found"), 404);
    });

    await expect(
      registerBrowserBinding(
        pending,
        LAUNCH_PRESENTER_ID,
        AUTHORITY_TOKEN,
        launchKey,
        { fetchImpl },
      ),
    ).resolves.toEqual({ state: "registered" });
    const renewal = await renewBrowserBinding(pending, {
      fetchImpl,
      pageInstanceId: PAGE_ID,
      renewalRequestId: RENEWAL_ID,
    });

    expect(renewal.bindingId).toBe(BINDING_ID);
    expect(renewal.installationId).toBe(INSTALLATION_ID);
    expect(renewal.session.runtimeGenerationId).toBe(GENERATION_ID);
    expect(renewal.session.supervisorLifetimeId).toBe(SUPERVISOR_LIFETIME_ID);
    expect(renewal.session.isActive()).toBe(true);
    expect(fetchImpl).toHaveBeenCalledTimes(4);
  });

  test("treats a committed registration as renewal recovery", async () => {
    const pending = await pendingBinding();
    const launchKey = await crypto.subtle.importKey(
      "raw",
      new Uint8Array(32),
      { name: "HMAC", hash: "SHA-256" },
      false,
      ["sign"],
    );
    const fetchImpl = vi.fn<typeof fetch>(async () =>
      jsonResponse(errorResponse("registration_committed"), 409),
    );

    await expect(
      registerBrowserBinding(
        pending,
        LAUNCH_PRESENTER_ID,
        AUTHORITY_TOKEN,
        launchKey,
        { fetchImpl },
      ),
    ).resolves.toEqual({ state: "already_committed" });
    expect(fetchImpl).toHaveBeenCalledOnce();
  });

  test("rejects duplicate response keys before using authority material", async () => {
    const pending = await pendingBinding();
    const duplicate = `{"schema":"shell.browser_binding.renewal_challenge_result.v2","schema":"shell.browser_binding.renewal_challenge_result.v2","version":2}`;
    const fetchImpl = vi.fn<typeof fetch>(async () =>
      new Response(duplicate, {
        status: 201,
        headers: jsonHeaders(),
      }),
    );

    await expect(
      renewBrowserBinding(pending, {
        fetchImpl,
        pageInstanceId: PAGE_ID,
        renewalRequestId: RENEWAL_ID,
      }),
    ).rejects.toMatchObject({
      code: "protocol_failure",
    } satisfies Partial<BrowserBindingClientError>);
  });

  test.each([
    ["missing", undefined],
    ["non-canonical", "supervisor-lifetime"],
    ["non-v4", "30000000-0000-3000-8000-000000000003"],
  ])(
    "rejects a %s supervisor lifetime before retaining authority material",
    async (_label, supervisorLifetimeId) => {
      const pending = await pendingBinding();
      let requestCount = 0;
      const fetchImpl = vi.fn<typeof fetch>(async () => {
        requestCount += 1;
        if (requestCount === 1) {
          return jsonResponse(
            challengeResponse(
              "renewal",
              RENEWAL_CHALLENGE_ID,
              RENEWAL_ID,
              new Uint8Array([2, 4, 6, 8, 10]),
            ),
            201,
          );
        }
        const payload = renewalResponse();
        if (supervisorLifetimeId === undefined) {
          delete (payload.authority_generation as {
            supervisor_lifetime_id?: string;
          }).supervisor_lifetime_id;
        } else {
          payload.authority_generation.supervisor_lifetime_id =
            supervisorLifetimeId;
        }
        return jsonResponse(payload, 201);
      });

      await expect(
        renewBrowserBinding(pending, {
          fetchImpl,
          pageInstanceId: PAGE_ID,
          renewalRequestId: RENEWAL_ID,
        }),
      ).rejects.toMatchObject({
        code: "protocol_failure",
      } satisfies Partial<BrowserBindingClientError>);
    },
  );

  test("treats only the retained Shell's exact Core-outage response as transient", async () => {
    const pending = await pendingBinding();
    const exactOutage = vi.fn<typeof fetch>(async () =>
      new Response("Core is unavailable.", {
        status: 502,
        headers: {
          "Cache-Control": "no-store",
          "Content-Type": "text/plain; charset=utf-8",
        },
      }),
    );

    await expect(
      renewBrowserBinding(pending, {
        fetchImpl: exactOutage,
        pageInstanceId: PAGE_ID,
        renewalRequestId: RENEWAL_ID,
      }),
    ).rejects.toMatchObject({
      code: "transport_failure",
      status: 502,
    } satisfies Partial<BrowserBindingClientError>);

    const malformedOutage = vi.fn<typeof fetch>(async () =>
      new Response("Core is unavailable!", {
        status: 502,
        headers: {
          "Cache-Control": "no-store",
          "Content-Type": "text/plain; charset=utf-8",
        },
      }),
    );
    await expect(
      renewBrowserBinding(pending, {
        fetchImpl: malformedOutage,
        pageInstanceId: PAGE_ID,
        renewalRequestId: RENEWAL_ID,
      }),
    ).rejects.toMatchObject({
      code: "protocol_failure",
      status: 502,
    } satisfies Partial<BrowserBindingClientError>);
  });

  test("does not loop on a coordinator disabled for the current Core process", async () => {
    const pending = await pendingBinding();
    const active = Object.freeze({
      ...pending,
      state: "active",
      installationId: INSTALLATION_ID,
      activatedAt: "2026-09-05T12:00:00.123Z",
    }) satisfies ActiveBrowserBindingRecord;
    const store = {
      load: vi.fn(),
      claimPending: vi.fn(),
      promote: vi.fn(),
      armManagedRuntimeHold: vi.fn(),
      retainPreparationReceipt: vi.fn(),
      loadPreparationHold: vi.fn(),
      clearManagedRuntimeHold: vi.fn(),
      inspectManagedRuntimeHold: vi.fn(),
      retireManagedRuntimeHoldAfterSupervisorRestart: vi.fn(),
      acknowledgeFullRestartRecoveryNotice: vi.fn(),
      clearIfMatches: vi.fn(),
    } satisfies BrowserBindingStore;
    const fetchImpl = vi.fn<typeof fetch>(async () =>
      jsonResponse(errorResponse("coordinator_unavailable"), 503),
    );
    const recovery = createBrowserBindingRecovery(active, store, {
      fetchImpl,
      pageInstanceId: PAGE_ID,
    });

    await expect(recovery.renew()).rejects.toMatchObject({
      disposition: "security_failure",
    });
    expect(fetchImpl).toHaveBeenCalledOnce();
    expect(store.clearIfMatches).not.toHaveBeenCalled();
  });

  test("exposes only the matching sibling preparation on an authenticated Shell outage", async () => {
    const active = await activeBinding();
    const hold = { ...managedRuntimeHold(active), preparation: { monitorToken: "Q".repeat(43), requestId: GENERATION_ID } };
    const store = recoveryStore({ state: "held_same_generation", hold });
    store.loadPreparationHold.mockResolvedValue(hold);
    const fetchImpl = vi.fn<typeof fetch>(async () => new Response("Core is unavailable.", { status: 502,
      headers: { "Cache-Control": "no-store", "Content-Type": "text/plain; charset=utf-8" } }));
    const recovery = createBrowserBindingRecovery(active, store, { fetchImpl, pageInstanceId: PAGE_ID });
    await expect(recovery.renew()).rejects.toMatchObject({ disposition: "managed_runtime_held", preparation: { read: expect.any(Function) } });
    expect(store.loadPreparationHold).toHaveBeenCalledWith(active);
    expect(store.clearManagedRuntimeHold).not.toHaveBeenCalled();
    expect(store.armManagedRuntimeHold).not.toHaveBeenCalled();
  });

  test("rejects a renewed session while a sibling owns the same-supervisor hold", async () => {
    const active = await activeBinding();
    const hold = managedRuntimeHold(active);
    const store = recoveryStore({ state: "held_same_generation", hold });
    const recovery = createBrowserBindingRecovery(active, store, {
      fetchImpl: successfulRenewalFetch(),
      pageInstanceId: PAGE_ID,
    });

    await expect(recovery.renew()).rejects.toMatchObject({
      disposition: "managed_runtime_held",
    });
    expect(store.inspectManagedRuntimeHold).toHaveBeenCalledWith(
      active,
      SUPERVISOR_LIFETIME_ID,
      GENERATION_ID,
    );
    expect(
      store.retireManagedRuntimeHoldAfterSupervisorRestart,
    ).not.toHaveBeenCalled();
  });

  test("returns a pending durable recovery notice and acknowledges only its exact identity", async () => {
    const active = await activeBinding();
    const notice: ManagedRuntimeRecoveryNoticeRecord = Object.freeze({
      noticeId: "40000000-0000-4000-8000-000000000004",
      bindingId: active.bindingId,
      installationId: active.installationId,
      shellOrigin: active.shellOrigin,
      holdId: "50000000-0000-4000-8000-000000000005",
      heldSupervisorLifetimeId:
        "60000000-0000-4000-8000-000000000006",
      heldRuntimeGenerationId:
        "70000000-0000-4000-8000-000000000007",
      recoverySupervisorLifetimeId: SUPERVISOR_LIFETIME_ID,
    });
    const store = recoveryStore({
      state: "full_restart_recovery_notice_pending",
      notice,
    });
    const recovery = createBrowserBindingRecovery(active, store, {
      fetchImpl: successfulRenewalFetch(),
      pageInstanceId: PAGE_ID,
    });

    const renewed = await recovery.renew();
    expect(renewed.session.isActive()).toBe(true);
    expect(renewed.recoveryNotice?.message).toContain(
      "earlier plugin command outcome was not verified",
    );
    await renewed.recoveryNotice?.acknowledge();
    expect(store.acknowledgeFullRestartRecoveryNotice).toHaveBeenCalledWith(
      active,
      notice.holdId,
      notice.noticeId,
      notice.recoverySupervisorLifetimeId,
    );
    renewed.session.invalidate();
  });

  test("bounds recovery renewal and reuses ambiguous transport identity", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("window", {
      setTimeout: globalThis.setTimeout.bind(globalThis),
      clearTimeout: globalThis.clearTimeout.bind(globalThis),
    });
    try {
      const pending = await pendingBinding();
      const active = Object.freeze({
        ...pending,
        state: "active",
        installationId: INSTALLATION_ID,
        activatedAt: "2026-09-05T12:00:00.123Z",
      }) satisfies ActiveBrowserBindingRecord;
      const store = {
        load: vi.fn(),
        claimPending: vi.fn(),
        promote: vi.fn(),
        armManagedRuntimeHold: vi.fn(),
        retainPreparationReceipt: vi.fn(),
        loadPreparationHold: vi.fn(),
        clearManagedRuntimeHold: vi.fn(),
        inspectManagedRuntimeHold: vi.fn(),
        retireManagedRuntimeHoldAfterSupervisorRestart: vi.fn(),
        acknowledgeFullRestartRecoveryNotice: vi.fn(),
        clearIfMatches: vi.fn(),
      } satisfies BrowserBindingStore;
      const renewalRequestIds: string[] = [];
      const fetchImpl = vi.fn<typeof fetch>(async (_input, init) => {
        const body = JSON.parse(String(init?.body)) as {
          renewal_request_id: string;
        };
        renewalRequestIds.push(body.renewal_request_id);
        return await new Promise<Response>((_resolve, reject) => {
          const signal = init?.signal;
          if (signal?.aborted) {
            reject(new DOMException("aborted", "AbortError"));
            return;
          }
          signal?.addEventListener(
            "abort",
            () => reject(new DOMException("aborted", "AbortError")),
            { once: true },
          );
        });
      });
      const recovery = createBrowserBindingRecovery(active, store, {
        fetchImpl,
        pageInstanceId: PAGE_ID,
      });

      const first = recovery.renew();
      const firstRejection = expect(first).rejects.toMatchObject({
        disposition: "transient",
      });
      await vi.advanceTimersByTimeAsync(10_000);
      await firstRejection;

      const second = recovery.renew();
      await Promise.resolve();
      expect(renewalRequestIds).toHaveLength(2);
      expect(renewalRequestIds[1]).toBe(renewalRequestIds[0]);
      recovery.dispose();
      await expect(second).rejects.toMatchObject({
        disposition: "security_failure",
      });
    } finally {
      vi.useRealTimers();
    }
  });

  test("uses a fresh recovery identity after explicit protocol expiry", async () => {
    const pending = await pendingBinding();
    const active = Object.freeze({
      ...pending,
      state: "active",
      installationId: INSTALLATION_ID,
      activatedAt: "2026-09-05T12:00:00.123Z",
    }) satisfies ActiveBrowserBindingRecord;
    const store = {
      load: vi.fn(),
      claimPending: vi.fn(),
      promote: vi.fn(),
      armManagedRuntimeHold: vi.fn(),
      retainPreparationReceipt: vi.fn(),
      loadPreparationHold: vi.fn(),
      clearManagedRuntimeHold: vi.fn(),
      inspectManagedRuntimeHold: vi.fn(),
      retireManagedRuntimeHoldAfterSupervisorRestart: vi.fn(),
      acknowledgeFullRestartRecoveryNotice: vi.fn(),
      clearIfMatches: vi.fn(),
    } satisfies BrowserBindingStore;
    const renewalRequestIds: string[] = [];
    const fetchImpl = vi.fn<typeof fetch>(async (_input, init) => {
      const body = JSON.parse(String(init?.body)) as {
        renewal_request_id: string;
      };
      renewalRequestIds.push(body.renewal_request_id);
      return jsonResponse(errorResponse("expired"), 410);
    });
    const recovery = createBrowserBindingRecovery(active, store, {
      fetchImpl,
      pageInstanceId: PAGE_ID,
    });

    await expect(recovery.renew()).rejects.toMatchObject({
      disposition: "transient",
    });
    await expect(recovery.renew()).rejects.toMatchObject({
      disposition: "transient",
    });

    expect(renewalRequestIds).toHaveLength(2);
    expect(renewalRequestIds[1]).not.toBe(renewalRequestIds[0]);
  });

  test("pairs, inventories, and revokes only through bearer plus binding proof", async () => {
    const binding = await pendingBinding();
    const publicKey = await crypto.subtle.importKey(
      "spki",
      decodeBase64Url(binding.publicSpkiBase64url),
      { name: "ECDSA", namedCurve: "P-256" },
      false,
      ["verify"],
    );
    const requestIds = [
      PAIRING_REQUEST_ID,
      INVENTORY_REQUEST_ID,
      REVOCATION_REQUEST_ID,
    ][Symbol.iterator]();
    vi.spyOn(crypto, "randomUUID").mockImplementation(
      () => requestIds.next().value as `${string}-${string}-${string}-${string}-${string}`,
    );
    const signingInputs = new Map<string, Uint8Array<ArrayBuffer>>([
      [PAIRING_CHALLENGE_ID, new Uint8Array([11, 12, 13])],
      [INVENTORY_CHALLENGE_ID, new Uint8Array([21, 22, 23])],
      [REVOCATION_CHALLENGE_ID, new Uint8Array([31, 32, 33])],
    ]);
    const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      const headers = new Headers(init?.headers);
      const request = JSON.parse(String(init?.body)) as Record<string, unknown>;
      expect(headers.get("Authorization")).toBe(`Bearer ${AUTHORITY_TOKEN}`);
      if (path.endsWith("/pairing-challenges")) {
        expect(request).toMatchObject({
          binding_id: BINDING_ID,
          page_instance_id: PAGE_ID,
          pairing_request_id: PAIRING_REQUEST_ID,
          target_browser: "safari",
        });
        return jsonResponse(
          operationChallengeResponse(
            "pairing",
            PAIRING_CHALLENGE_ID,
            PAIRING_REQUEST_ID,
            signingInputs.get(PAIRING_CHALLENGE_ID)!,
          ),
          201,
        );
      }
      if (path.endsWith("/pairings")) {
        await expectValidProof(request, publicKey, signingInputs);
        return jsonResponse(
          {
            schema: "shell.browser_binding.pairing_result.v2",
            version: 2,
            pairing_request_id: PAIRING_REQUEST_ID,
            pairing_launch_id: PAIRING_LAUNCH_ID,
            trusted_launch_url:
              `${SHELL_ORIGIN}/#branespace_handoff=${"a".repeat(43)}` +
              `&branespace_presenter_handoff=${"b".repeat(43)}`,
            expires_at: CHALLENGE_EXPIRES,
          },
          201,
        );
      }
      if (path.endsWith("/management-challenges")) {
        const operation = request.operation as "inventory" | "revocation";
        const challengeId =
          operation === "inventory"
            ? INVENTORY_CHALLENGE_ID
            : REVOCATION_CHALLENGE_ID;
        const requestId =
          operation === "inventory"
            ? INVENTORY_REQUEST_ID
            : REVOCATION_REQUEST_ID;
        expect(request).toMatchObject({
          binding_id: BINDING_ID,
          page_instance_id: PAGE_ID,
          management_request_id: requestId,
          operation,
          target_binding_id:
            operation === "inventory" ? "" : TARGET_BINDING_ID,
          reason_code: operation === "inventory" ? "" : "user_requested",
        });
        return jsonResponse(
          managementChallengeResponse(
            operation,
            challengeId,
            requestId,
            signingInputs.get(challengeId)!,
          ),
          201,
        );
      }
      if (path.endsWith("/inventory")) {
        await expectValidProof(request, publicKey, signingInputs);
        return jsonResponse(
          {
            schema: "shell.browser_binding.inventory_result.v2",
            version: 2,
            bindings: [
              {
                binding_id: BINDING_ID,
                credential_schema:
                  "shell.browser_binding_credential.ecdsa_p256.v2",
                shell_origin: SHELL_ORIGIN,
                lifecycle_state: "active",
                registered_at: ISSUED,
              },
            ],
          },
          200,
        );
      }
      if (path.endsWith("/revocations")) {
        await expectValidProof(request, publicKey, signingInputs);
        return jsonResponse(
          {
            schema: "shell.browser_binding.revocation_result.v2",
            version: 2,
            revocation_request_id: REVOCATION_REQUEST_ID,
            binding_id: TARGET_BINDING_ID,
            lifecycle_state: "revoked",
            reason_code: "user_requested",
            revoked_at: ISSUED,
          },
          200,
        );
      }
      return jsonResponse(errorResponse("not_found"), 404);
    });
    const custody = createBrowserBindingOperations(
      binding,
      PAGE_ID,
      AUTHORITY_TOKEN,
      { fetchImpl },
    );

    await expect(custody.operations.currentBrowserBindingId()).resolves.toBe(
      BINDING_ID,
    );
    await expect(custody.operations.pairBrowserProfile("safari")).resolves.toMatchObject({
      pairingRequestId: PAIRING_REQUEST_ID,
      pairingLaunchId: PAIRING_LAUNCH_ID,
    });
    await expect(custody.operations.listBrowserBindings()).resolves.toEqual([
      expect.objectContaining({
        bindingId: BINDING_ID,
        lifecycleState: "active",
      }),
    ]);
    await expect(
      custody.operations.revokeBrowserBinding(
        TARGET_BINDING_ID,
        "user_requested",
      ),
    ).resolves.toMatchObject({
      revocationRequestId: REVOCATION_REQUEST_ID,
      bindingId: TARGET_BINDING_ID,
    });
    expect(fetchImpl).toHaveBeenCalledTimes(6);
  });

  test("disposal destroys retained management authority before transport", async () => {
    const binding = await pendingBinding();
    const fetchImpl = vi.fn<typeof fetch>();
    const custody = createBrowserBindingOperations(
      binding,
      PAGE_ID,
      AUTHORITY_TOKEN,
      { fetchImpl },
    );

    custody.dispose();

    await expect(
      Promise.resolve().then(() => custody.operations.listBrowserBindings()),
    ).rejects.toMatchObject({
      code: "authority_required",
    } satisfies Partial<BrowserBindingClientError>);
    expect(fetchImpl).not.toHaveBeenCalled();
  });
});

async function pendingBinding() {
  const identities = [BINDING_ID, REGISTRATION_ID][Symbol.iterator]();
  return createPendingBrowserBinding(
    SHELL_ORIGIN,
    () => identities.next().value ?? "",
  );
}

async function activeBinding(): Promise<ActiveBrowserBindingRecord> {
  const pending = await pendingBinding();
  return Object.freeze({
    ...pending,
    state: "active",
    installationId: INSTALLATION_ID,
    activatedAt: ISSUED,
  });
}

function managedRuntimeHold(
  binding: ActiveBrowserBindingRecord,
): ManagedRuntimeHoldRecord {
  return Object.freeze({
    holdId: "50000000-0000-4000-8000-000000000005",
    bindingId: binding.bindingId,
    installationId: binding.installationId,
    shellOrigin: binding.shellOrigin,
    supervisorLifetimeId: SUPERVISOR_LIFETIME_ID,
    runtimeGenerationId: GENERATION_ID,
    subject: Object.freeze({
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
    }),
  });
}

function recoveryStore(inspection: ManagedRuntimeHoldInspection) {
  return {
    load: vi.fn(),
    claimPending: vi.fn(),
    promote: vi.fn(),
    armManagedRuntimeHold: vi.fn(),
    retainPreparationReceipt: vi.fn(),
    loadPreparationHold: vi.fn(),
    clearManagedRuntimeHold: vi.fn(),
    inspectManagedRuntimeHold: vi.fn(async () => inspection),
    retireManagedRuntimeHoldAfterSupervisorRestart: vi.fn(),
    acknowledgeFullRestartRecoveryNotice: vi.fn(async () => {}),
    clearIfMatches: vi.fn(),
  } satisfies BrowserBindingStore;
}

function successfulRenewalFetch(): typeof fetch {
  return vi.fn<typeof fetch>(async (input, init) => {
    const path = String(input);
    if (path.endsWith("/renewal-challenges")) {
      const request = JSON.parse(String(init?.body)) as {
        renewal_request_id: string;
      };
      return jsonResponse(
        challengeResponse(
          "renewal",
          RENEWAL_CHALLENGE_ID,
          request.renewal_request_id,
          new Uint8Array([2, 4, 6, 8, 10]),
        ),
        201,
      );
    }
    if (path.endsWith("/renewals")) {
      return jsonResponse(renewalResponse(), 201);
    }
    throw new Error(`Unexpected URL: ${path}`);
  });
}

function challengeResponse(
  operation: "registration" | "renewal",
  challengeId: string,
  requestId: string,
  signingInput: Uint8Array,
) {
  return {
    schema: `shell.browser_binding.${operation}_challenge_result.v2`,
    version: 2,
    challenge_id: challengeId,
    binding_id: BINDING_ID,
    [`${operation}_request_id`]: requestId,
    signing_input_base64url: encodeBase64Url(signingInput),
    issued_at: ISSUED,
    expires_at: CHALLENGE_EXPIRES,
  };
}

function operationChallengeResponse(
  operation: "pairing",
  challengeId: string,
  requestId: string,
  signingInput: Uint8Array,
) {
  return {
    schema: `shell.browser_binding.${operation}_challenge_result.v2`,
    version: 2,
    challenge_id: challengeId,
    binding_id: BINDING_ID,
    pairing_request_id: requestId,
    signing_input_base64url: encodeBase64Url(signingInput),
    issued_at: ISSUED,
    expires_at: CHALLENGE_EXPIRES,
  };
}

function managementChallengeResponse(
  operation: "inventory" | "revocation",
  challengeId: string,
  requestId: string,
  signingInput: Uint8Array,
) {
  return {
    schema: "shell.browser_binding.management_challenge_result.v2",
    version: 2,
    challenge_id: challengeId,
    binding_id: BINDING_ID,
    management_request_id: requestId,
    operation,
    signing_input_base64url: encodeBase64Url(signingInput),
    issued_at: ISSUED,
    expires_at: CHALLENGE_EXPIRES,
  };
}

async function expectValidProof(
  request: Record<string, unknown>,
  publicKey: CryptoKey,
  signingInputs: ReadonlyMap<string, Uint8Array<ArrayBuffer>>,
): Promise<void> {
  const challengeId = String(request.challenge_id);
  expect(request.binding_id).toBe(BINDING_ID);
  expect(
    await crypto.subtle.verify(
      { name: "ECDSA", hash: "SHA-256" },
      publicKey,
      decodeBase64Url(String(request.ecdsa_signature_base64url)),
      signingInputs.get(challengeId)!,
    ),
  ).toBe(true);
}

function registrationResponse() {
  return {
    schema: "shell.browser_binding.registration_result.v2",
    version: 2,
    state: "active",
    binding_id: BINDING_ID,
    registration_request_id: REGISTRATION_ID,
    installation_id: INSTALLATION_ID,
    shell_origin: SHELL_ORIGIN,
    credential_schema: "shell.browser_binding_credential.ecdsa_p256.v2",
    registered_at: ISSUED,
  };
}

function renewalResponse() {
  return {
    schema: "shell.browser_binding.renewal_result.v2",
    version: 2,
    binding_id: BINDING_ID,
    installation_id: INSTALLATION_ID,
    shell_origin: SHELL_ORIGIN,
    authority_generation: {
      schema: "shell.browser_authority_generation.v2",
      generation_id: GENERATION_ID,
      supervisor_lifetime_id: SUPERVISOR_LIFETIME_ID,
      authorization_scheme: "Bearer",
      authority_token: AUTHORITY_TOKEN,
      presenter_session: {
        schema: "agent.run.web_shell_presenter_session.v2",
        presenter_session_id: PRESENTER_ID,
        presenter_session_key: `hmac-sha256:${"4a".repeat(32)}`,
        binding_id: BINDING_ID,
        page_instance_id: PAGE_ID,
        shell_origin: SHELL_ORIGIN,
        actor_id: "local.node.operator",
        authority_scope: "app_home:/private/tmp/brane-home",
        issued_at: ISSUED,
        expires_at: PRESENTER_EXPIRES,
      },
    },
  };
}

function errorResponse(
  code:
    | "not_found"
    | "registration_committed"
    | "coordinator_unavailable"
    | "expired",
) {
  const values = {
    not_found: [404, "The browser binding was not found."],
    registration_committed: [
      409,
      "The browser-binding registration is committed.",
    ],
    coordinator_unavailable: [
      503,
      "Browser-binding authority is unavailable.",
    ],
    expired: [410, "The browser-binding challenge expired."],
  } as const;
  return {
    schema: "shell.browser_binding.error.v2",
    version: 2,
    code,
    message: values[code][1],
    retryable: false,
  };
}

function jsonResponse(payload: unknown, status: number): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: jsonHeaders(),
  });
}

function jsonHeaders(): HeadersInit {
  return {
    "Cache-Control": "no-store",
    "Content-Type": "application/json",
  };
}

function encodeBase64Url(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary)
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

function decodeBase64Url(value: string): Uint8Array<ArrayBuffer> {
  const remainder = value.length % 4;
  const decoded = atob(
    value.replace(/-/g, "+").replace(/_/g, "/") +
      (remainder === 0 ? "" : "=".repeat(4 - remainder)),
  );
  const bytes = new Uint8Array(new ArrayBuffer(decoded.length));
  for (let index = 0; index < decoded.length; index += 1) {
    bytes[index] = decoded.charCodeAt(index);
  }
  return bytes;
}

function hex(bytes: Uint8Array): string {
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join(
    "",
  );
}
