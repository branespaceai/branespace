import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import * as systemClient from "../../../../bridge/plugins/pluginSystemClient";
import { ApiClientError } from "../../../../bridge/transport/apiClient";
import type { PluginRegistryCatalogPage, PluginRegistryOperations } from "../../../../contracts/plugins/pluginRegistry";
import { buttonByLabel, deferred, registryOperations } from "../../../onboarding/wizard/onboarding.test.fixture";
import { SystemSurface } from "../../composition/SystemSurface";
import { activeDisposers, lifecycleOperations, setupSystemSurfaceFixtures } from "../../composition/systemSurfaceFixtures";
import { plugin, verifiedInventory } from "../manager/pluginManager.test.fixture";
import { RegistryManager } from "./RegistryManager";
import { RegistryCatalogDialog } from "./RegistryPresentation";
import { createRegistryManagerController } from "./registryManagerController";

type Browse = PluginRegistryOperations["listPluginRegistryCatalog"];
const original = "registry_source_00000000000000000000000000000001";
const second = "registry_source_00000000000000000000000000000002";
let dispose: (() => void) | undefined;

afterEach(() => {
  dispose?.();
  document.body.replaceChildren();
});

function catalog({ sourceId, page = 1, pageSize = 24, query = "" }: Parameters<Browse>[0]): PluginRegistryCatalogPage {
  const items = Array.from({ length: 84 }, (_, i) => ({
    pluginId: `ai.example.plugin.${i + 1}`, displayName: `Plugin ${i + 1}`,
    summary: i < 30 ? "Small collection" : "", currentVersion: "1.0", releaseChannel: "stable" as const,
    publisherId: "example", publisherName: "Example", publisherVerification: "unverified" as const,
    trustMode: "sandbox-only" as const, verification: "unverified" as const, categories: [],
  })).filter(item => item.summary.includes(query));
  return {
    registryId: "ai.example.registry", sourceId, page, pageSize, total: items.length,
    totalPages: Math.max(1, Math.ceil(items.length / pageSize)), acquisitionAvailable: false,
    items: items.slice((page - 1) * pageSize, page * pageSize),
  };
}

async function setup() {
  const ops = registryOperations();
  const list = await ops.listPluginRegistries();
  const listPluginRegistryCatalog = vi.fn<Browse>(async request => catalog(request));
  const acquireRegistryPlugin = vi.fn();
  const trustRegistryAcquisition = vi.fn();
  dispose = render(() => <RegistryManager context="system" operations={{ ...ops,
    listPluginRegistries: async () => ({ ...list, sources: [
      ...list.sources, { ...list.sources[0]!, sourceId: second, displayName: "Second registry" },
    ] }), listPluginRegistryCatalog, acquireRegistryPlugin, trustRegistryAcquisition,
  }} />, document.body);
  const click = (name: string) => buttonByLabel(document.body, name).click();
  await vi.waitFor(() => expect(buttonByLabel(document.body, "Browse catalog: Official Branespace Registry")).toBeTruthy());
  expect(listPluginRegistryCatalog).not.toHaveBeenCalled();
  click("Browse catalog: Official Branespace Registry");
  await shown(1, 4);
  return { browse: listPluginRegistryCatalog, click, acquireRegistryPlugin, trustRegistryAcquisition };
}

async function shown(page: number, pages: number) {
  await vi.waitFor(() => expect(document.querySelector(".registry-catalog__summary")?.textContent)
    .toContain(`Page ${page} of ${pages}`));
}

function draft(value: string) {
  const field = document.querySelector<HTMLInputElement>(".registry-catalog-search input")!;
  field.value = value;
  field.dispatchEvent(new Event("input", { bubbles: true }));
}

describe("Settings registry installation", () => {
  setupSystemSurfaceFixtures();

  test("installs the companion skill on first click after Studio, reconnect and visiting Skills", async ({ onTestFinished }) => {
    const ops = registryOperations();
    const list = await ops.listPluginRegistries();
    let source = list.sources[0]!;
    const version = "0.0.59";
    const studio = "ai.branespace.shumbark";
    const skill = "ai.branespace.skill.shumbark";
    const root = "484c9c34471559f54b74294570343a7c31931a7a17bf876e91c1417b479d3eab";
    const seed = catalog({ sourceId: original }).items[0]!;
    const items = [
      { ...seed, pluginId: studio, displayName: "Shumbark Studio 3D", currentVersion: version },
      { ...seed, pluginId: skill, displayName: "Shumbark Studio 3D scenes", currentVersion: version },
      { ...seed, displayName: "Another release" },
    ];
    const [connected, setConnected] = createSignal(true);
    let current = verifiedInventory([]);
    const read = vi.spyOn(systemClient, "fetchPluginInventory").mockImplementation(async () => current);
    onTestFinished(() => read.mockRestore());
    const browse = vi.fn<Browse>(async ({ sourceId, pageSize = 24, query }) => {
      const shown = query === "shumbark" ? items.slice(0, 2) : items;
      return { sourceId, registryId: source.registryId, page: 1, totalPages: 1, total: shown.length, pageSize,
        acquisitionAvailable: source.acquisitionAvailable, items: shown };
    });
    const acquire = vi.fn<NonNullable<PluginRegistryOperations["acquireRegistryPlugin"]>>(async input => {
      if (input.expectedRevision !== source.revision) throw new ApiClientError("Source changed", "http", 409);
      source = { ...source, revision: "after-" + input.pluginId };
      return { pluginId: input.pluginId, version: input.version, sourceRevision: source.revision, runtimeReconciliation: "managed_reconnect" };
    });
    const registries: PluginRegistryOperations = {
      ...ops, listPluginRegistries: async () => ({ ...list, sources: [source] }),
      listPluginRegistryCatalog: browse, acquireRegistryPlugin: acquire,
      probeRegistryAcquisition: async () => ({ sourceId: original, sourceRevision: source.revision, rootSha256: root }),
      trustRegistryAcquisition: async input => {
        expect(input).toEqual({ sourceId: original, expectedRevision: source.revision, expectedRootSha256: root });
        source = { ...source, revision: "trusted", acquisitionAvailable: true, acquisitionReady: true };
        return { sourceId: original, sourceRevision: source.revision };
      },
    };
    const installed = (index: number, enabled = false, activated = false) => ({
      ...plugin(index, { installed: true, enabled, activated, runtimeLoaded: activated }),
      runtimeReconciliationRequired: false,
      pluginId: items[index]!.pluginId, name: items[index]!.displayName, version, lifecycleVersion: version, sourceVersion: version,
    });
    const change = async (operation: "enable" | "activate") => {
      const activate = operation === "activate";
      current = { ...verifiedInventory([installed(0, true, activate)]), runtimeGenerationId: current.runtimeGenerationId };
      return { operation, pluginId: studio, version, state: "enabled", activated: activate || null,
        alreadyApplied: false, manifestDigest: null, runtimeArtifactRevision: null, failureCode: null,
        failureDetail: null, runtimeReconciliation: "not_required" as const };
    };
    const lifecycle = { ...lifecycleOperations({ enablePlugin: () => change("enable"), activatePlugin: () => change("activate") }),
      skills: { list: async () => [], read: vi.fn(), save: vi.fn() } };
    activeDisposers.push(render(() => <SystemSurface pluginSettings={undefined} pluginLifecycle={connected() ? lifecycle : undefined}
      pluginRegistries={connected() ? registries : undefined} sectionRequest={{ id: 1, section: "registries" }} />, document.body));
    const click = async (name: string, root: ParentNode = document.body) => {
      await vi.waitFor(() => expect(buttonByLabel(root, name).disabled).toBe(false));
      buttonByLabel(root, name).click();
    };
    const open = "Browse catalog: Official Branespace Registry";
    async function install(index: number, expectedRevision: string) {
      const item = items[index]!;
      await click("Open details for " + item.displayName);
      await click("Install", document.querySelector(".plugin-detail-dialog")!);
      expect(acquire).toHaveBeenCalledTimes(index + 1);
      expect(acquire).toHaveBeenLastCalledWith({ sourceId: original, expectedRevision, pluginId: item.pluginId, version });
      await vi.waitFor(() => expect(document.body.textContent).toContain("Core is reconnecting"));
      setConnected(false);
      current = { ...verifiedInventory([...current.entries, installed(index)]), runtimeGenerationId: "next-" + index };
      setConnected(true);
      await vi.waitFor(() => expect(document.querySelector("#system-panel-plugins")?.hasAttribute("hidden")).toBe(false));
      await vi.waitFor(() => expect(document.querySelector(".plugin-detail-dialog")?.textContent).toContain("Enable"));
      return document.querySelector(".plugin-detail-dialog")!;
    }

    await click(open);
    await click("Check package signing root");
    await vi.waitFor(() => expect(document.querySelector('[aria-label="Confirm registry signing root"]')?.textContent).toContain(root));
    await click("Trust this signing root");
    const details = await install(0, "trusted");
    await click("Enable", details);
    await click("Activate", details);
    await click("Confirm activation", details);
    await vi.waitFor(() => expect(details.querySelector(".plugin-status-chip")?.textContent).toBe("Active"));
    await click("Close plugin details", details);
    await click("Skills", document.querySelector("#system-panel-plugins")!);
    await vi.waitFor(() => expect(document.querySelector('.plugin-sections__panel:not([hidden])')?.textContent).toContain("No enabled skills yet"));
    await click("Registries");
    expect(document.querySelector("#system-panel-registries")?.hasAttribute("hidden")).toBe(false);
    await click(open);
    draft("shumbark");
    await click("Search", document.querySelector(".registry-catalog-search")!);
    await vi.waitFor(() => expect(browse.mock.calls.at(-1)?.[0].query).toBe("shumbark"));
    const companion = await install(1, "after-" + studio);
    await click("Close plugin details", companion);

    await click("Registries");
    await click(open);
    await click("Open details for Another release");
    source = { ...source, revision: "external-change" };
    await click("Install", document.querySelector(".plugin-detail-dialog")!);
    await vi.waitFor(() => expect(document.querySelector(".plugin-detail-dialog")?.textContent).toContain("command was not retried"));
    expect(acquire).toHaveBeenCalledTimes(3);
  });
});

test("opens an explicitly selected source with the initial search in its first request", async () => {
  const operations = registryOperations();
  const source = (await operations.listPluginRegistries()).sources[0]!;
  const browse = vi.fn<Browse>(async request => catalog(request));
  dispose = render(() => {
    const manager = createRegistryManagerController({
      context: "system", operations: { ...operations, listPluginRegistryCatalog: browse },
    });
    return <>
      <button type="button" disabled={manager.busy()}
        onClick={() => manager.openCatalog(source, "Small")}>Browse the Small collection</button>
      <RegistryCatalogDialog manager={manager} />
    </>;
  }, document.body);
  const choose = buttonByLabel(document.body, "Browse the Small collection");
  await vi.waitFor(() => expect(choose.disabled).toBe(false));
  expect(browse).not.toHaveBeenCalled();
  choose.click();
  await shown(1, 2);
  expect(document.querySelector<HTMLInputElement>(".registry-catalog-search input")!.value).toBe("Small");
  expect(browse.mock.calls.map(([r]) => [r.sourceId, r.page, r.query])).toEqual([[source.sourceId, 1, "Small"]]);
});

test("browses 84 remote items to both boundaries and searches from page one without changing package trust", async () => {
  const { browse, click, acquireRegistryPlugin, trustRegistryAcquisition } = await setup();
  expect(buttonByLabel(document.body, "Previous page").disabled).toBe(true);
  draft("Small");
  for (const page of [2, 3, 4]) {
    click("Next page");
    await shown(page, 4);
  }
  expect(document.querySelectorAll(".plugin-card")).toHaveLength(12);
  expect(buttonByLabel(document.body, "Open details for Plugin 84")).toBeTruthy();
  expect(buttonByLabel(document.body, "Next page").disabled).toBe(true);
  click("Next page");
  click("Previous page");
  await shown(3, 4);
  click("Search");
  await shown(1, 2);
  click("Next page");
  await shown(2, 2);
  expect(document.querySelectorAll(".plugin-card")).toHaveLength(6);
  draft("absent"); click("Search");
  await shown(1, 1);
  expect(document.body.textContent).toContain("No plugins match this search.");
  draft(""); click("Search");
  await shown(1, 4);
  expect(browse.mock.calls.map(([r]) => [r.page, r.query])).toEqual([
    [1, ""], [2, ""], [3, ""], [4, ""], [3, ""], [1, "Small"], [2, "Small"], [1, "absent"], [1, ""],
  ]);
  expect(browse.mock.calls.every(([r]) => r.pageSize === 24 && r.sourceId === original)).toBe(true);
  expect(acquireRegistryPlugin).not.toHaveBeenCalled();
  expect(trustRegistryAcquisition).not.toHaveBeenCalled();
});

test("a submitted search and a source switch each discard a superseded page", async () => {
  const { browse, click } = await setup();
  const oldPage = deferred<PluginRegistryCatalogPage>();
  browse.mockReturnValueOnce(oldPage.promise);
  click("Next page");
  const previous = browse.mock.calls.at(-1)![0];
  expect(buttonByLabel(document.body, "Next page").getAttribute("aria-disabled")).toBe("true");
  click("Next page");
  expect(browse).toHaveBeenCalledTimes(2);
  draft("Small"); click("Search");
  await shown(1, 2);
  expect(previous.signal?.aborted).toBe(true);
  oldPage.resolve(catalog(previous));
  await oldPage.promise;
  await shown(1, 2);

  const oldSource = deferred<PluginRegistryCatalogPage>();
  browse.mockReturnValueOnce(oldSource.promise);
  click("Next page");
  const priorSource = browse.mock.calls.at(-1)![0];
  click("Close");
  click("Browse catalog: Second registry");
  await shown(1, 4);
  expect(browse.mock.calls.at(-1)![0]).toMatchObject({sourceId: second, page: 1, query: ""});
  expect(priorSource.signal?.aborted).toBe(true);
  oldSource.reject(new Error("Old source error"));
  await oldSource.promise.catch(() => {});
  expect(document.body.textContent).not.toContain("Old source error");
  expect(document.body.textContent).toContain("Second registry catalog");
});

test("keeps the previous page after failure and recovers when the catalog shrinks", async () => {
  const { browse, click } = await setup();
  click("Next page");
  await shown(2, 4);
  browse.mockRejectedValueOnce(new Error("Catalog temporarily unavailable"));
  click("Next page");
  await vi.waitFor(() => expect(document.querySelector('[role="alert"]')?.textContent).toContain("try the page again"));
  await shown(2, 4);
  expect(buttonByLabel(document.body, "Open details for Plugin 25")).toBeTruthy();

  browse.mockImplementation(async request => ({
    ...catalog(request),
    total: 1, totalPages: 1,
    items: request.page === 1 ? catalog(request).items.slice(0, 1) : [],
  }));
  click("Next page");
  await vi.waitFor(() => expect(document.body.textContent).toContain("Page 3 is no longer available"));
  expect(buttonByLabel(document.body, "Next page").disabled).toBe(true);
  click("Previous page");
  await shown(1, 1);
  expect(document.querySelectorAll(".plugin-card")).toHaveLength(1);
  expect(browse.mock.calls.map(([r]) => r.page)).toEqual([1, 2, 3, 3, 1]);
});
