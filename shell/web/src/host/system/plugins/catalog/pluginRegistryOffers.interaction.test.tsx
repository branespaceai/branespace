import { createSignal } from "solid-js";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { PluginRegistryOperations, PluginRegistrySource } from "../../../../contracts/plugins/pluginRegistry";
import {
  button, buttonByAriaLabel, catalogPage, deferred, disposers, filterInput, inventory, plugin, registryOperations,
  registrySource, renderPanel, setInput,
} from "../manager/pluginManager.test.fixture";

const official = { ...registrySource(), sourceId: "official", displayName: "Official registry" };
const team = { ...registrySource(), sourceId: "team", displayName: "Team registry" };
const fresh = "ai.branespace.catalog.83";
const root = "a".repeat(64);

function setup(configured: PluginRegistrySource[], total = 84) {
  const [request, browse] = createSignal(0);
  const [active, show] = createSignal(true);
  const [connected, connect] = createSignal(true);
  const [local, setLocal] = createSignal(inventory(Array.from({ length: 26 }, (_, index) => ({
    ...plugin(index, { installed: index < 10 }), sourceOnly: index >= 17,
  }))));
  let sources = configured;
  const list = vi.fn<PluginRegistryOperations["listPluginRegistries"]>().mockImplementation(async () => ({
    sources, recommended: official, acquisitionAvailable: false, acquisitionUnavailableReason: "",
  }));
  const pages = vi.fn<PluginRegistryOperations["listPluginRegistryCatalog"]>().mockImplementation(async ({ sourceId, page = 1, pageSize = 50 }) => {
    const source = sources.find(entry => entry.sourceId === sourceId)!;
    const seed = catalogPage(source, "", "Published by " + source.displayName);
    const start = (page - 1) * pageSize;
    const items = Array.from({ length: Math.min(pageSize, Math.max(0, total - start)) }, (_, offset) => {
      const index = start + offset;
      return { ...seed.items[0], pluginId: index < 15 ? plugin(index).pluginId : "ai.branespace.catalog." + index,
        displayName: index === 83 ? "Shumbark Studio" : "Published plugin " + index };
    });
    return { ...seed, items, page, pageSize, total, totalPages: Math.ceil(total / pageSize) };
  });
  const denied = vi.fn().mockRejectedValue(new Error("Unexpected registry change"));
  const probe = vi.fn<NonNullable<PluginRegistryOperations["probeRegistryAcquisition"]>>()
    .mockImplementation(async input => ({ sourceId: input.sourceId, sourceRevision: input.expectedRevision, rootSha256: root }));
  const trust = vi.fn<NonNullable<PluginRegistryOperations["trustRegistryAcquisition"]>>().mockImplementation(async input => {
    sources = sources.map(s => s.sourceId === input.sourceId ? { ...s, revision: "confirmed", acquisitionAvailable: true } : s);
    return { sourceId: input.sourceId, sourceRevision: "confirmed" };
  });
  const pending = deferred<{ pluginId: string; version: string; runtimeReconciliation: string }>();
  const acquire = vi.fn<NonNullable<PluginRegistryOperations["acquireRegistryPlugin"]>>().mockReturnValue(pending.promise);
  const operations = { ...registryOperations({ listPluginRegistries: list, listPluginRegistryCatalog: pages,
    probePluginRegistry: denied, addPluginRegistry: denied, updatePluginRegistry: denied, deletePluginRegistry: denied }),
    probeRegistryAcquisition: probe, trustRegistryAcquisition: trust, acquireRegistryPlugin: acquire };
  const host = document.createElement("div");
  document.body.append(host);
  const lifecycle = vi.fn();
  const manage = vi.fn();
  renderPanel(host, local, lifecycle, operations, {
    get browseRequest() { return request(); }, get active() { return active(); },
    get registryOperations() { return connected() ? operations : undefined; },
    get authorityAvailable() { return connected(); },
    onManageRegistries: manage,
    onRegistryInstalled(id) { setLocal(old => inventory([...old.entries, { ...plugin(83, { installed: true }), pluginId: id, name: "Shumbark Studio" }])); },
  });
  const counts = () => ["all", "installed", "available"].map(name => filterInput(host, name).labels?.[0]?.querySelector(".br-tab-count")?.textContent);
  const find = (value: string) => setInput(host.querySelector('input[type="search"]'), value);
  return { host, browse, show, connect, setLocal, pages, list, pending, probe, trust, acquire, denied, lifecycle, counts, find, manage };
}

describe("the unified Plugins Manager", () => {
  beforeEach(() => vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} }));
  afterEach(() => { disposers.splice(0).reverse().forEach(dispose => dispose()); document.body.replaceChildren(); vi.unstubAllGlobals(); });

  test("browses every page in the manager, keeps searches local, and installs one reviewed release into Installed", async () => {
    const t = setup([official]);
    expect(t.counts()).toEqual(["26", "10", "7"]);
    expect(t.list).not.toHaveBeenCalled();
    t.browse(1);
    await vi.waitFor(() => expect(t.counts()).toEqual(["95", "10", "76"]));
    expect(t.pages.mock.calls.map(([r]) => [r.sourceId, r.page, r.pageSize, r.query])).toEqual([
      ["official", 1, 50, undefined], ["official", 2, 50, undefined],
    ]);
    filterInput(t.host, "available").click();
    t.find("Shumbark");
    expect(t.host.querySelectorAll(".plugin-card")).toHaveLength(1);
    button(t.host, "Review install").click();
    const details = () => document.querySelector<HTMLElement>(".plugin-detail-dialog")!;
    await vi.waitFor(() => expect(button(details(), "Install").disabled).toBe(true));
    expect(t.probe).not.toHaveBeenCalled();
    button(details(), "Check package signing root").click();
    await vi.waitFor(() => expect(details().textContent).toContain(root));
    button(details(), "Trust this signing root").click();
    await vi.waitFor(() => expect(button(details(), "Install").disabled).toBe(false));
    expect(t.trust.mock.calls).toEqual([[{ sourceId: "official", expectedRevision: official.revision, expectedRootSha256: root }]]);
    const install = button(details(), "Install");
    install.click(); install.click();
    expect(t.acquire.mock.calls).toEqual([[{ sourceId: "official", expectedRevision: "confirmed", pluginId: fresh, version: "1.0.0" }]]);
    t.pending.resolve({ pluginId: fresh, version: "1.0.0", runtimeReconciliation: "not_required" });
    await vi.waitFor(() => expect(details().textContent).toContain("Shumbark Studio is installed."));
    await vi.waitFor(() => expect(button(details(), "Enable").disabled).toBe(false));
    buttonByAriaLabel(details(), "Close plugin details").click();
    expect(t.counts()).toEqual(["95", "11", "75"]);
    expect(t.host.querySelectorAll(".plugin-card")).toHaveLength(0);
    filterInput(t.host, "installed").click();
    expect(t.host.querySelectorAll(".plugin-card")).toHaveLength(1);
    expect(t.pages).toHaveBeenCalledTimes(2);
    expect(t.lifecycle).not.toHaveBeenCalled();
    expect(t.denied).not.toHaveBeenCalled();
  });

  test("requires a source choice, skips disabled registries and keeps details through managed reconnect", async () => {
    const second = { ...team, revision: "team-3", acquisitionAvailable: true, acquisitionReady: true };
    const t = setup([official, second, { ...team, sourceId: "disabled", enabled: false }]);
    t.browse(1);
    await vi.waitFor(() => expect(t.counts()).toEqual(["95", "10", "76"]));
    t.find("Shumbark");
    expect(t.host.querySelectorAll(".plugin-card")).toHaveLength(1);
    button(t.host, "Choose source").click();
    const choice = document.querySelector<HTMLElement>('[role="dialog"]')!;
    expect(choice.textContent).toContain("Official registry");
    button(choice, "Team registry · Shumbark Studio v1.0.0").click();
    const details = () => document.querySelector<HTMLElement>(".plugin-detail-dialog")!;
    await vi.waitFor(() => expect(button(details(), "Install").disabled).toBe(false));
    button(details(), "Install").click();
    expect(t.acquire.mock.calls).toEqual([[{ sourceId: "team", expectedRevision: "team-3", pluginId: fresh, version: "1.0.0" }]]);
    expect(t.pages.mock.calls.map(([r]) => r.sourceId)).toEqual(["official", "official", "team", "team"]);
    expect(t.trust).not.toHaveBeenCalled();
    t.pending.resolve({ pluginId: fresh, version: "1.0.0", runtimeReconciliation: "managed_reconnect" });
    await vi.waitFor(() => expect(details().textContent).toContain("Core is reconnecting"));
    expect(() => button(details(), "Enable")).toThrow("Button not found: Enable");
    t.connect(false);
    expect(details().textContent).toContain("Core is reconnecting");
    const installed = { ...plugin(83, { installed: true }), pluginId: fresh, name: "Shumbark Studio" };
    const next = { ...inventory([installed]), runtimeGenerationId: "10000000-0000-4000-8000-000000000002" };
    t.setLocal(next);
    expect(() => button(details(), "Enable")).toThrow("Button not found: Enable");
    t.setLocal({ ...next, entries: [{ ...installed, lifecycleVersion: "2.0.0", sourceVersion: "2.0.0" }] });
    t.connect(true);
    expect(() => button(details(), "Enable")).toThrow("Button not found: Enable");
    t.setLocal(next);
    await vi.waitFor(() => expect(button(details(), "Enable").disabled).toBe(false));
    expect(t.lifecycle).not.toHaveBeenCalled();
    button(details(), "Enable").click();
    expect(t.lifecycle.mock.calls).toEqual([[installed, "enable"]]);
    expect(t.acquire).toHaveBeenCalledOnce();
  });

  test("keeps local inventory available during an outage, with an explicit retry", async () => {
    const t = setup([official, team]);
    t.pages.mockRejectedValueOnce(new Error("offline"));
    t.browse(1);
    await vi.waitFor(() => expect(t.counts()).toEqual(["95+", "10", "76+"]));
    expect(t.host.textContent).toContain("Official registry");
    filterInput(t.host, "installed").click();
    expect(t.host.querySelectorAll(".plugin-card")).toHaveLength(10);
    button(t.host, "Retry registry listings").click();
    await vi.waitFor(() => expect(t.counts()).toEqual(["95", "10", "76"]));
    expect(t.acquire).not.toHaveBeenCalled();
  });

  test("cancels a hidden panel's reads and ignores late replies until a new explicit visit", async () => {
    const t = setup([official]);
    const pending = deferred<Awaited<ReturnType<PluginRegistryOperations["listPluginRegistryCatalog"]>>>();
    t.pages.mockReturnValueOnce(pending.promise);
    t.browse(1);
    await vi.waitFor(() => expect(t.pages).toHaveBeenCalledOnce());
    t.show(false);
    expect(t.pages.mock.calls[0][0].signal?.aborted).toBe(true);
    pending.resolve(catalogPage(official, fresh, "stale"));
    t.show(true);
    await Promise.resolve();
    expect(t.counts()).toEqual(["26", "10", "7"]);
    expect(t.pages).toHaveBeenCalledOnce();
    t.browse(2);
    await vi.waitFor(() => expect(t.counts()).toEqual(["95", "10", "76"]));
  });

  test("continues a large source explicitly and ignores the unconfigured registry recommendation", async () => {
    const big = setup([official], 201);
    big.browse(1);
    await vi.waitFor(() => expect(big.counts()).toEqual(["211+", "10", "192+"]));
    button(big.host, "Load more registry plugins").click();
    await vi.waitFor(() => expect(big.counts()).toEqual(["212", "10", "193"]));
    expect(big.pages.mock.calls.map(([r]) => r.page)).toEqual([1, 2, 3, 4, 5]);
    const none = setup([]);
    none.browse(1);
    await vi.waitFor(() => expect(button(none.host, "Manage registries")).toBeDefined());
    button(none.host, "Manage registries").click();
    expect(none.manage).toHaveBeenCalledOnce();
    expect(none.pages).not.toHaveBeenCalled();
  });
});
