import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { PluginInventory, PluginLifecycleProjection, PluginPreviewOperations } from "../../../contracts/plugins/pluginSystem";
import type { PluginRegistryOperations, PluginRegistrySource } from "../../../contracts/plugins/pluginRegistry";
import { RegistryPluginDetailsDialog } from "../plugins/manager/PluginDetailsDialog";
import { SystemPluginsPanel } from "../plugins/manager/SystemPluginsPanel";
import { ManagedRuntimeReconciliationPendingError } from "../../../bridge/governance/authority/stableShellAuthority";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import type { ManagedRuntimeReconciler, PluginLifecycleMutationResult, PluginLifecycleOperations } from "../../../contracts/plugins/pluginLifecycle";
import { fetchPluginInventory } from "../../../bridge/plugins/pluginSystemClient";
import { SystemSurface } from "./SystemSurface";
import { choosePluginOption } from "../plugins/manager/pluginManager.test.fixture";
import { COMPUTER_SELECTION_ID, DIGEST, PLUGIN_ID, activeDisposers, clickButton, deferred, fetchMock, jsonResponse, lifecycleOperations, profileCategoryTabs, readProjection, renderSystem, setupSystemSurfaceFixtures, waitFor } from "./systemSurfaceFixtures";

let dispose: (() => void) | undefined;
beforeEach(() => vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} }));
afterEach(() => { dispose?.(); vi.unstubAllGlobals(); document.body.replaceChildren(); });

describe("Plugin update and activation recovery", () => {
  test.each([false, true])("keeps source-only definitions inspectable without lifecycle actions (installed: %s)", (installed) => {
    const entry: PluginLifecycleProjection = { ...plugin(), sourceOnly: true, installed,
      lifecycleState: installed ? "installed" : null, lifecycleVersion: installed ? "1.0.0" : null,
      enabled: false, activated: false, runtimeLoaded: false, preflightState: null };
    const { host, action } = mount(entry);
    openDetails(host);
    const dialog = document.body.querySelector(".plugin-detail-dialog")!;
    expect(dialog.textContent).toContain("Shared contract definitions are available from this source");
    expect(dialog.textContent).toContain("Installation and activation are not required");
    expect(dialog.querySelector(".plugin-status-chip")?.textContent).toBe("Shared contracts");
    button(dialog, "Technical details").click();
    expect(dialog.textContent).toContain("RuntimeNot required");
    expect(dialog.textContent).toContain("Activation checkNot required");
    expect([...dialog.querySelectorAll("button")].map((item) => item.textContent?.trim()))
      .not.toEqual(expect.arrayContaining([expect.stringMatching(/^(Install|Enable|Activate|Reload activated release|Disable)$/)]));
    expect(action).not.toHaveBeenCalled();
  });

  test("offers only Disable for a previously enabled source-only contract steward", () => {
    const entry = { ...plugin(), sourceOnly: true, activated: false, runtimeLoaded: false, preflightState: "blocked",
      preflightBlockers: [{ code: "activation_manifest_invalid", detail: "entrypoints must not be empty" }] };
    const { host, action } = mount(entry);
    openDetails(host);
    const dialog = document.body.querySelector(".plugin-detail-dialog")!;
    expect(dialog.textContent).not.toContain("entrypoints must not be empty");
    expect(dialog.textContent).not.toContain("Plugin release needs repair");
    expect(dialog.textContent).not.toContain("Activation needs attention");
    expect([...dialog.querySelectorAll("button")].some((item) => item.textContent?.trim() === "Activate")).toBe(false);
    button(dialog, "Disable").click();
    expect(action).toHaveBeenCalledWith(entry, "disable");
  });

  test("retains repair guidance for an invalid executable plugin", () => {
    const entry = { ...plugin(), sourceOnly: false, activated: false, runtimeLoaded: false, preflightState: "blocked",
      preflightBlockers: [{ code: "activation_manifest_invalid", detail: "entrypoints must not be empty" }] };
    const { host, action } = mount(entry);
    openDetails(host);
    const dialog = document.body.querySelector(".plugin-detail-dialog")!;
    expect(dialog.textContent).toContain("Plugin release needs repair");
    expect(dialog.textContent).toContain("entrypoints must not be empty");
    expect(button(dialog, "Activate").disabled).toBe(true);
    expect(action).not.toHaveBeenCalled();
  });

  test("explains an older registry release without an update badge or downgrade action", async () => {
    const { host, action } = mount(plugin(), registry("0.9.0"));
    choosePluginOption(host, "Check for updates");
    await vi.waitFor(() => expect(host.textContent).toContain("No newer versions found"));
    expect(host.querySelector(".plugin-card .br-badge")).toBeNull();
    expect(host.textContent).not.toContain("Installed version is newer");
    openDetails(host);
    const dialog = document.body.querySelector(".plugin-detail-dialog")!;
    expect(dialog.textContent).toContain("Installed version is newer: installed v1.0.0; registry v0.9.0");
    expect(dialog.textContent).toContain("No downgrade is needed");
    expect(dialog.textContent).not.toContain("Replace release");
    expect(action).not.toHaveBeenCalled();
  });

  test("directs the user to the registry catalog to review a published version missing locally", async () => {
    const { host, action } = mount(plugin(), registry("2.0.0"));
    choosePluginOption(host, "Check for updates");
    await vi.waitFor(() => expect(host.querySelector(".plugin-card .br-badge")?.textContent).toBe("New version"));
    openDetails(host);
    const dialog = document.body.querySelector(".plugin-detail-dialog")!;
    expect(dialog.textContent).toContain("open Registry catalog in Plugins Manager");
    expect(dialog.textContent).not.toContain("Replace release");
    expect(action).not.toHaveBeenCalled();
  });

  test("offers explicit same-version replacement after the source path moved", () => {
    const moved = { ...plugin(), activated: false, runtimeLoaded: false, preflightState: "blocked",
      preflightBlockers: [{ code: "manifest_path_mismatch", detail: "The installed source /old/plugin.json differs from /new/plugin.json." }] };
    const { host, action } = mount(moved);
    openDetails(host);
    const dialog = document.body.querySelector(".plugin-detail-dialog")!;
    expect(dialog.textContent).toContain("Installed release and source differ");
    expect(dialog.textContent).toContain("then enable and activate it again");
    expect(dialog.textContent).toContain("/old/plugin.json");
    button(dialog, "Replace release").click();
    expect(action).toHaveBeenCalledWith(moved, "install");
  });

  test("keeps activation blocked while explaining a missing dependency", () => {
    const blocked = { ...plugin(), activated: false, runtimeLoaded: false, preflightState: "blocked",
      preflightBlockers: [{ code: "required_capability_unavailable", detail: "Required capability unavailable: records.read." }] };
    const { host, action } = mount(blocked);
    openDetails(host);
    const dialog = document.body.querySelector(".plugin-detail-dialog")!;
    expect(dialog.textContent).toContain("A required capability is unavailable");
    expect(dialog.textContent).toContain("records.read");
    expect(dialog.textContent).toContain("Install and enable a plugin that provides");
    expect(button(dialog, "Activate").disabled).toBe(true);
    expect(action).not.toHaveBeenCalled();
  });

  test("uses Core reconciliation evidence even when a moved release has the same manifest digest", () => {
    const entry = plugin();
    const { host, action, setInventory } = mount(entry);
    openDetails(host);
    let dialog = document.body.querySelector(".plugin-detail-dialog")!;
    expect(dialog.textContent).not.toContain("Reload activated release");
    const replacement = { ...entry, runtimeReconciliationRequired: true };
    setInventory(inventory(replacement));
    dialog = document.body.querySelector(".plugin-detail-dialog")!;
    button(dialog, "Reload activated release").click();
    expect(action).toHaveBeenCalledWith(replacement, "activate");
    setInventory(inventory({ ...entry, runtimeReconciliationRequired: null }, "b"));
    expect(document.body.querySelector(".plugin-detail-dialog")?.textContent).not.toContain("Reload activated release");
    expect(document.body.querySelector(".plugin-detail-dialog")?.textContent).toContain("could not confirm");
    setInventory(inventory({ ...entry, runtimeReconciliationRequired: false, runtimeLoaded: false, runtimeState: "failed" }));
    expect(document.body.querySelector(".plugin-detail-dialog")?.textContent).not.toContain("Reload activated release");
  });

  test("discards a stale update badge when installed release changes", async () => {
    const entry = plugin();
    const { host, setInventory } = mount(entry, registry("2.0.0"));
    choosePluginOption(host, "Check for updates");
    await vi.waitFor(() => expect(host.querySelector(".plugin-card .br-badge")?.textContent).toBe("New version"));
    setInventory(inventory({ ...entry, version: "2.0.0", sourceVersion: "2.0.0", lifecycleVersion: "2.0.0" }));
    expect(host.querySelector(".plugin-card .br-badge")).toBeNull();
    expect(host.textContent).not.toContain("Update check complete");
  });
});

function mount(entry: PluginLifecycleProjection, registryOperations?: PluginRegistryOperations, options: {
  previewOperations?: PluginPreviewOperations;
  detailsRequest?: () => { id: number; pluginId: string } | undefined;
} = {}) {
  const host = document.createElement("div"); document.body.append(host);
  const action = vi.fn();
  const [current, setInventory] = createSignal(inventory(entry));
  dispose = render(() => <SystemPluginsPanel inventory={current()} registryOperations={registryOperations}
    previewOperations={options.previewOperations} detailsRequest={options.detailsRequest?.()}
    authorityAvailable loading={false} error={undefined} busyPluginId={undefined}
    lifecycleError={undefined} lifecycleStatus={undefined} lifecycleFeedbackPluginId={undefined}
    activationConfirmation={undefined} runtimeVerificationRetryAvailable={false}
    onRetryRuntimeVerification={vi.fn()} onAction={action} onDismissLifecycleFeedback={vi.fn()} />, host);
  return { host, action, setInventory };
}

function plugin(): PluginLifecycleProjection {
  return { pluginId: "ai.branespace.example", name: "Example plugin", version: "1.0.0", sourceDiscovered: true,
    sourceVersion: "1.0.0", sourceManifestDigest: `sha256:${"a".repeat(64)}`, installed: true,
    lifecycleVersion: "1.0.0", lifecycleState: "enabled", enabled: true, activated: true,
    runtimeLoaded: true, preflightState: "eligible", preflightBlockers: [], runtimeState: "loaded", runtimeDetail: null };
}

function inventory(entry: PluginLifecycleProjection, digest = "a"): PluginInventory {
  return { runtimeGenerationId: "10000000-0000-4000-8000-000000000001", sourceDiscoveredCount: 1,
    sourceErrorCount: 0, sourceConflictCount: 0, lifecycleRecordCount: 1, lifecycleError: null,
    activationError: null, runtimeSourceErrorCount: 0, runtimeSourceConflictCount: 0,
    runtimeLifecycleError: null, runtimeActivationError: null, runtimeStarted: true,
    activatedRuntimeIdentityOmittedCount: 0, activatedRuntimeIdentities: [{ pluginId: entry.pluginId,
      manifestDigest: `sha256:${digest.repeat(64)}`, runtimeArtifactRevision: `sha256:${"c".repeat(64)}` }], entries: [entry] };
}

function registry(version: string): PluginRegistryOperations {
  const source: PluginRegistrySource = { sourceId: "source-test", kind: "custom", registryId: "ai.branespace.registry.test",
    displayName: "Test registry", baseUrl: "http://127.0.0.1:5297", apiBaseUrl: "http://127.0.0.1:5297/api/registry/v1",
    protocolVersion: "1.0", anonymousAccess: true, enabled: true, priority: 10, allowInsecureHttp: true,
    identityDigest: `sha256:${"d".repeat(64)}`, revision: "revision-1", status: "active", createdAt: "2026-01-01T00:00:00Z",
    updatedAt: "2026-01-01T00:00:00Z", deletedAt: null, acquisitionReady: false, acquisitionAvailable: false,
    acquisitionUnavailableReason: "Remote acquisition is unavailable.", trustedKeys: [] };
  const unexpected = async (): Promise<never> => { throw new Error("Unexpected registry mutation"); };
  return { listPluginRegistries: async () => ({ recommended: { kind: "official", displayName: "Official registry",
    baseUrl: "https://registry.branespace.ai", allowInsecureHttp: false }, acquisitionAvailable: false,
    acquisitionUnavailableReason: "Remote acquisition is unavailable.", sources: [source] }),
    listPluginRegistryCatalog: async () => ({ sourceId: source.sourceId, registryId: source.registryId,
      page: 1, pageSize: 50, total: 1, totalPages: 1, acquisitionAvailable: false, items: [{ pluginId: plugin().pluginId,
        displayName: "Example plugin", summary: "Example provider", currentVersion: version, releaseChannel: "stable",
        publisherId: "publisher", publisherName: "Publisher", publisherVerification: "unverified", trustMode: "sandbox-only",
        verification: "unverified", categories: [] }] }),
    inspectPluginRegistry: unexpected, probePluginRegistry: unexpected, addPluginRegistry: unexpected,
    updatePluginRegistry: unexpected, deletePluginRegistry: unexpected };
}

function openDetails(host: HTMLElement) {
  host.querySelector<HTMLButtonElement>('button[aria-label="Open details for Example plugin"]')!.click();
}
function button(root: ParentNode, label: string): HTMLButtonElement {
  const found = [...root.querySelectorAll("button")].find((candidate) => candidate.textContent?.trim() === label);
  if (!found) throw new Error(`Missing button: ${label}`);
  return found;
}

describe("Reviewed plugin batches and recovery", () => {
  setupSystemSurfaceFixtures();

  test.each(["complete", "pending", "source_changed", "batch_drift", "stale_generation", "runtime_not_started", "read_failed", "rejected"])("reviews one exact batch across reconnects and defers setup until runtime recovery (%s)", async (mode) => {
    const needsRecovery = !["complete", "batch_drift", "rejected"].includes(mode);
    let generation = 1;
    const generationId = () => `10000000-0000-4000-8000-${String(generation).padStart(12, "0")}`;
    let entries: PluginLifecycleProjection[] = [true, false].map((active, index) => ({
      pluginId: `${PLUGIN_ID}.p${index}`, name: `Batch plugin ${index}`, version: "2.0.0",
      sourceDiscovered: true, sourceVersion: "2.0.0", sourceManifestDigest: DIGEST,
      installed: true, lifecycleVersion: "1.0.0", lifecycleState: active ? "enabled" : "disabled",
      enabled: active, activated: false, installedReleaseActivated: active, runtimeLoaded: false, runtimeReconciliationRequired: false,
      preflightState: "eligible", preflightBlockers: [], runtimeState: "skipped_not_activated", runtimeDetail: null,
    }));
    fetchMock.mockImplementation(async (input) => {
      const path = String(input);
      const base = readProjection(path);
      if (!base || typeof base !== "object") return jsonResponse(base);
      if (path === "/api/v1/plugins") return jsonResponse({ ...base, source_discovered_count: 2, lifecycle_record_count: 2,
        entries: entries.map((p) => ({ plugin_id: p.pluginId, name: p.name, version: p.sourceVersion, manifest_path: "/not-rendered/plugin.json",
          source_discovered: true, source_version: p.sourceVersion, source_manifest_digest: p.sourceManifestDigest,
          installed: true, lifecycle_version: p.lifecycleVersion, lifecycle_state: p.lifecycleState, enabled: p.enabled,
          activated: p.activated, installed_release_activated: p.installedReleaseActivated,
          runtime_loaded: p.runtimeLoaded, runtime_reconciliation_required: false })) });
      if (path === "/api/v1/plugins/preflight") return jsonResponse({ ...base, source_discovered_count: 2, lifecycle_record_count: 2,
        eligible_count: entries.filter((p) => p.enabled).length, blocked_count: 0, skipped_count: entries.filter((p) => !p.enabled).length,
        entries: entries.map((p) => ({ plugin_id: p.pluginId, name: p.name, lifecycle_state: p.lifecycleState,
          lifecycle_version: p.lifecycleVersion, preflight_state: p.enabled ? "eligible" : "skipped", manifest_version: p.enabled ? p.sourceVersion : null,
          manifest_path: p.enabled ? "/not-rendered/plugin.json" : null, blockers: [] })) });
      if (path === "/api/v1/plugins/runtime") return jsonResponse({ ...base, runtime_generation_id: generationId(),
        loaded_plugin_count: entries.filter((p) => p.activated).length,
        skipped_not_activated_count: entries.filter((p) => !p.activated).length,
        active_provider_count: 0, provider_handler_count: 0, active_providers: [],
        activated_plugin_count: entries.filter((p) => p.activated).length,
        activated_plugins: entries.filter((p) => p.activated).map((p) => ({ plugin_id: p.pluginId,
          manifest_digest: p.sourceManifestDigest, runtime_artifact_revision: COMPUTER_SELECTION_ID })),
        plugin_results: entries.map((p) => ({ plugin_id: p.pluginId, state: p.runtimeState, detail: "", provider_ids: [], provider_handler_ids: [] })) });
      return jsonResponse(base);
    });
    expect((await fetchPluginInventory()).entries).toHaveLength(2);
    const operations = lifecycleOperations({});
    const [available, setAvailable] = createSignal<PluginLifecycleOperations | undefined>(operations);
    const pending = deferred<void>();
    const onSettled = vi.fn(), onVerified = vi.fn();
    const onFinishSetup = vi.fn();
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind === "verification") {
        expect(await request.verify({ inspectPluginInventory: fetchPluginInventory }, generationId(), undefined)).toBe(true);
        setAvailable(operations);
        return { result: undefined, responseLost: true, resolution: "verified" };
      }
      const { operation, options: { plugin } } = request;
      setAvailable(undefined);
      if (reconcile.mock.calls.length === 1) await pending.promise;
      if (mode === "rejected" && reconcile.mock.calls.length === 2) {
        setAvailable(operations);
        throw new ApiClientError("The reviewed plugin update was rejected.", "http", 422);
      }
      generation += 1;
      entries = entries.map((p) => p.pluginId !== plugin.pluginId ? p : { ...p,
        lifecycleVersion: "2.0.0", lifecycleState: operation === "install" ? "installed" : "enabled",
        enabled: operation !== "install", activated: operation === "activate", installedReleaseActivated: operation === "activate", runtimeLoaded: operation === "activate",
        runtimeState: operation === "activate" ? "loaded" : "skipped_not_activated" });
      const result: PluginLifecycleMutationResult = { operation, pluginId: plugin.pluginId, version: "2.0.0",
        state: operation === "install" ? "installed" : "enabled", activated: operation === "activate" ? true : null,
        alreadyApplied: false, manifestDigest: DIGEST, runtimeArtifactRevision: operation === "activate" ? COMPUTER_SELECTION_ID : null,
        runtimeReconciliation: "managed_reconnect", failureCode: null, failureDetail: null };
      if (needsRecovery && reconcile.mock.calls.length === 2) {
        if (mode !== "pending") {
          entries = entries.map((p) => p.pluginId === plugin.pluginId ? { ...p, sourceVersion: "3.0.0" } : p);
          const reader = { inspectPluginInventory: async () => ({ ...await fetchPluginInventory(), runtimeStarted: mode !== "runtime_not_started" }) };
          expect(await request.verify(reader, mode === "stale_generation" ? "stale-generation" : generationId(), result)).toBe(false);
          if (mode === "read_failed") {
            await expect(request.verify({ inspectPluginInventory: async () => { throw new Error("Read failed"); } }, generationId(), result)).rejects.toThrow("Read failed");
          }
          if (mode !== "source_changed") entries = entries.map((p) => p.pluginId === plugin.pluginId ? { ...p, sourceVersion: "2.0.0" } : p);
        }
        throw new ManagedRuntimeReconciliationPendingError("Replacement is not verified yet");
      }
      if (mode === "batch_drift") entries = entries.map((p) => p.pluginId !== plugin.pluginId ? { ...p, sourceVersion: "3.0.0" } : p);
      expect(await request.verify({ inspectPluginInventory: fetchPluginInventory }, generationId(), result)).toBe(true);
      setAvailable(operations);
      return { result, responseLost: false, resolution: "verified" };
    });
    const host = document.createElement("div"); document.body.append(host);
    const dispose = render(() => <SystemSurface pluginLifecycle={available()} pluginSettings={undefined}
      reconcileManagedRuntime={reconcile} onPluginChangesSettled={onSettled} onPluginChangeVerified={onVerified}
      pendingUpdateSetup onResumeUpdateSetup={onFinishSetup} />, host);
    activeDisposers.push(() => { dispose(); host.remove(); });
    clickButton(host, "Plugins");
    await waitFor(() => host.textContent?.includes("Batch plugin 0"));
    clickButton(host, "Update all (2)");
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain("v1.0.0 → v2.0.0");
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain("Restore active state");
    expect(reconcile).not.toHaveBeenCalled();
    clickButton(document, "Update 2 plugins");
    await waitFor(() => reconcile.mock.calls.length === 1);
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain("Installing reviewed release");
    expect(onSettled).not.toHaveBeenCalled();
    pending.resolve();
    if (mode === "rejected") {
      await waitFor(() => document.querySelector('[role="dialog"]')?.textContent?.includes("The reviewed plugin update was rejected."));
      clickButton(document.querySelector('[role="dialog"]')!, "Review plugin");
      await waitFor(() => document.querySelector(".plugin-detail-dialog")?.textContent?.includes("Batch plugin 1"));
      expect(onSettled).not.toHaveBeenCalled();
      expect(onVerified).toHaveBeenCalledExactlyOnceWith(`${PLUGIN_ID}.p0`);
      expect(reconcile).toHaveBeenCalledTimes(2);
      return;
    }
    if (mode === "batch_drift") {
      await waitFor(() => document.querySelector('[role="dialog"]')?.textContent?.includes("A reviewed plugin release or its saved state changed"));
      expect(document.querySelector('[role="dialog"]')?.textContent).not.toContain("completed for");
      expect(reconcile).toHaveBeenCalledOnce();
      return;
    }
    if (needsRecovery) {
      const message = mode === "source_changed" ? "The plugin source changed during this update" : "The replacement plugin runtime is not ready yet";
      await waitFor(() => document.querySelector('[role="dialog"]')?.textContent?.includes(message));
      expect(onSettled).not.toHaveBeenCalled();
      expect(onVerified).toHaveBeenCalledExactlyOnceWith(`${PLUGIN_ID}.p0`);
      const dialog = document.querySelector('[role="dialog"]')!;
      expect(dialog.textContent).toContain("Remaining updates are stopped. No command was retried.");
      if (mode === "source_changed") {
        expect([...dialog.querySelectorAll("button")].some((button) => button.textContent === "Retry runtime verification")).toBe(false);
        clickButton(dialog, "Review plugin");
        expect(reconcile.mock.calls.map(([request]) => request.kind)).toEqual(["mutation", "mutation"]);
        return;
      }
      clickButton(dialog, "Retry runtime verification");
      await waitFor(() => document.querySelector('[role="dialog"]')?.textContent?.includes("Continue updates"));
      expect(onSettled).not.toHaveBeenCalled();
      if (mode === "pending") {
        const resume = [...dialog.querySelectorAll("button")].find((button) => button.textContent === "Continue updates")!;
        await waitFor(() => !resume.disabled);
        resume.click();
        await waitFor(() => dialog.textContent?.includes("All reviewed updates are verified"));
        expect(reconcile.mock.calls.map(([request]) => request.kind === "mutation" ? request.operation : request.kind))
          .toEqual(["install", "install", "verification", "enable", "activate"]);
        expect(onSettled).not.toHaveBeenCalled();
      }
      clickButton(document, "Done");
      await waitFor(() => onSettled.mock.calls.length === 1);
      if (mode !== "pending") expect(reconcile.mock.calls.map(([request]) => request.kind === "mutation" ? request.operation : request.kind))
        .toEqual(["install", "install", "verification"]);
      expect(onSettled).toHaveBeenCalledExactlyOnceWith([`${PLUGIN_ID}.p0`, `${PLUGIN_ID}.p1`]);
      return;
    }
    await waitFor(() => document.querySelector('[role="dialog"]')?.textContent?.includes("All reviewed updates are verified"));
    expect(reconcile.mock.calls.map(([request]) => request.kind === "mutation" ? [request.options.plugin.pluginId, request.operation] : "unexpected")).toEqual([
      [`${PLUGIN_ID}.p0`, "install"], [`${PLUGIN_ID}.p1`, "install"], [`${PLUGIN_ID}.p0`, "enable"], [`${PLUGIN_ID}.p0`, "activate"],
    ]);
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain("Updated · disabled");
    expect(onSettled).not.toHaveBeenCalled();
    expect(new Set(onVerified.mock.calls.map(([id]) => id))).toEqual(new Set([`${PLUGIN_ID}.p0`, `${PLUGIN_ID}.p1`]));
    clickButton(document, "Done");
    expect(onSettled).toHaveBeenCalledExactlyOnceWith([`${PLUGIN_ID}.p0`, `${PLUGIN_ID}.p1`]);
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    clickButton(host, "Resume update setup");
    expect(onFinishSetup).toHaveBeenCalledOnce();
  });

});

describe("Plugin preview artwork", () => {
  const FIRST = `sha256:${"e".repeat(64)}`;
  const SECOND = `sha256:${"f".repeat(64)}`;
  const declared = (descriptorDigest = FIRST, pluginId = "ai.branespace.example"): PluginLifecycleProjection =>
    ({ ...plugin(), pluginId, preview: { alt: "Example plugin in a workspace", descriptorDigest } });
  const png = () => new Blob([new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10])], { type: "image/png" });
  const reader = (respond: (signal: AbortSignal) => Promise<Blob> = async () => png()) => ({
    readPluginPreview: vi.fn((_request: { readonly pluginId: string; readonly descriptorDigest: string },
      options?: { readonly signal?: AbortSignal }) => respond(options!.signal!)),
  });
  const artwork = () => document.body.querySelector<HTMLElement>(".plugin-detail-dialog__artwork");
  const shown = () => artwork()?.querySelector("img") ?? null;
  const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
  // These tests wait while Kobalte dialogs open and close; its deferred frame callbacks need a frame clock.
  beforeEach(() => {
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => { callback(0); return 1; });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
  });
  afterEach(async () => {
    dispose?.();
    dispose = undefined;
    document.body.replaceChildren();
    await settle();
  });

  test("loads the declared screenshot while prose and lifecycle controls stay usable", async () => {
    const pending = deferred<Blob>();
    const operations = reader(() => pending.promise);
    const { host } = mount(declared(), undefined, { previewOperations: operations });
    openDetails(host);
    expect(operations.readPluginPreview).toHaveBeenCalledExactlyOnceWith(
      { pluginId: "ai.branespace.example", descriptorDigest: FIRST }, { signal: expect.any(AbortSignal) });
    expect(artwork()?.getAttribute("aria-busy")).toBe("true");
    const dialog = document.body.querySelector(".plugin-detail-dialog")!;
    expect(dialog.querySelector('[aria-label="Core plugin status"]')).not.toBeNull();
    expect(button(dialog, "Disable").disabled).toBe(false);
    pending.resolve(png());
    await vi.waitFor(() => expect(shown()?.getAttribute("src")).toMatch(/^data:image\/png;base64,/));
    expect(shown()?.getAttribute("alt")).toBe("Example plugin in a workspace");
  });

  test("shows no artwork when the read fails or the image cannot be decoded", async () => {
    const failing = mount(declared(), undefined, {
      previewOperations: reader(async () => { throw new Error("unavailable"); }),
    });
    openDetails(failing.host);
    await vi.waitFor(() => expect(artwork()).toBeNull());
    expect(document.body.querySelector(".plugin-detail-dialog")?.textContent).not.toContain("No preview image");
    dispose?.();
    document.body.replaceChildren();
    const decoding = mount(declared(), undefined, { previewOperations: reader() });
    openDetails(decoding.host);
    await vi.waitFor(() => expect(shown()).not.toBeNull());
    shown()!.dispatchEvent(new Event("error"));
    await vi.waitFor(() => expect(artwork()).toBeNull());
  });

  test("reads once per declaration and never for unchanged refreshes", async () => {
    const operations = reader();
    const { host, setInventory } = mount(declared(), undefined, { previewOperations: operations });
    openDetails(host);
    await vi.waitFor(() => expect(shown()).not.toBeNull());
    setInventory(inventory(declared()));
    setInventory(inventory({ ...declared(), runtimeDetail: "refreshed" }));
    await settle();
    expect(operations.readPluginPreview).toHaveBeenCalledTimes(1);
    expect(shown()).not.toBeNull();
    setInventory(inventory(declared(SECOND)));
    await vi.waitFor(() => expect(operations.readPluginPreview).toHaveBeenCalledTimes(2));
    expect(operations.readPluginPreview.mock.calls[0]![1]!.signal!.aborted).toBe(true);
    expect(operations.readPluginPreview.mock.calls[1]![0])
      .toEqual({ pluginId: "ai.branespace.example", descriptorDigest: SECOND });
    setInventory(inventory(plugin()));
    await vi.waitFor(() => expect(artwork()).toBeNull());
    expect(operations.readPluginPreview).toHaveBeenCalledTimes(2);
  });

  test("aborts on plugin switch and close, ignores late results and reads again on reopen", async () => {
    const pending: ReturnType<typeof deferred<Blob>>[] = [];
    const operations = reader(() => { const next = deferred<Blob>(); pending.push(next); return next.promise; });
    const [request, setRequest] = createSignal<{ id: number; pluginId: string }>();
    const other = { ...declared(SECOND, "ai.branespace.other"), name: "Other plugin" };
    const { host, setInventory } = mount(declared(), undefined,
      { previewOperations: operations, detailsRequest: request });
    setInventory({ ...inventory(declared()), entries: [declared(), other] });
    openDetails(host);
    const signal = (call: number) => operations.readPluginPreview.mock.calls[call]![1]!.signal!;
    setRequest({ id: 1, pluginId: "ai.branespace.other" });
    expect(signal(0).aborted).toBe(true);
    expect(operations.readPluginPreview.mock.calls[1]![0])
      .toEqual({ pluginId: "ai.branespace.other", descriptorDigest: SECOND });
    pending[0]!.resolve(png());
    await settle();
    expect(artwork()?.getAttribute("aria-busy")).toBe("true");
    pending[1]!.resolve(png());
    await vi.waitFor(() => expect(shown()).not.toBeNull());
    button(document.body, "Close").click();
    expect(signal(1).aborted).toBe(true);
    expect(artwork()).toBeNull();
    openDetails(host);
    expect(operations.readPluginPreview).toHaveBeenCalledTimes(3);
  });

  test("registry listings show no artwork and never read a preview", async () => {
    const operations = registry("1.0.0");
    const source = (await operations.listPluginRegistries()).sources[0]!;
    const item = (await operations.listPluginRegistryCatalog({ sourceId: source.sourceId })).items[0]!;
    const host = document.createElement("div");
    document.body.append(host);
    dispose = render(() => <RegistryPluginDetailsDialog detail={{ item, source }} onClose={vi.fn()} />, host);
    expect(artwork()).toBeNull();
    expect(document.body.querySelector('table[aria-label="Registry listing"]')).not.toBeNull();
  });
});

describe("Plugin details navigation", () => {
  setupSystemSurfaceFixtures();

  test("opens capability contracts in Profiles and the Skills tab from what a plugin adds", async () => {
    fetchMock.mockImplementation(async (input) => jsonResponse(readProjection(String(input), { restartPending: true })));
    const skills = { read: vi.fn(), save: vi.fn(), list: vi.fn(async () => [{ id: `${PLUGIN_ID}/draft`, plugin_id: PLUGIN_ID,
      plugin_version: "1.0.0", name: "draft", description: "Drafts.", manifest_digest: DIGEST, runtime_artifact_revision: DIGEST }]) };
    const { host } = renderSystem(undefined, { ...lifecycleOperations({}), skills });
    const added = () => [...document.querySelectorAll('table[aria-label="Adds to Branespace"] th')].map((cell) => cell.textContent);
    const openDetails = async () => {
      clickButton(host, "Plugins");
      await waitFor(() => host.querySelector('[aria-label="Open details for Example plugin"]') !== null);
      host.querySelector<HTMLButtonElement>('[aria-label="Open details for Example plugin"]')!.click();
      await waitFor(() => added().length === 2);
    };
    const selectedTab = (list: string) => host.querySelector(`[aria-label="${list}"] [role="tab"][aria-selected="true"]`)?.textContent;

    await openDetails();
    // The fixture's runtime is not loaded, so System > Modules could not open its settings: no Settings row.
    expect(added()).toEqual(["Contracts", "Skills"]);
    clickButton(document.body, "View in Profiles");
    await waitFor(() => selectedTab("System sections") === "Profiles");
    await waitFor(() => profileCategoryTabs(host).querySelector('[aria-selected="true"]')?.textContent === "Capability contracts");
    // A closing window hands focus back on a timer; nothing may take it from the destination afterwards.
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(document.activeElement).toBe(host.querySelector("#system-tab-profiles"));
    expect(document.querySelector(".plugin-detail-dialog")).toBeNull();

    await openDetails();
    clickButton(document.body, "Open Skills");
    await waitFor(() => selectedTab("Plugins and skills") === "Skills");
    expect(document.activeElement?.textContent).toBe("Skills");
    expect(document.querySelector(".plugin-detail-dialog")).toBeNull();
  });
});
