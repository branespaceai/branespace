import { webcrypto } from "node:crypto";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { createTrustedShellSession } from "./trustedShellSession";
import type { BrowserBindingOperations } from "./browserBindingClient";

const ACTIVE_AT = "2026-08-02T10:00:00Z";
const EXPIRES_AT = "2026-08-02T10:00:05Z";

let originalCrypto: Crypto;

describe("trusted Web Shell session expiry", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(ACTIVE_AT));
    originalCrypto = globalThis.crypto;
    Object.defineProperty(globalThis, "crypto", {
      configurable: true,
      value: webcrypto,
    });
  });

  afterEach(() => {
    Object.defineProperty(globalThis, "crypto", {
      configurable: true,
      value: originalCrypto,
    });
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  test("exposes only the admitted typed command surface", async () => {
    const fetchImpl = vi.fn<typeof fetch>();
    const session = await trustedSession(fetchImpl);

    expect(Object.keys(session.commands).sort()).toEqual([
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
      "grantRelevanceEmbeddingAuthorization",
      "grantRelevanceMaintenanceAuthorization",
      "inspectAgentPolicy",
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
      "inspectPolicy",
      "inspectRelevanceAuthorizations",
      "inspectRelevanceIndexes",
      "inspectRelevanceMaintenanceAuthorizations",
      "inspectRemoteCatalogOperation",
      "inspectRemoteClientSelection",
      "inspectRemoteSource",
      "inspectSelection",
      "installPlugin",
      "invokePluginViewOperation",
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
      "nativeStats",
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
      "readOperationalFailureHistory",
      "readOperationalStatus",
      "readPluginViewAsset",
      "reconcileOAuth",
      "recoverPermissionGate",
      "refreshFunctionToolCatalogs",
      "replaceAgentPolicy",
      "replaceCompositionPreset",
      "replaceDomainRecord",
      "replaceEmbeddingTargetPreset",
      "replaceFunctionToolProfile",
      "replacePluginSettings",
      "replacePolicy",
      "replaceSelection",
      "replaceSequentialCompositionPreset",
      "requestOperationalRecovery",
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
      "startRelevanceReindex",
      "tombstoneDomainRecord",
      "updateConnection",
      "updatePluginRegistry",
      "updateRemoteSource",
    ]);

    expect(Object.keys(session.commands.nativeStats ?? {})).toEqual(["readTokenUsage"]);
    expect(fetchImpl).not.toHaveBeenCalled();
    session.invalidate();
  });

  test("reads native usage through retained authority and refuses dispatch after expiry", async () => {
    const counts = { input_tokens: 10, output_tokens: 5, total_tokens: 15, reported_calls: 1, unreported_calls: 0 };
    const data = { days: 7, timezone: "UTC", start_date: "2026-07-27", end_date: "2026-08-02",
      input_tokens: 70, output_tokens: 35, total_tokens: 105, reported_calls: 7, unreported_calls: 0,
      daily: Array.from({ length: 7 }, (_, index) => ({
        date: new Date(Date.UTC(2026, 6, 27 + index)).toISOString().slice(0, 10), ...counts,
      })) };
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(new Response(JSON.stringify(data), {
      status: 200, headers: { "Content-Type": "application/json" },
    }));
    const session = await trustedSession(fetchImpl);
    const usage = await session.commands.nativeStats!.readTokenUsage(7);
    expect(usage.totalTokens).toBe(105);
    expect(String(fetchImpl.mock.calls[0]?.[0])).toContain("/api/v1/model-token-usage?days=7");
    vi.setSystemTime(new Date("2026-08-02T10:00:06Z"));
    await expect(session.commands.nativeStats!.readTokenUsage(7)).rejects.toThrow("Command authority unavailable.");
    expect(fetchImpl).toHaveBeenCalledOnce();
  });

  test("retires presenter authority at its absolute expiry and notifies listeners once", async () => {
    const session = await trustedSession(vi.fn<typeof fetch>());
    const first = vi.fn();
    const second = vi.fn();
    session.subscribeInvalidation(first);
    session.subscribeInvalidation(second);

    expect(session.isActive()).toBe(true);
    await vi.advanceTimersByTimeAsync(5_000);

    expect(session.isActive()).toBe(false);
    expect(first).toHaveBeenCalledOnce();
    expect(second).toHaveBeenCalledOnce();

    session.invalidate();
    await vi.runAllTimersAsync();
    expect(first).toHaveBeenCalledOnce();
    expect(second).toHaveBeenCalledOnce();
  });

  test("fails closed before dispatch when a suspended page observes expiry late", async () => {
    const fetchImpl = vi.fn<typeof fetch>();
    const session = await trustedSession(fetchImpl);
    const invalidated = vi.fn();
    session.subscribeInvalidation(invalidated);

    // Moving the wall clock does not run the scheduled timer. This represents
    // a suspended tab or sleeping computer whose timer resumes late.
    vi.setSystemTime(new Date("2026-08-02T10:00:06Z"));

    await expect(
      session.commands.sessionWorkspace.createAgentSession(),
    ).rejects.toThrow("Command authority unavailable.");
    expect(fetchImpl).not.toHaveBeenCalled();
    expect(session.isActive()).toBe(false);
    expect(invalidated).toHaveBeenCalledOnce();

    await vi.runAllTimersAsync();
    expect(invalidated).toHaveBeenCalledOnce();
  });

  test("invalidates on a detected Shell or Core transport outage so recovery can lock", async () => {
    for (const response of [
      () => Promise.reject(new TypeError("connection refused")),
      () => Promise.resolve(new Response("Core is unavailable.", { status: 502 })),
    ]) {
      const session = await trustedSession(vi.fn<typeof fetch>(response));
      const invalidated = vi.fn();
      session.subscribeInvalidation(invalidated);

      await expect(session.commands.queryMemoryItems({ limit: 1 })).rejects.toBeDefined();

      expect(session.isActive()).toBe(false);
      expect(invalidated).toHaveBeenCalledOnce();
    }
  });

  test("exposes only the exact Memory manager operations over retained authority", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({ schema_version: 1, items: [] }),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        },
      ),
    );
    const session = await trustedSession(fetchImpl);

    await expect(
      session.commands.queryMemoryItems({ limit: 50, search: "local" }),
    ).resolves.toEqual({ schemaVersion: 1, items: [] });
    expect(fetchImpl).toHaveBeenCalledOnce();
    const [url, init] = fetchImpl.mock.calls[0] ?? [];
    expect(String(url)).toContain("/api/v1/memory/items/query");
    expect(String(url)).not.toContain("local");
    expect(init?.headers).toMatchObject({
      Authorization: "Bearer opaque-authority-token",
    });
    expect(JSON.parse(String(init?.body))).toEqual({
      limit: 50,
      search: "local",
    });
  });

  test("routes the Spatial record lane only through the relevance federation", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({ detail: "Relevance-federation query permission is needed." }),
        {
          status: 403,
          headers: { "Content-Type": "application/json" },
        },
      ),
    );
    const session = await trustedSession(fetchImpl);

    await expect(
      session.commands.queryPagedSpatialSemanticRecordNeighborhood({
        focusSessionId: "11111111-1111-4111-8111-111111111111",
        pageSize: 24,
      }),
    ).rejects.toMatchObject({ outcome: "permission_needed" });
    expect(fetchImpl).toHaveBeenCalledOnce();
    const [url] = fetchImpl.mock.calls[0] ?? [];
    expect(String(url)).toContain("/api/v1/relevance-federations/query");
    expect(String(url)).not.toContain("semantic-record-neighborhood");
  });

  test("exposes the exact relevance-authorization inspection route", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ routes: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    const session = await trustedSession(fetchImpl);
    const focus = {
      sessionId: "11111111-1111-4111-8111-111111111111",
    } as const;

    await expect(
      session.commands.inspectRelevanceAuthorizations({ focus }),
    ).resolves.toEqual({ routes: [] });
    expect(fetchImpl).toHaveBeenCalledOnce();
    const [url, init] = fetchImpl.mock.calls[0] ?? [];
    expect(String(url)).toContain(
      `/api/v1/relevance-federations/authorizations?focus_session_id=${focus.sessionId}`,
    );
    expect(init?.method).toBeUndefined();
    expect(init?.headers).toMatchObject({
      Authorization: "Bearer opaque-authority-token",
    });
  });

  test("retains authority only behind fixed MCP operations and retires them on expiry", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValueOnce(new Response(JSON.stringify({
      sources: [], limit: 50, returned_count: 0, next_after_source_id: null,
    }), { status: 200, headers: { "Content-Type": "application/json" } }));
    const session = await trustedSession(fetchImpl);
    await expect(session.commands.listRemoteSources()).resolves.toMatchObject({ sources: [] });
    const [url, init] = fetchImpl.mock.calls[0] ?? [];
    expect(String(url)).toContain("/api/v1/agent-tool-remote-sources?limit=50");
    expect(init?.headers).toMatchObject({ Authorization: "Bearer opaque-authority-token" });
    expect(session.commands).not.toHaveProperty("get");
    expect(session.commands).not.toHaveProperty("post");
    await vi.advanceTimersByTimeAsync(5_000);
    await expect(session.commands.listRemoteSources()).rejects.toThrow("Command authority unavailable.");
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  test("keeps function-profile authority behind fixed routes and retires it on expiry", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValueOnce(new Response(JSON.stringify({
      presets: [], limit: 50, returned_count: 0, next_after_preset_id: null,
    }), { status: 200, headers: { "Content-Type": "application/json" } }));
    const session = await trustedSession(fetchImpl);
    await expect(session.commands.listFunctionToolProfiles()).resolves.toMatchObject({ presets: [] });
    const [url, init] = fetchImpl.mock.calls[0] ?? [];
    expect(String(url)).toContain("/api/v1/agent-run-sequential-function-tool-composition-presets?limit=50");
    expect(init?.headers).toMatchObject({ Authorization: "Bearer opaque-authority-token" });
    expect(session.commands).not.toHaveProperty("get");
    await vi.advanceTimersByTimeAsync(5_000);
    await expect(session.commands.listFunctionToolProfiles()).rejects.toThrow("Command authority unavailable.");
    await expect(session.commands.listFunctionToolLeafDependents({
      presetId: `preset_${"1".repeat(32)}`, expectedRevision: `rev_${"2".repeat(32)}`,
      toolBindingId: "11111111-1111-4111-8111-111111111111",
    })).rejects.toThrow("Command authority unavailable.");
    await expect(session.commands.inspectFunctionToolGrants({
      presetId: `preset_${"1".repeat(32)}`, expectedRevision: `rev_${"2".repeat(32)}`,
      computerAllowance: 16, delegationLifetimeSeconds: 1800,
    })).rejects.toThrow("Presenter authority unavailable.");
    await expect(session.commands.authorizeFunctionToolGrants({
      presetId: `preset_${"1".repeat(32)}`, expectedPresetRevision: `rev_${"2".repeat(32)}`,
      snapshotId: "11111111-1111-4111-8111-111111111111", idempotencyKey: "expired",
    })).rejects.toMatchObject({ state: "refused" });
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  test("invalidates the current page immediately after self-revocation", async () => {
    const bindingId = "10000000-0000-4000-8000-000000000001";
    const release = vi.fn();
    const browserBindingOperations: BrowserBindingOperations = {
      currentBrowserBindingId: async () => bindingId,
      pairBrowserProfile: vi.fn(),
      listBrowserBindings: vi.fn(),
      revokeBrowserBinding: vi.fn(async () => ({
        revocationRequestId: "20000000-0000-4000-8000-000000000001",
        bindingId,
        reasonCode: "user_requested" as const,
        revokedAt: "2026-08-02T10:00:01.000000Z",
      })),
    };
    const session = await trustedSession(vi.fn<typeof fetch>(), {
      browserBindingOperations,
      releaseBrowserBindingOperations: release,
    });
    const invalidated = vi.fn();
    session.subscribeInvalidation(invalidated);

    await expect(
      session.commands.revokeBrowserBinding!(bindingId, "user_requested"),
    ).resolves.toMatchObject({ bindingId });

    expect(session.isActive()).toBe(false);
    expect(invalidated).toHaveBeenCalledOnce();
    expect(release).toHaveBeenCalledOnce();
  });
});

async function trustedSession(
  fetchImpl: typeof fetch,
  browserOptions: {
    browserBindingOperations?: BrowserBindingOperations;
    releaseBrowserBindingOperations?: () => void;
  } = {},
) {
  const presenterKey = (await webcrypto.subtle.importKey(
    "raw",
    new Uint8Array(32),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  )) as unknown as CryptoKey;
  return createTrustedShellSession(
    "opaque-authority-token",
    {
      presenterSessionId: "2aaaaaaa-0000-4000-8000-000000000002",
      shellOrigin: "http://127.0.0.1:5173",
      actorId: "local.node.operator",
      authorityScope: "app_home:/tmp/brane-home",
      issuedAt: ACTIVE_AT,
      expiresAt: EXPIRES_AT,
    },
    presenterKey,
    { fetchImpl, ...browserOptions },
  );
}
