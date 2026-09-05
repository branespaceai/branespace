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
  PendingBrowserBindingRecord,
} from "./browserBindingStore";
import { createPendingBrowserBinding } from "./browserBindingStore";

const COMMAND_HANDOFF = "A".repeat(43);
const PRESENTER_HANDOFF = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8";
const PRESENTER_KEY = "Hx4dHBsaGRgXFhUUExIREA8ODQwLCgkIBwYFBAMCAQA";
const REATTACHMENT_KEY = "ERERERERERERERERERERERERERERERERERERERERERE";
const REPLACEMENT_REATTACHMENT_KEY =
  "IiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiI";
const SHELL_ORIGIN = "http://127.0.0.1:5173";
const AUTHORITY_TOKEN = "opaque.token:with=punctuation";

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
    expect(Object.keys(result.session).sort()).toEqual([
      "commands",
      "invalidate",
      "isActive",
      "subscribeInvalidation",
    ]);
    expect(Object.keys(result.session.commands).sort()).toEqual([
      "activatePlugin",
      "addPluginRegistry",
      "applyOnboarding",
      "bindAgenticView",
      "clearDefaultCompositionPreset",
      "clearDefaultEmbeddingTargetPreset",
      "clearDefaultSequentialCompositionPreset",
      "configureDefaultConnectionCredential",
      "createCompositionPreset",
      "createConnection",
      "createDomainRecord",
      "createEmbeddingTargetPreset",
      "createSequentialCompositionPreset",
      "currentBrowserBindingId",
      "deleteCompositionPreset",
      "deleteConnection",
      "deleteEmbeddingTargetPreset",
      "deletePluginRegistry",
      "deleteSequentialCompositionPreset",
      "disableConnection",
      "disablePlugin",
      "enablePlugin",
      "fetchPermissionPromptability",
      "forgetMemoryItem",
      "grantRelevanceAuthorization",
      "grantRelevanceMaintenanceAuthorization",
      "inspectDefaultConnectionCredential",
      "inspectDomainRecordAuthority",
      "inspectOnboarding",
      "inspectPluginRegistry",
      "inspectRelevanceAuthorizations",
      "inspectRelevanceMaintenanceAuthorizations",
      "installPlugin",
      "invokeSystemProviderProbe",
      "listBrowserBindings",
      "listCompositionPresets",
      "listConnections",
      "listDomainRecordAuthorities",
      "listDomainRecordTypes",
      "listEmbeddingTargetPresets",
      "listPluginRegistries",
      "listPluginRegistryCatalog",
      "listPluginSettings",
      "listPluginViewTypes",
      "listSequentialCompositionOptions",
      "listSequentialCompositionPresets",
      "onboardConnection",
      "pairBrowserProfile",
      "preflightSystemProviderProbe",
      "prepareProvider",
      "probePluginRegistry",
      "queryDomainRecords",
      "queryMemoryItems",
      "queryPagedSpatialSemanticRecordNeighborhood",
      "querySpatialSemanticRecordNeighborhood",
      "readDomainRecord",
      "readPluginViewAsset",
      "recoverPermissionGate",
      "replaceCompositionPreset",
      "replaceDomainRecord",
      "replaceEmbeddingTargetPreset",
      "replacePluginSettings",
      "replaceSequentialCompositionPreset",
      "revokeBrowserBinding",
      "revokeRelevanceAuthorization",
      "revokeRelevanceMaintenanceAuthorization",
      "selectExternalDomainRecordAuthority",
      "selectLocalDomainRecordAuthority",
      "sessionWorkspace",
      "setDefaultCompositionPreset",
      "setDefaultConnection",
      "setDefaultEmbeddingTargetPreset",
      "setDefaultSequentialCompositionPreset",
      "tombstoneDomainRecord",
      "updateConnection",
      "updatePluginRegistry",
    ]);

    const invalidated = vi.fn();
    result.session.subscribeInvalidation(invalidated);
    await expect(
      result.session.commands.fetchPermissionPromptability(),
    ).rejects.toBeInstanceOf(ApiClientError);
    expect(result.session.isActive()).toBe(false);
    expect(invalidated).toHaveBeenCalledOnce();
  });

  test("keeps the documented Vite topology on explicit v1 reattachment", async () => {
    const reattachment = memoryReattachmentStore();
    const browserBinding = memoryBrowserBindingStore();
    const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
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

    expect(fetchImpl).toHaveBeenCalledTimes(3);
    expect(browserBinding.current()).toBeUndefined();
    expect(reattachment.current()?.reattachmentKey.extractable).toBe(false);
    expect(result.state).toBe("redeemed");
    if (result.state !== "redeemed") {
      throw new Error("expected redeemed development session");
    }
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

  test("reattaches a bare development reload with a one-use v1 proof", async () => {
    const reattachment = memoryReattachmentStore();
    await reattachment.store.replace(
      await reattachmentRecordFromMaterial(parsedReattachmentMaterial()),
    );
    const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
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
    expect(fetchImpl).toHaveBeenCalledOnce();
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

function browserRenewalResponse(bindingId: string, pageInstanceId: string) {
  return {
    schema: "shell.browser_binding.renewal_result.v2",
    version: 2,
    binding_id: bindingId,
    installation_id: "80000000-0000-4000-8000-000000000008",
    shell_origin: SHELL_ORIGIN,
    authority_generation: {
      schema: "shell.browser_authority_generation.v2",
      generation_id: "90000000-0000-4000-8000-000000000009",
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

function browserErrorResponse(code: "not_found"): Response {
  return jsonResponse(
    {
      schema: "shell.browser_binding.error.v2",
      version: 2,
      code,
      message: "The browser binding was not found.",
      retryable: false,
    },
    404,
  );
}

function memoryBrowserBindingStore() {
  let current: BrowserBindingRecord | undefined;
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
    async clearIfMatches(bindingId) {
      if (current?.bindingId === bindingId) current = undefined;
    },
  };
  return {
    store,
    current: () => current,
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
