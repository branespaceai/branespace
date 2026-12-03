import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { PluginRegistryOperations, PluginRegistrySource } from "../../../../contracts/plugins/pluginRegistry";
import {
  button, buttonByAriaLabel, catalogPage, deferred, disposers, filterInput, inventory, plugin, registryOperations, registrySource,
  renderPanel, selectedFilter, setInput,
} from "../manager/pluginManager.test.fixture";

const official = {
  ...registrySource(), kind: "official" as const, sourceId: "official", displayName: "Official Branespace Registry",
  baseUrl: "https://registry.branespace.ai", allowInsecureHttp: false,
};
const team = { ...registrySource(), sourceId: "team", displayName: "Team registry" };
const overlap = plugin(0).pluginId;
const remoteOnly = "ai.branespace.example.remote";

function sources(list: readonly PluginRegistrySource[]) {
  return {
    recommended: official, acquisitionAvailable: false,
    acquisitionUnavailableReason: "No signing root has been confirmed.", sources: list,
  };
}

function setup(configured: readonly PluginRegistrySource[], options: {
  emptyLocal?: boolean;
  acquire?: PluginRegistryOperations["acquireRegistryPlugin"];
} = {}) {
  const listPluginRegistries = vi.fn<PluginRegistryOperations["listPluginRegistries"]>().mockResolvedValue(sources(configured));
  const listPluginRegistryCatalog = vi.fn<PluginRegistryOperations["listPluginRegistryCatalog"]>()
    .mockImplementation(async ({ sourceId, query }) => {
      const source = configured.find((item) => item.sourceId === sourceId)!;
      const page = catalogPage(source, query ? remoteOnly : overlap, `Published by ${source.displayName}`);
      const items = query ? page.items : [page.items[0], ...Array.from({ length: 23 }, (_, index) => ({
        ...page.items[0], pluginId: `ai.branespace.catalog.${index}`, displayName: `Catalog plugin ${index}`,
      }))];
      return { ...page, items, pageSize: 24, total: query ? 1 : 84, totalPages: query ? 1 : 4 };
    });
  const mutate = vi.fn().mockRejectedValue(new Error("Unexpected registry change"));
  const operations = {
    ...registryOperations({ listPluginRegistries, listPluginRegistryCatalog, probePluginRegistry: mutate,
      addPluginRegistry: mutate, updatePluginRegistry: mutate, deletePluginRegistry: mutate }),
    probeRegistryAcquisition: mutate, trustRegistryAcquisition: mutate, acquireRegistryPlugin: options.acquire ?? mutate,
  };
  const local = inventory(Array.from({ length: options.emptyLocal ? 0 : 26 }, (_, index) => ({
    ...plugin(index, { installed: index < 10 }), sourceOnly: index >= 17, lifecycleVersion: index < 10 ? "0.9.0" : null,
  })));
  const host = document.createElement("div");
  document.body.append(host);
  const onAction = vi.fn();
  const onManageRegistries = vi.fn();
  renderPanel(host, local, onAction, operations, { onManageRegistries });
  return { host, onAction, onManageRegistries, listPluginRegistries, listPluginRegistryCatalog, mutate };
}

function catalog() {
  const dialog = document.querySelector<HTMLElement>(".registry-subdialog");
  if (!dialog) throw new Error("No registry catalog opened in Plugins Manager");
  return dialog;
}

describe("registry discovery inside Plugins Manager", () => {
  beforeEach(() => vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} }));
  afterEach(() => {
    disposers.splice(0).reverse().forEach((dispose) => dispose());
    document.body.replaceChildren();
    vi.unstubAllGlobals();
  });

  test("opens the selected registry's complete published count alongside the scoped 26/10/7 local inventory", async () => {
    const { host, listPluginRegistryCatalog, mutate, onAction } = setup([official, team]);
    const counts = () => ["all", "installed", "available"].map((name) =>
      filterInput(host, name).labels?.[0]?.querySelector(".br-tab-count")?.textContent);
    expect(counts()).toEqual(["26", "10", "7"]);
    expect.soft(host.querySelector(".plugin-filter-group")?.getAttribute("aria-label")).toBe("Plugins on this device");
    expect.soft(host.textContent).toContain("On this device");
    expect.soft([...host.querySelectorAll("button")].some((item) => item.textContent?.trim() === "Registry catalog")).toBe(true);
    filterInput(host, "available").click();
    await vi.waitFor(() => expect(button(host, "Browse Official Branespace Registry")).toBeDefined());
    expect(button(host, "Browse Team registry")).toBeDefined();
    expect(listPluginRegistryCatalog).not.toHaveBeenCalled();

    const browse = button(host, "Browse Official Branespace Registry");
    browse.click();
    await vi.waitFor(() => expect(catalog().textContent).toContain("84 plugins"));
    expect(catalog().textContent).toContain(overlap);
    expect(catalog().querySelectorAll(".plugin-card")).toHaveLength(24);
    const installedCard = buttonByAriaLabel(catalog(), `Open details for ${overlap}`);
    expect(installedCard.closest("article")?.textContent).toContain("Installed on this device · v0.9.0");
    expect(installedCard.closest("article")?.textContent).toContain("v1.0.0 · stable");
    expect(catalog().textContent).toContain("Check package signing root");
    installedCard.click();
    const details = document.querySelector<HTMLElement>(".plugin-detail-dialog")!;
    expect(button(details, "Install").disabled).toBe(true);
    button(details, "Install").click();
    buttonByAriaLabel(details, "Close plugin details").click();
    await vi.waitFor(() => expect(document.activeElement).toBe(installedCard));
    expect(listPluginRegistryCatalog.mock.calls.map(([request]) => [request.sourceId, request.query])).toEqual([["official", ""]]);
    button(catalog(), "Close").click();
    await vi.waitFor(() => expect(document.activeElement).toBe(browse));
    expect(selectedFilter(host)?.value).toBe("available");
    expect(counts()).toEqual(["26", "10", "7"]);
    expect(mutate).not.toHaveBeenCalled();
    expect(onAction).not.toHaveBeenCalled();
  });

  test("submits one reviewed release from the explicitly chosen trusted source and no activation or grants", async () => {
    const trusted = { ...team, revision: "team-revision-3", acquisitionAvailable: true, acquisitionReady: true };
    const pending = deferred<{ pluginId: string; version: string; runtimeReconciliation: string }>();
    const acquire = vi.fn<NonNullable<PluginRegistryOperations["acquireRegistryPlugin"]>>().mockReturnValue(pending.promise);
    const { host, mutate, onAction } = setup([official, trusted], { acquire });
    filterInput(host, "available").click();
    await vi.waitFor(() => expect(button(host, "Browse Team registry")).toBeDefined());
    button(host, "Browse Team registry").click();
    await vi.waitFor(() => expect(catalog().textContent).toContain("Catalog plugin 12"));
    buttonByAriaLabel(catalog(), "Open details for Catalog plugin 12").click();
    const details = document.querySelector<HTMLElement>(".plugin-detail-dialog")!;
    const install = button(details, "Install");
    expect(acquire).not.toHaveBeenCalled();
    expect(install.disabled).toBe(false);
    install.click();
    expect(install.disabled).toBe(true);
    install.click();
    expect(acquire.mock.calls).toEqual([[{
      sourceId: trusted.sourceId, expectedRevision: trusted.revision, pluginId: "ai.branespace.catalog.12", version: "1.0.0",
    }]]);
    pending.resolve({ pluginId: "ai.branespace.catalog.12", version: "1.0.0", runtimeReconciliation: "not_required" });
    await vi.waitFor(() => expect(details.textContent).toContain("Catalog plugin 12 is installed."));
    expect(onAction).not.toHaveBeenCalled();
    expect(mutate).not.toHaveBeenCalled();
  });

  test("sends a local search only to the chosen enabled source and keeps identically named listings separate", async () => {
    const disabled = { ...team, sourceId: "disabled", displayName: "Disabled registry", enabled: false };
    const { host, listPluginRegistryCatalog, mutate, onAction } = setup([team, official, disabled]);
    const search = host.querySelector<HTMLInputElement>('input[type="search"]');
    setInput(search, "remote");
    await vi.waitFor(() => expect(button(host, "Search Team registry")).toBeDefined());
    expect(host.textContent).toContain("No installed plugins match");
    expect(host.textContent).not.toContain("Search Disabled registry");
    expect(listPluginRegistryCatalog).not.toHaveBeenCalled();
    for (const source of [team, official]) {
      button(host, `Search ${source.displayName}`).click();
      await vi.waitFor(() => expect(catalog().textContent).toContain(remoteOnly));
      expect(catalog().textContent).toContain(`Published by ${source.displayName}`);
      expect(catalog().querySelector<HTMLInputElement>(".registry-catalog-search input")?.value).toBe("remote");
      button(catalog(), "Close").click();
      expect(search?.value).toBe("remote");
    }
    expect(listPluginRegistryCatalog.mock.calls.map(([r]) => [r.sourceId, r.query, r.page])).toEqual([
      ["team", "remote", 1], ["official", "remote", 1],
    ]);
    expect(onAction).not.toHaveBeenCalled();
    expect(mutate).not.toHaveBeenCalled();
  });

  test("keeps local cards available when the chosen catalog is offline and refreshes the local source list explicitly", async () => {
    const { host, listPluginRegistryCatalog, listPluginRegistries, mutate } = setup([official]);
    listPluginRegistryCatalog.mockRejectedValueOnce(new Error("Registry offline"));
    button(host, "Registry catalog").click();
    await vi.waitFor(() => expect(button(host, "Browse Official Branespace Registry")).toBeDefined());
    button(host, "Browse Official Branespace Registry").click();
    await vi.waitFor(() => expect(catalog().textContent).toContain("Registry offline"));
    button(catalog(), "Close").click();
    expect(selectedFilter(host)?.value).toBe("installed");
    expect(host.querySelectorAll(".plugin-card")).toHaveLength(10);
    listPluginRegistries.mockResolvedValue(sources([]));
    button(host, "Refresh sources").click();
    await vi.waitFor(() => expect(host.textContent).toContain("No enabled registries."));
    expect(host.textContent).not.toContain("Browse Official Branespace Registry");
    expect(listPluginRegistryCatalog).toHaveBeenCalledTimes(1);
    expect(mutate).not.toHaveBeenCalled();
  });

  test("offers normal source management from an empty workspace without contacting an unregistered recommendation", async () => {
    const { host, onManageRegistries, listPluginRegistries, listPluginRegistryCatalog, mutate } = setup([], { emptyLocal: true });
    expect(host.textContent).toContain("No plugin projections are available.");
    button(host, "Registry catalog").click();
    await vi.waitFor(() => expect(host.textContent).toContain("No enabled registries."));
    expect(host.textContent).not.toContain("Browse Official Branespace Registry");
    button(host, "Manage registries").click();
    expect(onManageRegistries).toHaveBeenCalledOnce();
    expect(listPluginRegistries).toHaveBeenCalledOnce();
    expect(listPluginRegistryCatalog).not.toHaveBeenCalled();
    expect(mutate).not.toHaveBeenCalled();
  });

  test("keeps local inventory usable when trusted registry operations are unavailable", () => {
    const host = document.createElement("div");
    document.body.append(host);
    renderPanel(host, inventory([plugin(0, { installed: true })]));
    button(host, "Registry catalog").click();
    expect(host.textContent).toContain("Open the Shell from Branespace Core to browse registries.");
    expect(host.querySelectorAll(".plugin-card")).toHaveLength(1);
    expect(host.textContent).not.toContain("Browse Official Branespace Registry");
  });
});
