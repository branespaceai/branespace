import { webcrypto } from "node:crypto";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { createTrustedShellSession } from "./trustedShellSession";
import { createStableShellAuthorityController } from "./stableShellAuthority";
import type { BrowserBindingOperations } from "./browserBindingClient";
import {
  jsonResponse,
  sequentialPresetCatalogResponse,
} from "../../agents/agenticClient.test.fixture";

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

  test("shares sequential catalog reads between Shell commands and Agent views", async () => {
    const response = deferred<Response>();
    const fetchImpl = vi.fn<typeof fetch>(() => response.promise);
    const session = await trustedSession(fetchImpl);
    const view = session.commands.bindAgenticView({ moduleId: "test", viewId: "onboarding" });
    const controller = new AbortController();
    const command = session.commands.listSequentialCompositionPresets;
    const viewRead = view.listSequentialCompositionPresets!;
    const cancelled = expect(command({ signal: controller.signal })).rejects.toMatchObject({ name: "AbortError" });
    const wizard = viewRead();
    const monitor = command();
    expect(fetchImpl).toHaveBeenCalledOnce();
    controller.abort();
    await cancelled;
    expect(fetchImpl.mock.calls[0]![1]!.signal!.aborted).toBe(false);
    const value = sequentialPresetCatalogResponse();
    response.resolve(jsonResponse(value));
    const [wizardCatalog, monitorCatalog] = await Promise.all([wizard, monitor]);
    expect(wizardCatalog).toEqual(monitorCatalog);
    fetchImpl.mockResolvedValueOnce(jsonResponse(value));
    await command();
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    session.invalidate();
  });

  test.each([true, false])("catalog reads stay fresh across a command (success: %s)", async success => {
    const reads: { response: ReturnType<typeof deferred<Response>>; signal: AbortSignal }[] = [];
    const changed = deferred<Response>();
    const fetchImpl = vi.fn<typeof fetch>((_input, init) => {
      if (init?.method === "DELETE") return changed.promise;
      const response = deferred<Response>();
      reads.push({ response, signal: init!.signal! });
      return response.promise;
    });
    const session = await trustedSession(fetchImpl);
    const view = session.commands.bindAgenticView({ moduleId: "test", viewId: "composer" });
    const before = session.commands.listSequentialCompositionPresets();
    const change = session.commands.clearDefaultSequentialCompositionPreset({
      expectedPresetId: null, expectedPresetRevision: null,
    }).catch(error => error);
    const during = view.listSequentialCompositionPresets!();
    expect(reads).toHaveLength(2);
    changed.resolve(success ? jsonResponse({}) : new Response("Conflict", { status: 409 }));
    const outcome = await change;
    if (success) expect(outcome).toBeUndefined();
    else expect(outcome).toMatchObject({ status: 409 });
    const after = session.commands.listSequentialCompositionPresets();
    const shared = view.listSequentialCompositionPresets!();
    expect(reads).toHaveLength(3);
    expect(reads.every(read => !read.signal.aborted)).toBe(true);
    const previous = sequentialPresetCatalogResponse();
    reads[2]!.response.resolve(jsonResponse({ ...previous, default: null }));
    await expect(after).resolves.toMatchObject({ defaultPresetId: null });
    await expect(shared).resolves.toMatchObject({ defaultPresetId: null });
    reads[0]!.response.resolve(jsonResponse(previous));
    reads[1]!.response.resolve(jsonResponse(previous));
    await expect(before).resolves.toMatchObject({ defaultPresetId: previous.default.preset_id });
    await expect(during).resolves.toMatchObject({ defaultPresetId: previous.default.preset_id });
    session.invalidate();
  });

  test.each(["invalidate", "expiry", "401"] as const)("%s retires catalog reads detached by commands", async cause => {
    const signals: AbortSignal[] = [];
    const fetchImpl = vi.fn<typeof fetch>(async (_input, init) => {
      if (init?.method === "DELETE") return jsonResponse({});
      if (init?.method === "PUT") return new Response("Unauthorized", { status: 401 });
      signals.push(init!.signal!);
      return new Promise<Response>(() => undefined); // A late transport cannot retain reader authority.
    });
    const session = await trustedSession(fetchImpl);
    const before = expect(session.commands.listSequentialCompositionPresets()).rejects.toMatchObject({ name: "AbortError" });
    await session.commands.clearDefaultCompositionPreset({ expectedPresetId: null, expectedPresetRevision: null });
    const after = expect(session.commands.listSequentialCompositionPresets()).rejects.toMatchObject({ name: "AbortError" });
    expect(signals).toHaveLength(2);
    if (cause === "expiry") await vi.advanceTimersByTimeAsync(5_000);
    else if (cause === "401") {
      await expect(session.commands.setDefaultCompositionPreset({
        presetId: "preset_" + "1".repeat(32), expectedRevision: "rev_" + "2".repeat(32),
      })).rejects.toMatchObject({ status: 401 });
    } else session.invalidate();
    await Promise.all([before, after]);
    expect(signals.every(signal => signal.aborted)).toBe(true);
    expect(session.isActive()).toBe(false);
    await expect(session.commands.listSequentialCompositionPresets()).rejects.toThrow("Command authority unavailable.");
    expect(signals).toHaveLength(2);
  });

  test("catalog sharing never crosses authority sessions", async () => {
    const responses: ReturnType<typeof deferred<Response>>[] = [];
    const fetchImpl = vi.fn<typeof fetch>(() => {
      const response = deferred<Response>();
      responses.push(response);
      return response.promise;
    });
    const first = await trustedSession(fetchImpl);
    const second = await trustedSession(fetchImpl);
    const firstRead = expect(first.commands.listSequentialCompositionPresets()).rejects.toMatchObject({ name: "AbortError" });
    const secondRead = second.commands.listSequentialCompositionPresets();
    expect(responses).toHaveLength(2);
    first.invalidate();
    await firstRead;
    expect(second.isActive()).toBe(true);
    responses[1]!.resolve(jsonResponse(sequentialPresetCatalogResponse()));
    await expect(secondRead).resolves.toHaveProperty("presets");
    second.invalidate();
  });

  test("a shared catalog cannot skip absolute expiry while the timer is delayed", async () => {
    const fetchImpl = vi.fn<typeof fetch>(() => new Promise<Response>(() => undefined));
    const session = await trustedSession(fetchImpl);
    const pending = expect(session.commands.listSequentialCompositionPresets()).rejects.toMatchObject({ name: "AbortError" });
    vi.setSystemTime(new Date("2026-08-02T10:00:06Z"));
    await expect(session.commands.listSequentialCompositionPresets()).rejects.toThrow("Command authority unavailable.");
    await pending;
    expect(fetchImpl).toHaveBeenCalledOnce();
  });

  test("exposes only the admitted typed command surface", async () => {
    const fetchImpl = vi.fn<typeof fetch>();
    const session = await trustedSession(fetchImpl);

    expect(Object.keys(session.commands).sort()).toEqual([
      "acknowledgeReportingGap",
      "acquireRegistryPlugin",
      "activatePlugin",
      "addPluginRegistry",
      "agentDebugger",
      "applyChatOnlyOnboarding",
      "applyOnboarding",
      "authorizeFunctionToolGrants",
      "authorizeRemoteCatalog",
      "bindAgenticView",
      "cancelMemoryRebuild",
      "cancelOAuth",
      "changeNotificationAttention",
      "changeNotificationAttentionBatch",
      "channelSetupCommand",
      "checkFunctionModel",
      "checkNativeToolCompatibility",
      "clearDefaultCompositionPreset",
      "clearDefaultEmbeddingTargetPreset",
      "clearDefaultSequentialCompositionPreset",
      "clearRemoteClientSelection",
      "configureDefaultConnectionCredential",
      "coreStorage",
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
      "getPluginSettings",
      "grantRelevanceAuthorization",
      "grantRelevanceEmbeddingAuthorization",
      "grantRelevanceMaintenanceAuthorization",
      "inspectAgentPolicy",
      "inspectDefaultConnectionCredential",
      "inspectDomainRecordAuthority",
      "inspectFeedback",
      "inspectFunctionToolAccessStatus",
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
      "listBackgroundWork",
      "listBrowserBindings",
      "listChannelSetup",
      "listCompositionPresets",
      "listConnections",
      "listDomainRecordAuthorities",
      "listDomainRecordTypes",
      "listEmbeddingTargetPresets",
      "listFilePreviews",
      "listFunctionToolCompositionOptions",
      "listFunctionToolLeafDependents",
      "listFunctionToolOptions",
      "listFunctionToolProfiles",
      "listNativeToolOptions",
      "listNotifications",
      "listPluginRegistries",
      "listPluginRegistryCatalog",
      "listPluginSettings",
      "listPluginViewToolResults",
      "listPluginViewTypes",
      "listRememberedToolConsents",
      "listRemoteClientOptions",
      "listRemoteSources",
      "listSequentialCompositionOptions",
      "listSequentialCompositionPresets",
      "loadRemoteCatalog",
      "managedContexts",
      "managedConversations",
      "managedQueue",
      "memoryRebuildStatus",
      "nativeStats",
      "onboardConnection",
      "openWorkspaceConversation",
      "pairBrowserProfile",
      "preflightSystemProviderProbe",
      "prepareOAuthSetup",
      "prepareProvider",
      "previewMemoryRebuild",
      "probePluginRegistry",
      "probeRegistryAcquisition",
      "profileReasoning",
      "queryDomainRecords",
      "queryMemoryItems",
      "queryPagedSpatialSemanticRecordNeighborhood",
      "querySpatialSemanticRecordNeighborhood",
      "readDomainRecord",
      "readFilePreview",
      "readOperationalFailureHistory",
      "readOperationalStatus",
      "readPluginPreview",
      "readPluginViewAsset",
      "readPluginViewToolResult",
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
      "reviewFunctionModel",
      "reviewRemoteCatalogAccess",
      "revokeBrowserBinding",
      "revokeFunctionToolGrant",
      "revokeRelevanceAuthorization",
      "revokeRelevanceMaintenanceAuthorization",
      "revokeRememberedToolConsent",
      "revokeRemoteCatalog",
      "routingProfiles",
      "runtimeSetup",
      "saveRemoteClientSelection",
      "scheduler",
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
      "trustRegistryAcquisition",
      "uninstallPlugin",
      "updateConnection",
      "updatePluginRegistry",
      "updateRemoteSource",
      "updateSetup",
      "windowsPowerShell",
      "workspaceDocumentLifetime",
    ]);

    expect(Object.keys(session.commands.coreStorage ?? {})).toEqual(["inspect"]);
    expect(Object.keys(session.commands.managedContexts ?? {})).toEqual(["list", "review", "start", "inspect", "complete", "cancel", "leave"]);
    expect(Object.keys(session.commands.nativeStats ?? {})).toEqual(["readTokenUsage"]);
    expect(Object.keys(session.commands.windowsPowerShell ?? {}).sort()).toEqual(["inspect", "reviewProfile", "save"]);
    expect(fetchImpl).not.toHaveBeenCalled();
    session.invalidate();
  });

  test("real update setup command group survives stable facade construction with scope metadata separate", async () => {
    const fetchImpl = vi.fn<typeof fetch>();
    const session = await trustedSession(fetchImpl);
    const authority = createStableShellAuthorityController(session);
    expect(authority.snapshot().preferenceScope).toBe("app_home:/tmp/brane-home");
    expect(Object.keys(authority.commands.updateSetup)).toEqual(["inspectUpdateSetup", "permissions"]);
    expect(Object.keys(authority.commands.updateSetup.permissions!)).toEqual(["review", "authorize"]);
    expect(session.commands.updateSetup).not.toHaveProperty("preferenceScope");
    expect(fetchImpl).not.toHaveBeenCalled();
    authority.dispose();
  });

  test("managed context inspection survives the stable facade and retains local authority in transport", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockImplementation(async () => new Response(
      JSON.stringify({ contexts: [] }), { headers: { "Content-Type": "application/json" } },
    ));
    const session = await trustedSession(fetchImpl);
    const authority = createStableShellAuthorityController(session);
    const operations = authority.commands.managedContexts!;
    expect(Object.keys(operations).sort()).toEqual(["cancel", "complete", "inspect", "leave", "list", "review", "start"]);
    await expect(operations.list()).resolves.toEqual([]);
    expect(fetchImpl).toHaveBeenCalledOnce();
    const [url, init] = fetchImpl.mock.calls[0]!;
    expect(String(url)).toContain("/api/v1/identity/contexts/query");
    expect(init?.method).toBe("POST");
    expect(init?.headers).toMatchObject({ Authorization: "Bearer opaque-authority-token" });
    expect(JSON.parse(String(init?.body))).toEqual({});
    authority.dispose();
    await expect(operations.list()).rejects.toThrow();
    expect(fetchImpl).toHaveBeenCalledOnce();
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

  test.each(["network", "gateway"] as const)("keeps an isolated %s failure local when Core status is reachable", async failure => {
    const fetchImpl = vi.fn<typeof fetch>(async input => {
      if (String(input).endsWith("/api/v1/status")) {
        return statusResponse(false);
      }
      if (failure === "network") throw new TypeError("One route is blocked");
      return new Response("One route is unavailable", { status: 502 });
    });
    const session = await trustedSession(fetchImpl);
    const invalidated = vi.fn();
    session.subscribeInvalidation(invalidated);

    await expect(session.commands.queryMemoryItems({ limit: 1 })).rejects.toMatchObject(
      failure === "network" ? { kind: "network" } : { kind: "http", status: 502 },
    );

    expect(session.isActive()).toBe(true);
    expect(invalidated).not.toHaveBeenCalled();
    expect(fetchImpl.mock.calls.map(([url]) => String(url))).toEqual([
      "/api/v1/memory/items/query", "/api/v1/status",
    ]);
    expect(fetchImpl.mock.calls[1]?.[1]?.headers).not.toHaveProperty("Authorization");
    session.invalidate();
  });

  test("coalesces concurrent failures into one probe without repeating the original operations", async () => {
    const status = deferred<Response>();
    const fetchImpl = vi.fn<typeof fetch>(async input => {
      if (String(input).endsWith("/api/v1/status")) return status.promise;
      throw new TypeError("Lost response");
    });
    const session = await trustedSession(fetchImpl);
    const failedReads = [1, 2, 3].map(limit =>
      session.commands.queryMemoryItems({ limit }).catch(error => error),
    );
    await vi.advanceTimersByTimeAsync(0);
    expect(fetchImpl.mock.calls.filter(([url]) => String(url).endsWith("/status"))).toHaveLength(1);
    status.resolve(statusResponse());
    for (const result of await Promise.all(failedReads)) expect(result).toMatchObject({ kind: "network" });
    expect(fetchImpl).toHaveBeenCalledTimes(4);
    expect(session.isActive()).toBe(true);
    session.invalidate();
  });

  test("preserves an uncertain mutation response without replay after a successful probe", async () => {
    const fetchImpl = vi.fn<typeof fetch>(async input => {
      if (String(input).endsWith("/api/v1/status")) return statusResponse();
      if (String(input).endsWith("/creation-receipt")) return jsonResponse({ session: null });
      throw new TypeError("Mutation acknowledgement lost");
    });
    const session = await trustedSession(fetchImpl);
    const options = { idempotencyKey: crypto.randomUUID() };
    const workspace = session.commands.sessionWorkspace;
    await expect(workspace.createAgentSession(options)).rejects.toMatchObject({ kind: "network" });
    await expect(workspace.readAgentSessionCreationReceipt(options)).resolves.toBeNull();
    expect(fetchImpl.mock.calls.map(([url]) => String(url))).toEqual([
      "/api/v1/agent-sessions", "/api/v1/status", "/api/v1/agent-sessions/creation-receipt",
    ]);
    expect(fetchImpl.mock.calls[0]?.[1]?.method).toBe("POST");
    const receipt = fetchImpl.mock.calls[2]![1]!;
    expect(receipt.method ?? "GET").toBe("GET");
    const headers = new Headers(receipt.headers);
    expect(headers.get("Idempotency-Key")).toBe(options.idempotencyKey);
    expect(headers.get("Authorization")).toBe("Bearer opaque-authority-token");
    expect(session.isActive()).toBe(true);
    session.invalidate();
    await expect(workspace.readAgentSessionCreationReceipt(options)).rejects.toThrow("Command authority unavailable");
    expect(fetchImpl).toHaveBeenCalledTimes(3);
  });

  test.each([
    [410, "conversation_creation_deleted", "conversation_creation_deleted"],
    [410, "unrelated_resource_deleted", undefined],
    [404, "conversation_creation_deleted", undefined],
  ] as const)("reads the deletion receipt code only for its exact status and detail (%s, %s)", async (status, detail, detailCode) => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ detail }), { status, headers: { "Content-Type": "application/json" } }),
    );
    const session = await trustedSession(fetchImpl);
    await expect(session.commands.sessionWorkspace.readAgentSessionCreationReceipt({ idempotencyKey: crypto.randomUUID() }))
      .rejects.toMatchObject({ kind: "http", status, detailCode });
    expect(fetchImpl).toHaveBeenCalledOnce();
    session.invalidate();
  });

  test.each(["headers", "body"] as const)("bounds a reachability probe stalled at response %s", async phase => {
    let probeSignal: AbortSignal | null | undefined;
    const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
      if (!String(input).endsWith("/api/v1/status")) throw new TypeError("Route failed");
      probeSignal = init?.signal;
      if (phase === "headers") return new Promise<Response>((_, reject) => {
        probeSignal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
      });
      return new Response(new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(new TextEncoder().encode('{"healthy":'));
          probeSignal?.addEventListener("abort", () => controller.error(new DOMException("Aborted", "AbortError")));
        },
      }), { headers: { "Content-Type": "application/json" } });
    });
    const session = await trustedSession(fetchImpl);
    const invalidated = vi.fn();
    session.subscribeInvalidation(invalidated);
    const failure = session.commands.queryMemoryItems({ limit: 1 }).catch(error => error);
    await vi.advanceTimersByTimeAsync(2_000);
    expect(await failure).toMatchObject({ kind: "network" });
    expect(probeSignal?.aborted).toBe(true);
    expect(session.isActive()).toBe(false);
    expect(invalidated).toHaveBeenCalledOnce();
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });

  test("retires rejected authority immediately without a reachability probe", async () => {
    const fetchImpl = vi.fn<typeof fetch>(async () => new Response("Unauthorized", { status: 401 }));
    const session = await trustedSession(fetchImpl);
    await expect(session.commands.queryMemoryItems({ limit: 1 })).rejects.toMatchObject({ status: 401 });
    expect(session.isActive()).toBe(false);
    expect(fetchImpl).toHaveBeenCalledOnce();
  });

  test("a managed human sign-in expiry preserves independent Personal Shell authority", async () => {
    const fetchImpl = vi.fn<typeof fetch>(async () => new Response(JSON.stringify({ detail: "managed_conversation.authentication_required" }), { status: 401, headers: { "content-type": "application/json" } }));
    const session = await trustedSession(fetchImpl);
    await expect(session.commands.managedConversations!.list("10000000-0000-0000-0000-000000000001")).rejects.toMatchObject({ code: "authentication_required" });
    expect(session.isActive()).toBe(true);
    await expect(session.commands.managedQueue!.query("10000000-0000-0000-0000-000000000001", "20000000-0000-0000-0000-000000000002")).rejects.toMatchObject({ code: "authentication_required" });
    expect(session.isActive()).toBe(true);
    fetchImpl.mockResolvedValue(new Response("Unauthorized", { status: 401 }));
    await expect(session.commands.managedConversations!.list("10000000-0000-0000-0000-000000000001")).rejects.toThrow();
    expect(session.isActive()).toBe(false);
  });

  test.each(["upload", "inspection", "download"] as const)("managed material %s expiry preserves Personal authority but an untyped 401 retires it", async action => {
    const context = "10000000-0000-0000-0000-000000000001", resource = "20000000-0000-0000-0000-000000000002";
    const fetchImpl = vi.fn<typeof fetch>(async () => new Response(JSON.stringify({detail:"managed_conversation.authentication_required"}), {status:401}));
    const session = await trustedSession(fetchImpl), operations = session.commands.managedConversations!;
    const invoke = () => action === "upload" ? operations.importArtifact(context, resource, new File(["a"],"synthetic.txt")) : action === "inspection" ? operations.inspectArtifactImport(context, resource) : operations.artifactContent(context, resource, resource);
    await expect(invoke()).rejects.toThrow();
    expect(session.isActive()).toBe(true);
    expect(fetchImpl.mock.calls[0]![1]).toMatchObject({method:"POST", headers:expect.objectContaining({Authorization:expect.stringMatching(/^Bearer /)})});
    fetchImpl.mockResolvedValueOnce(new Response("Unauthorized", {status:401}));
    await expect(invoke()).rejects.toThrow();
    expect(session.isActive()).toBe(false);
  });

  test("precise pre-send refusal preserves Personal authority only on the exact send route", async () => {
    const context = "10000000-0000-0000-0000-000000000001", conversation = "20000000-0000-0000-0000-000000000002";
    const fetchImpl = vi.fn<typeof fetch>(async () => new Response(JSON.stringify({ detail: "managed_conversation.authentication_required_before_send" }), { status: 401, headers: { "content-type": "application/json" } }));
    const session = await trustedSession(fetchImpl);
    await expect(session.commands.managedConversations!.send(context, conversation, {
      operation_id: "30000000-0000-0000-0000-000000000003", preset_id: "preset_" + "a".repeat(32), preset_revision: "rev_" + "b".repeat(32), text_blocks: ["Synthetic message"],
    })).rejects.toMatchObject({ code: "authentication_required_before_send" });
    expect(session.isActive()).toBe(true);
    await expect(session.commands.managedConversations!.list(context)).rejects.toThrow();
    expect(session.isActive()).toBe(false);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });

  test.each(["invalidation", "expiry", "401"] as const)("a late successful probe cannot revive authority after %s", async cause => {
    const status = deferred<Response>();
    let probeSignal: AbortSignal | null | undefined;
    let rejectAuthority = false;
    const fetchImpl = vi.fn<typeof fetch>(async (input, init) => {
      if (String(input).endsWith("/api/v1/status")) {
        probeSignal = init?.signal;
        return status.promise;
      }
      if (rejectAuthority) return new Response("Unauthorized", { status: 401 });
      throw new TypeError("Route failed");
    });
    const session = await trustedSession(fetchImpl);
    const invalidated = vi.fn();
    session.subscribeInvalidation(invalidated);
    const failure = session.commands.queryMemoryItems({ limit: 1 }).catch(error => error);
    await vi.advanceTimersByTimeAsync(0);
    if (cause === "expiry") vi.setSystemTime(new Date("2026-08-02T10:00:06Z"));
    else if (cause === "invalidation") session.invalidate();
    else {
      rejectAuthority = true;
      await expect(session.commands.queryMemoryItems({ limit: 2 })).rejects.toMatchObject({ status: 401 });
    }
    expect(session.isActive()).toBe(false);
    expect(probeSignal?.aborted).toBe(true);
    status.resolve(statusResponse());
    expect(await failure).toMatchObject({ kind: "network" });
    expect(session.isActive()).toBe(false);
    expect(invalidated).toHaveBeenCalledOnce();
  });

  test("an invalid status body cannot establish Core reachability", async () => {
    const fetchImpl = vi.fn<typeof fetch>(async input => {
      if (String(input).endsWith("/api/v1/status")) {
        return new Response(JSON.stringify({ healthy: true, checks: [], unexpected: true }));
      }
      throw new TypeError("Route failed");
    });
    const session = await trustedSession(fetchImpl);
    await expect(session.commands.queryMemoryItems({ limit: 1 })).rejects.toMatchObject({ kind: "network" });
    expect(session.isActive()).toBe(false);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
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
    const fetchImpl = vi.fn<typeof fetch>(async input => {
      const path = new URL(String(input), "http://localhost").pathname;
      if (path === "/api/v1/domain-record-types") return jsonResponse({ schema_version: 1, record_types: [{
        declaring_plugin_id: "ai.example.records", record_type_id: "example.record.v1",
        declaration_digest: `sha256:${"a".repeat(64)}`, stable_brane_type: "example.record",
        version_brane_type: "example.record.version", has_version_relation_type: "example.record.has_version",
        version_content_relation_type: "example.record.content", created_event_type: "example.record.created",
        replaced_event_type: "example.record.replaced", tombstoned_event_type: "example.record.tombstoned",
        record_schema_id: "example.record.schema.v1", record_schema: { type: "object", additionalProperties: false,
          properties: { label: { type: "string", maxLength: 160 } }, required: ["label"] },
        display: { label_field: "/label", summary_fields: [] }, semantic_fields: ["/label"], presentations: [],
      }] });
      if (path === "/api/v1/domain-record-authorities") return jsonResponse({ authorities: [{
        plugin_id: "ai.example.records", plugin_version: "1.0.0", manifest_digest: `sha256:${"a".repeat(64)}`,
        settings_revision: null, selected_mode_id: "local", record_type_ids: ["example.record.v1"],
        disclosure_codes: ["remote_canonical_ownership", "user_owned_remote_egress", "remote_record_mutation", "no_synchronization", "dataset_switch"],
        modes: [{ mode_id: "local", kind: "core_local", selected: true, ready: true, blocker_codes: [] }],
      }] });
      if (path !== "/api/v1/relevance-federations/query") throw new Error("Unexpected Spatial route.");
      return new Response(
        JSON.stringify({ detail: "Relevance-federation query permission is needed." }),
        {
          status: 403,
          headers: { "Content-Type": "application/json" },
        },
      );
    });
    const session = await trustedSession(fetchImpl);

    await expect(
      session.commands.queryPagedSpatialSemanticRecordNeighborhood({
        focusSessionId: "11111111-1111-4111-8111-111111111111",
        pageSize: 24,
      }),
    ).rejects.toMatchObject({ outcome: "permission_needed" });
    expect(fetchImpl).toHaveBeenCalledTimes(3);
    const [url] = fetchImpl.mock.calls[2] ?? [];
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

function statusResponse(healthy = true): Response {
  return new Response(JSON.stringify({ healthy, checks: [] }), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(complete => { resolve = complete; });
  return { promise, resolve };
}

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
