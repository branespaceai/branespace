import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import type { PluginRegistryCatalogPage, PluginRegistryOperations } from "../../../../contracts/plugins/pluginRegistry";
import { buttonByLabel, deferred, registryOperations } from "../../../onboarding/wizard/onboarding.test.fixture";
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
