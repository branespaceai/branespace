import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import { afterEach, describe, expect, test, vi } from "vitest";
import { UpdatePermissionAuthorizationError, type UpdatePermissionEntry, type UpdatePermissionOperations,
  type UpdatePermissionReview, type UpdateSetupItem } from "../../../contracts/plugins/updateSetup";
import { createUpdateSetupController, type UpdateSetupController } from "./controller";
import { FinishUpdateSetup } from "./FinishUpdateSetup";
import { CHOICES, DIGEST, OPTIONS, TOOL_OPTIONS, fixtureProfile } from "../../../../test-support/functionTools";
import type { ProfileRenewalServices } from "./profileRenewal";
import type { FunctionToolProfileOperations } from "../../../contracts/functionTools/functionTools";
import type { NativeToolOption } from "../../../contracts/onboarding/onboarding";
import type { RemoteCatalogAccess, RemoteCatalogOperation } from "../../../contracts/connections/remoteTools";
import type { SettingsRenewalServices } from "./settingsRenewal";
import type { ConnectionRenewalServices } from "./connectionRenewal";

const disposers: (() => void)[] = [];
const tick = () => new Promise(resolve => setTimeout(resolve, 0));
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); localStorage.clear(); vi.useRealTimers(); });
function entry(id: string, state: UpdatePermissionEntry["state"] = "eligible", revoked = false): UpdatePermissionEntry {
  return { ownerKey: `basic_profile:${id}`, ownerKind: "basic_profile", displayName: id, state, reasonCode: null,
    target: { kind: "basic_profile", pluginId: null, profileId: id, profileRevision: "r1", family: "agent.run.composition_preset.model_only.v1",
      connectionId: null, connectionTypeId: null, sourcePluginId: null, focusSessionId: null, focusTurnId: null },
    requirements: [{ key: `model:${id}`, label: "Model and conversation access", capabilityName: "model.inference", callerPluginId: "caller",
      recipient: "Example provider · exact-model", dataEgressClass: "external", authorityScopeDigest: "digest", riskClass: "critical", effectClass: "unclassified_external",
      disclosures: ["Keep private summaries in the conversation database. Separate model calls may incur usage charges."],
      grantStatus: state === "ready" ? "active" : revoked ? "revoked" : "missing" }] };
}
function mount(entries: readonly UpdatePermissionEntry[], authorize = vi.fn<UpdatePermissionOperations["authorize"]>(async options => ({ ownerKey: options.ownerKey, state: "authorized" })), services?: ProfileRenewalServices, settings?: SettingsRenewalServices, connections?: ConnectionRenewalServices) {
  const review = vi.fn<UpdatePermissionOperations["review"]>(async () => ({ reviewId: "review", expiresInSeconds: 300, entries }));
  const items: UpdateSetupItem[] = entries.map(row => ({ ownerKind: row.ownerKind, ownerId: row.target.profileId ?? row.target.connectionId ?? row.target.sourcePluginId!,
    displayName: row.displayName, state: row.state === "ready" ? "ready" : row.state === "needs_attention" ? "connection_review" : "permissions",
    dependencyPluginIds: ["updated"], reasonCodes: [], target: row.target }));
  const inspectUpdateSetup = vi.fn(async () => ({ complete: false, checkedOwnerCount: items.length, items }));
  const operations = { inspectUpdateSetup, permissions: { review, authorize } };
  const [enabled, setEnabled] = createSignal(true), onOpen = vi.fn(async () => undefined);
  const onProfilesChanged = vi.fn();
  let controller!: UpdateSetupController;
  const host = document.createElement("div"); document.body.append(host);
  disposers.push(render(() => {
    controller = createUpdateSetupController({ operations: () => operations, controls: () => undefined,
      enabled, renewalServices: () => services, settingsServices: () => settings, connectionServices: () => connections, focus: () => undefined, onOpen, onProfilesChanged });
    return <FinishUpdateSetup controller={controller} />;
  }, host));
  controller.open(["updated"]);
  return { controller, inspectUpdateSetup, review, authorize, setEnabled, onOpen, onProfilesChanged };
}
function button(label: string) {
  const result = [...document.querySelectorAll<HTMLButtonElement>("button")].find(node => node.textContent?.trim() === label);
  expect(result, label).toBeTruthy(); return result!;
}
function deferred<T>() { let resolve!: (value: T) => void; const promise = new Promise<T>(done => { resolve = done; }); return { promise, resolve }; }
async function openReview() { await vi.waitFor(() => expect(document.querySelector('table[aria-label="Reviewed permissions"]')).toBeTruthy()); }

function savedProfileReview(remote?: ProfileRenewalServices["remote"], includeRouter = false) {
  const option = { ...TOOL_OPTIONS[remote ? 1 : 0]!, toolScopeDigest: DIGEST };
  const saved = fixtureProfile({ webSearchProviderId: "search", webSearchProviderPluginId: "search.plugin", webSearchModelId: "saved-search",
    functionToolBindings: [{ ...option, ordinal: 1, reviewDigest: "previous-model-release" }] });
  const profile = { ...entry(saved.displayName, "needs_attention"), ownerKind: "agent_profile" as const, ownerKey: "profile:affected",
    target: { ...entry("x").target, kind: "agent_profile" as const, family: saved.family, profileRevision: saved.revision, profileId: saved.presetId },
    reasonCode: remote ? "profile_catalog_expired" : "profile_binding_changed", requirements: [] };
  const newOptions = { ...OPTIONS, presetId: saved.presetId, presetRevision: saved.revision, modelScopeDigest: DIGEST, options: [option] };
  const profiles = {
    inspectFunctionToolProfile: vi.fn().mockResolvedValue(saved),
    listFunctionToolCompositionOptions: vi.fn().mockResolvedValue(CHOICES),
    listFunctionToolOptions: vi.fn<FunctionToolProfileOperations["listFunctionToolOptions"]>().mockResolvedValue(newOptions),
    listFunctionToolLeafDependents: vi.fn(), deleteFunctionToolProfile: vi.fn(), createFunctionToolProfile: vi.fn(), listFunctionToolProfiles: vi.fn(),
    replaceFunctionToolProfile: vi.fn().mockResolvedValue({ changed: true, preset: { ...saved, revision: "new-revision", functionToolBindings: [{ ...option, ordinal: 1 }] } }),
  };
  let compatibility: NativeToolOption["compatibility"] = "unverified";
  const native = {
    listNativeToolOptions: vi.fn(async () => ({ catalogDigest: DIGEST, nextCursor: null, options: [{
      capabilityName: "web.search" as const, providerId: "search", providerPluginId: "search.plugin", modelId: "saved-search",
      checkScopeDigest: DIGEST, compatibility,
    }] })),
    checkNativeToolCompatibility: vi.fn(async ({ operationId }: { operationId: string }) => {
      compatibility = "supported";
      return { operationId, state: "supported" as const };
    }),
  };
  const base = entry("my router", "ready");
  const router: UpdatePermissionEntry = { ...base, ownerKey: "routing_profile:router", ownerKind: "routing_profile",
    target: { ...base.target, kind: "routing_profile", family: "profile.routing.preset.v1" },
    routingDestinations: [{ family: saved.family, profileId: saved.presetId, profileRevision: saved.revision }] };
  const state = mount([...(includeRouter ? [router] : []), profile, entry("Other profile")], undefined, { profiles, native, remote });
  return { ...state, router, profile, profiles, native, option, saved, newOptions };
}

describe("combined update permission consent", () => {
  test("one approval saves the selected destination before renewing the router and refreshes open views once", async () => {
    const f = savedProfileReview(undefined, true);
    await openReview();
    const row = document.querySelector('tbody[aria-label="my router · Routing profile"]')!;
    expect(row.querySelector<HTMLInputElement>("input")?.checked).toBe(true);
    expect(row.textContent).toContain("Use updated destinations");
    expect(row.textContent).toContain(`${f.saved.displayName} · ${f.saved.modelId}`);
    expect(f.profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(f.authorize).not.toHaveBeenCalled();
    f.review.mockResolvedValueOnce({ reviewId: "current", expiresInSeconds: 300, setupComplete: true, entries: [f.router] });
    button("Approve selected changes").click();
    await vi.waitFor(() => expect(f.onProfilesChanged).toHaveBeenCalledTimes(1));
    expect(f.authorize).toHaveBeenLastCalledWith(expect.objectContaining({ ownerKey: f.router.ownerKey, renewedDestinations: [{
      profileId: f.saved.presetId, previousRevision: f.saved.revision, revision: "new-revision",
    }] }));
    expect(f.profiles.replaceFunctionToolProfile.mock.invocationCallOrder[0]).toBeLessThan(f.authorize.mock.invocationCallOrder.at(-1)!);
    expect(row.isConnected).toBe(false);
    expect(document.querySelector('tbody[aria-label="my router · Routing profile"]')?.textContent).toContain("Current");
    expect(f.onOpen).not.toHaveBeenCalled();
    expect(f.controller.hasPendingUpdate()).toBe(false);
    button("Done").click();
    expect(f.controller.opened()).toBe(false);
    expect(f.review).toHaveBeenCalledTimes(2);
    expect(f.inspectUpdateSetup).not.toHaveBeenCalled();
  });

  test("current permission rows cannot retire an update whose setup is incomplete", async () => {
    const f = savedProfileReview(undefined, true);
    await openReview();
    f.review.mockResolvedValueOnce({ reviewId: "partial", expiresInSeconds: 300, setupComplete: false, entries: [f.router] });
    button("Approve selected changes").click();
    await vi.waitFor(() => expect(f.controller.permissions.review()?.reviewId).toBe("partial"));
    expect(f.controller.hasPendingUpdate()).toBe(true);
    button("Done").click();
    await vi.waitFor(() => expect(f.inspectUpdateSetup).toHaveBeenCalledOnce());
    expect(f.controller.hasPendingUpdate()).toBe(true);
  });

  test.each(["router", "destination"])("deselecting the %s leaves the saved router alone", async choice => {
    const f = savedProfileReview(undefined, true);
    await openReview();
    f.controller.permissions.select(choice === "router" ? f.router : f.profile, false);
    expect(f.controller.permissions.selected()).not.toContain(f.router.ownerKey);
    if (choice === "destination") {
      expect(document.querySelector<HTMLInputElement>('tbody[aria-label="my router · Routing profile"] input')?.disabled).toBe(true);
    }
    f.review.mockResolvedValueOnce({ reviewId: "next", expiresInSeconds: 300, entries: [] });
    button("Approve selected changes").click();
    await vi.waitFor(() => expect(f.onProfilesChanged).toHaveBeenCalledOnce());
    expect(f.authorize.mock.calls.map(([value]) => value.ownerKey)).toEqual([entry("Other profile").ownerKey]);
    expect(f.profiles.replaceFunctionToolProfile).toHaveBeenCalledTimes(choice === "router" ? 1 : 0);
  });

  test("a previously stale router is an actionable review item without a destination save", async () => {
    const base = entry("my router");
    const router: UpdatePermissionEntry = { ...base, ownerKey: "routing_profile:router", ownerKind: "routing_profile",
      reasonCode: "routing_profile_renewal", target: { ...base.target, kind: "routing_profile" } };
    const f = mount([router]);
    await openReview();
    expect(document.querySelector("table")?.textContent).toContain("Update routing profile");
    f.review.mockResolvedValueOnce({ reviewId: "current", entries: [], expiresInSeconds: 300 });
    button("Approve selected changes").click();
    await vi.waitFor(() => expect(f.onProfilesChanged).toHaveBeenCalledOnce());
    expect(f.authorize).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ reviewId: "review", ownerKey: router.ownerKey }));
    expect(f.onOpen).not.toHaveBeenCalled();
  });

  test("renews compatible connections together and sends connections missing a required credential to their editor", async () => {
    const saved = { connectionId: "account", connectionTypeId: "service.account", declaringPluginId: "service",
      displayName: "My account", connectionTypeDigest: "old", status: "active" as const, settings: { budget: 2 },
      secretRefs: { key: "connection:private-reference" }, createdAt: "", updatedAt: "original", disabledAt: null, deletedAt: null };
    const missing = { ...saved, connectionId: "missing", displayName: "New credential needed", secretRefs: {} };
    const setup = (account: typeof saved | typeof missing): UpdatePermissionEntry => ({
      ...entry(account.displayName, "needs_attention"), ownerKind: "connection", ownerKey: account.connectionId,
      target: { ...entry("").target, kind: "connection", profileId: null, profileRevision: null, family: null, pluginId: "service",
        connectionId: account.connectionId, connectionTypeId: account.connectionTypeId },
      reasonCode: "connection_definition_changed", requirements: [],
    });
    const definition = { pluginId: "service", connectionTypeId: saved.connectionTypeId, displayName: "Model service", aliases: [],
      digest: DIGEST, settingsSchema: { type: "object", additionalProperties: false, properties: { budget: { type: "integer" } } },
      advertisedRoles: [], defaultRecommended: false, secretRequirements: [{ name: "key", displayName: "API key", required: true, kind: "api_key" }] };
    const services = {
      connections: { listConnections: vi.fn().mockResolvedValue({ connections: [saved, missing] }),
        updateConnection: vi.fn().mockResolvedValue({ ...saved, connectionTypeDigest: DIGEST }) },
      catalog: vi.fn().mockResolvedValue({ connectionTypes: [definition] }),
    };
    const state = mount([setup(saved), setup(missing)], undefined, undefined, undefined, services);
    await openReview();
    expect(state.controller.permissions.selected()).toEqual([saved.connectionId]);
    expect(document.querySelector("table")?.textContent).toContain("Keep credential references for API key");
    expect(document.body.textContent).not.toContain("private-reference");
    expect(button("Open setup").closest("tbody")?.textContent).toContain(missing.displayName);
    expect(services.connections.updateConnection).not.toHaveBeenCalled();
    state.review.mockResolvedValueOnce({ reviewId: "next", entries: [setup(missing)], expiresInSeconds: 300 });
    button("Approve selected changes").click();
    await vi.waitFor(() => expect(state.controller.permissions.review()?.reviewId).toBe("next"));
    expect(services.connections.updateConnection).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ connectionId: saved.connectionId,
      settings: saved.settings, secretRefs: saved.secretRefs, definitionReview: { savedDigest: saved.connectionTypeDigest, currentDigest: DIGEST, updatedAt: saved.updatedAt } }));
  });

  test.each([412, 503])("shows the distinction between a release refusal and an uncertain settings save (%s)", async status => {
    const base = entry("Simple CRM", "needs_attention");
    const module = { ...base, ownerKind: "plugin_settings" as const, reasonCode: "settings_release_changed",
      target: { ...base.target, kind: "plugin_settings" as const, pluginId: "updated" }, requirements: [] };
    const saved = { pluginId: "updated", pluginVersion: "1.0", manifestDigest: "old", revision: "saved",
      settings: { mode: "local" }, createdAt: "", updatedAt: "" };
    const replacePluginSettings = vi.fn().mockRejectedValue(new ApiClientError("settings", "http", status));
    const services = { release: () => ({ version: "1.1", digest: DIGEST }), settings: {
      listPluginSettings: vi.fn(), getPluginSettings: vi.fn().mockResolvedValue(saved), replacePluginSettings } };
    const state = mount([module], undefined, undefined, services);
    await openReview();
    button("Approve selected changes").click();
    await vi.waitFor(() => expect(state.controller.permissions.phase()).toBe("stopped"));
    expect(document.body.textContent).toContain(status === 412 ? "Your settings are intact." : "has an unconfirmed result");
    expect(replacePluginSettings).toHaveBeenCalledOnce();
    expect(state.authorize).not.toHaveBeenCalled();
  });

  test("renewing module settings keeps the exact saved values and selects newly available profiles for a fresh review", async () => {
    const base = entry("Updated module", "needs_attention");
    const module = { ...base, ownerKind: "plugin_settings" as const, ownerKey: "plugin_settings:updated",
      target: { ...base.target, kind: "plugin_settings" as const, profileId: null, profileRevision: null, family: null, pluginId: "updated" },
      requirements: [], reasonCode: "settings_release_changed" };
    const waiting = { ...entry("Agent waiting for settings", "needs_attention"), reasonCode: "settings_review_required", requirements: [] };
    const skipped = entry("Keep for later");
    const saved = { pluginId: "updated", pluginVersion: "1.0", manifestDigest: "old", revision: "saved", settings: { mode: "private" },
      createdAt: "", updatedAt: "" };
    const services = { release: () => ({ version: "1.1", digest: DIGEST }), settings: { listPluginSettings: vi.fn(),
      getPluginSettings: vi.fn().mockResolvedValue(saved), replacePluginSettings: vi.fn().mockResolvedValue({ ...saved, pluginVersion: "1.1", manifestDigest: DIGEST }) } };
    const state = mount([module, waiting, skipped], undefined, undefined, services);
    await openReview();
    expect(document.querySelector("table")?.textContent).toContain("Version 1.0 → 1.1");
    expect(document.querySelector("table")?.textContent).toContain("Waiting for settings");
    expect(services.settings.listPluginSettings).not.toHaveBeenCalled();
    expect(services.settings.replacePluginSettings).not.toHaveBeenCalled();
    state.controller.permissions.select(skipped, false);
    state.review.mockResolvedValueOnce({ reviewId: "current", entries: [entry(waiting.displayName)], expiresInSeconds: 300 });
    button("Approve selected changes").click();
    await vi.waitFor(() => expect(state.controller.permissions.review()?.reviewId).toBe("current"));
    expect(state.controller.permissions.selected()).toEqual([waiting.ownerKey]);
    expect(services.settings.replacePluginSettings).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      pluginId: "updated", settings: saved.settings, expectedRevision: saved.revision, expectedManifestDigest: DIGEST,
    }));
    expect(document.body.textContent).toContain("1 change completed");
    expect(state.authorize).not.toHaveBeenCalled();
    state.review.mockResolvedValueOnce({ reviewId: "current-again", entries: [entry(waiting.displayName), skipped], expiresInSeconds: 300 });
    await state.controller.permissions.startReview();
    expect(state.controller.permissions.selected()).toEqual([waiting.ownerKey]);
  });

  test.each(["same tool", "changed tool"])("an expired MCP list is checked before charging for a model or saving a profile (%s)", async catalogResult => {
    const tool = TOOL_OPTIONS[1]!;
    const target = { sourceId: tool.sourceId, connectionId: tool.connectionId! };
    const access: RemoteCatalogAccess = { ...target, callerPluginId: "caller", capabilityName: "mcp.catalog.read", riskClass: "high",
      authorityScopeDigest: DIGEST, requirementId: "review", clientId: "gateway", endpoint: "https://example.test/mcp",
      authenticationClass: "oauth_bearer", selectionRevision: 1, grantRevision: 2, grantStatus: "active", providerId: "gateway",
      providerPluginId: "gateway.plugin", networkPolicyClass: "public_only", dataEgressClass: "external_provider", expiresInSeconds: 60 };
    let operation: RemoteCatalogOperation = { ...target, operationId: tool.catalogOperationId!, status: "observed", dispatchStatus: "started",
      duplicate: false, catalogAvailable: true, diagnosticCode: null, expiresAtEpochMs: 1 };
    const remote = { inspectLatestRemoteCatalog: vi.fn(async () => ({ ...target, operation })), reviewRemoteCatalogAccess: vi.fn(async () => access),
      loadRemoteCatalog: vi.fn(async () => (operation = { ...operation, expiresAtEpochMs: Date.now() + 60_000 })) };
    const f = savedProfileReview(remote);
    await openReview();
    expect(document.querySelector("table")?.textContent).toContain("Read the tool list with existing catalog access");
    expect(remote.loadRemoteCatalog).not.toHaveBeenCalled();
    if (catalogResult === "changed tool") {
      f.profiles.listFunctionToolOptions.mockResolvedValue({ ...f.newOptions, options: [{ ...f.option, toolScopeDigest: "different-tool-scope" }] });
    }
    f.review.mockResolvedValueOnce({ reviewId: "next", expiresInSeconds: 300, entries: catalogResult === "changed tool" ? [f.profile] : [] });
    button("Approve selected changes").click();
    if (catalogResult === "changed tool") {
      await vi.waitFor(() => expect(f.controller.permissions.review()?.reviewId).toBe("next"));
      expect(f.native.checkNativeToolCompatibility).not.toHaveBeenCalled();
      expect(f.profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
      expect(document.body.textContent).toContain("Use the updated tool");
      expect(document.body.textContent).toContain("Review its changes before continuing");
    } else {
      await vi.waitFor(() => expect(f.profiles.replaceFunctionToolProfile).toHaveBeenCalledOnce());
      expect(f.profiles.listFunctionToolOptions).toHaveBeenLastCalledWith(expect.objectContaining({
        previewOnly: false, remoteCatalogOperationIds: [tool.catalogOperationId],
      }));
    }
    expect(remote.loadRemoteCatalog).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ ...target, expectedAccess: access }));
  });
  test.each(["ready", "eligible"] as const)("updates a selected plugin tool before reviewing its new permissions and its previously %s router", async previous => {
    const f = savedProfileReview(undefined, true);
    const original = { ...f.router, state: previous, reasonCode: previous === "eligible" ? "routing_profile_renewal" : null };
    f.review.mockResolvedValueOnce({ reviewId: "before-tool-save", expiresInSeconds: 300, entries: [original, f.profile] });
    const updated = { ...f.option, toolScopeDigest: "new-plugin-release", reviewDigest: "new-reviewed-tool", bindingId: "current-binding" };
    f.profiles.listFunctionToolOptions.mockResolvedValue({ ...f.newOptions, options: [updated] });
    f.profiles.replaceFunctionToolProfile.mockResolvedValue({ changed: true, preset: { ...f.saved, revision: "renewed", functionToolBindings: [{ ...updated, ordinal: 1 }] } });
    await openReview();
    expect(document.body.textContent).toContain("Use the updated tool");
    expect(document.body.textContent).toContain("Waiting for updated tools");
    expect(f.controller.permissions.selected()).toContain(f.profile.ownerKey);
    const router = { ...f.router, state: "eligible" as const, reasonCode: "routing_profile_renewal" };
    const leaf = { ...f.profile, state: "eligible" as const, reasonCode: "permissions_required", target: { ...f.profile.target, profileRevision: "renewed" } };
    f.review.mockResolvedValueOnce({ reviewId: "exact-new-permissions", expiresInSeconds: 300, entries: [router, leaf] });
    button("Approve selected changes").click();
    await vi.waitFor(() => expect(f.controller.permissions.review()?.reviewId).toBe("exact-new-permissions"));
    expect(f.profiles.replaceFunctionToolProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      presetId: f.saved.presetId, expectedRevision: f.saved.revision, modelId: f.saved.modelId,
      executionProfile: f.saved.executionProfile, bindingIds: [updated.bindingId],
    }));
    expect(f.authorize.mock.calls.map(([row]) => row.ownerKey)).not.toContain(f.router.ownerKey);
    f.review.mockResolvedValueOnce({ reviewId: "settled", expiresInSeconds: 300, entries: [] });
    button("Approve selected changes").click();
    await vi.waitFor(() => expect(f.authorize).toHaveBeenCalledWith(expect.objectContaining({ reviewId: "exact-new-permissions", ownerKey: leaf.ownerKey })));
    expect(f.authorize).toHaveBeenCalledWith(expect.objectContaining({ reviewId: "exact-new-permissions", ownerKey: router.ownerKey }));
    expect(f.profiles.replaceFunctionToolProfile).toHaveBeenCalledOnce();
  });
  test.each(["missing", "wider access"] as const)("a tool with %s requires a visible choice before replacing the profile", async reason => {
    const f = savedProfileReview();
    const updated = { ...f.option, effectClass: "non_idempotent_write" as const, riskClass: "critical" as const, toolScopeDigest: "broader", reviewDigest: "review-broader" };
    const options = reason === "missing" ? [] : [updated];
    f.profiles.listFunctionToolOptions.mockResolvedValue({ ...f.newOptions, options });
    f.profiles.replaceFunctionToolProfile.mockResolvedValue({ changed: true, preset: { ...f.saved, revision: "renewed",
      functionToolBindings: options.map((tool, index) => ({ ...tool, ordinal: index + 1 })) } });
    await openReview();
    expect(document.body.textContent).toContain(reason === "missing" ? "Remove this unavailable tool from the profile" : "Previously");
    expect(button("Choose different tools")).toBeTruthy();
    expect(f.controller.permissions.selected()).not.toContain(f.profile.ownerKey);
    expect(f.profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    f.controller.permissions.select(f.profile, true);
    f.review.mockResolvedValueOnce({ reviewId: "new-access", expiresInSeconds: 300, entries: [] });
    button("Approve selected changes").click();
    await vi.waitFor(() => expect(f.profiles.replaceFunctionToolProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      expectedRevision: f.saved.revision, bindingIds: options.map(tool => tool.bindingId) })));
    await vi.waitFor(() => expect(f.review).toHaveBeenCalledTimes(2));
    expect(f.review.mock.lastCall?.[0].affectedProfileIds).toEqual(reason === "missing" ? [f.saved.presetId] : undefined);
  });
  test("one confirmation runs the displayed owner grants, compatibility check and exact same-tool renewal", async () => {
    const f = savedProfileReview();
    await openReview();
    expect(f.controller.permissions.selected()).toContain(f.profile.ownerKey);
    expect(document.querySelector("table")!.textContent).toContain("saved-search");
    expect(document.querySelector("table")!.textContent).toContain("World Wide Web Consortium");
    expect(document.querySelector("table")!.textContent).toContain("Charges may apply");
    expect(f.profiles.listFunctionToolOptions).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ previewOnly: true }));
    expect(f.native.checkNativeToolCompatibility).not.toHaveBeenCalled();
    expect(f.profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(f.authorize).not.toHaveBeenCalled();
    const next = { ...entry("Updated profile access"), ownerKey: f.profile.ownerKey };
    f.review.mockResolvedValueOnce({ reviewId: "updated", entries: [next], expiresInSeconds: 300 });
    button("Approve selected changes").click();
    await vi.waitFor(() => expect(document.querySelector("table")?.textContent).toContain("Updated profile access"));
    expect(f.native.checkNativeToolCompatibility).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      modelId: "saved-search", expectedScopeDigest: DIGEST, allowBillableCheck: true }));
    expect(f.profiles.replaceFunctionToolProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      expectedRevision: f.saved.revision, presetId: f.saved.presetId, modelId: f.saved.modelId,
      webSearchModelId: f.saved.webSearchModelId, bindingIds: [f.option.bindingId], snapshotId: OPTIONS.snapshotId }));
    expect(f.authorize).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ ownerKey: "basic_profile:Other profile" }));
    button("Approve selected changes").click();
    await vi.waitFor(() => expect(f.authorize).toHaveBeenCalledTimes(2));
    expect(f.authorize).toHaveBeenLastCalledWith(expect.objectContaining({ ownerKey: next.ownerKey, reviewId: "updated" }));
  });
  test("a tool or model scope that changes after review stops before a paid check or a profile write", async () => {
    const f = savedProfileReview();
    await openReview();
    f.profiles.listFunctionToolOptions.mockResolvedValue({ ...f.newOptions, options: [{ ...f.option, toolScopeDigest: "changed-schema-or-account" }] });
    button("Approve selected changes").click();
    await vi.waitFor(() => expect(f.controller.permissions.results()[f.profile.ownerKey]).toBe("rejected"));
    expect(f.native.checkNativeToolCompatibility).not.toHaveBeenCalled();
    expect(f.profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(f.controller.permissions.results()["basic_profile:Other profile"]).toBe("authorized");
  });
  test("grouped and individual reviews open from the named action without granting access", async () => {
    const state = mount([entry("First profile"), entry("Second profile")]);
    await tick();
    expect(button("Approve selected changes").getAttribute("data-variant")).toBe("primary");
    button("Review individually").click(); await tick();
    const individual = button("Review individually (2)");
    expect(individual.getAttribute("aria-expanded")).not.toBe("true");
    individual.click(); await tick();
    const row = [...document.querySelectorAll('[aria-label="Individual permission reviews"] li')]
      .find(item => item.textContent?.includes("Second profile"));
    expect(row).toBeDefined();
    row!.querySelector("button")!.click(); await tick();
    expect(state.onOpen).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ displayName: "Second profile" }));
    expect(state.review).toHaveBeenCalledWith(expect.objectContaining({ updatedPluginIds: ["updated"] }));
    expect(state.authorize).not.toHaveBeenCalled();
  });

  test("shows exact access and separate repairs; skips current and previously revoked access until explicitly selected", async () => {
    const account = { ...entry("Repair sign-in", "needs_attention"), ownerKind: "connection" as const,
      target: { ...entry("x").target, kind: "connection" as const, connectionId: "account", connectionTypeId: "mcp", profileId: null, profileRevision: null, family: null } };
    const state = mount([entry("Basic"), entry("Current", "ready"), entry("Revoked", "eligible", true), account]);
    await openReview();
    expect(document.body.textContent).toContain("Example provider · exact-model");
    expect(document.body.textContent).toContain("Model and conversation access");
    expect(document.querySelectorAll("table tbody")).toHaveLength(4);
    expect(document.body.textContent).toContain("Review window: up to 5 minutes");
    expect(document.body.textContent).toContain("1 already current");
    expect(document.body.textContent).toContain("Previously revoked");
    expect(document.body.textContent).toContain("critical risk");
    expect(document.body.textContent).toContain("Separate model calls may incur usage charges");
    expect(button("Open setup").closest("tbody")?.textContent).toContain("Repair sign-in");
    expect(state.controller.permissions.selected()).toEqual(["basic_profile:Basic"]);
    expect(state.authorize).not.toHaveBeenCalled();
    button("Approve selected changes").click(); await tick();
    expect(state.authorize).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ ownerKey: "basic_profile:Basic", reviewId: "review" }));
    const statusFor = (owner: string) => document.querySelector(`tbody[aria-label="${owner} · Basic profile"] .update-setup__permission-status`)?.textContent;
    expect(statusFor("Basic")).toBe("Allowed");
    expect(statusFor("Revoked")).toBe("Previously revoked");
  });
  test("groups owners in one labelled table without hiding consent or revoked access", async () => {
    const profile = entry("Profile");
    const existing = { ...profile.requirements[0]!, key: "existing", label: "Existing model access", grantStatus: "active" as const };
    const service = (kind: "conversation_relevance" | "semantic_indexing", revoked = false): UpdatePermissionEntry => ({
      ...entry(kind, "eligible", revoked), displayName: "Simple ERP", ownerKey: `${kind}:erp`, ownerKind: kind,
      target: { ...entry(kind).target, kind, sourcePluginId: "erp", profileId: null, profileRevision: null, family: null },
    });
    const related = service("conversation_relevance", true), indexing = service("semantic_indexing");
    const state = mount([{ ...profile, requirements: [...profile.requirements, existing] }, related, indexing]);
    await openReview();
    const table = document.querySelector<HTMLTableElement>('table[aria-label="Reviewed permissions"]')!;
    expect(table).toBeTruthy();
    expect(document.querySelectorAll("table")).toHaveLength(1);
    expect(table.querySelectorAll("thead")).toHaveLength(1);
    expect([...table.tBodies].map(body => body.getAttribute("aria-label"))).toEqual([
      "Profile · Basic profile", "Simple ERP · Related items", "Simple ERP · Semantic indexing",
    ]);
    expect(table.textContent).toContain("Needs approval");
    expect(table.textContent).toContain("Already allowed");
    expect(table.textContent).toContain("Previously revoked");
    expect(table.textContent).toContain("Includes access you previously revoked");
    expect(table.querySelectorAll(".update-setup__permission-disclosure")).toHaveLength(4);
    expect(table.querySelector(".br-accordion, [hidden]")).toBeNull();
    expect(state.controller.permissions.selected()).toEqual(["basic_profile:Profile", "semantic_indexing:erp"]);
    expect(state.authorize).not.toHaveBeenCalled();
  });
  test("keyboard focus reveals exact recipients and supplementary details without granting access", async () => {
    const profile = entry("Profile");
    const recipient = "ai.example.provider.inference · ai.example.provider.inference.account · exact-model-version";
    const state = mount([{ ...profile, requirements: [{ ...profile.requirements[0]!, recipient }] }]);
    await openReview();
    const target = document.querySelector<HTMLElement>(".update-setup__permission-recipient")!;
    expect(target.textContent).toBe(recipient);
    expect(target.tabIndex).toBe(0);
    target.focus();
    await vi.waitFor(() => expect(document.querySelector('[role="tooltip"][aria-hidden="false"]')?.textContent).toBe(recipient));
    const details = document.querySelector<HTMLButtonElement>('[aria-label="Permission details: Model and conversation access"]')!;
    details.focus();
    await vi.waitFor(() => {
      const tooltip = document.querySelector('[role="tooltip"][aria-hidden="false"]')!;
      expect(tooltip.textContent).toContain("Requested by caller");
      expect(tooltip.textContent).toContain("Capability: model.inference");
      expect(tooltip.textContent).toContain("Effect: unclassified external");
      expect(details.getAttribute("aria-describedby")).toContain(tooltip.id);
    });
    details.click();
    expect(state.authorize).not.toHaveBeenCalled();
    expect(state.controller.permissions.selected()).toEqual(["basic_profile:Profile"]);
  });
  test("already-current owners remain visible without an approval action", async () => {
    const state = mount([entry("Current", "ready")]);
    await tick();
    expect(document.querySelector("table tbody")?.textContent).toContain("Current");
    expect(state.controller.permissions.canAllow()).toBe(false);
    expect(button("Done")).toBeTruthy();
    expect(state.authorize).not.toHaveBeenCalled();
  });
  test("Done shows a spinner until the final setup check closes the review", async () => {
    const state = mount([entry("Profile")]);
    await openReview();
    button("Approve selected changes").click();
    await vi.waitFor(() => expect(state.controller.permissions.phase()).toBe("complete"));

    const check = deferred<Awaited<ReturnType<typeof state.inspectUpdateSetup>>>();
    state.inspectUpdateSetup.mockReturnValueOnce(check.promise);
    const done = button("Done");
    done.click();
    expect(done.getAttribute("aria-busy")).toBe("true");
    expect(done.querySelector(".ui-async-button__spinner:not([hidden])")).toBeTruthy();
    expect(done.disabled).toBe(true);
    expect(state.controller.opened()).toBe(true);
    done.click();
    expect(state.inspectUpdateSetup).toHaveBeenCalledOnce();

    check.resolve({ complete: true, checkedOwnerCount: 1, items: [] });
    await vi.waitFor(() => expect(state.controller.opened()).toBe(false));
    expect(state.authorize).toHaveBeenCalledOnce();
  });
  test("runs each selected owner sequentially and stops future commands on cancellation", async () => {
    const first = deferred<{ ownerKey: string; state: "authorized" }>();
    const authorize = vi.fn<UpdatePermissionOperations["authorize"]>(() => first.promise);
    const state = mount([entry("First"), entry("Second")], authorize); await openReview();
    // jsdom applies the production declarations without their outer cascade layer.
    const style = document.createElement("style");
    style.textContent = readFileSync(resolve("src/host/system/updateSetup/update-setup.css"), "utf8")
      .replace("@layer br.layout {", "").replace(/}\s*$/, "");
    document.body.append(style);
    const details = document.querySelector(".update-setup--permissions")!;
    expect(details.querySelector('table[aria-label="Reviewed permissions"]')).toBeTruthy();
    button("Approve selected changes").click(); await tick();
    expect(authorize).toHaveBeenCalledTimes(1);
    const progress = document.querySelector('[role="progressbar"]')!;
    expect(progress.nextElementSibling).toBe(details);
    expect(getComputedStyle(progress).flexShrink).toBe("0");
    expect(getComputedStyle(details).overflow).toBe("auto");
    expect(getComputedStyle(details).gridAutoRows).toBe("max-content");
    expect(progress.getAttribute("aria-valuemax")).toBe("2");
    expect(progress.textContent).toContain("First · 0 of 2");
    button("Stop after current item").click();
    expect(progress.textContent).toContain("Stopping after this item");
    expect(authorize.mock.calls[0]![0].signal!.aborted).toBe(false);
    first.resolve({ ownerKey: "basic_profile:First", state: "authorized" }); await tick();
    expect(progress.isConnected).toBe(false);
    expect(authorize).toHaveBeenCalledTimes(1);
    expect(state.controller.permissions.results()).toEqual({ "basic_profile:First": "authorized", "basic_profile:Second": "pending" });
    expect(document.body.textContent).toContain("Completed changes are retained");
    button("Check current setup").click(); await tick();
    expect(state.inspectUpdateSetup).toHaveBeenCalledTimes(1);
    expect(authorize).toHaveBeenCalledTimes(1);
  });
  test.each(["rejected", "unknown"] as const)("retains partial results and stops on %s without replay or automatic resume", async disposition => {
    const authorize = vi.fn<UpdatePermissionOperations["authorize"]>()
      .mockImplementationOnce(async options => ({ ownerKey: options.ownerKey, state: "already_active" }))
      .mockRejectedValueOnce(new UpdatePermissionAuthorizationError(disposition));
    const state = mount([entry("First"), entry("Second"), entry("Third")], authorize); await openReview();
    button("Approve selected changes").click(); await tick();
    expect(authorize).toHaveBeenCalledTimes(2);
    expect(state.controller.permissions.results()).toEqual({ "basic_profile:First": "already_active", "basic_profile:Second": disposition, "basic_profile:Third": "pending" });
    expect(state.controller.permissions.phase()).toBe("stopped");
    await state.controller.permissions.allow(); expect(authorize).toHaveBeenCalledTimes(2);
    state.controller.close(); state.controller.open(["updated"]); await tick();
    expect(state.review).toHaveBeenCalledTimes(2); expect(authorize).toHaveBeenCalledTimes(2);
  });
  test("authority replacement stops the review and never resumes after reconnection", async () => {
    const state = mount([entry("Basic")]); await openReview();
    state.setEnabled(false); await tick(); state.setEnabled(true); await tick();
    expect(state.controller.permissions.phase()).toBe("stopped");
    expect(state.controller.permissions.canAllow()).toBe(false);
    await state.controller.permissions.allow(); expect(state.authorize).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain("no request will resume automatically");
  });
  test("reviewing again keeps an explicitly unchecked profile out of the batch", async () => {
    const included = entry("Documentation");
    const excluded = entry("Private workspace");
    const state = mount([included, excluded]);
    await openReview();
    const checkbox = document.querySelector<HTMLInputElement>('tbody[aria-label^="Private workspace"] input[type="checkbox"]')!;
    checkbox.click();
    expect(state.controller.permissions.selected()).toEqual([included.ownerKey]);
    state.authorize.mockRejectedValueOnce(new UpdatePermissionAuthorizationError("rejected"));
    button("Approve selected changes").click();
    await vi.waitFor(() => expect(state.controller.permissions.phase()).toBe("stopped"));
    state.review.mockImplementationOnce(async () => {
      await new Promise(resolve => setTimeout(resolve, 10));
      return { reviewId: "arrived-after-expiry", expiresInSeconds: 0.001, entries: [included, excluded] };
    });
    await state.controller.permissions.startReview();
    expect(state.controller.permissions.phase()).toBe("stopped");
    expect(state.authorize).toHaveBeenCalledTimes(1);
    button("Review again").click();
    await openReview();
    expect(state.controller.permissions.selected()).toEqual([included.ownerKey]);
    button("Approve selected changes").click();
    await vi.waitFor(() => expect(state.controller.permissions.phase()).toBe("complete"));
    expect(state.authorize.mock.calls.map(([request]) => request.ownerKey)).toEqual([included.ownerKey, included.ownerKey]);

    state.controller.close();
    state.controller.open(["updated"]);
    await openReview();
    expect(state.controller.permissions.selected()).toEqual([included.ownerKey, excluded.ownerKey]);
  });
  test("a timed-out grant keeps its uncertain result even if a late success arrives", async () => {
    const pending = deferred<{ ownerKey: string; state: "authorized" }>();
    const authorize = vi.fn<UpdatePermissionOperations["authorize"]>(() => pending.promise);
    const state = mount([entry("First"), entry("Second")], authorize); await openReview();
    vi.useFakeTimers();
    const applying = state.controller.permissions.allow();
    await vi.advanceTimersByTimeAsync(30_001);
    await applying;
    expect(authorize).toHaveBeenCalledTimes(1);
    expect(authorize.mock.calls[0]![0].signal!.aborted).toBe(true);
    expect(state.controller.permissions.results()).toEqual({ "basic_profile:First": "unknown", "basic_profile:Second": "pending" });
    expect(state.controller.permissions.phase()).toBe("stopped");
    pending.resolve({ ownerKey: "basic_profile:First", state: "authorized" });
    await vi.advanceTimersByTimeAsync(1);
    await state.controller.permissions.allow();
    expect(authorize).toHaveBeenCalledTimes(1);
    expect(state.controller.permissions.results()["basic_profile:First"]).toBe("unknown");
    expect(document.body.textContent).toContain("unconfirmed result");
  });
  test("review lifetime is enforced locally before any command", async () => {
    const state = mount([entry("Basic")]); await tick();
    state.review.mockResolvedValueOnce({ reviewId: "expired", expiresInSeconds: 0.001, entries: [entry("Basic")] } as UpdatePermissionReview);
    await state.controller.permissions.startReview();
    await new Promise(resolve => setTimeout(resolve, 5));
    await state.controller.permissions.allow();
    expect(state.authorize).not.toHaveBeenCalled(); expect(state.controller.permissions.phase()).toBe("stopped");
  });
  test("semantic services use the same owner review and existing connection repair stays actionable", async () => {
    const semantic = (kind: "semantic_indexing" | "conversation_relevance") => ({ ...entry(kind), ownerKind: kind, ownerKey: `${kind}:source`,
      target: { ...entry(kind).target, kind, sourcePluginId: "source", profileId: null, profileRevision: null, family: null } });
    const account = { ...entry("MCP", "needs_attention"), ownerKind: "connection" as const,
      target: { ...entry("x").target, kind: "connection" as const, connectionId: "account", connectionTypeId: "mcp", profileId: null, profileRevision: null, family: null } };
    const state = mount([semantic("semantic_indexing"), semantic("conversation_relevance"), account]); await openReview();
    expect(state.controller.permissions.selected()).toEqual(["semantic_indexing:source", "conversation_relevance:source"]);
    button("Open setup").click(); await tick(); await tick();
    expect(state.onOpen).toHaveBeenCalledWith(expect.objectContaining({ ownerKind: "connection", target: expect.objectContaining({ connectionId: "account" }) }));
    expect(state.authorize).not.toHaveBeenCalled();
  });
});
