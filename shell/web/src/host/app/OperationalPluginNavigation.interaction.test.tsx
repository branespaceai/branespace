import { render } from "solid-js/web";
import { describe, expect, test, vi } from "vitest";
import type { OperationalAction, OperationalFailureOperations } from "../../bridge/operational/types";
import type { MemoryRebuildOperations, MemoryRebuildPreview } from "../../contracts/memory/memoryRebuild";
import { fetchActivatedSettingsCatalog, fetchPluginInventory } from "../../bridge/plugins/pluginSystemClient";
import {
  activeDisposers, buttonByLabel, clickButton, lifecycleOperations, setupSystemSurfaceFixtures,
} from "../system/composition/systemSurfaceFixtures";
import { ProductSurfaceHost } from "./SurfaceHost";
import { memoryInventory } from "./surfaceHost.test.fixture";

vi.mock("../workspace/composition/ShellCompositionWorkspace", () => ({ ShellCompositionWorkspace: () => null }));
vi.mock("../../bridge/plugins/pluginSystemClient", async importOriginal => ({
  ...await importOriginal<typeof import("../../bridge/plugins/pluginSystemClient")>(),
  fetchPluginInventory: vi.fn(), fetchActivatedSettingsCatalog: vi.fn(),
}));

describe("plugin navigation from Operational status", () => {
  setupSystemSurfaceFixtures();
  const pluginId = "example.image.provider";
  const settingsAction: OperationalAction = {
    id: "settings", label: "Open settings", kind: "settings", available: true, unavailableReason: null,
  };
  const viewAction: OperationalAction = { ...settingsAction, id: "view_plugin", label: "View plugin", kind: "plugin" };

  const profilesAction: OperationalAction = { ...settingsAction, id: "open_profiles", label: "Open profiles" };

  test.each([
    { name: "checked model", enabled: true, schema: true, action: profilesAction, opensModule: false },
    { name: "disabled plugin", enabled: false, schema: false, action: viewAction, opensModule: false },
    { name: "older settings action for a disabled plugin", enabled: false, schema: true, action: settingsAction, opensModule: false },
    { name: "enabled plugin without module settings", enabled: true, schema: false, action: settingsAction, opensModule: false },
    { name: "enabled module with settings", enabled: true, schema: true, action: settingsAction, opensModule: true },
  ])("$name opens its settings destination without performing recovery", async ({ enabled, schema, action, opensModule }) => {
    const inventory = memoryInventory();
    const other = inventory.entries[0]!;
    const plugin = { ...other, pluginId, name: "Image provider", enabled, lifecycleState: enabled ? "enabled" : "disabled",
      activated: enabled, runtimeLoaded: enabled, runtimeState: enabled ? "loaded" : "not_loaded" };
    vi.mocked(fetchPluginInventory).mockResolvedValue({ ...inventory, entries: [other, plugin] });
    vi.mocked(fetchActivatedSettingsCatalog).mockResolvedValue({
      lifecycleError: null, activationError: null, activatedPluginCount: enabled ? 2 : 1, settingsSchemaCount: Number(schema),
      schemas: schema ? [{ pluginId, schema: { properties: { size: { type: "string" } } } }] : [],
      connectionTypes: [], connectionTypeCount: 0,
    });
    const lifecycle = lifecycleOperations({});
    const settings = { listPluginSettings: vi.fn().mockResolvedValue({ snapshots: [] }), replacePluginSettings: vi.fn() };
    const observedAt = "2026-11-22T12:00:00Z";
    const operations: OperationalFailureOperations = {
      readOperationalStatus: vi.fn().mockResolvedValue({ mode: "alternate", unresolvedCount: 1, observedAt,
        nextCursor: null, failures: [{ id: "image-failure", revision: 1, pluginId, operation: "image.generate",
          title: "Operation unavailable", detail: "The selected resource is unavailable.", scopeLabel: "Affected operation",
          firstObservedAt: observedAt, lastObservedAt: observedAt, status: "unresolved", pendingRecovery: null, actions: [action] }] }),
      requestOperationalRecovery: vi.fn(), readOperationalFailureHistory: vi.fn(), acknowledgeReportingGap: vi.fn(),
    };
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => <ProductSurfaceHost agenticHost={undefined} onboarding={undefined}
      pluginLifecycle={lifecycle} pluginRegistries={undefined} pluginSettings={settings} operationalFailures={operations} />, host));

    clickButton(host, "Open System menu");
    clickButton(document.body, "Operational status");
    await vi.waitFor(() => expect(buttonByLabel(document.body, action.label).disabled).toBe(false));
    const button = buttonByLabel(document.body, action.label);
    expect(button.dataset.variant).toBe("quiet");
    button.click();
    if (action.id === "open_profiles") {
      const selected = '[role="tablist"][aria-label="Profile category"] [aria-selected="true"]';
      await vi.waitFor(() => expect(document.querySelector(selected)?.textContent).toBe("Run profiles"));
      expect(document.querySelector(".plugin-detail-dialog")).toBeNull();
    } else if (opensModule) {
      await vi.waitFor(() => expect(document.querySelector(".system-module-dialog h2")?.textContent).toBe(plugin.name));
      expect(document.querySelector(".plugin-detail-dialog")).toBeNull();
    } else {
      await vi.waitFor(() => expect(document.querySelector(".plugin-detail-dialog h2")?.textContent).toBe(plugin.name));
      if (!enabled) expect(buttonByLabel(document.querySelector(".plugin-detail-dialog")!, "Enable").disabled).toBe(false);
    }
    expect(document.body.textContent).not.toContain("Module settings are unavailable");
    expect(operations.requestOperationalRecovery).not.toHaveBeenCalled();
    expect(lifecycle.enablePlugin).not.toHaveBeenCalled();
    expect(lifecycle.disablePlugin).not.toHaveBeenCalled();
    expect(settings.replacePluginSettings).not.toHaveBeenCalled();
  });

  test("interrupted Memory rebuild warning reaches the affected collection, explains why it paused, cancels, and starts a fresh rebuild", async () => {
    const memoryPluginId = "ai.branespace.memory.default";
    const providerId = "memory.default.revectorize";
    const pausedJobId = "d2712d08-83bb-4c7e-92a4-b22d04b495c9";
    const freshJobId = "11111111-2222-4333-8444-555555555555";
    const approvalDigest = `sha256:${"b".repeat(64)}`;
    const inventory = memoryInventory();
    const memoryEntry = {
      ...inventory.entries[0]!,
      pluginId: memoryPluginId,
      name: "Branespace Memory",
      enabled: true,
      lifecycleState: "enabled",
      activated: true,
      runtimeLoaded: true,
      runtimeState: "loaded",
    };
    vi.mocked(fetchPluginInventory).mockResolvedValue({ ...inventory, entries: [memoryEntry] });
    vi.mocked(fetchActivatedSettingsCatalog).mockResolvedValue({
      lifecycleError: null, activationError: null, activatedPluginCount: 1, settingsSchemaCount: 0,
      schemas: [], connectionTypes: [], connectionTypeCount: 0,
    });
    const lifecycle = lifecycleOperations({});
    const settings = {
      listPluginSettings: vi.fn().mockResolvedValue({
        limit: 100, returnedCount: 1,
        snapshots: [{
          pluginId: memoryPluginId, pluginVersion: "1.0.0", manifestDigest: approvalDigest,
          revision: "mem-rev-1", createdAt: "2026-11-28T10:00:00Z", updatedAt: "2026-11-28T10:00:00Z",
          settings: {},
        }],
      }),
      replacePluginSettings: vi.fn(),
    };
    const readyPreview: MemoryRebuildPreview = {
      resultState: "ready",
      approvalDigest,
      sourceModelId: "embed-old",
      targetProviderId: "local.embed",
      targetModelId: "embed-new",
      externalEgress: false,
      latestJobId: pausedJobId,
      jobId: null,
      jobState: null,
    };
    let jobPhase: "paused" | "cancelled" | "completed" = "paused";
    const memoryRebuilds: MemoryRebuildOperations = {
      previewMemoryRebuild: vi.fn(async (req) => {
        if (jobPhase === "completed") {
          return {
            ...readyPreview,
            resultState: "compatible",
            sourceModelId: "embed-new",
            latestJobId: freshJobId,
          };
        }
        return { ...readyPreview, latestJobId: req.memoryScopeId === "research" ? pausedJobId : null };
      }),
      memoryRebuildStatus: vi.fn(async (jobId) => {
        if (jobId === pausedJobId) {
          return jobPhase === "paused"
            ? { jobId, jobState: "running", authorizationState: "active", pausedReason: "outcome_unconfirmed" as const }
            : { jobId, jobState: "cancelled", authorizationState: "invalidated", pausedReason: null };
        }
        return { jobId, jobState: "completed", authorizationState: "invalidated", pausedReason: null };
      }),
      cancelMemoryRebuild: vi.fn(async () => {
        jobPhase = "cancelled";
      }),
      startMemoryRebuild: vi.fn(async () => {
        jobPhase = "completed";
        return { ...readyPreview, resultState: "queued", jobId: freshJobId, jobState: "queued" };
      }),
    };
    const observedAt = "2026-11-28T12:00:00Z";
    const operations: OperationalFailureOperations = {
      readOperationalStatus: vi.fn(async () => jobPhase === "paused"
        ? {
            mode: "alternate" as const,
            unresolvedCount: 1,
            observedAt,
            nextCursor: null,
            failures: [{
              id: "memory-rebuild-failure",
              revision: 1,
              pluginId: memoryPluginId,
              operation: "memory.revectorize.v1",
              title: "Memory collection rebuild paused",
              detail: "An embedding step ended without a confirmed result, so this rebuild is paused to avoid repeating model work. Open the affected collection to cancel it and start a fresh rebuild.",
              scopeLabel: "Memory collection · research",
              firstObservedAt: observedAt,
              lastObservedAt: observedAt,
              status: "outcome_unknown" as const,
              pendingRecovery: null,
              navigationTarget: {
                kind: "memory_collection" as const,
                providerId,
                scopeId: "research",
                jobId: pausedJobId,
              },
              actions: [{
                id: "open_memory_collection",
                label: "Open Memory collection",
                kind: "settings" as const,
                available: true,
                unavailableReason: null,
              }],
            }],
          }
        : { mode: "normal" as const, unresolvedCount: 0, observedAt, nextCursor: null, failures: [] }),
      requestOperationalRecovery: vi.fn(),
      readOperationalFailureHistory: vi.fn(),
      acknowledgeReportingGap: vi.fn(),
    };

    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => (
      <ProductSurfaceHost
        agenticHost={undefined}
        onboarding={undefined}
        pluginLifecycle={lifecycle}
        pluginRegistries={undefined}
        pluginSettings={settings}
        memoryRebuilds={memoryRebuilds}
        operationalFailures={operations}
      />
    ), host));

    // 1. Open Operational Status from the System menu and inspect the paused rebuild warning.
    clickButton(host, "Open System menu");
    clickButton(document.body, "Operational status");
    await vi.waitFor(() => expect(buttonByLabel(document.body, "Open Memory collection").disabled).toBe(false));
    expect(document.body.textContent).toContain("Memory collection rebuild paused");
    expect(document.body.textContent).toContain("Memory collection · research");

    // 2. Follow the warning directly to Profiles → Memory collections for the affected collection.
    buttonByLabel(document.body, "Open Memory collection").click();
    const selectedTab = '[role="tablist"][aria-label="Profile category"] [aria-selected="true"]';
    await vi.waitFor(() => expect(document.querySelector(selectedTab)?.textContent).toBe("Memory collections"));
    await vi.waitFor(() => expect(document.body.textContent).toContain("Rebuild: paused (embedding outcome unconfirmed)."));
    expect(document.body.textContent).toContain("will not repeat model work automatically");
    expect(document.querySelector(".memory-collections [role='progressbar']")).toBeNull();
    expect(memoryRebuilds.previewMemoryRebuild).toHaveBeenCalledWith({
      memoryProviderId: providerId,
      memoryScopeId: "research",
      expectedSettingsRevision: "mem-rev-1",
    });

    // 3. Cancel the paused rebuild; the warning clears and the collection becomes ready to rebuild.
    buttonByLabel(document.body, "Cancel rebuild").click();
    await vi.waitFor(() => expect(buttonByLabel(document.body, "Approve and rebuild collection").disabled).toBe(false));
    expect(memoryRebuilds.cancelMemoryRebuild).toHaveBeenCalledWith(pausedJobId, expect.any(String));
    expect(document.body.textContent).toContain("Rebuild: cancelled.");

    // 4. Start a fresh rebuild and verify completion.
    buttonByLabel(document.body, "Approve and rebuild collection").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("no rebuild is needed"));
    expect(memoryRebuilds.startMemoryRebuild).toHaveBeenCalledWith({
      memoryProviderId: providerId,
      memoryScopeId: "research",
      expectedSettingsRevision: "mem-rev-1",
      approvalDigest,
      actionId: expect.any(String),
    });
    expect(document.body.textContent).toContain("Rebuild: completed.");
    expect(operations.requestOperationalRecovery).not.toHaveBeenCalled();
  });
});
