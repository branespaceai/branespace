import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { PluginInventory, PluginLifecycleProjection } from "../../../contracts/plugins/pluginSystem";
import type { PluginRegistryOperations, PluginRegistrySource } from "../../../contracts/plugins/pluginRegistry";
import { SystemPluginsPanel } from "../plugins/SystemPluginsPanel";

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
    button(host, "Check for updates").click();
    await vi.waitFor(() => expect(host.textContent).toContain("No newer versions found"));
    expect(host.querySelector(".plugin-card .br-badge:not(.plugin-activation-badge)")).toBeNull();
    expect(host.textContent).not.toContain("Installed version is newer");
    openDetails(host);
    const dialog = document.body.querySelector(".plugin-detail-dialog")!;
    expect(dialog.textContent).toContain("Installed version is newer: installed v1.0.0; registry v0.9.0");
    expect(dialog.textContent).toContain("No downgrade is needed");
    expect(dialog.textContent).not.toContain("Replace release");
    expect(action).not.toHaveBeenCalled();
  });

  test("shows a new registry version with no local source as unavailable for installation", async () => {
    const { host, action } = mount(plugin(), registry("2.0.0"));
    button(host, "Check for updates").click();
    await vi.waitFor(() => expect(host.querySelector(".plugin-card .br-badge:not(.plugin-activation-badge)")?.textContent).toBe("New version"));
    openDetails(host);
    const dialog = document.body.querySelector(".plugin-detail-dialog")!;
    expect(dialog.textContent).toContain("not available from a configured local source");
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
    button(host, "Check for updates").click();
    await vi.waitFor(() => expect(host.querySelector(".plugin-card .br-badge:not(.plugin-activation-badge)")?.textContent).toBe("New version"));
    setInventory(inventory({ ...entry, version: "2.0.0", sourceVersion: "2.0.0", lifecycleVersion: "2.0.0" }));
    expect(host.querySelector(".plugin-card .br-badge:not(.plugin-activation-badge)")).toBeNull();
    expect(host.textContent).not.toContain("Update check complete");
  });
});

function mount(entry: PluginLifecycleProjection, registryOperations?: PluginRegistryOperations) {
  const host = document.createElement("div"); document.body.append(host);
  const action = vi.fn();
  const [current, setInventory] = createSignal(inventory(entry));
  dispose = render(() => <SystemPluginsPanel inventory={current()} registryOperations={registryOperations}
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
