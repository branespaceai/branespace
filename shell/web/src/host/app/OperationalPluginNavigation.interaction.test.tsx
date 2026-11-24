import { render } from "solid-js/web";
import { describe, expect, test, vi } from "vitest";
import type { OperationalAction, OperationalFailureOperations } from "../../bridge/operational/types";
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
});
