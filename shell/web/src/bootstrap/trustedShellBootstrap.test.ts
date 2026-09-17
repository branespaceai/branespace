import { webcrypto } from "node:crypto";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import {
  redeemShellAuthorityHandoff,
  redeemWebShellPresenterHandoff,
} from "../bridge/shellAuthorityClient";
import { ApiClientError } from "../bridge/apiClient";
import { bootstrapShellSession } from "./trustedShellBootstrap";
import type { CapturedLaunchFragment } from "./launchFragment";
import {
  reattachmentRecordFromMaterial,
  type TrustedShellReattachmentRecord,
  type TrustedShellReattachmentStore,
} from "./trustedShellReattachment";
import type {
  ActiveBrowserBindingRecord,
  BrowserBindingRecord,
  BrowserBindingStore,
  ManagedRuntimeHoldRecord,
  ManagedRuntimeRecoveryNoticeRecord,
  PendingBrowserBindingRecord,
} from "./browserBindingStore";
import type { ManagedRuntimeVerificationSubject } from "../bridge/managedRuntimeVerification";
import { createPendingBrowserBinding } from "./browserBindingStore";

const COMMAND_HANDOFF = "A".repeat(43);
const PRESENTER_HANDOFF = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8";
const PRESENTER_KEY = "Hx4dHBsaGRgXFhUUExIREA8ODQwLCgkIBwYFBAMCAQA";
const REATTACHMENT_KEY = "ERERERERERERERERERERERERERERERERERERERERERE";
const REPLACEMENT_REATTACHMENT_KEY =
  "IiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiI";
const SHELL_ORIGIN = "http://127.0.0.1:5173";
const AUTHORITY_TOKEN = "opaque.token:with=punctuation";
const SUPERVISOR_LIFETIME_A = "b0000000-0000-4000-8000-00000000000b";
const SUPERVISOR_LIFETIME_B = "c0000000-0000-4000-8000-00000000000c";
const RUNTIME_GENERATION_A = "90000000-0000-4000-8000-000000000009";
const RUNTIME_GENERATION_B = "d0000000-0000-4000-8000-00000000000d";
const MANAGED_HOLD_ID = "e0000000-0000-4000-8000-00000000000e";
const RECOVERY_NOTICE_ID = "a0000000-0000-4000-8000-00000000000a";

let originalCrypto: Crypto;

describe("trusted Web Shell bootstrap", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-08-02T10:00:00Z"));
    originalCrypto = globalThis.crypto;
    Object.defineProperty(globalThis, "crypto", {
      configurable: true,
      value: webcrypto,
    });
    window.history.replaceState({}, "", "/");
  });

  afterEach(() => {
    Object.defineProperty(globalThis, "crypto", {
      configurable: true,
      value: originalCrypto,
    });
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  test("redeems command then presenter and exposes only typed operations", async () => {
    const reattachment = memoryReattachmentStore();
    const browserBinding = memoryBrowserBindingStore();
    let bindingId = "";
    let registrationRequestId = "";
    let pageInstanceId = "";
    let renewalRequestId = "";
    const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      if (path.endsWith("/api/v1/shell/authority-handoff")) {
        expect(new Headers(init?.headers).has("Authorization")).toBe(false);
        expect(JSON.parse(String(init?.body))).toEqual({
          handoff_code: COMMAND_HANDOFF,
        });
        return jsonResponse(commandResponse(), 200);
      }
      if (path.endsWith("/api/v1/shell/presenter-sessions")) {
        expect(new Headers(init?.headers).get("Authorization")).toBe(
          `Bearer ${AUTHORITY_TOKEN}`,
        );
        expect(new Headers(init?.headers).has("Origin")).toBe(false);
        expect(JSON.parse(String(init?.body))).toEqual({
          schema_id: "agent.run.web_shell_presenter_bootstrap.v1",
          schema_version: 1,
          handoff_code: PRESENTER_HANDOFF,
        });
        return jsonResponse(presenterResponse(), 201);
      }
      if (path.endsWith("/api/v2/shell/browser-bindings/registration-challenges")) {
        expect(new Headers(init?.headers).get("Authorization")).toBe(
          `Bearer ${AUTHORITY_TOKEN}`,
        );
        const request = JSON.parse(String(init?.body)) as Record<string, string>;
        bindingId = request.binding_id;
        registrationRequestId = request.registration_request_id;
        expect(request.launch_presenter_session_id).toBe(
          "2aaaaaaa-0000-0000-8000-000000000002",
        );
        return jsonResponse(
          browserChallengeResponse(
            "registration",
            bindingId,
            registrationRequestId,
          ),
          201,
        );
      }
      if (path.endsWith("/api/v2/shell/browser-bindings/registrations")) {
        return jsonResponse(
          browserRegistrationResponse(bindingId, registrationRequestId),
          201,
        );
      }
      if (path.endsWith("/renewal-challenges")) {
        expect(new Headers(init?.headers).has("Authorization")).toBe(false);
        const request = JSON.parse(String(init?.body)) as Record<string, string>;
        pageInstanceId = request.page_instance_id;
        renewalRequestId = request.renewal_request_id;
        return jsonResponse(
          browserChallengeResponse("renewal", bindingId, renewalRequestId),
          201,
        );
      }
      if (path.endsWith("/renewals")) {
        expect(new Headers(init?.headers).has("Authorization")).toBe(false);
        return jsonResponse(
          browserRenewalResponse(bindingId, pageInstanceId),
          201,
        );
      }
      return new Response(null, { status: 401 });
    });

    const result = await bootstrapShellSession(capturedLaunch(), {
      fetchImpl,
      shellOrigin: SHELL_ORIGIN,
      reattachmentStore: reattachment.store,
      browserBindingStore: browserBinding.store,
    });

    expect(fetchImpl).toHaveBeenCalledTimes(6);
    expect(reattachment.current()).toBeUndefined();
    expect(browserBinding.current()?.state).toBe("active");
    expect(result.state).toBe("redeemed");
    if (result.state !== "redeemed") {
      throw new Error("expected redeemed session");
    }
    expect(result.session.isActive()).toBe(true);
    expect(result.session.runtimeGenerationId).toBe(
      "90000000-0000-4000-8000-000000000009",
    );
    expect(result.session.supervisorLifetimeId).toBe(SUPERVISOR_LIFETIME_A);
    expect(result.recoveryNotice).toBeUndefined();
    expect(Object.keys(result.session).sort()).toEqual([
      "commands",
      "invalidate",
      "isActive",
      "runtimeGenerationId",
      "subscribeInvalidation",
      "supervisorLifetimeId",
    ]);
    expect(Object.keys(result.session.commands).sort()).toEqual([
      "activatePlugin",
      "addPluginRegistry",
      "applyOnboarding",
      "authorizeFunctionToolGrants",
      "authorizeRemoteCatalog",
      "bindAgenticView",
      "cancelMemoryRebuild",
      "cancelOAuth",
      "clearDefaultCompositionPreset",
      "clearDefaultEmbeddingTargetPreset",
      "clearDefaultSequentialCompositionPreset",
      "clearRemoteClientSelection",
      "configureDefaultConnectionCredential",
      "createCompositionPreset",
      "createConnection",
      "createDomainRecord",
      "createEmbeddingTargetPreset",
      "createFunctionToolProfile",
      "createRemoteSource",
      "createSequentialCompositionPreset",
      "currentBrowserBindingId",
      "decideOAuthSetup",
      "deleteCompositionPreset",
      "deleteConnection",
      "deleteEmbeddingTargetPreset",
      "deleteFunctionToolProfile",
      "deletePluginRegistry",
      "deleteRemoteSource",
      "deleteSequentialCompositionPreset",
      "disableConnection",
      "disablePlugin",
      "disableRemoteSource",
      "disconnectOAuth",
      "discoverRemoteCatalog",
      "enablePlugin",
      "fetchPermissionPromptability",
      "forgetMemoryItem",
      "grantRelevanceAuthorization",
      "grantRelevanceMaintenanceAuthorization",
      "inspectDefaultConnectionCredential",
      "inspectDomainRecordAuthority",
      "inspectFeedback",
      "inspectFunctionToolGrants",
      "inspectFunctionToolProfile",
      "inspectLatestRemoteCatalog",
      "inspectOAuthAuthorization",
      "inspectOAuthSetup",
      "inspectOnboarding",
      "inspectPluginInventory",
      "inspectPluginRegistry",
      "inspectRelevanceAuthorizations",
      "inspectRelevanceMaintenanceAuthorizations",
      "inspectRemoteCatalogOperation",
      "inspectRemoteClientSelection",
      "inspectRemoteSource",
      "installPlugin",
      "invokeSystemProviderProbe",
      "listBrowserBindings",
      "listCompositionPresets",
      "listConnections",
      "listDomainRecordAuthorities",
      "listDomainRecordTypes",
      "listEmbeddingTargetPresets",
      "listFunctionToolCompositionOptions",
      "listFunctionToolLeafDependents",
      "listFunctionToolOptions",
      "listFunctionToolProfiles",
      "listPluginRegistries",
      "listPluginRegistryCatalog",
      "listPluginSettings",
      "listPluginViewTypes",
      "listRememberedToolConsents",
      "listRemoteClientOptions",
      "listRemoteSources",
      "listSequentialCompositionOptions",
      "listSequentialCompositionPresets",
      "memoryRebuildStatus",
      "onboardConnection",
      "pairBrowserProfile",
      "preflightSystemProviderProbe",
      "prepareOAuthSetup",
      "prepareProvider",
      "previewMemoryRebuild",
      "probePluginRegistry",
      "queryDomainRecords",
      "queryMemoryItems",
      "queryPagedSpatialSemanticRecordNeighborhood",
      "querySpatialSemanticRecordNeighborhood",
      "readDomainRecord",
      "readPluginViewAsset",
      "reconcileOAuth",
      "recoverPermissionGate",
      "replaceCompositionPreset",
      "replaceDomainRecord",
      "replaceEmbeddingTargetPreset",
      "replaceFunctionToolProfile",
      "replacePluginSettings",
      "replaceSequentialCompositionPreset",
      "reviewRemoteCatalogAccess",
      "revokeBrowserBinding",
      "revokeFunctionToolGrant",
      "revokeRelevanceAuthorization",
      "revokeRelevanceMaintenanceAuthorization",
      "revokeRememberedToolConsent",
      "revokeRemoteCatalog",
      "saveRemoteClientSelection",
      "selectExternalDomainRecordAuthority",
      "selectLocalDomainRecordAuthority",
      "selectOAuthSetup",
      "sessionWorkspace",
      "setDefaultCompositionPreset",
      "setDefaultConnection",
      "setDefaultEmbeddingTargetPreset",
      "setDefaultSequentialCompositionPreset",
      "setFeedback",
      "skills",
      "startMemoryRebuild",
      "tombstoneDomainRecord",
      "updateConnection",
      "updatePluginRegistry",
      "updateRemoteSource",
    ]);

    const invalidated = vi.fn();
    result.session.subscribeInvalidation(invalidated);
    await expect(
      result.session.commands.fetchPermissionPromptability(),
    ).rejects.toBeInstanceOf(ApiClientError);
    expect(result.session.isActive()).toBe(false);
    expect(invalidated).toHaveBeenCalledOnce();
  });

  test("preserves explicit legacy v1 reattachment compatibility", async () => {
    const reattachment = memoryReattachmentStore();
    const browserBinding = memoryBrowserBindingStore();
    const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      if (path.endsWith("/api/v1/plugins/runtime")) {
        expect(new Headers(init?.headers).get("Authorization")).toBe(`Bearer ${AUTHORITY_TOKEN}`);
        return jsonResponse(managedRuntimeInventoryDocuments(RUNTIME_GENERATION_A, "ai.branespace.fixture")["/api/v1/plugins/runtime"], 200);
      }
      if (path.endsWith("/oauth/inspect")) {
        expect(JSON.parse(String(init?.body)).presenter.host_generation_id).toBe(RUNTIME_GENERATION_A);
        return jsonResponse({ schema_version: 1, connection_id: "conn_" + "a".repeat(32), request_id: null, step: "idle", options: null, review: null }, 200);
      }
      if (path.endsWith("/api/v1/shell/authority-handoff")) {
        return jsonResponse(commandResponse(), 200);
      }
      if (path.endsWith("/api/v1/shell/presenter-sessions")) {
        return jsonResponse(presenterResponse(), 201);
      }
      if (path.endsWith("/api/v1/shell/session-reattachments")) {
        expect(new Headers(init?.headers).get("Authorization")).toBe(
          `Bearer ${AUTHORITY_TOKEN}`,
        );
        expect(JSON.parse(String(init?.body))).toEqual({
          schema_id: "shell.session_reattachment_registration.v1",
          schema_version: 1,
          presenter_session_id: "2aaaaaaa-0000-0000-8000-000000000002",
        });
        return jsonResponse(reattachmentMaterialResponse(), 201);
      }
      throw new Error(`Unexpected development bootstrap request: ${path}`);
    });

    const result = await bootstrapShellSession(capturedLaunch(), {
      authorityMode: "development_reattachment_v1",
      fetchImpl,
      shellOrigin: SHELL_ORIGIN,
      reattachmentStore: reattachment.store,
      browserBindingStore: browserBinding.store,
    });

    expect(fetchImpl).toHaveBeenCalledTimes(4);
    expect(browserBinding.current()).toBeUndefined();
    expect(reattachment.current()?.reattachmentKey.extractable).toBe(false);
    expect(result.state).toBe("redeemed");
    if (result.state !== "redeemed") {
      throw new Error("expected redeemed development session");
    }
    expect(result.session.runtimeGenerationId).toBe(RUNTIME_GENERATION_A);
    await expect(result.session.commands.inspectOAuthSetup!({ connectionId: "conn_" + "a".repeat(32) })).resolves.toMatchObject({ step: "idle" });
    expect(result.recovery).toBeUndefined();
    expect(result.session.isActive()).toBe(true);
    result.session.invalidate();
  });

  test("does not downgrade an installed v2 bootstrap to v1 reattachment", async () => {
    const reattachment = memoryReattachmentStore();
    await reattachment.store.replace(
      await reattachmentRecordFromMaterial(parsedReattachmentMaterial()),
    );
    const fetchImpl = vi.fn<typeof fetch>();

    const result = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        reattachmentStore: reattachment.store,
        browserBindingStore: memoryBrowserBindingStore().store,
      },
    );

    expect(result).toEqual({ state: "absent" });
    expect(fetchImpl).not.toHaveBeenCalled();
    expect(reattachment.current()).toBeDefined();
  });

  test("bounds a bare reload renewal attempt", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    browserBinding.set(active);
    let renewalSignal: AbortSignal | undefined;
    const fetchImpl = vi.fn<typeof fetch>(async (_input, init) => {
      renewalSignal = init?.signal ?? undefined;
      return await new Promise<Response>((_resolve, reject) => {
        if (renewalSignal?.aborted) {
          reject(new DOMException("aborted", "AbortError"));
          return;
        }
        renewalSignal?.addEventListener(
          "abort",
          () => reject(new DOMException("aborted", "AbortError")),
          { once: true },
        );
      });
    });

    const bootstrap = bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );
    await Promise.resolve();
    await vi.advanceTimersByTimeAsync(10_000);

    await expect(bootstrap).resolves.toEqual({ state: "failed" });
    expect(fetchImpl).toHaveBeenCalledOnce();
    expect(renewalSignal?.aborted).toBe(true);
  });

  test("keeps a reload fail closed when its durable hold names the renewed runtime generation", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    browserBinding.set(active);
    await browserBinding.store.armManagedRuntimeHold(
      active,
      SUPERVISOR_LIFETIME_A,
      RUNTIME_GENERATION_A,
      managedRuntimeSubject(),
    );
    const fetchImpl = renewalOnlyFetch(
      active.bindingId,
      RUNTIME_GENERATION_A,
      SUPERVISOR_LIFETIME_A,
    );

    const result = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );

    expect(result).toEqual({
      state: "runtime_restart_required",
      message:
        "Branespace is still finishing a plugin update. Wait a moment, then reload this page. If this message returns, quit and reopen Branespace completely.",
    });
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    expect(browserBinding.managedRuntimeHold()?.runtimeGenerationId).toBe(
      RUNTIME_GENERATION_A,
    );
  });

  test("conditionally clears a durable hold only after a new generation verifies the exact plugin", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    browserBinding.set(active);
    await browserBinding.store.armManagedRuntimeHold(
      active,
      SUPERVISOR_LIFETIME_A,
      RUNTIME_GENERATION_A,
      managedRuntimeSubject(),
    );
    const fetchImpl = renewalOnlyFetch(
      active.bindingId,
      RUNTIME_GENERATION_B,
      SUPERVISOR_LIFETIME_A,
    );

    const result = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );

    expect(result.state).toBe("redeemed");
    expect(browserBinding.managedRuntimeHold()).toBeUndefined();
    if (result.state === "redeemed") {
      expect(result.recoveryNotice).toBeUndefined();
      result.session.invalidate();
    }
  });

  test.each([
    { label: "null artifact identity", artifactRevision: null },
    {
      label: "non-null view artifact identity",
      artifactRevision: `sha256:${"b".repeat(64)}`,
    },
  ])(
    "clears a reloaded activation hold for exact no-entrypoint readback with $label",
    async ({ artifactRevision }) => {
      const browserBinding = memoryBrowserBindingStore();
      const active = await activeBrowserBinding();
      browserBinding.set(active);
      await browserBinding.store.armManagedRuntimeHold(
        active,
        SUPERVISOR_LIFETIME_A,
        RUNTIME_GENERATION_A,
        managedRuntimeSubject(),
      );
      const fetchImpl = renewalOnlyFetch(
        active.bindingId,
        RUNTIME_GENERATION_B,
        SUPERVISOR_LIFETIME_A,
        "ai.branespace.example",
        active.installationId,
        {
          runtimeState: "skipped_no_runtime_entrypoint",
          artifactRevision,
        },
      );

      const result = await bootstrapShellSession(
        { state: "absent" },
        {
          fetchImpl,
          shellOrigin: SHELL_ORIGIN,
          browserBindingStore: browserBinding.store,
        },
      );

      expect(result.state).toBe("redeemed");
      expect(fetchImpl).toHaveBeenCalledTimes(5);
      expect(browserBinding.managedRuntimeHold()).toBeUndefined();
      if (result.state === "redeemed") {
        expect(result.recoveryNotice).toBeUndefined();
        result.session.invalidate();
      }
    },
  );

  test("keeps a new generation locked when readback names the wrong plugin", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    browserBinding.set(active);
    await browserBinding.store.armManagedRuntimeHold(
      active,
      SUPERVISOR_LIFETIME_A,
      RUNTIME_GENERATION_A,
      managedRuntimeSubject(),
    );
    const fetchImpl = renewalOnlyFetch(
      active.bindingId,
      RUNTIME_GENERATION_B,
      SUPERVISOR_LIFETIME_A,
      "ai.branespace.different",
    );

    const result = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );

    expect(result.state).toBe("runtime_restart_required");
    expect(browserBinding.managedRuntimeHold()?.holdId).toBe(MANAGED_HOLD_ID);
    expect(fetchImpl).toHaveBeenCalledTimes(5);
  });

  test("retires the exact hold after a full Branespace restart without claiming command verification", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    browserBinding.set(active);
    await browserBinding.store.armManagedRuntimeHold(
      active,
      SUPERVISOR_LIFETIME_A,
      RUNTIME_GENERATION_A,
      managedRuntimeSubject(),
    );
    const fetchImpl = renewalOnlyFetch(
      active.bindingId,
      RUNTIME_GENERATION_B,
      SUPERVISOR_LIFETIME_B,
    );

    const result = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );

    expect(result.state).toBe("redeemed");
    expect(browserBinding.managedRuntimeHold()).toBeUndefined();
    expect(browserBinding.recoveryNotice()).toMatchObject({
      holdId: MANAGED_HOLD_ID,
      heldSupervisorLifetimeId: SUPERVISOR_LIFETIME_A,
      heldRuntimeGenerationId: RUNTIME_GENERATION_A,
      recoverySupervisorLifetimeId: SUPERVISOR_LIFETIME_B,
    });
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    if (result.state === "redeemed") {
      expect(result.recoveryNotice).toEqual({
        resolution: "full_restart_recovered",
        message:
          "Branespace restarted and restored the workspace. The earlier plugin command outcome was not verified. Review the current plugin state before making another change.",
        acknowledge: expect.any(Function),
      });
      result.session.invalidate();
    }

    const reloaded = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl: renewalOnlyFetch(
          active.bindingId,
          RUNTIME_GENERATION_B,
          SUPERVISOR_LIFETIME_B,
        ),
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );
    expect(reloaded.state).toBe("redeemed");
    expect(browserBinding.recoveryNotice()).toBeDefined();
    if (reloaded.state === "redeemed") {
      expect(reloaded.recoveryNotice?.message).toContain(
        "earlier plugin command outcome was not verified",
      );
      await reloaded.recoveryNotice?.acknowledge();
      reloaded.session.invalidate();
    }
    expect(browserBinding.recoveryNotice()).toBeUndefined();
  });

  test("keeps revoked installation custody held until a different supervisor lifetime retires it", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const original = await activeBrowserBinding();
    browserBinding.set(original);
    await browserBinding.store.armManagedRuntimeHold(
      original,
      SUPERVISOR_LIFETIME_A,
      RUNTIME_GENERATION_A,
      managedRuntimeSubject(),
    );
    await browserBinding.store.clearIfMatches(original.bindingId);
    const replacementPending = await createPendingBrowserBinding(SHELL_ORIGIN);
    const replacement = Object.freeze({
      ...replacementPending,
      state: "active" as const,
      installationId: "f0000000-0000-4000-8000-00000000000f",
      activatedAt: "2026-08-02T10:00:01.000Z",
    });
    browserBinding.set(replacement);

    const sameSupervisor = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl: renewalOnlyFetch(
          replacement.bindingId,
          RUNTIME_GENERATION_B,
          SUPERVISOR_LIFETIME_A,
          "ai.branespace.example",
          replacement.installationId,
        ),
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );
    expect(sameSupervisor.state).toBe("runtime_restart_required");
    expect(browserBinding.managedRuntimeHold()?.holdId).toBe(MANAGED_HOLD_ID);

    const restarted = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl: renewalOnlyFetch(
          replacement.bindingId,
          RUNTIME_GENERATION_B,
          SUPERVISOR_LIFETIME_B,
          "ai.branespace.example",
          replacement.installationId,
        ),
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );
    expect(restarted.state).toBe("redeemed");
    expect(browserBinding.managedRuntimeHold()).toBeUndefined();
    expect(browserBinding.recoveryNotice()).toMatchObject({
      bindingId: original.bindingId,
      installationId: original.installationId,
      recoverySupervisorLifetimeId: SUPERVISOR_LIFETIME_B,
    });
    if (restarted.state === "redeemed") {
      expect(restarted.recoveryNotice?.resolution).toBe(
        "full_restart_recovered",
      );
      await restarted.recoveryNotice?.acknowledge();
      restarted.session.invalidate();
    }
    expect(browserBinding.recoveryNotice()).toBeUndefined();
  });

  test("does not overwrite an existing durable hold for a sibling page", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    browserBinding.set(active);
    await browserBinding.store.armManagedRuntimeHold(
      active,
      SUPERVISOR_LIFETIME_A,
      RUNTIME_GENERATION_A,
      managedRuntimeSubject(),
    );

    await expect(
      browserBinding.store.armManagedRuntimeHold(
        active,
        SUPERVISOR_LIFETIME_A,
        RUNTIME_GENERATION_B,
        managedRuntimeSubject(),
      ),
    ).rejects.toThrow("already armed");
    expect(browserBinding.managedRuntimeHold()?.runtimeGenerationId).toBe(
      RUNTIME_GENERATION_A,
    );
  });

  test("reattaches a bare development reload with a one-use v1 proof", async () => {
    const reattachment = memoryReattachmentStore();
    await reattachment.store.replace(
      await reattachmentRecordFromMaterial(parsedReattachmentMaterial()),
    );
    const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
      if (String(input).endsWith("/api/v1/plugins/runtime")) {
        expect(new Headers(init?.headers).get("Authorization")).toBe(`Bearer ${AUTHORITY_TOKEN}`);
        return jsonResponse(managedRuntimeInventoryDocuments(RUNTIME_GENERATION_B, "ai.branespace.fixture")["/api/v1/plugins/runtime"], 200);
      }
      expect(String(input)).toMatch(/\/api\/v1\/shell\/session-reattachments\/proofs$/);
      const headers = new Headers(init?.headers);
      expect(headers.has("Authorization")).toBe(false);
      const proof = JSON.parse(String(init?.body)) as Record<string, unknown>;
      expect(proof).toMatchObject({
        schema_id: "shell.session_reattachment_proof.v1",
        schema_version: 1,
        reattachment_id: "30000000-0000-4000-8000-000000000003",
        shell_origin: SHELL_ORIGIN,
      });
      expect(proof.nonce).toMatch(/^[A-Za-z0-9_-]{43}$/);
      expect(proof.mac).toMatch(/^hmac-sha256:[0-9a-f]{64}$/);
      return jsonResponse(reattachmentResultResponse(), 200);
    });

    const result = await bootstrapShellSession(
      { state: "absent" },
      {
        authorityMode: "development_reattachment_v1",
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        reattachmentStore: reattachment.store,
        browserBindingStore: memoryBrowserBindingStore().store,
      },
    );

    expect(result.state).toBe("redeemed");
    if (result.state === "redeemed") expect(result.session.runtimeGenerationId).toBe(RUNTIME_GENERATION_B);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    expect(reattachment.current()?.reattachmentId).toBe(
      "40000000-0000-4000-8000-000000000004",
    );
    expect(reattachment.current()?.reattachmentKey.extractable).toBe(false);
  });

  test("fails closed without retry when either response is not exact", async () => {
    const commandWrongStatus = vi.fn<typeof fetch>(async () =>
      jsonResponse(commandResponse(), 201),
    );
    await expect(
      bootstrapShellSession(capturedLaunch(), {
        fetchImpl: commandWrongStatus,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: memoryBrowserBindingStore().store,
      }),
    ).resolves.toEqual({ state: "failed" });
    expect(commandWrongStatus).toHaveBeenCalledOnce();

    const presenterWrongStatus = vi.fn<typeof fetch>(async (_input, _init) => {
      if (presenterWrongStatus.mock.calls.length === 1) {
        return jsonResponse(commandResponse(), 200);
      }
      return jsonResponse(presenterResponse(), 200);
    });
    await expect(
      bootstrapShellSession(capturedLaunch(), {
        fetchImpl: presenterWrongStatus,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: memoryBrowserBindingStore().store,
      }),
    ).resolves.toEqual({ state: "failed" });
    expect(presenterWrongStatus).toHaveBeenCalledTimes(2);
  });

  test("checks no-store before parsing a sensitive success body", async () => {
    const parseSensitiveBody = vi.fn(async () => commandResponse());
    const fetchImpl = vi.fn<typeof fetch>(async () => {
      return {
        status: 200,
        headers: new Headers(),
        json: parseSensitiveBody,
      } as unknown as Response;
    });

    await expect(
      redeemShellAuthorityHandoff(COMMAND_HANDOFF, { fetchImpl }),
    ).rejects.toThrow("cacheable");
    expect(parseSensitiveBody).not.toHaveBeenCalled();
  });

  test.each([
    { code: "binding_revoked", held: false },
    { code: "not_found", held: false },
    { code: "binding_revoked", held: true },
  ] as const)(
    "fresh explicit pairing replaces $code custody while preserving runtime hold=$held",
    async ({ code, held }) => {
      const browserBinding = memoryBrowserBindingStore();
      const previous = await activeBrowserBinding();
      browserBinding.set(previous);
      if (held) {
        await browserBinding.store.armManagedRuntimeHold(
          previous, SUPERVISOR_LIFETIME_A, RUNTIME_GENERATION_A, managedRuntimeSubject(),
        );
      }
      const clear = vi.spyOn(browserBinding.store, "clearIfMatches");
      let replacementBindingId = "";
      let registrationRequestId = "";
      let pageInstanceId = "";
      const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        if (path.endsWith("/api/v1/shell/authority-handoff")) {
          return jsonResponse(commandResponse(), 200);
        }
        if (path.endsWith("/api/v1/shell/presenter-sessions")) {
          return jsonResponse(presenterResponse(), 201);
        }
        if (path.includes(`/${previous.bindingId}/`)) {
          return browserErrorResponse(code);
        }
        const request = JSON.parse(String(init?.body)) as Record<string, string>;
        if (path.endsWith("/registration-challenges")) {
          replacementBindingId = request.binding_id;
          registrationRequestId = request.registration_request_id;
          expect(request.public_spki_base64url).not.toBe(previous.publicSpkiBase64url);
          expect(request.launch_presenter_session_id).toBe(presenterResponse().presenter_session_id);
          expect(new Headers(init?.headers).get("Authorization")).toBe(`Bearer ${AUTHORITY_TOKEN}`);
          return jsonResponse(browserChallengeResponse("registration", replacementBindingId, registrationRequestId), 201);
        }
        if (path.endsWith("/registrations")) {
          expect(request.launch_presenter_mac).toMatch(/^hmac-sha256:[0-9a-f]{64}$/);
          expect(request.ecdsa_signature_base64url).toMatch(/^[A-Za-z0-9_-]{86}$/);
          return jsonResponse(browserRegistrationResponse(replacementBindingId, registrationRequestId), 201);
        }
        if (path.endsWith("/renewal-challenges")) {
          pageInstanceId = request.page_instance_id;
          return jsonResponse(browserChallengeResponse("renewal", replacementBindingId, request.renewal_request_id), 201);
        }
        if (path.endsWith("/renewals")) {
          return jsonResponse(browserRenewalResponse(replacementBindingId, pageInstanceId), 201);
        }
        throw new Error("Unexpected pairing request.");
      });

      const result = await bootstrapShellSession(capturedLaunch(), {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      });

      expect(result.state).toBe(held ? "runtime_restart_required" : "redeemed");
      expect(clear).toHaveBeenCalledExactlyOnceWith(previous.bindingId);
      expect(browserBinding.current()?.state).toBe("active");
      expect(browserBinding.current()?.bindingId).toBe(replacementBindingId);
      expect(replacementBindingId).not.toBe(previous.bindingId);
      expect(fetchImpl).toHaveBeenCalledTimes(7);
      if (result.state === "redeemed") result.session.invalidate();
    },
  );

  test.each(["transport_failure", "proof_invalid", "origin_mismatch"] as const)(
    "explicit pairing keeps active custody when renewal has %s",
    async (code) => {
      const browserBinding = memoryBrowserBindingStore();
      const previous = await activeBrowserBinding();
      browserBinding.set(previous);
      const clear = vi.spyOn(browserBinding.store, "clearIfMatches");
      const claim = vi.spyOn(browserBinding.store, "claimPending");
      const fetchImpl = vi.fn<typeof fetch>(async (input) => {
        const path = String(input);
        if (path.endsWith("/api/v1/shell/authority-handoff")) {
          return jsonResponse(commandResponse(), 200);
        }
        if (path.endsWith("/api/v1/shell/presenter-sessions")) {
          return jsonResponse(presenterResponse(), 201);
        }
        if (code === "transport_failure") throw new TypeError("Connection unavailable.");
        return jsonResponse({
          schema: "shell.browser_binding.error.v2",
          version: 2,
          code,
          message: code === "proof_invalid"
            ? "The browser-binding proof is invalid."
            : "The trusted Shell origin is required.",
          retryable: false,
        }, code === "proof_invalid" ? 401 : 403);
      });

      await expect(bootstrapShellSession(capturedLaunch(), {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      })).resolves.toEqual({ state: "failed" });

      expect(browserBinding.current()).toBe(previous);
      expect(clear).not.toHaveBeenCalled();
      expect(claim).not.toHaveBeenCalled();
      expect(fetchImpl).toHaveBeenCalledTimes(3);
    },
  );

  test("bare renewal of a revoked binding never creates replacement pairing authority", async () => {
    const browserBinding = memoryBrowserBindingStore();
    browserBinding.set(await activeBrowserBinding());
    const claim = vi.spyOn(browserBinding.store, "claimPending");
    const fetchImpl = vi.fn<typeof fetch>(async () => browserErrorResponse("binding_revoked"));
    const options = { fetchImpl, shellOrigin: SHELL_ORIGIN, browserBindingStore: browserBinding.store };

    await expect(bootstrapShellSession({ state: "absent" }, options)).resolves.toEqual({ state: "failed" });
    await expect(bootstrapShellSession({ state: "absent" }, options)).resolves.toEqual({ state: "absent" });

    expect(browserBinding.current()).toBeUndefined();
    expect(claim).not.toHaveBeenCalled();
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  test.each([false, true])("explicit pairing retains a valid sibling credential after concurrent replacement=%s", async (concurrentReplacement) => {
    const browserBinding = memoryBrowserBindingStore();
    const previous = await activeBrowserBinding();
    const retained = concurrentReplacement ? await activeBrowserBinding() : previous;
    browserBinding.set(previous);
    const clear = vi.spyOn(browserBinding.store, "clearIfMatches");
    if (concurrentReplacement) {
      clear.mockImplementation(async () => {
        // A sibling completed re-pairing before this stale conditional clear.
        browserBinding.set(retained);
      });
    }
    const renew = renewalOnlyFetch(retained.bindingId, RUNTIME_GENERATION_A, SUPERVISOR_LIFETIME_A);
    const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      if (path.endsWith("/api/v1/shell/authority-handoff")) {
        return jsonResponse(commandResponse(), 200);
      }
      if (path.endsWith("/api/v1/shell/presenter-sessions")) {
        return jsonResponse(presenterResponse(), 201);
      }
      if (concurrentReplacement && path.includes(`/${previous.bindingId}/`)) {
        return browserErrorResponse("binding_revoked");
      }
      return renew(input, init);
    });

    const result = await bootstrapShellSession(capturedLaunch(), {
      fetchImpl,
      shellOrigin: SHELL_ORIGIN,
      browserBindingStore: browserBinding.store,
    });

    expect(result.state).toBe("redeemed");
    expect(browserBinding.current()).toBe(retained);
    expect(fetchImpl.mock.calls.some(([path]) => String(path).includes("/registration"))).toBe(false);
    expect(clear).toHaveBeenCalledTimes(concurrentReplacement ? 1 : 0);
    if (result.state === "redeemed") result.session.invalidate();
  });

  test("preserves a pre-commit pending key for a fresh explicit pairing grant", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const pending = await createPendingBrowserBinding(SHELL_ORIGIN);
    browserBinding.set(pending);
    const absentFetch = vi.fn<typeof fetch>(async () =>
      browserErrorResponse("not_found"),
    );

    await expect(
      bootstrapShellSession(
        { state: "absent" },
        {
          fetchImpl: absentFetch,
          shellOrigin: SHELL_ORIGIN,
          browserBindingStore: browserBinding.store,
          reattachmentStore: memoryReattachmentStore().store,
        },
      ),
    ).resolves.toEqual({ state: "absent" });
    expect(browserBinding.current()?.bindingId).toBe(pending.bindingId);
    expect(browserBinding.current()?.privateKey).toBe(pending.privateKey);

    let pageInstanceId = "";
    const pairedFetch = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      if (path.endsWith("/api/v1/shell/authority-handoff")) {
        return jsonResponse(commandResponse(), 200);
      }
      if (path.endsWith("/api/v1/shell/presenter-sessions")) {
        return jsonResponse(presenterResponse(), 201);
      }
      const request = JSON.parse(String(init?.body)) as Record<string, string>;
      if (path.endsWith("/registration-challenges")) {
        expect(request.binding_id).toBe(pending.bindingId);
        expect(request.registration_request_id).toBe(
          pending.registrationRequestId,
        );
        expect(request.public_spki_base64url).toBe(
          pending.publicSpkiBase64url,
        );
        return jsonResponse(
          browserChallengeResponse(
            "registration",
            pending.bindingId,
            pending.registrationRequestId,
          ),
          201,
        );
      }
      if (path.endsWith("/registrations")) {
        return jsonResponse(
          browserRegistrationResponse(
            pending.bindingId,
            pending.registrationRequestId,
          ),
          201,
        );
      }
      if (path.endsWith("/renewal-challenges")) {
        pageInstanceId = request.page_instance_id;
        return jsonResponse(
          browserChallengeResponse(
            "renewal",
            pending.bindingId,
            request.renewal_request_id,
          ),
          201,
        );
      }
      return jsonResponse(
        browserRenewalResponse(pending.bindingId, pageInstanceId),
        201,
      );
    });

    const paired = await bootstrapShellSession(capturedLaunch(), {
      fetchImpl: pairedFetch,
      shellOrigin: SHELL_ORIGIN,
      browserBindingStore: browserBinding.store,
    });

    expect(paired.state).toBe("redeemed");
    expect(browserBinding.current()).toMatchObject({
      state: "active",
      bindingId: pending.bindingId,
      registrationRequestId: pending.registrationRequestId,
    });
  });

  test("recovers a committed registration whose response was lost by renewal", async () => {
    const browserBinding = memoryBrowserBindingStore();
    let pending: PendingBrowserBindingRecord | undefined;
    const firstFetch = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      if (path.endsWith("/api/v1/shell/authority-handoff")) {
        return jsonResponse(commandResponse(), 200);
      }
      if (path.endsWith("/api/v1/shell/presenter-sessions")) {
        return jsonResponse(presenterResponse(), 201);
      }
      const request = JSON.parse(String(init?.body)) as Record<string, string>;
      if (path.endsWith("/registration-challenges")) {
        pending = browserBinding.current() as PendingBrowserBindingRecord;
        return jsonResponse(
          browserChallengeResponse(
            "registration",
            request.binding_id,
            request.registration_request_id,
          ),
          201,
        );
      }
      throw new TypeError("response lost after durable commit");
    });

    await expect(
      bootstrapShellSession(capturedLaunch(), {
        fetchImpl: firstFetch,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      }),
    ).resolves.toEqual({ state: "failed" });
    expect(pending).toBeDefined();
    expect(browserBinding.current()?.state).toBe("pending");
    if (pending === undefined) throw new Error("pending binding unavailable");
    const committedPending = pending;

    let pageInstanceId = "";
    const recoveryFetch = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      const request = JSON.parse(String(init?.body)) as Record<string, string>;
      if (path.endsWith("/renewal-challenges")) {
        pageInstanceId = request.page_instance_id;
        return jsonResponse(
          browserChallengeResponse(
            "renewal",
            committedPending.bindingId,
            request.renewal_request_id,
          ),
          201,
        );
      }
      return jsonResponse(
        browserRenewalResponse(committedPending.bindingId, pageInstanceId),
        201,
      );
    });
    const recovered = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl: recoveryFetch,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );

    expect(recovered.state).toBe("redeemed");
    expect(browserBinding.current()?.state).toBe("active");
    expect(browserBinding.current()?.bindingId).toBe(committedPending.bindingId);
  });

  test("accepts opaque bearer punctuation and rejects invalid presenter scope", async () => {
    await expect(
      redeemShellAuthorityHandoff(COMMAND_HANDOFF, {
        fetchImpl: vi.fn<typeof fetch>(async () =>
          jsonResponse(commandResponse(), 200),
        ),
      }),
    ).resolves.toEqual({
      authorizationScheme: "Bearer",
      authorityToken: AUTHORITY_TOKEN,
    });

    await expect(
      redeemWebShellPresenterHandoff(
        PRESENTER_HANDOFF,
        AUTHORITY_TOKEN,
        SHELL_ORIGIN,
        {
          fetchImpl: vi.fn<typeof fetch>(async () =>
            jsonResponse(
              { ...presenterResponse(), authority_scope: "bad\ud800" },
              201,
            ),
          ),
        },
      ),
    ).rejects.toThrow("invalid");
  });
});

function capturedLaunch(): CapturedLaunchFragment {
  let consumed = false;
  return {
    state: "captured",
    consume() {
      if (consumed) {
        return undefined;
      }
      consumed = true;
      return {
        commandHandoff: COMMAND_HANDOFF,
        presenterHandoff: PRESENTER_HANDOFF,
      };
    },
  };
}

function commandResponse() {
  return {
    authorization_scheme: "Bearer",
    authority_token: AUTHORITY_TOKEN,
  };
}

function presenterResponse() {
  return {
    schema_id: "agent.run.web_shell_presenter_session.v1",
    schema_version: 1,
    presenter_session_id: "2aaaaaaa-0000-0000-8000-000000000002",
    presenter_session_key: PRESENTER_KEY,
    shell_origin: SHELL_ORIGIN,
    actor_id: "local.node.operator",
    authority_scope: "app_home:/tmp/brane-home",
    issued_at: "2026-08-02T10:00:00Z",
    expires_at: "2026-08-02T18:00:00Z",
  };
}

function replacementPresenterResponse() {
  return {
    ...presenterResponse(),
    presenter_session_id: "5aaaaaaa-0000-4000-8000-000000000005",
    presenter_session_key: "MzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzM",
  };
}

function reattachmentMaterialResponse() {
  return {
    schema_id: "shell.session_reattachment.v1" as const,
    schema_version: 1 as const,
    reattachment_id: "30000000-0000-4000-8000-000000000003",
    reattachment_key: REATTACHMENT_KEY,
    shell_origin: SHELL_ORIGIN,
    issued_at: "2026-08-02T10:00:00Z",
    expires_at: "2026-08-02T18:00:00Z",
  };
}

function parsedReattachmentMaterial() {
  return {
    schemaId: "shell.session_reattachment.v1" as const,
    schemaVersion: 1 as const,
    reattachmentId: "30000000-0000-4000-8000-000000000003",
    reattachmentKey: REATTACHMENT_KEY,
    shellOrigin: SHELL_ORIGIN,
    issuedAt: "2026-08-02T10:00:00Z",
    expiresAt: "2026-08-02T18:00:00Z",
  };
}

function reattachmentResultResponse() {
  return {
    schema_id: "shell.session_reattachment_result.v1",
    schema_version: 1,
    authorization_scheme: "Bearer",
    authority_token: AUTHORITY_TOKEN,
    presenter_session: replacementPresenterResponse(),
    reattachment: {
      ...reattachmentMaterialResponse(),
      reattachment_id: "40000000-0000-4000-8000-000000000004",
      reattachment_key: REPLACEMENT_REATTACHMENT_KEY,
    },
  };
}

function browserChallengeResponse(
  operation: "registration" | "renewal",
  bindingId: string,
  requestId: string,
) {
  return {
    schema: `shell.browser_binding.${operation}_challenge_result.v2`,
    version: 2,
    challenge_id:
      operation === "registration"
        ? "60000000-0000-4000-8000-000000000006"
        : "70000000-0000-4000-8000-000000000007",
    binding_id: bindingId,
    [`${operation}_request_id`]: requestId,
    signing_input_base64url: "AQIDBA",
    issued_at: "2026-08-02T10:00:00.000000Z",
    expires_at: "2026-08-02T10:00:30.000000Z",
  };
}

function browserRegistrationResponse(
  bindingId: string,
  registrationRequestId: string,
) {
  return {
    schema: "shell.browser_binding.registration_result.v2",
    version: 2,
    state: "active",
    binding_id: bindingId,
    registration_request_id: registrationRequestId,
    installation_id: "80000000-0000-4000-8000-000000000008",
    shell_origin: SHELL_ORIGIN,
    credential_schema: "shell.browser_binding_credential.ecdsa_p256.v2",
    registered_at: "2026-08-02T10:00:00.000000Z",
  };
}

function browserRenewalResponse(
  bindingId: string,
  pageInstanceId: string,
  runtimeGenerationId = RUNTIME_GENERATION_A,
  supervisorLifetimeId = SUPERVISOR_LIFETIME_A,
  installationId = "80000000-0000-4000-8000-000000000008",
) {
  return {
    schema: "shell.browser_binding.renewal_result.v2",
    version: 2,
    binding_id: bindingId,
    installation_id: installationId,
    shell_origin: SHELL_ORIGIN,
    authority_generation: {
      schema: "shell.browser_authority_generation.v2",
      generation_id: runtimeGenerationId,
      supervisor_lifetime_id: supervisorLifetimeId,
      authorization_scheme: "Bearer",
      authority_token: AUTHORITY_TOKEN,
      presenter_session: {
        schema: "agent.run.web_shell_presenter_session.v2",
        presenter_session_id: "a0000000-0000-4000-8000-00000000000a",
        presenter_session_key: `hmac-sha256:${"33".repeat(32)}`,
        binding_id: bindingId,
        page_instance_id: pageInstanceId,
        shell_origin: SHELL_ORIGIN,
        actor_id: "local.node.operator",
        authority_scope: "app_home:/tmp/brane-home",
        issued_at: "2026-08-02T10:00:00.000000Z",
        expires_at: "2026-08-02T18:00:00.000000Z",
      },
    },
  };
}

async function activeBrowserBinding(): Promise<ActiveBrowserBindingRecord> {
  const pending = await createPendingBrowserBinding(SHELL_ORIGIN);
  return Object.freeze({
    ...pending,
    state: "active",
    installationId: "80000000-0000-4000-8000-000000000008",
    activatedAt: "2026-08-02T10:00:00.000Z",
  });
}

function renewalOnlyFetch(
  bindingId: string,
  runtimeGenerationId: string,
  supervisorLifetimeId: string,
  inventoryPluginId = "ai.branespace.example",
  installationId = "80000000-0000-4000-8000-000000000008",
  inventoryOptions: {
    readonly runtimeState?: "loaded" | "skipped_no_runtime_entrypoint";
    readonly artifactRevision?: string | null;
  } = {},
) {
  let pageInstanceId = "";
  return vi.fn<typeof fetch>(async (input, init) => {
    const path = String(input);
    if (path.endsWith("/renewal-challenges")) {
      const request = JSON.parse(String(init?.body)) as Record<string, string>;
      pageInstanceId = request.page_instance_id;
      return jsonResponse(
        browserChallengeResponse(
          "renewal",
          bindingId,
          request.renewal_request_id,
        ),
        201,
      );
    }
    if (path.endsWith("/renewals")) {
      return jsonResponse(
        browserRenewalResponse(
          bindingId,
          pageInstanceId,
          runtimeGenerationId,
          supervisorLifetimeId,
          installationId,
        ),
        201,
      );
    }
    const inventory = managedRuntimeInventoryDocuments(
      runtimeGenerationId,
      inventoryPluginId,
      inventoryOptions,
    );
    const document = inventory[new URL(path, SHELL_ORIGIN).pathname];
    if (document !== undefined) return jsonResponse(document, 200);
    throw new Error(`Unexpected browser renewal request: ${path}`);
  });
}

function managedRuntimeSubject(): ManagedRuntimeVerificationSubject {
  return {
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
  };
}

function managedRuntimeInventoryDocuments(
  runtimeGenerationId: string,
  pluginId: string,
  options: {
    readonly runtimeState?: "loaded" | "skipped_no_runtime_entrypoint";
    readonly artifactRevision?: string | null;
  } = {},
): Record<string, unknown> {
  const manifestDigest = `sha256:${"a".repeat(64)}`;
  const runtimeState = options.runtimeState ?? "loaded";
  const artifactRevision =
    options.artifactRevision === undefined
      ? `sha256:${"b".repeat(64)}`
      : options.artifactRevision;
  return {
    "/api/v1/plugins": {
      app_home: "/app",
      source_roots: ["/plugins"],
      source_discovered_count: 1,
      source_error_count: 0,
      source_conflict_count: 0,
      source_errors: [],
      source_conflicts: [],
      lifecycle_record_count: 1,
      lifecycle_error: null,
      activation_error: null,
      entries: [
        {
          plugin_id: pluginId,
          name: "Example",
          version: "1.0.0",
          source_discovered: true,
          manifest_path: "/plugins/example/plugin.json",
          source_version: "1.0.0",
          source_manifest_digest: manifestDigest,
          installed: true,
          lifecycle_version: "1.0.0",
          lifecycle_state: "enabled",
          enabled: true,
          activated: true,
          runtime_loaded: runtimeState === "loaded",
        },
      ],
    },
    "/api/v1/plugins/preflight": {
      app_home: "/app",
      source_roots: ["/plugins"],
      source_discovered_count: 1,
      source_error_count: 0,
      source_conflict_count: 0,
      source_errors: [],
      source_conflicts: [],
      lifecycle_record_count: 1,
      lifecycle_error: null,
      eligible_count: 1,
      blocked_count: 0,
      skipped_count: 0,
      entries: [
        {
          plugin_id: pluginId,
          name: "Example",
          lifecycle_state: "enabled",
          lifecycle_version: "1.0.0",
          preflight_state: "eligible",
          manifest_version: "1.0.0",
          manifest_path: "/plugins/example/plugin.json",
          blockers: [],
        },
      ],
    },
    "/api/v1/plugins/runtime": {
      runtime_generation_id: runtimeGenerationId,
      source_roots: ["/plugins"],
      source_error_count: 0,
      source_conflict_count: 0,
      lifecycle_error: null,
      activation_error: null,
      loaded_plugin_count: runtimeState === "loaded" ? 1 : 0,
      skipped_not_activated_count: 0,
      skipped_no_runtime_entrypoint_count:
        runtimeState === "skipped_no_runtime_entrypoint" ? 1 : 0,
      failed_import_count: 0,
      failed_entrypoint_count: 0,
      failed_provider_validation_count: 0,
      active_provider_count: 0,
      provider_handler_count: 0,
      provider_contract_sidecar_count: 0,
      provider_contract_sidecar_omitted_count: 0,
      activated_plugin_count: 1,
      activated_plugin_omitted_count: 0,
      app_lifecycle_hook_count: 0,
      started: true,
      app_lifecycle_ready_delivery: {
        signal_name: "app.lifecycle.ready",
        delivered_count: 0,
        skipped_count: 0,
        failed_count: 0,
        hook_results: [],
      },
      plugin_results: [
        {
          plugin_id: pluginId,
          state: runtimeState,
          detail:
            runtimeState === "loaded"
              ? "runtime loaded"
              : "no Python runtime entrypoint",
          provider_ids: [],
          provider_handler_ids: [],
        },
      ],
      active_providers: [],
      provider_contract_sidecars: [],
      activated_plugins: [
        {
          plugin_id: pluginId,
          manifest_digest: manifestDigest,
          runtime_artifact_revision: artifactRevision,
        },
      ],
      app_lifecycle_hooks: [],
    },
  };
}

function browserErrorResponse(code: "not_found" | "binding_revoked"): Response {
  return jsonResponse(
    {
      schema: "shell.browser_binding.error.v2",
      version: 2,
      code,
      message: code === "not_found"
        ? "The browser binding was not found."
        : "The browser binding is unavailable.",
      retryable: false,
    },
    code === "not_found" ? 404 : 403,
  );
}

function memoryBrowserBindingStore() {
  let current: BrowserBindingRecord | undefined;
  let managedRuntimeState:
    | ManagedRuntimeHoldRecord
    | ManagedRuntimeRecoveryNoticeRecord
    | undefined;
  const isRecoveryNotice = (
    state: ManagedRuntimeHoldRecord | ManagedRuntimeRecoveryNoticeRecord,
  ): state is ManagedRuntimeRecoveryNoticeRecord =>
    "recoverySupervisorLifetimeId" in state;
  const requireActive = (
    binding: ActiveBrowserBindingRecord,
  ): ActiveBrowserBindingRecord => {
    if (
      current?.state !== "active" ||
      current.bindingId !== binding.bindingId ||
      current.installationId !== binding.installationId ||
      current.shellOrigin !== binding.shellOrigin
    ) {
      throw new Error("active binding changed");
    }
    return current;
  };
  const store: BrowserBindingStore = {
    async load(shellOrigin) {
      return current?.shellOrigin === shellOrigin ? current : undefined;
    },
    async claimPending(proposed) {
      current ??= proposed;
      return current;
    },
    async promote(pending, installationId) {
      if (
        current?.bindingId !== pending.bindingId ||
        current.registrationRequestId !== pending.registrationRequestId
      ) {
        throw new Error("pending binding changed");
      }
      const active: ActiveBrowserBindingRecord = {
        ...pending,
        state: "active",
        installationId,
        activatedAt: new Date().toISOString(),
      };
      current = active;
      return active;
    },
    async armManagedRuntimeHold(
      binding,
      supervisorLifetimeId,
      runtimeGenerationId,
      subject,
    ) {
      requireActive(binding);
      if (managedRuntimeState !== undefined) {
        throw new Error("managed runtime hold or recovery notice already armed");
      }
      managedRuntimeState = Object.freeze({
        holdId: MANAGED_HOLD_ID,
        bindingId: binding.bindingId,
        installationId: binding.installationId,
        shellOrigin: binding.shellOrigin,
        supervisorLifetimeId,
        runtimeGenerationId,
        subject: Object.freeze({ ...subject }),
      });
      return MANAGED_HOLD_ID;
    },
    async clearManagedRuntimeHold(
      binding,
      holdId,
      supervisorLifetimeId,
      runtimeGenerationId,
    ) {
      requireActive(binding);
      if (managedRuntimeState === undefined) return;
      if (
        isRecoveryNotice(managedRuntimeState) ||
        managedRuntimeState.bindingId !== binding.bindingId ||
        managedRuntimeState.installationId !== binding.installationId ||
        managedRuntimeState.shellOrigin !== binding.shellOrigin ||
        managedRuntimeState.holdId !== holdId ||
        managedRuntimeState.supervisorLifetimeId !== supervisorLifetimeId ||
        managedRuntimeState.runtimeGenerationId !== runtimeGenerationId
      ) {
        throw new Error("managed runtime hold changed");
      }
      managedRuntimeState = undefined;
    },
    async inspectManagedRuntimeHold(
      binding,
      supervisorLifetimeId,
      runtimeGenerationId,
    ) {
      requireActive(binding);
      if (managedRuntimeState === undefined) return { state: "not_held" };
      if (managedRuntimeState.shellOrigin !== binding.shellOrigin) {
        throw new Error("managed runtime state changed");
      }
      if (isRecoveryNotice(managedRuntimeState)) {
        return {
          state: "full_restart_recovery_notice_pending",
          notice: managedRuntimeState,
        };
      }
      if (managedRuntimeState.supervisorLifetimeId !== supervisorLifetimeId) {
        return { state: "supervisor_restarted", hold: managedRuntimeState };
      }
      if (
        managedRuntimeState.bindingId !== binding.bindingId ||
        managedRuntimeState.installationId !== binding.installationId
      ) {
        return { state: "stale_binding_held", hold: managedRuntimeState };
      }
      if (managedRuntimeState.runtimeGenerationId === runtimeGenerationId) {
        return { state: "held_same_generation", hold: managedRuntimeState };
      }
      return { state: "verification_required", hold: managedRuntimeState };
    },
    async retireManagedRuntimeHoldAfterSupervisorRestart(
      binding,
      holdId,
      heldSupervisorLifetimeId,
      heldRuntimeGenerationId,
      currentSupervisorLifetimeId,
    ) {
      requireActive(binding);
      if (managedRuntimeState === undefined) {
        throw new Error("managed runtime hold unavailable");
      }
      if (isRecoveryNotice(managedRuntimeState)) {
        if (
          managedRuntimeState.shellOrigin !== binding.shellOrigin ||
          managedRuntimeState.holdId !== holdId ||
          managedRuntimeState.heldSupervisorLifetimeId !==
            heldSupervisorLifetimeId ||
          managedRuntimeState.heldRuntimeGenerationId !==
            heldRuntimeGenerationId ||
          managedRuntimeState.recoverySupervisorLifetimeId !==
            currentSupervisorLifetimeId
        ) {
          throw new Error("managed runtime recovery notice changed");
        }
        return managedRuntimeState;
      }
      if (
        managedRuntimeState.shellOrigin !== binding.shellOrigin ||
        managedRuntimeState.holdId !== holdId ||
        managedRuntimeState.supervisorLifetimeId !== heldSupervisorLifetimeId ||
        managedRuntimeState.runtimeGenerationId !== heldRuntimeGenerationId ||
        heldSupervisorLifetimeId === currentSupervisorLifetimeId
      ) {
        throw new Error("managed runtime hold changed");
      }
      managedRuntimeState = Object.freeze({
        noticeId: RECOVERY_NOTICE_ID,
        bindingId: managedRuntimeState.bindingId,
        installationId: managedRuntimeState.installationId,
        shellOrigin: managedRuntimeState.shellOrigin,
        holdId: managedRuntimeState.holdId,
        heldSupervisorLifetimeId: managedRuntimeState.supervisorLifetimeId,
        heldRuntimeGenerationId: managedRuntimeState.runtimeGenerationId,
        recoverySupervisorLifetimeId: currentSupervisorLifetimeId,
      });
      return managedRuntimeState;
    },
    async acknowledgeFullRestartRecoveryNotice(
      binding,
      holdId,
      noticeId,
      recoverySupervisorLifetimeId,
    ) {
      requireActive(binding);
      if (managedRuntimeState === undefined) return;
      if (
        !isRecoveryNotice(managedRuntimeState) ||
        managedRuntimeState.shellOrigin !== binding.shellOrigin ||
        managedRuntimeState.holdId !== holdId ||
        managedRuntimeState.noticeId !== noticeId ||
        managedRuntimeState.recoverySupervisorLifetimeId !==
          recoverySupervisorLifetimeId
      ) {
        throw new Error("managed runtime recovery notice changed");
      }
      managedRuntimeState = undefined;
    },
    async clearIfMatches(bindingId) {
      if (current?.bindingId === bindingId) current = undefined;
    },
  };
  return {
    store,
    current: () => current,
    managedRuntimeHold: () =>
      managedRuntimeState === undefined || isRecoveryNotice(managedRuntimeState)
        ? undefined
        : managedRuntimeState,
    recoveryNotice: () =>
      managedRuntimeState !== undefined && isRecoveryNotice(managedRuntimeState)
        ? managedRuntimeState
        : undefined,
    set(record: PendingBrowserBindingRecord | ActiveBrowserBindingRecord) {
      current = record;
    },
  };
}

function memoryReattachmentStore(): {
  readonly store: TrustedShellReattachmentStore;
  readonly current: () => TrustedShellReattachmentRecord | undefined;
} {
  let current: TrustedShellReattachmentRecord | undefined;
  return {
    store: {
      async load(shellOrigin) {
        return current?.shellOrigin === shellOrigin ? current : undefined;
      },
      async replace(record) {
        current = record;
      },
      async clearIfMatches(reattachmentId) {
        if (current?.reattachmentId === reattachmentId) {
          current = undefined;
        }
      },
    },
    current: () => current,
  };
}

function jsonResponse(payload: unknown, status: number): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "Cache-Control": "private, no-store",
      "Content-Type": "application/json",
    },
  });
}
