import { createSignal, type JSX } from "solid-js";
import { render } from "solid-js/web";
import { DialogWindow } from "@brane-uikit";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type {
  ContractProfileCatalog,
  PluginInventory,
  PluginLifecycleProjection,
} from "../../../contracts/plugins/pluginSystem";
import { SystemOverviewPanel } from "./SystemOverviewPanel";

const disposers: Array<() => void> = [];

describe("System overview charts", () => {
  beforeEach(() => {
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      callback(0);
      return 1;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.stubGlobal("ResizeObserver", class {
      observe() {}
      unobserve() {}
      disconnect() {}
    });
  });

  afterEach(() => {
    for (const dispose of disposers.splice(0)) dispose();
    document.body.replaceChildren();
    vi.unstubAllGlobals();
  });

  test("counts each known plugin once, including missing sources and unknown installation state", () => {
    const current = inventory([
      plugin("running", { installed: true, activated: true, runtimeLoaded: true }),
      plugin("definitions", { installed: true, activated: true }),
      plugin("missing-source", { installed: true, sourceDiscovered: false }),
      plugin("available"),
      plugin("unknown", { installed: null }),
      plugin("restart-pending", { installed: true, runtimeLoaded: true }),
    ]);
    const host = mount(() => <SystemOverviewPanel inventory={current}
      inventoryError={undefined} settingsCatalog={undefined} profiles={undefined} loading={false} />);

    expect(metricValues(host)).toEqual(["5", "4", "2", "2", "—", "—"]);
    const chart = host.querySelector<HTMLElement>('[aria-label="Known plugins by state"]')!;
    expect(chart.querySelector(".br-pie__center strong")?.textContent).toBe("6");
    expect(legendValues(chart)).toEqual([
      ["Running", "2"],
      ["Activated without runtime", "1"],
      ["Installed, inactive", "1"],
      ["Not installed", "1"],
      ["Status unavailable", "1"],
    ]);
    expect(host.textContent).toContain("Branespace restart required");
    expect(host.textContent).not.toContain("Browser state is a disposable projection");
  });

  test("groups capability profiles by plugin without losing totals and refreshes the chart", () => {
    const [catalog, setCatalog] = createSignal(profiles([9, 6, 4, 2, 1]));
    const host = mount(() => <SystemOverviewPanel
      inventory={inventory(Array.from({ length: 5 }, (_, index) => plugin(`publisher-${index}`)))}
      inventoryError={undefined} settingsCatalog={undefined} profiles={catalog()} loading={false} />);
    const chart = host.querySelector<HTMLElement>('[aria-label="Capability profiles by plugin"]')!;

    expect(legendValues(chart)).toEqual([
      ["Plugin publisher-0", "9"], ["Plugin publisher-1", "6"],
      ["Plugin publisher-2", "4"], ["Other plugins", "3"],
    ]);
    expect(chart.querySelector(".br-pie__center strong")?.textContent).toBe("22");
    expect(metricValues(host).at(-1)).toBe("22");

    setCatalog(profiles([0, 1]));
    expect(legendValues(chart)).toEqual([["Plugin publisher-1", "1"]]);
    expect(chart.querySelector(".br-pie__center strong")?.textContent).toBe("1");
    expect(metricValues(host).at(-1)).toBe("1");
  });

  test("distinguishes loading and unavailable data from a successful empty inventory", () => {
    const [current, setCurrent] = createSignal<PluginInventory>();
    const [loading, setLoading] = createSignal(true);
    const [error, setError] = createSignal<string>();
    const host = mount(() => <SystemOverviewPanel inventory={current()}
      inventoryError={error()} settingsCatalog={undefined} profiles={undefined} loading={loading()} />);

    expect(metricValues(host)).toEqual(["—", "—", "—", "—", "—", "—"]);
    expect(host.textContent).toContain("Loading plugin data…");
    expect(host.querySelector(".br-pie")).toBeNull();

    setLoading(false);
    setError("Could not read plugin inventory.");
    expect(host.textContent).toContain("Plugin data is unavailable.");
    expect(host.querySelector('[role="alert"]')?.textContent).toBe("Could not read plugin inventory.");

    setError(undefined);
    setCurrent(inventory([]));
    expect(metricValues(host).slice(0, 4)).toEqual(["0", "0", "0", "0"]);
    expect(host.querySelector(".br-pie__center strong")?.textContent).toBe("0");
    expect(host.querySelector(".br-pie__slice")?.getAttribute("d")).toBe("");
    expect(host.textContent).not.toContain("NaN");
    expect(host.querySelector('[role="alert"]')).toBeNull();
  });

  test("supports keyboard tooltips on chart legends and dismisses them with Escape", async () => {
    mount(() => <DialogWindow title="Settings" onClose={() => {}}>
      <SystemOverviewPanel inventory={inventory([plugin("available")])}
        inventoryError={undefined} settingsCatalog={undefined} profiles={undefined} loading={false} />
    </DialogWindow>);
    await vi.waitFor(() => expect(document.activeElement?.getAttribute("aria-label")).toBe("Close"));
    const trigger = document.querySelector<HTMLButtonElement>('.br-pie__legend-row[aria-label="Not installed: 1, 100%"]')!;
    trigger.focus();
    await vi.waitFor(() => expect(trigger.hasAttribute("aria-describedby")).toBe(true));
    const tooltip = document.getElementById(trigger.getAttribute("aria-describedby")!)!;
    // Kobalte defers hiding content outside the modal until the next frame.
    await new Promise(resolve => window.setTimeout(resolve, 0));
    expect(tooltip.getAttribute("role")).toBe("tooltip");
    expect(tooltip.textContent).toContain("Not installed");
    expect(tooltip.textContent).toContain("100%");
    expect(tooltip.closest(".br-card")).toBeNull();
    expect(tooltip.closest('[aria-hidden="true"]')).toBeNull();
    expect(document.querySelectorAll(".br-pie__slice[data-active]")).toHaveLength(1);
    trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await vi.waitFor(() => expect(tooltip.isConnected).toBe(false));
    expect(document.activeElement).toBe(trigger);
  });
});

function mount(view: () => JSX.Element): HTMLElement {
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(render(view, host));
  return host;
}

function metricValues(host: HTMLElement): Array<string | null> {
  return [...host.querySelectorAll(".system-overview-stat strong")].map(element => element.textContent);
}

function legendValues(chart: HTMLElement): Array<Array<string | null | undefined>> {
  return [...chart.querySelectorAll(".br-pie__legend-row")].map(row => [
    row.querySelector(".br-pie__legend-name")?.textContent,
    row.querySelector("strong")?.textContent,
  ]);
}

function plugin(id: string, overrides: Partial<PluginLifecycleProjection> = {}): PluginLifecycleProjection {
  return {
    pluginId: id, name: `Plugin ${id}`, version: "1.0.0", sourceDiscovered: true,
    sourceVersion: "1.0.0", sourceManifestDigest: null, installed: false,
    lifecycleVersion: null, lifecycleState: null, enabled: false, activated: false,
    runtimeLoaded: false, preflightState: null, preflightBlockers: [],
    runtimeState: null, runtimeDetail: null, ...overrides,
  };
}

function inventory(entries: PluginLifecycleProjection[]): PluginInventory {
  return {
    runtimeGenerationId: "test", sourceDiscoveredCount: entries.filter(entry => entry.sourceDiscovered).length,
    sourceErrorCount: 0, sourceConflictCount: 0,
    lifecycleRecordCount: entries.filter(entry => entry.installed).length,
    lifecycleError: null, activationError: null, runtimeSourceErrorCount: 0,
    runtimeSourceConflictCount: 0, runtimeLifecycleError: null, runtimeActivationError: null,
    runtimeStarted: true, activatedRuntimeIdentityOmittedCount: 0,
    activatedRuntimeIdentities: [], entries,
  };
}

function profiles(counts: number[]): ContractProfileCatalog {
  return {
    structurallyValid: true, allReferencesResolved: true,
    profiles: counts.flatMap((count, publisher) => Array.from({ length: count }, (_, index) => ({
      profileId: `profile-${publisher}-${index}`, contractId: `contract-${publisher}`,
      capabilityName: `capability-${publisher}`, stewardPluginId: `publisher-${publisher}`,
      mediaType: "application/json", contractDigest: "test",
      requestSchemaId: "request", responseSchemaId: "response",
    }))),
  };
}
