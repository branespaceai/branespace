import { createSignal, type ComponentProps } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import {
  RelevanceAuthorizationMutationError,
  type RelevanceAuthorizationInspection,
  type RelevanceAuthorizationFocus,
  type RelevanceMaintenanceAuthorizationInspection,
  type RelevanceAuthorizationOperations,
} from "../../contracts/relevance/relevanceAuthorizations";
import { SystemRelevancePermissionsPanel, type RelevanceRouteNavigationRequest } from "./SystemRelevancePermissionsPanel";

const SESSION_ID = "11111111-1111-4111-8111-111111111111";
const SOURCE_PLUGIN_ID = "ai.example.records";
const SCOPE_DIGEST = `sha256:${"a".repeat(64)}`;
const disposers: Array<() => void> = [];

describe("System relevance permissions panel", () => {
  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
    vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  });
  afterEach(() => {
    for (const dispose of disposers.splice(0)) dispose();
    document.body.replaceChildren();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  test("setup opens only the requested indexing source and returns without granting", async () => {
    const onRouteClose = vi.fn();
    const api = operations({ inspectRelevanceMaintenanceAuthorizations: vi.fn().mockResolvedValue(maintenanceInspection("permission_needed")) });
    const host = mount(api, undefined, true, { routeRequest: { id: "index", category: "maintenance", sourcePluginId: SOURCE_PLUGIN_ID }, onRouteClose });
    await waitFor(() => host.querySelector('[role="dialog"]')?.textContent?.includes("Authorize host-managed indexing"));
    expect(api.inspectRelevanceAuthorizations).not.toHaveBeenCalled();
    expect(api.grantRelevanceMaintenanceAuthorization).not.toHaveBeenCalled();
    button(host, "Back to setup").click();
    expect(onRouteClose).toHaveBeenCalledOnce();
    expect(host.querySelector('[role="dialog"]')).toBeNull();
  });

  test("setup uses its explicit conversation instead of the active conversation", async () => {
    const focus = { sessionId: "22222222-2222-4222-8222-222222222222" };
    const api = operations({ inspectRelevanceAuthorizations: vi.fn().mockResolvedValue(inspection("permission_needed", "query_content")) });
    const host = mount(api, undefined, true, { routeRequest: { id: "query", category: "query", sourcePluginId: SOURCE_PLUGIN_ID, focus } });
    await waitFor(() => host.querySelector('[role="dialog"]')?.textContent?.includes("Authorize exact route"));
    expect(api.inspectRelevanceAuthorizations).toHaveBeenCalledExactlyOnceWith({ focus, signal: expect.any(AbortSignal) });
    expect(api.grantRelevanceAuthorization).not.toHaveBeenCalled();
  });

  test("missing setup conversation never borrows the active conversation", async () => {
    const onRouteClose = vi.fn();
    const api = operations({});
    const host = mount(api, undefined, true, { routeRequest: { id: "query", category: "query", sourcePluginId: SOURCE_PLUGIN_ID }, onRouteClose });
    await waitFor(() => host.textContent?.includes("This conversation is unavailable"));
    expect(api.inspectRelevanceAuthorizations).not.toHaveBeenCalled();
    button(host, "Back to setup").click(); expect(onRouteClose).toHaveBeenCalledOnce();
  });

  test("missing setup source keeps a return action instead of selecting another source", async () => {
    const onRouteClose = vi.fn();
    const api = operations({ inspectRelevanceMaintenanceAuthorizations: vi.fn().mockResolvedValue(maintenanceInspection("permission_needed")) });
    const host = mount(api, undefined, false, { routeRequest: { id: "missing", category: "maintenance", sourcePluginId: "missing-source" }, onRouteClose });
    await waitFor(() => host.textContent?.includes("The selected module’s permission route could not be read"));
    expect(host.querySelector('[role="dialog"]')?.textContent).not.toContain("Authorize host-managed indexing");
    button(host, "Back to setup").click(); expect(onRouteClose).toHaveBeenCalledOnce();
  });

  test("changing setup requests fences a pending confirmation and rereads the route", async () => {
    const focus = { sessionId: SESSION_ID };
    const [request, setRequest] = createSignal<RelevanceRouteNavigationRequest>({ id: "first", category: "query", sourcePluginId: SOURCE_PLUGIN_ID, focus });
    const api = operations({ inspectRelevanceAuthorizations: vi.fn().mockResolvedValue(inspection("permission_needed", "query_content")) });
    const host = mount(api, undefined, true, { get routeRequest() { return request(); } });
    await waitFor(() => host.querySelector('[role="dialog"]')?.textContent?.includes("Authorize exact route"));
    button(host, "Authorize exact route").click();
    expect(host.textContent).toContain("Confirm authorization");
    setRequest({ ...request(), id: "second" });
    await waitFor(() => vi.mocked(api.inspectRelevanceAuthorizations).mock.calls.length === 2 && host.querySelector('[role="dialog"]')?.textContent?.includes("Authorize exact route"));
    expect(host.textContent).not.toContain("Confirm authorization");
    expect(api.grantRelevanceAuthorization).not.toHaveBeenCalled();
  });

  test("a setup module-settings detour does not finish the parent review", async () => {
    const onRouteClose = vi.fn(); const onOpenModuleSettings = vi.fn();
    const api = operations({ inspectRelevanceMaintenanceAuthorizations: vi.fn().mockResolvedValue({ routes: [{
      sourcePluginId: SOURCE_PLUGIN_ID, state: "unavailable", reasonCode: "relevance.maintenance.settings_release_stale",
      settingsReview: { pluginId: "example.vector", savedVersion: "1.0.0", currentVersion: "1.1.0" },
    }] }) });
    const host = mount(api, undefined, false, { routeRequest: { id: "index-settings", category: "maintenance", sourcePluginId: SOURCE_PLUGIN_ID }, onRouteClose, onOpenModuleSettings });
    await waitFor(() => host.querySelector('[role="dialog"]')?.textContent?.includes("Open module settings"));
    button(host, "Open module settings").click();
    expect(onOpenModuleSettings).toHaveBeenCalledExactlyOnceWith("example.vector");
    expect(onRouteClose).not.toHaveBeenCalled();
    expect(host.querySelector('[role="dialog"]')).toBeNull();
    expect(api.grantRelevanceMaintenanceAuthorization).not.toHaveBeenCalled();
  });

  test("an explicit category request overrides the retained tab and search", async () => {
    const [request, setRequest] = createSignal<{ id: number; category: "query" | "maintenance" }>();
    const api = operations({ inspectRelevanceAuthorizations: vi.fn().mockResolvedValue(inspection("authorized", "query_content")) });
    const host = mount(api, undefined, true, { get categoryRequest() { return request(); } });
    await waitFor(() => host.textContent?.includes("Authorized"));
    button(host, "Semantic indexing").click();
    const search = host.querySelector<HTMLInputElement>('input[aria-label="Search permissions"]')!;
    search.value = "old filter";
    search.dispatchEvent(new InputEvent("input", { bubbles: true }));
    setRequest({ id: 1, category: "query" });
    expect(button(host, "Conversation relevance").getAttribute("aria-selected")).toBe("true");
    expect(search.value).toBe("");
    button(host, "Semantic indexing").click();
    expect(button(host, "Semantic indexing").getAttribute("aria-selected")).toBe("true");
    setRequest({ id: 2, category: "query" });
    expect(button(host, "Conversation relevance").getAttribute("aria-selected")).toBe("true");
    expect(api.grantRelevanceAuthorization).not.toHaveBeenCalled();
  });

  test("stale indexing settings open the responsible module without granting permission", async () => {
    const onOpenModuleSettings = vi.fn();
    const api = operations({ inspectRelevanceMaintenanceAuthorizations: vi.fn().mockResolvedValue({ routes: [{
      sourcePluginId: SOURCE_PLUGIN_ID, state: "unavailable", reasonCode: "relevance.maintenance.settings_release_stale",
      settingsReview: { pluginId: "example.vector", savedVersion: "1.0.0", currentVersion: "1.1.0" },
    }] }) });
    const host = mount(api, undefined, false, { onOpenModuleSettings,
      moduleName: id => id === "example.vector" ? "Example Vector" : undefined });
    await waitFor(() => host.textContent?.includes("Settings review needed"));
    const tableBadge = host.querySelector<HTMLElement>("tbody .relevance-permission-state")!;
    expect(tableBadge.textContent).toBe("Settings review needed");
    expect(tableBadge.dataset.state).toBe("unavailable");
    expect(tableBadge.dataset.tone).toBe("warning");
    buttonByLabel(host, "Review permission").click();
    expect(host.querySelector('[role="dialog"] .relevance-permission-state')?.textContent).toBe("Settings review needed");
    expect(host.textContent).toContain("Example Vector has saved settings for version 1.0.0");
    expect(host.textContent).toContain("active plugin is version 1.1.0");
    expect(host.textContent).not.toContain("Check its plugin and data-location setup");
    expect(host.textContent).not.toContain("Authorize host-managed indexing");
    const action = button(host, "Open module settings");
    expect(action.dataset.variant).toBe("primary");
    action.click();
    expect(onOpenModuleSettings).toHaveBeenCalledExactlyOnceWith("example.vector");
    expect(api.grantRelevanceMaintenanceAuthorization).not.toHaveBeenCalled();
    expect(api.grantRelevanceEmbeddingAuthorization).not.toHaveBeenCalled();
  });

  test.each([false, true])("reviews and confirms embedding access separately from indexing (images: %s)", async (includesImages) => {
    const embeddingPermission = { includesImages, callerPluginId: "example.vector", providerId: "example.embedding", modelId: "example-model",
      dataEgressClass: "local_process", authorityScopeDigest: `sha256:${"b".repeat(64)}`, bindingDigest: `sha256:${"c".repeat(64)}` };
    const inspect = vi.fn().mockResolvedValueOnce({ routes: [{ sourcePluginId: SOURCE_PLUGIN_ID, state: "unavailable",
      reasonCode: "relevance.maintenance.embedding_permission_needed", embeddingPermission }] }).mockResolvedValue(maintenanceInspection("permission_needed"));
    const api = operations({ inspectRelevanceMaintenanceAuthorizations: inspect,
      grantRelevanceEmbeddingAuthorization: vi.fn().mockResolvedValue(maintenanceInspection("permission_needed")) });
    const host = mount(api, undefined, false);
    await waitFor(() => host.textContent?.includes("Model permission needed"));
    buttonByLabel(host, "Review permission").click();
    expect(host.textContent).toContain("example-model");
    expect(host.textContent).toContain("This device");
    expect(host.textContent).toContain(includesImages ? "Text and generated images" : "Embedding inputsText");
    expect(host.textContent).not.toContain("Authorize host-managed indexing");
    button(host, "Authorize embedding model").click();
    expect(api.grantRelevanceEmbeddingAuthorization).not.toHaveBeenCalled();
    expect(host.textContent).toContain("does not authorize source indexing");
    expect(host.textContent).toContain(includesImages ? "send text and generated image content" : "send text to this exact embedding model");
    button(host, "Confirm model access").click();
    await waitFor(() => vi.mocked(api.grantRelevanceEmbeddingAuthorization).mock.calls.length === 1);
    expect(api.grantRelevanceEmbeddingAuthorization).toHaveBeenCalledWith({ sourcePluginId: SOURCE_PLUGIN_ID,
      authorityScopeDigest: embeddingPermission.authorityScopeDigest, embeddingBindingDigest: embeddingPermission.bindingDigest,
      authorizeExactScope: true, signal: expect.any(AbortSignal) });
    await waitFor(() => host.textContent?.includes("Authorize host-managed indexing"));
    expect(api.grantRelevanceMaintenanceAuthorization).not.toHaveBeenCalled();
    expect(api.grantRelevanceAuthorization).not.toHaveBeenCalled();
  });

  test("discloses the exact route and requires an individual confirmation", async () => {
    const inspectRelevanceAuthorizations = vi
      .fn<RelevanceAuthorizationOperations["inspectRelevanceAuthorizations"]>()
      .mockResolvedValueOnce(inspection("permission_needed", "query_content"))
      .mockResolvedValueOnce(inspection("authorized", "query_content"));
    const grantRelevanceAuthorization = vi
      .fn<RelevanceAuthorizationOperations["grantRelevanceAuthorization"]>()
      .mockResolvedValue(inspection("authorized", "query_content"));
    const onAuthorizationChanged = vi.fn();
    const host = mount(
      operations({
        inspectRelevanceAuthorizations,
        grantRelevanceAuthorization,
      }),
      onAuthorizationChanged,
    );

    await waitFor(() => host.textContent?.includes("Permission needed"));
    buttonByLabel(host, "Review permission").click();
    expect(host.textContent).toContain("Conversation content for ranking");
    expect(host.textContent).toContain("example.remote_search");
    expect(host.textContent).toContain("Your remote service");
    expect(host.textContent).not.toContain("Authorize all");

    button(host, "Authorize exact route").click();
    expect(grantRelevanceAuthorization).not.toHaveBeenCalled();
    expect(host.textContent).toContain(SCOPE_DIGEST);
    expect(host.textContent).toContain("user_owned_remote");
    expect(host.textContent).toContain("Only this source and the scope shown above");
    button(host, "Confirm authorization").click();

    await waitFor(() => grantRelevanceAuthorization.mock.calls.length === 1);
    expect(grantRelevanceAuthorization).toHaveBeenCalledWith({
      focus: { sessionId: SESSION_ID },
      sourcePluginId: SOURCE_PLUGIN_ID,
      authorityScopeDigest: SCOPE_DIGEST,
      authorizeExactScope: true,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => inspectRelevanceAuthorizations.mock.calls.length === 2);
    expect(onAuthorizationChanged).toHaveBeenCalledTimes(1);
    await waitFor(() => host.textContent?.includes("Authorized"));
    expect(host.textContent).toContain(
      "The exact relevance route is authorized until revoked or its binding changes.",
    );
  });

  test("keeps an unknown mutation visible and never retries it", async () => {
    const inspectRelevanceAuthorizations = vi
      .fn<RelevanceAuthorizationOperations["inspectRelevanceAuthorizations"]>()
      .mockResolvedValue(inspection("authorized", "query_vector"));
    const revokeRelevanceAuthorization = vi
      .fn<RelevanceAuthorizationOperations["revokeRelevanceAuthorization"]>()
      .mockRejectedValue(
        new RelevanceAuthorizationMutationError(
          "outcome_unknown",
          "The relevance-authorization outcome is unknown. The command was not retried; refresh the current route before deciding again.",
        ),
      );
    const host = mount(
      operations({
        inspectRelevanceAuthorizations,
        revokeRelevanceAuthorization,
      }),
    );

    await waitFor(() => host.textContent?.includes("Authorized"));
    buttonByLabel(host, "Review permission").click();
    expect(host.textContent).toContain("A derived query vector for ranking");
    expect(host.textContent).toContain("not raw conversation content");
    button(host, "Revoke exact route").click();
    button(host, "Confirm revocation").click();

    await waitFor(() => revokeRelevanceAuthorization.mock.calls.length === 1);
    await waitFor(() =>
      host.textContent?.includes("outcome is unknown"),
    );
    expect(revokeRelevanceAuthorization).toHaveBeenCalledTimes(1);
    expect(inspectRelevanceAuthorizations).toHaveBeenCalledTimes(1);

    expect(button(host, "Revoke exact route").disabled).toBe(true);
    buttonByLabel(host, "Refresh permission details").click();
    await waitFor(() => inspectRelevanceAuthorizations.mock.calls.length === 2);
    expect(revokeRelevanceAuthorization).toHaveBeenCalledTimes(1);
  });

  test.each(["query", "maintenance"] as const)("a confirmed %s grant keeps a failed opposite-category read separate and recoverable", async (kind) => {
    const queryBefore = inspection("permission_needed", "query_content");
    const queryAfter = inspection("authorized", "query_content");
    const maintenanceBefore = maintenanceInspection("permission_needed");
    const maintenanceAfter = maintenanceInspection("authorized");
    const queryInspect = vi.fn().mockResolvedValueOnce(queryBefore).mockResolvedValue(queryAfter);
    const maintenanceInspect = vi.fn().mockResolvedValueOnce(maintenanceBefore).mockResolvedValue(maintenanceAfter);
    const failedInspect = kind === "query" ? maintenanceInspect : queryInspect;
    failedInspect.mockRejectedValueOnce(new Error("Projection temporarily unavailable"));
    const api = operations({
      inspectRelevanceAuthorizations: queryInspect,
      inspectRelevanceMaintenanceAuthorizations: maintenanceInspect,
      grantRelevanceAuthorization: vi.fn().mockResolvedValue(queryAfter),
      grantRelevanceMaintenanceAuthorization: vi.fn().mockResolvedValue(maintenanceAfter),
    });
    const host = mount(api);
    await waitFor(() => !buttonByLabel(host, "Refresh relevance permissions").disabled);
    if (kind === "maintenance") button(host, "Semantic indexing").click();
    buttonByLabel(host, "Review permission").click();
    button(host, kind === "query" ? "Authorize exact route" : "Authorize host-managed indexing").click();
    button(host, kind === "query" ? "Confirm authorization" : "Confirm indexing authority").click();
    await waitFor(() => failedInspect.mock.calls.length === 2 && !buttonByLabel(host, "Close permission details").disabled);
    const success = kind === "query" ? "The exact relevance route is authorized" : "Host-managed semantic indexing is authorized";
    expect(host.textContent).toContain(success);
    expect(host.textContent).not.toContain("Permission change needs attention");
    buttonByLabel(host, "Close permission details").click();
    expect(host.textContent).toContain(success);
    button(host, kind === "query" ? "Semantic indexing" : "Conversation relevance").click();
    expect(host.textContent).not.toContain(success);
    expect(host.textContent).toContain(kind === "query" ? "Semantic indexing unavailable" : "Conversation relevance unavailable");
    buttonByLabel(host, "Review permission").click();
    const authorizeLabel = kind === "query" ? "Authorize host-managed indexing" : "Authorize exact route";
    expect(button(host, authorizeLabel).disabled).toBe(true);
    expect(host.textContent).toContain("Previously loaded details");
    buttonByLabel(host, "Refresh permission details").click();
    await waitFor(() => failedInspect.mock.calls.length === 3 && !buttonByLabel(host, "Refresh permission details").disabled);
    expect(host.textContent).not.toContain("could not load");
    expect(button(host, kind === "query" ? "Revoke host-managed indexing" : "Revoke exact route").disabled).toBe(false);
    expect(api.grantRelevanceAuthorization).toHaveBeenCalledTimes(kind === "query" ? 1 : 0);
    expect(api.grantRelevanceMaintenanceAuthorization).toHaveBeenCalledTimes(kind === "maintenance" ? 1 : 0);
  });

  test("a failed refresh of the granted category preserves confirmation and blocks stale actions", async () => {
    const inspect = vi.fn().mockResolvedValueOnce(inspection("permission_needed", "query_content"))
      .mockRejectedValueOnce(new Error("Projection temporarily unavailable"))
      .mockResolvedValue(inspection("authorized", "query_content"));
    const grant = vi.fn().mockResolvedValue(inspection("authorized", "query_content"));
    const host = mount(operations({ inspectRelevanceAuthorizations: inspect, grantRelevanceAuthorization: grant }));
    await waitFor(() => !buttonByLabel(host, "Refresh relevance permissions").disabled);
    buttonByLabel(host, "Review permission").click();
    button(host, "Authorize exact route").click();
    button(host, "Confirm authorization").click();
    await waitFor(() => inspect.mock.calls.length === 2 && !buttonByLabel(host, "Close permission details").disabled);
    expect(host.textContent).toContain("The exact relevance route is authorized");
    expect(host.textContent).toContain("Permission details could not be refreshed");
    expect(host.textContent).not.toContain("Permission change needs attention");
    expect(button(host, "Revoke exact route").disabled).toBe(true);
    buttonByLabel(host, "Refresh permission details").click();
    await waitFor(() => !button(host, "Revoke exact route").disabled);
    expect(host.textContent).not.toContain("could not load");
    expect(grant).toHaveBeenCalledTimes(1);
  });

  test("inspects host-managed indexing without an active conversation", async () => {
    const inspectRelevanceAuthorizations = vi
      .fn<RelevanceAuthorizationOperations["inspectRelevanceAuthorizations"]>();
    const inspectRelevanceMaintenanceAuthorizations = vi
      .fn<
        RelevanceAuthorizationOperations["inspectRelevanceMaintenanceAuthorizations"]
      >()
      .mockResolvedValue(maintenanceInspection("permission_needed"));
    const host = mount(
      operations({
        inspectRelevanceAuthorizations,
        inspectRelevanceMaintenanceAuthorizations,
      }),
      undefined,
      false,
    );

    await waitFor(
      () => inspectRelevanceMaintenanceAuthorizations.mock.calls.length === 1,
    );
    expect(button(host, "Semantic indexing").getAttribute("aria-selected")).toBe("true");
    buttonByLabel(host, "Review permission").click();
    expect(host.textContent).toContain("Authorize host-managed indexing");
    expect(host.textContent).toContain("External provider");
    expect(inspectRelevanceAuthorizations).not.toHaveBeenCalled();
    expect(buttonByLabel(host, "Refresh relevance permissions").disabled).toBe(
      false,
    );
  });

  test("keeps host-managed indexing usable when conversation inspection fails", async () => {
    const inspectRelevanceAuthorizations = vi
      .fn<RelevanceAuthorizationOperations["inspectRelevanceAuthorizations"]>()
      .mockRejectedValue(new Error("query inspection unavailable"));
    const inspectRelevanceMaintenanceAuthorizations = vi
      .fn<
        RelevanceAuthorizationOperations["inspectRelevanceMaintenanceAuthorizations"]
      >()
      .mockResolvedValue(maintenanceInspection("permission_needed"));
    const host = mount(
      operations({
        inspectRelevanceAuthorizations,
        inspectRelevanceMaintenanceAuthorizations,
      }),
    );

    await waitFor(() => host.textContent?.includes("Conversation relevance unavailable"));
    button(host, "Semantic indexing").click();
    buttonByLabel(host, "Review permission").click();
    expect(host.textContent).toContain("Authorize host-managed indexing");
    expect(inspectRelevanceMaintenanceAuthorizations).toHaveBeenCalledTimes(1);
  });

  test("filters compact rows without exposing technical scope until review", async () => {
    const first = inspection("permission_needed", "query_content").routes[0]!;
    const second = { ...first, sourcePluginId: "ai.example.calendar", destinationId: "calendar.search" };
    const host = mount(operations({ inspectRelevanceAuthorizations: vi.fn().mockResolvedValue({ routes: [first, second] }) }),
      undefined, true, { moduleName: id => id === SOURCE_PLUGIN_ID ? "Example Records" : "Calendar" });
    await waitFor(() => host.textContent?.includes("Calendar"));
    expect(host.textContent).not.toContain(SCOPE_DIGEST);
    expect(host.textContent).not.toContain(SOURCE_PLUGIN_ID);
    const search = host.querySelector<HTMLInputElement>('input[aria-label="Search permissions"]')!;
    search.value = "calendar.search";
    search.dispatchEvent(new InputEvent("input", { bubbles: true }));
    expect(host.querySelectorAll("tbody tr")).toHaveLength(1);
    expect(host.textContent).toContain("Permission routes: 1 of 2");
    buttonByLabel(host, "Review permission").click();
    expect(host.querySelector('[role="dialog"]')?.textContent).toContain("Calendar permission");
    const disclosure = button(host, "Exact scope and technical details");
    expect(disclosure.getAttribute("aria-expanded")).toBe("false");
    disclosure.click();
    expect(host.textContent).toContain(SCOPE_DIGEST);
    buttonByLabel(host, "Close permission details").click();
    search.value = "no matching source";
    search.dispatchEvent(new InputEvent("input", { bubbles: true }));
    expect(host.textContent).toContain("No permission routes match your search.");
    button(host, "Semantic indexing").click();
    expect(search.value).toBe("");
    expect(host.textContent).toContain("No local source currently offers semantic indexing.");
  });

  test.each([
    ["local_process", "The declared ranking destination runs on this device."],
    ["external_provider", "This data leaves this device for the declared recipient."],
    ["custom_boundary", "Review the declared data-sharing class above"],
  ])("describes %s disclosure without inventing an egress guarantee", async (dataEgressClass, description) => {
    const route = { ...inspection("permission_needed", "query_content").routes[0]!, dataEgressClass };
    const api = operations({ inspectRelevanceAuthorizations: vi.fn().mockResolvedValue({ routes: [route] }) });
    const host = mount(api);
    await waitFor(() => host.textContent?.includes("Permission needed"));
    buttonByLabel(host, "Review permission").click();
    expect(host.textContent).toContain(description);
    button(host, "Authorize exact route").click();
    button(host, "Cancel").click();
    expect(api.grantRelevanceAuthorization).not.toHaveBeenCalled();
    expect(host.textContent).not.toContain("Confirm this exact permission");
  });

  test("confirms indexing independently, with its exact recipient and quiet revocation", async () => {
    const inspect = vi.fn<RelevanceAuthorizationOperations["inspectRelevanceMaintenanceAuthorizations"]>()
      .mockResolvedValueOnce(maintenanceInspection("permission_needed"))
      .mockResolvedValueOnce(maintenanceInspection("authorized"))
      .mockResolvedValue(maintenanceInspection("permission_needed"));
    const api = operations({
      inspectRelevanceMaintenanceAuthorizations: inspect,
      grantRelevanceMaintenanceAuthorization: vi.fn().mockResolvedValue(maintenanceInspection("authorized")),
      revokeRelevanceMaintenanceAuthorization: vi.fn().mockResolvedValue(maintenanceInspection("permission_needed")),
    });
    const host = mount(api, undefined, false);
    await waitFor(() => host.textContent?.includes("Permission needed"));
    buttonByLabel(host, "Review permission").click();
    expect(host.textContent).toContain("ai.branespace.models.openai");
    expect(host.textContent).toContain("Index storage and embedding requests have separate destinations");
    button(host, "Authorize host-managed indexing").click();
    expect(host.textContent).toContain(`sha256:${"b".repeat(64)}`);
    expect(host.textContent).toContain(`sha256:${"c".repeat(64)}`);
    expect(api.grantRelevanceMaintenanceAuthorization).not.toHaveBeenCalled();
    button(host, "Confirm indexing authority").click();
    await waitFor(() => inspect.mock.calls.length === 2 && !buttonByLabel(host, "Close permission details").disabled);
    expect(api.grantRelevanceMaintenanceAuthorization).toHaveBeenCalledWith({
      sourcePluginId: SOURCE_PLUGIN_ID, authorityScopeDigest: SCOPE_DIGEST,
      authorizeExactScope: true, signal: expect.any(AbortSignal),
    });
    const revoke = button(host, "Revoke host-managed indexing");
    expect(revoke.classList.contains("relevance-permission-action--danger")).toBe(true);
    expect(revoke.getAttribute("data-variant")).toBe("quiet");
    revoke.click();
    button(host, "Confirm indexing revocation").click();
    await waitFor(() => inspect.mock.calls.length === 3);
    expect(api.revokeRelevanceMaintenanceAuthorization).toHaveBeenCalledWith({
      sourcePluginId: SOURCE_PLUGIN_ID, authorityScopeDigest: SCOPE_DIGEST,
      revokeExactScope: true, signal: expect.any(AbortSignal),
    });
    expect(api.grantRelevanceAuthorization).not.toHaveBeenCalled();
    expect(api.revokeRelevanceAuthorization).not.toHaveBeenCalled();
  });

  test("shows progress in the confirmation button and blocks duplicate actions", async () => {
    const mutation = deferred<RelevanceAuthorizationInspection>();
    const api = operations({
      inspectRelevanceAuthorizations: vi.fn().mockResolvedValue(inspection("permission_needed", "query_content")),
      grantRelevanceAuthorization: vi.fn().mockReturnValue(mutation.promise),
    });
    const host = mount(api);
    await waitFor(() => host.textContent?.includes("Permission needed"));
    buttonByLabel(host, "Review permission").click();
    button(host, "Authorize exact route").click();
    const confirm = button(host, "Confirm authorization");
    confirm.click(); confirm.click();
    expect(confirm.getAttribute("aria-busy")).toBe("true");
    expect(confirm.disabled).toBe(true);
    expect(confirm.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(false);
    expect(buttonByLabel(host, "Close permission details").disabled).toBe(true);
    expect(buttonByLabel(host, "Refresh permission details").disabled).toBe(true);
    expect(button(host, "Cancel").disabled).toBe(true);
    expect(api.grantRelevanceAuthorization).toHaveBeenCalledTimes(1);
    mutation.resolve(inspection("authorized", "query_content"));
    await waitFor(() => !buttonByLabel(host, "Close permission details").disabled);
  });

  test("requires a fresh review when refresh replaces the exact scope", async () => {
    const changedScope = `sha256:${"d".repeat(64)}`;
    const changed = { routes: [{ ...inspection("permission_needed", "query_content").routes[0]!, authorityScopeDigest: changedScope }] };
    const api = operations({
      inspectRelevanceAuthorizations: vi.fn()
        .mockResolvedValueOnce(inspection("permission_needed", "query_content"))
        .mockResolvedValue(changed),
      grantRelevanceAuthorization: vi.fn().mockResolvedValue(changed),
    });
    const host = mount(api);
    await waitFor(() => host.textContent?.includes("Permission needed"));
    buttonByLabel(host, "Review permission").click();
    button(host, "Authorize exact route").click();
    buttonByLabel(host, "Refresh permission details").click();
    await waitFor(() => host.textContent?.includes(changedScope));
    expect(host.textContent).not.toContain("Confirm authorization");
    expect(api.grantRelevanceAuthorization).not.toHaveBeenCalled();
    button(host, "Authorize exact route").click();
    button(host, "Confirm authorization").click();
    await waitFor(() => vi.mocked(api.grantRelevanceAuthorization).mock.calls.length === 1);
    expect(vi.mocked(api.grantRelevanceAuthorization).mock.calls[0]?.[0].authorityScopeDigest).toBe(changedScope);
  });

  test.each(["query", "maintenance"] as const)("a failed %s details refresh keeps the dialog open and disables stale permission actions until recovery", async (kind) => {
    const projection = kind === "query" ? inspection("permission_needed", "query_content") : maintenanceInspection("permission_needed");
    const inspect = vi.fn().mockResolvedValueOnce(projection)
      .mockRejectedValueOnce(new Error("Temporary unavailable read"))
      .mockResolvedValue(projection);
    const api = operations(kind === "query" ? { inspectRelevanceAuthorizations: inspect } : { inspectRelevanceMaintenanceAuthorizations: inspect });
    const host = mount(api, undefined, kind === "query");
    const authorize = kind === "query" ? "Authorize exact route" : "Authorize host-managed indexing";
    await waitFor(() => host.textContent?.includes("Permission needed"));
    buttonByLabel(host, "Review permission").click();
    button(host, authorize).click();
    buttonByLabel(host, "Refresh permission details").click();
    await waitFor(() => inspect.mock.calls.length === 2);
    await waitFor(() => host.textContent?.includes("could not load"));
    const dialog = host.querySelector('[role="dialog"]');
    expect(dialog).not.toBeNull();
    expect(dialog?.textContent).toContain("Previously loaded details");
    expect(button(host, authorize).disabled).toBe(true);
    expect(host.textContent).not.toContain("Confirm authorization");
    expect(api.grantRelevanceAuthorization).not.toHaveBeenCalled();
    expect(api.grantRelevanceMaintenanceAuthorization).not.toHaveBeenCalled();
    buttonByLabel(host, "Refresh permission details").click();
    await waitFor(() => !button(host, authorize).disabled);
    expect(dialog?.textContent).not.toContain("Previously loaded details");
    expect(api.grantRelevanceAuthorization).not.toHaveBeenCalled();
  });

  test("invalidates a pending review when browser authority is lost", async () => {
    const [available, setAvailable] = createSignal(true);
    const api = operations({ inspectRelevanceAuthorizations: vi.fn().mockResolvedValue(inspection("permission_needed", "query_content")) });
    const host = mount(api, undefined, true, { get authorityAvailable() { return available(); } });
    await waitFor(() => host.textContent?.includes("Permission needed"));
    buttonByLabel(host, "Review permission").click();
    button(host, "Authorize exact route").click();
    const staleConfirm = button(host, "Confirm authorization");
    setAvailable(false);
    expect(host.querySelector('[role="dialog"]')).toBeNull();
    expect(host.textContent).toContain("Browser access unavailable");
    staleConfirm.click();
    expect(api.grantRelevanceAuthorization).not.toHaveBeenCalled();
    expect(buttonByLabel(host, "Refresh relevance permissions").disabled).toBe(true);
  });

  test.each(["query", "maintenance"] as const)("equivalent polled focus keeps %s actions enabled and preserves exact-scope review", async (kind) => {
    const [focus, setFocus] = createSignal<RelevanceAuthorizationFocus>({ sessionId: SESSION_ID });
    const api = operations({
      inspectRelevanceAuthorizations: vi.fn().mockResolvedValue(inspection("permission_needed", "query_content")),
      inspectRelevanceMaintenanceAuthorizations: vi.fn().mockResolvedValue(maintenanceInspection("permission_needed")),
    });
    const host = mount(api, undefined, true, { get focus() { return focus(); } });
    await waitFor(() => !buttonByLabel(host, "Refresh relevance permissions").disabled);
    if (kind === "maintenance") button(host, "Semantic indexing").click();
    buttonByLabel(host, "Review permission").click();
    const authorizeLabel = kind === "query" ? "Authorize exact route" : "Authorize host-managed indexing";
    const authorize = button(host, authorizeLabel);
    for (let tick = 0; tick < 4; tick += 1) {
      setFocus({ sessionId: SESSION_ID });
      expect(button(host, authorizeLabel)).toBe(authorize);
      expect(authorize.disabled).toBe(false);
      await Promise.resolve();
    }
    authorize.click();
    const confirmLabel = kind === "query" ? "Confirm authorization" : "Confirm indexing authority";
    const confirm = button(host, confirmLabel);
    setFocus({ sessionId: SESSION_ID });
    expect(button(host, confirmLabel)).toBe(confirm);
    expect(confirm.disabled).toBe(false);
    expect(api.inspectRelevanceAuthorizations).toHaveBeenCalledTimes(1);
    expect(api.inspectRelevanceMaintenanceAuthorizations).toHaveBeenCalledTimes(1);
    expect(api.grantRelevanceAuthorization).not.toHaveBeenCalled();
    expect(api.grantRelevanceMaintenanceAuthorization).not.toHaveBeenCalled();
  });

  test("equivalent focus does not abort a pending read, but a different turn invalidates it", async () => {
    const [focus, setFocus] = createSignal<RelevanceAuthorizationFocus>({ sessionId: SESSION_ID });
    const read = deferred<RelevanceAuthorizationInspection>();
    const inspect = vi.fn().mockReturnValueOnce(read.promise).mockResolvedValue({ routes: [] });
    const api = operations({ inspectRelevanceAuthorizations: inspect });
    const host = mount(api, undefined, true, { get focus() { return focus(); } });
    const initialSignal = inspect.mock.calls[0]![0].signal as AbortSignal;
    setFocus({ sessionId: SESSION_ID });
    expect(initialSignal.aborted).toBe(false);
    expect(inspect).toHaveBeenCalledTimes(1);
    const nextFocus = { sessionId: SESSION_ID, turnId: "22222222-2222-4222-8222-222222222222" };
    setFocus(nextFocus);
    expect(initialSignal.aborted).toBe(true);
    expect(inspect.mock.calls[1]![0].focus).toEqual(nextFocus);
    read.resolve(inspection("permission_needed", "query_content"));
    await waitFor(() => host.textContent?.includes("No activated source"));
    expect(host.textContent).not.toContain("Permission needed");
  });

  test("closes stale details when the conversation changes and ignores the old result", async () => {
    const nextSession = "22222222-2222-4222-8222-222222222222";
    const [sessionId, setSessionId] = createSignal(SESSION_ID);
    const mutation = deferred<RelevanceAuthorizationInspection>();
    const inspect = vi.fn().mockResolvedValueOnce(inspection("permission_needed", "query_content")).mockResolvedValue({ routes: [] });
    const api = operations({ inspectRelevanceAuthorizations: inspect, grantRelevanceAuthorization: vi.fn().mockReturnValue(mutation.promise) });
    const onChanged = vi.fn();
    const host = mount(api, onChanged, true, { get focus() { return { sessionId: sessionId() }; } });
    await waitFor(() => host.textContent?.includes("Permission needed"));
    buttonByLabel(host, "Review permission").click();
    button(host, "Authorize exact route").click();
    button(host, "Confirm authorization").click();
    setSessionId(nextSession);
    const submitted = vi.mocked(api.grantRelevanceAuthorization).mock.calls[0]![0];
    expect(submitted.signal?.aborted).toBe(true);
    mutation.resolve(inspection("authorized", "query_content"));
    await waitFor(() => host.textContent?.includes("No activated source"));
    expect(host.querySelector('[role="dialog"]')).toBeNull();
    expect(host.textContent).not.toContain("The exact relevance route is authorized");
    expect(onChanged).not.toHaveBeenCalled();
    expect(inspect.mock.calls[1]?.[0].focus.sessionId).toBe(nextSession);
  });

  test("names an unavailable route's cause and opens the chosen recovery section", async () => {
    const api = operations({ inspectRelevanceAuthorizations: vi.fn().mockResolvedValue({ routes: [{
      sourcePluginId: SOURCE_PLUGIN_ID, state: "unavailable", reasonCode: "relevance.provider_unavailable",
    }] }) });
    const onOpenDataAuthority = vi.fn();
    const onOpenPlugins = vi.fn();
    const host = mount(api, undefined, true, { onOpenDataAuthority, onOpenPlugins });
    await waitFor(() => host.textContent?.includes("Unavailable"));
    buttonByLabel(host, "Review permission").click();
    expect(host.querySelector('.ui-alert--warning')?.textContent).toContain("relevance.provider_unavailable");
    expect(host.textContent).not.toContain("Authorize exact route");
    button(host, "Data locations").click();
    expect(onOpenDataAuthority).toHaveBeenCalledTimes(1);
    expect(host.querySelector('[role="dialog"]')).toBeNull();
    buttonByLabel(host, "Review permission").click();
    button(host, "Plugins Manager").click();
    expect(onOpenPlugins).toHaveBeenCalledTimes(1);
    expect(api.grantRelevanceAuthorization).not.toHaveBeenCalled();
  });
});

function mount(
  operationsValue: RelevanceAuthorizationOperations,
  onAuthorizationChanged?: () => void,
  withFocus = true,
  overrides: Partial<ComponentProps<typeof SystemRelevancePermissionsPanel>> = {},
): HTMLElement {
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(
    render(
      () => (
        <SystemRelevancePermissionsPanel
          active
          authorityAvailable
          operations={operationsValue}
          focus={withFocus ? { sessionId: SESSION_ID } : undefined}
          moduleName={() => "Example Records"}
          onAuthorizationChanged={onAuthorizationChanged}
          {...overrides}
        />
      ),
      host,
    ),
  );
  return document.body;
}

function operations(
  overrides: Partial<RelevanceAuthorizationOperations>,
): RelevanceAuthorizationOperations {
  return {
    inspectRelevanceAuthorizations: vi.fn().mockResolvedValue({ routes: [] }),
    grantRelevanceAuthorization: vi.fn(),
    revokeRelevanceAuthorization: vi.fn(),
    inspectRelevanceMaintenanceAuthorizations: vi
      .fn()
      .mockResolvedValue({ routes: [] }),
    grantRelevanceMaintenanceAuthorization: vi.fn(),
    grantRelevanceEmbeddingAuthorization: vi.fn(),
    revokeRelevanceMaintenanceAuthorization: vi.fn(),
    ...overrides,
  };
}

function inspection(
  state: "permission_needed" | "authorized",
  disclosureClass: "query_content" | "query_vector",
): RelevanceAuthorizationInspection {
  return {
    routes: [
      {
        sourcePluginId: SOURCE_PLUGIN_ID,
        authorityId: `${SOURCE_PLUGIN_ID}/remote`,
        authorityModeId: "remote",
        routeKind: "authority_local_provider",
        state,
        authorityScopeDigest: SCOPE_DIGEST,
        disclosureClass,
        destinationId: "example.remote_search",
        dataEgressClass: "user_owned_remote",
      },
    ],
  };
}

function maintenanceInspection(
  state: "permission_needed" | "authorized",
): RelevanceMaintenanceAuthorizationInspection {
  return {
    routes: [
      {
        sourcePluginId: SOURCE_PLUGIN_ID,
        state,
        authorityId: `${SOURCE_PLUGIN_ID}/core_local`,
        authorityModeId: "core_local",
        authorityScopeDigest: SCOPE_DIGEST,
        destinationId: "ai.branespace.relevance.local_vector.query",
        dataEgressClass: "local_process",
        embeddingRecipientId: "ai.branespace.models.openai",
        embeddingDataEgressClass: "external_provider",
        embeddingTargetDigest: `sha256:${"b".repeat(64)}`,
        embeddingBindingDigest: `sha256:${"c".repeat(64)}`,
      },
    ],
  };
}

function button(root: ParentNode, label: string): HTMLButtonElement {
  const match = Array.from(root.querySelectorAll("button")).find(
    (candidate) => candidate.textContent?.trim() === label,
  );
  if (!(match instanceof HTMLButtonElement)) {
    throw new Error(`Missing button: ${label}`);
  }
  return match;
}

function buttonByLabel(root: ParentNode, label: string): HTMLButtonElement {
  const match = root.querySelector(`[aria-label="${label}"]`);
  if (!(match instanceof HTMLButtonElement)) {
    throw new Error(`Missing labelled button: ${label}`);
  }
  return match;
}

async function waitFor(predicate: () => boolean | undefined): Promise<void> {
  for (let index = 0; index < 80; index += 1) {
    if (predicate()) return;
    await new Promise<void>((resolve) => window.setTimeout(resolve, 0));
  }
  throw new Error("Condition was not reached.");
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}
