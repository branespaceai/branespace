import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { PluginInventory, PluginLifecycleProjection } from "../../../contracts/plugins/pluginSystem";

import { HEALTH_QUERY_DEADLINE_MS, SystemHealthPanel } from "./SystemHealthPanel";

describe("SystemHealthPanel typed Core projection", () => {
  beforeEach(() => {
    document.body.replaceChildren();
  });

  test("renders the shared loading indicator while Core health is pending", async () => {
    const pendingStatus = deferred<Response>();
    const fetchImpl = vi.fn<typeof fetch>().mockReturnValue(pendingStatus.promise);
    vi.stubGlobal("fetch", fetchImpl);
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => <SystemHealthPanel />, host);

    await waitFor(() => fetchImpl.mock.calls.length === 1);
    const indicator = host.querySelector<HTMLElement>(".ui-loading-indicator");
    expect(indicator?.getAttribute("role")).toBe("status");
    expect(indicator?.textContent).toBe(
      "Reading current node health from Core…",
    );
    expect(host.querySelector(".system-health")?.getAttribute("aria-busy")).toBe(
      "true",
    );

    pendingStatus.resolve(jsonResponse({ healthy: true, checks: [] }));
    await waitFor(() => host.textContent?.includes("Healthy"));
    expect(host.querySelector(".ui-loading-indicator")).toBeNull();
    dispose();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });

  test("renders bounded safe check identity and state without free-form detail", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      jsonResponse({
        healthy: true,
        checks: [
          {
            name: "database",
            state: "pass",
            detail: "/private/path/must-not-render",
          },
          {
            name: "brane registry",
            state: "pass",
            detail: "private configuration detail",
          },
        ],
      }),
    );
    vi.stubGlobal("fetch", fetchImpl);
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => <SystemHealthPanel />, host);

    await waitFor(() => host.dataset.unused === undefined && host.textContent?.includes("Healthy"));
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    expect(host.querySelector(".system-health")?.getAttribute("data-node-health-state"))
      .toBe("healthy");
    expect(host.textContent).toContain("Database");
    expect(host.textContent).toContain("Brane registry");
    expect(host.textContent).not.toContain("Live Core projection");
    expect(host.textContent).not.toContain("/private/path");
    expect(host.textContent).not.toContain("private configuration");
    expect(host.querySelector("table.ui-key-value-table")).not.toBeNull();
    expect(host.querySelector(".system-inventory__table, thead")).toBeNull();
    expect([...host.querySelectorAll("th[scope=row]")].map((row) => row.textContent))
      .toEqual(["Database", "Brane registry"]);
    expect(
      host.querySelectorAll('[aria-label="Node health checks"] tbody tr'),
    ).toHaveLength(2);
    expect(
      host.querySelector('[data-state="pass"] .system-health__status')
        ?.textContent,
    ).toBe("Pass");

    dispose();
  });

  test("presents failed checks in the shared warning alert and refreshes on request", async () => {
    const fetchImpl = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        jsonResponse({
          healthy: false,
          checks: [
            { name: "database", state: "fail", detail: "private" },
            { name: "plugin runtime", state: "warn", detail: "private" },
          ],
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          healthy: true,
          checks: [{ name: "database", state: "pass", detail: "private" }],
        }),
      );
    vi.stubGlobal("fetch", fetchImpl);
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => <SystemHealthPanel />, host);

    await waitFor(() => host.textContent?.includes("Installation checks need attention"));
    const notice = host.querySelector(".ui-alert--warning[role=status]");
    expect(notice?.querySelector(".ui-alert__icon svg")).not.toBeNull();
    expect(notice?.textContent).toContain("1 check failed; 1 check has a warning.");
    expect(host.querySelector('tr[data-state="fail"] .br-badge[data-tone="danger"]')?.textContent).toBe("Fail");
    expect(fetchImpl).toHaveBeenCalledTimes(1);

    button(host, "Refresh node health").click();
    await waitFor(() => host.textContent?.includes("1 of 1 checks pass"));
    expect(fetchImpl).toHaveBeenCalledTimes(2);

    dispose();
  });

  test("identifies blocked plugins and opens the exact plugin without exposing raw diagnostics", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse({
      healthy: false,
      checks: [{ name: "activation preflight", state: "fail", detail: "private source path" }],
    }));
    vi.stubGlobal("fetch", fetchImpl);
    const onOpenOperationalStatus = vi.fn();
    const onOpenPlugins = vi.fn();
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => <SystemHealthPanel onOpenOperationalStatus={onOpenOperationalStatus}
      operationalIssueCount={2} inventory={inventory([
        blockedPlugin("probe", "System Runtime Probe", "source_manifest_missing"),
        blockedPlugin("conflict", "Conflicting plugin", "source_manifest_conflict"),
        blockedPlugin("dependent", "Dependent plugin", "required_capability_unavailable"),
        { ...blockedPlugin("contracts", "Contract definitions", "activation_manifest_invalid"), sourceOnly: true },
        { ...blockedPlugin("disabled", "Disabled plugin", "source_manifest_missing"), enabled: false, preflightState: "skipped" },
      ])} onOpenPlugins={onOpenPlugins} />, host);

    await waitFor(() => host.textContent?.includes("1 check failed."));
    expect(host.textContent).not.toContain("0 warning");
    expect(host.textContent).not.toContain("private source path");
    const notice = host.querySelector(".system-health__notice")!;
    expect(notice.textContent).toContain("System Runtime Probe");
    expect(notice.textContent).toContain("ai.branespace.probe");
    expect(notice.textContent).toContain("Source files are missing");
    expect(notice.textContent).toContain("disable it in Plugins Manager");
    expect(notice.textContent).toContain("Leave bundled and Registry files in place");
    expect(notice.textContent).toContain("A required capability is unavailable");
    expect(notice.textContent).toContain("This source supplies shared contract definitions and needs no activation");
    expect(notice.textContent).not.toContain("The plugin manifest is invalid");
    expect(notice.textContent).not.toContain("Disabled plugin");
    expect(notice.textContent).not.toContain("Operational status");
    const header = host.querySelector(".system-health > header")!;
    const operationalButton = [...header.querySelectorAll("button")].find((item) => item.textContent === "Operational status (2 issues)")!;
    expect(operationalButton.closest(".system-health__actions"))
      .toBe(button(host, "Refresh node health").closest(".system-health__actions"));
    operationalButton.click();
    expect(onOpenOperationalStatus).toHaveBeenCalledOnce();
    button(notice, "Open System Runtime Probe in Plugins Manager").click();
    expect(onOpenPlugins).toHaveBeenLastCalledWith("ai.branespace.probe");
    button(notice, "Open Conflicting plugin in Plugins Manager").click();
    expect(onOpenPlugins).toHaveBeenLastCalledWith("ai.branespace.conflict");
    button(notice, "Open Dependent plugin in Plugins Manager").click();
    expect(onOpenPlugins).toHaveBeenLastCalledWith("ai.branespace.dependent");
    const info = button(host, "About node health");
    expect(document.getElementById(info.getAttribute("aria-describedby")!)?.textContent)
      .toContain("Normal law does not mean every installation check has passed");
    expect(fetchImpl).toHaveBeenCalledOnce();
    dispose();
  });

  test("keeps live operational counts in the toolbar even when health is healthy and handles unavailable status", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ healthy: true, checks: [] })));
    const [count, setCount] = createSignal(0);
    const [unavailable, setUnavailable] = createSignal(false);
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => <SystemHealthPanel onOpenOperationalStatus={() => {}}
      operationalIssueCount={count()} operationalStatusUnavailable={unavailable()} />, host);
    await waitFor(() => host.textContent?.includes("Healthy"));
    expect(host.textContent).toContain("Operational status (0 issues)");
    setCount(1);
    expect(host.textContent).toContain("Operational status (1 issue)");
    setUnavailable(true);
    expect(host.textContent).toContain("Operational status (unavailable)");
    expect(host.textContent).not.toContain("Operational status (1 issue)");
    dispose();
  });

  test("does not misattribute a failed check when plugin diagnostics are pending, unavailable, or have changed", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ healthy: false,
      checks: [{ name: "activation preflight", state: "fail", detail: "private" }] })));
    const [loading, setLoading] = createSignal(true);
    const [plugins, setPlugins] = createSignal<PluginInventory>();
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => <SystemHealthPanel inventory={plugins()} inventoryLoading={loading()} />, host);
    await waitFor(() => host.textContent?.includes("Reading plugin diagnostics"));
    setLoading(false);
    expect(host.textContent).toContain("Plugin diagnostics are unavailable");
    setPlugins(inventory([]));
    expect(host.textContent).toContain("does not identify a blocked plugin");
    expect(host.querySelector(".system-health__plugins")).toBeNull();
    dispose();
  });

  test("reloads when opened or refreshed globally and ignores a stale hidden request", async () => {
    const pending = deferred<Response>();
    const fetchImpl = vi.fn<typeof fetch>()
      .mockReturnValueOnce(pending.promise)
      .mockImplementation(async () => jsonResponse({ healthy: true, checks: [{ name: "database", state: "pass", detail: "safe" }] }));
    vi.stubGlobal("fetch", fetchImpl);
    const [active, setActive] = createSignal(false);
    const [refreshKey, setRefreshKey] = createSignal(0);
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => <SystemHealthPanel active={active()} refreshKey={refreshKey()} />, host);
    expect(fetchImpl).not.toHaveBeenCalled();
    setActive(true);
    await waitFor(() => fetchImpl.mock.calls.length === 1);
    const signal = fetchImpl.mock.calls[0]?.[1]?.signal;
    setActive(false);
    expect(signal?.aborted).toBe(true);
    setActive(true);
    await waitFor(() => host.textContent?.includes("Healthy"));
    pending.resolve(jsonResponse({ healthy: false, checks: [{ name: "database", state: "fail", detail: "old" }] }));
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(host.textContent).not.toContain("Installation checks need attention");
    setRefreshKey(1);
    await waitFor(() => fetchImpl.mock.calls.length === 3 && host.textContent?.includes("Healthy"));
    setActive(false);
    setRefreshKey(2);
    expect(fetchImpl).toHaveBeenCalledTimes(3);
    dispose();
  });

  test("aborts at the deadline, renders no raw failure, and aborts on disposal", async () => {
    vi.useFakeTimers();
    const signals: AbortSignal[] = [];
    const fetchImpl = vi.fn<typeof fetch>((_input, init) => {
      const signal = init?.signal;
      if (signal instanceof AbortSignal) signals.push(signal);
      return new Promise((_resolve, reject) => {
        signal?.addEventListener("abort", () => reject(new DOMException("private", "AbortError")));
      });
    });
    vi.stubGlobal("fetch", fetchImpl);
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => <SystemHealthPanel />, host);

    await vi.advanceTimersByTimeAsync(HEALTH_QUERY_DEADLINE_MS);
    await vi.runAllTicks();
    expect(signals[0]?.aborted).toBe(true);
    expect(host.textContent).toContain("Node health is temporarily unavailable");
    expect(host.textContent).not.toContain("private");

    button(host, "Refresh node health").click();
    await vi.runAllTicks();
    expect(signals).toHaveLength(2);
    dispose();
    expect(signals[1]?.aborted).toBe(true);
  });

  test("rejects oversized or duplicate check inventories as unavailable", async () => {
    for (const checks of [
      Array.from({ length: 65 }, (_value, index) => ({
        name: `check-${index}`,
        state: "pass",
        detail: "private",
      })),
      [
        { name: "database", state: "pass", detail: "private" },
        { name: "database", state: "warn", detail: "private" },
      ],
    ]) {
      const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
        jsonResponse({ healthy: false, checks }),
      );
      vi.stubGlobal("fetch", fetchImpl);
      const host = document.createElement("div");
      document.body.append(host);
      const dispose = render(() => <SystemHealthPanel />, host);

      await waitFor(() => host.textContent?.includes("temporarily unavailable"));
      expect(host.querySelector('[aria-label="Node health checks"]')).toBeNull();

      dispose();
      host.remove();
    }
  });
});

function blockedPlugin(id: string, name: string, code: string): PluginLifecycleProjection {
  return { pluginId: `ai.branespace.${id}`, name, version: "1.0.0", sourceDiscovered: false,
    sourceVersion: null, sourceManifestDigest: null, installed: true, lifecycleVersion: "1.0.0",
    lifecycleState: "enabled", enabled: true, activated: false, runtimeLoaded: false,
    preflightState: "blocked", preflightBlockers: [{ code, detail: "private source path" }],
    runtimeState: null, runtimeDetail: null };
}

function inventory(entries: readonly PluginLifecycleProjection[]): PluginInventory {
  return { runtimeGenerationId: "generation", sourceDiscoveredCount: 0, sourceErrorCount: 0,
    sourceConflictCount: 0, lifecycleRecordCount: entries.length, lifecycleError: null, activationError: null,
    runtimeSourceErrorCount: 0, runtimeSourceConflictCount: 0, runtimeLifecycleError: null,
    runtimeActivationError: null, runtimeStarted: true, activatedRuntimeIdentityOmittedCount: 0,
    activatedRuntimeIdentities: [], entries };
}

function button(root: ParentNode, label: string): HTMLButtonElement {
  const found = root.querySelector<HTMLButtonElement>(
    `button[aria-label="${label}"]`,
  );
  if (found === null) throw new Error(`missing button: ${label}`);
  return found;
}

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function deferred<T>(): {
  readonly promise: Promise<T>;
  readonly resolve: (value: T | PromiseLike<T>) => void;
} {
  let resolve!: (value: T | PromiseLike<T>) => void;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

async function waitFor(predicate: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 100; attempt += 1) {
    if (predicate()) return;
    await new Promise((resolve) => window.setTimeout(resolve, 0));
  }
  throw new Error("condition was not met");
}
