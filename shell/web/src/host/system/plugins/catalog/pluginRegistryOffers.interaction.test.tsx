import { createRoot, createSignal } from "solid-js";
import { ApiClientError } from "../../../../bridge/transport/apiClient";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { PluginRegistryOperations, PluginRegistrySource } from "../../../../contracts/plugins/pluginRegistry";
import { advanceSource, createPluginRegistryOffers } from "./pluginRegistryOffers";
import {
  button, buttonByAriaLabel, catalogPage, choosePluginOption, deferred, disposers, filterInput, inventory, plugin, registryOperations,
  registrySource, renderPanel, setInput,
} from "../manager/pluginManager.test.fixture";

const official = {
  ...registrySource(), sourceId: "official", displayName: "Official registry", kind: "official" as const,
  registryId: "ai.branespace.registry.official", baseUrl: "https://registry.branespace.ai",
  apiBaseUrl: "https://registry.branespace.ai/api/registry/v1", allowInsecureHttp: false,
};
const team = { ...registrySource(), sourceId: "team", displayName: "Team registry" };
const fresh = "ai.branespace.catalog.83";
const root = "484c9c34471559f54b74294570343a7c31931a7a17bf876e91c1417b479d3eab";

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
  type Acquire = NonNullable<PluginRegistryOperations["acquireRegistryPlugin"]>;
  const pending = deferred<Awaited<ReturnType<Acquire>>>();
  const acquire = vi.fn<Acquire>().mockReturnValue(pending.promise);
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

  const verified = { ...official, acquisitionReady: true, acquisitionAvailable: true };
  const bundled = { ...plugin(0, { installed: true, enabled: true }), sourceVersion: "0.9.0", lifecycleVersion: "0.9.0", bundledStarter: true };

  test("advances only matching source snapshots and preserves each listing's identity", () => {
    const identityDigest = "sha256:" + "a".repeat(64);
    const rows = [official, { ...official, sourceId: "another" }, { ...official, identityDigest },
      { ...official, revision: "later" }].map(source => ({ source }));
    const next = { ...verified, revision: "confirmed" };
    expect(advanceSource(rows, { ...official }, { ...next, displayName: "unrelated" }))
      .toEqual([{ source: next }, ...rows.slice(1)]);
    expect(advanceSource(rows, official, { ...next, sourceId: "another" })).toEqual(rows);
    expect(advanceSource(rows, official, { ...next, identityDigest })).toEqual(rows);
  });

  test("keeps a confirmed revision while a second registry is still loading", async () => {
    const pending = deferred<ReturnType<typeof catalogPage>>();
    const operations = registryOperations({
      listPluginRegistries: async () => ({
        sources: [official, team], recommended: official, acquisitionAvailable: false, acquisitionUnavailableReason: "",
      }),
      listPluginRegistryCatalog: async ({ sourceId }) => sourceId === team.sourceId
        ? pending.promise : catalogPage(official, fresh, ""),
    });
    const catalog = createRoot(dispose => {
      disposers.push(dispose);
      return createPluginRegistryOffers(() => operations);
    });
    const reading = catalog.load();
    await vi.waitFor(() => expect(catalog.sources()).toHaveLength(1));
    const confirmed = { ...verified, revision: "confirmed" };
    catalog.updateSource(official, confirmed);
    pending.resolve(catalogPage(team, fresh, ""));
    await reading;
    expect(catalog.offers().get(fresh)?.releases.map(row => row.source)).toEqual([confirmed, team]);
  });

  async function reviewStarter(source: PluginRegistrySource = verified, latest = source, via = "catalog") {
    const t = setup([source]);
    t.setLocal(inventory([bundled]));
    if (via === "Check for updates") {
      choosePluginOption(document.body, via);
      await vi.waitFor(() => expect(t.host.textContent).toContain("Update check complete"));
      expect(t.pages.mock.calls[0][0].query).toBe(bundled.pluginId);
    } else {
      t.browse(1);
      await vi.waitFor(() => expect(t.pages).toHaveBeenCalledTimes(2));
    }
    buttonByAriaLabel(t.host, "Open details for Plugin 0").click();
    const review = button(document.body, "Review registry release");
    if (latest !== source) t.list.mockImplementation(async () => ({ sources: [latest], recommended: official, acquisitionAvailable: true, acquisitionUnavailableReason: "" }));
    review.click();
    await vi.waitFor(() => expect(document.querySelectorAll(".plugin-detail-dialog")).toHaveLength(2));
    return t;
  }

  test("reviews the exact bundled release and chooses the official replacement once", async () => {
    const t = await reviewStarter();
    expect(document.body.textContent).toContain("Replace bundled v0.9.0 with v1.0.0 from Official registry.");
    const confirm = await vi.waitFor(() => button(document.body, "Replace release"));
    expect(t.acquire).not.toHaveBeenCalled();
    t.acquire.mockRejectedValueOnce(new ApiClientError("HTTP 422", "http", 422));
    confirm.click(); confirm.click();
    expect(t.acquire.mock.calls).toEqual([[{ sourceId: verified.sourceId, expectedRevision: verified.revision,
      pluginId: bundled.pluginId, version: "1.0.0", replaceStarter: {
        expectedSourceVersion: "0.9.0", expectedSourceManifestDigest: bundled.sourceManifestDigest,
        expectedLifecycleVersion: "0.9.0", expectedLifecycleState: "enabled",
      } }]]);
    expect(t.trust).not.toHaveBeenCalled();
    expect(t.lifecycle).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Core rejected this replacement."));
    expect(document.body.textContent).not.toContain("outcome may be unknown");
    expect(t.acquire).toHaveBeenCalledOnce();
  });

  test("requires explicit signing-root trust and reads the replacement from a fresh generation", async () => {
    const t = await reviewStarter({ ...verified, acquisitionAvailable: false });
    expect((await vi.waitFor(() => button(document.body, "Replace release"))).disabled).toBe(true);
    button(document.body, "Check package signing root").click();
    (await vi.waitFor(() => button(document.body, "Trust this signing root"))).click();
    await vi.waitFor(() => expect(button(document.body, "Replace release").disabled).toBe(false));
    expect(t.acquire).not.toHaveBeenCalled();
    button(document.body, "Replace release").click();
    expect(t.acquire.mock.calls[0]?.[0].expectedRevision).toBe("confirmed");
    t.pending.resolve({ pluginId: bundled.pluginId, version: "1.0.0", sourceRevision: "installed", runtimeReconciliation: "managed_reconnect" });
    await vi.waitFor(() => expect(document.body.textContent).toContain("Core is reconnecting"));
    const next = { ...inventory([{ ...bundled, sourceVersion: "1.0.0", lifecycleVersion: "1.0.0" }]), runtimeGenerationId: "new-generation" };
    t.setLocal(next);
    expect(document.body.textContent).toContain("Core is reconnecting");
    t.setLocal({ ...next, entries: [{ ...next.entries[0]!, bundledStarter: false }] });
    await vi.waitFor(() => expect(document.body.textContent).not.toContain("Core is reconnecting"));
    expect(t.acquire).toHaveBeenCalledOnce();
    expect(t.lifecycle).not.toHaveBeenCalled();
  });

  test("can review a bundled replacement after another plugin installs and reconnects", async () => {
    const t = setup([official]);
    t.setLocal(inventory([bundled]));
    t.browse(1);
    t.find("Shumbark");
    (await vi.waitFor(() => button(t.host, "Review install"))).click();
    (await vi.waitFor(() => button(document.body, "Check package signing root"))).click();
    (await vi.waitFor(() => button(document.body, "Trust this signing root"))).click();
    await vi.waitFor(() => expect(button(document.body, "Install").disabled).toBe(false));
    button(document.body, "Install").click();
    expect(t.acquire).toHaveBeenCalledOnce();
    expect(t.acquire.mock.calls[0]?.[0].expectedRevision).toBe("confirmed");
    t.pending.resolve({ pluginId: fresh, version: "1.0.0", sourceRevision: "installed", runtimeReconciliation: "managed_reconnect" });
    await vi.waitFor(() => expect(document.body.textContent).toContain("Core is reconnecting"));
    t.connect(false);
    t.list.mockResolvedValue({ sources: [{ ...verified, revision: "installed" }], recommended: official,
      acquisitionAvailable: true, acquisitionUnavailableReason: "" });
    const installed = { ...plugin(83, { installed: true }), pluginId: fresh, name: "Shumbark Studio" };
    t.setLocal({ ...inventory([bundled, installed]), runtimeGenerationId: "new-generation" });
    t.connect(true);
    await vi.waitFor(() => expect(button(document.body, "Enable").disabled).toBe(false));
    buttonByAriaLabel(document.body, "Close plugin details").click();
    t.find("Plugin 0");
    buttonByAriaLabel(t.host, "Open details for Plugin 0").click();
    button(document.body, "Review registry release").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Replace bundled v0.9.0 with v1.0.0"));
    expect(button(document.body, "Replace release").disabled).toBe(false);
    expect(t.acquire).toHaveBeenCalledOnce();
    expect(t.pages).toHaveBeenCalledTimes(2);
  });

  test.each(["catalog", "Check for updates"])("%s keeps a confirmed signing root for the next review but refuses a later source change", async via => {
    const source = { ...verified, acquisitionAvailable: false };
    const t = await reviewStarter(source, source, via);
    (await vi.waitFor(() => button(document.body, "Check package signing root"))).click();
    (await vi.waitFor(() => button(document.body, "Trust this signing root"))).click();
    await vi.waitFor(() => expect(button(document.body, "Replace release").disabled).toBe(false));
    const reopen = () => {
      button(button(document.body, "Replace release").closest(".plugin-detail-dialog")!, "Close").click();
      button(document.body, "Review registry release").click();
    };
    reopen();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Replace bundled v0.9.0 with v1.0.0"));
    expect(button(document.body, "Replace release").disabled).toBe(false);
    t.list.mockResolvedValue({ sources: [{ ...verified, revision: "elsewhere" }], recommended: official,
      acquisitionAvailable: true, acquisitionUnavailableReason: "" });
    reopen();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Refresh Plugins and review the release again."));
    expect(() => button(document.body, "Replace release")).toThrow();
    expect(t.trust).toHaveBeenCalledOnce();
    expect(t.acquire).not.toHaveBeenCalled();
  });

  test("a new published version invalidates the open review until the user reviews it again", async () => {
    const t = await reviewStarter();
    const previousButton = await vi.waitFor(() => button(document.body, "Replace release"));
    const next = catalogPage(verified, bundled.pluginId, "A newer release");
    t.pages.mockResolvedValue({ ...next, items: [{ ...next.items[0]!, currentVersion: "1.1.0" }] });
    t.browse(2);
    await vi.waitFor(() => expect(document.body.textContent).toContain("review the current releases."));
    expect(() => button(document.body, "Replace release")).toThrow();
    previousButton.click();
    expect(t.acquire).not.toHaveBeenCalled();
    button(document.body, "Close").click();
    expect(t.acquire).not.toHaveBeenCalled();
  });

  test("a changed bundled manifest invalidates the open replacement review", async () => {
    const t = await reviewStarter();
    const previousButton = await vi.waitFor(() => button(document.body, "Replace release"));
    t.setLocal(inventory([{ ...bundled, sourceManifestDigest: `sha256:${"f".repeat(64)}` }]));
    expect(document.body.textContent).toContain("Refresh Plugins and review the release again.");
    previousButton.click();
    expect(t.acquire).not.toHaveBeenCalled();
  });

  test.each([
    [team, team, "Only the official Branespace Registry"],
    [verified, { ...verified, revision: "changed" }, "Refresh Plugins and review the release again."],
  ] as const)("keeps an ineligible registry release read-only", async (source, latest, reason) => {
    const t = await reviewStarter(source, latest);
    await vi.waitFor(() => expect(document.body.textContent).toContain(reason));
    expect(() => button(document.body, "Replace release")).toThrow();
    expect(() => button(document.body, "Install")).toThrow();
    button(document.body, "Close").click();
    expect(t.acquire).not.toHaveBeenCalled();
    expect(t.trust).not.toHaveBeenCalled();
  });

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
    const review = details().querySelector('[aria-label="Confirm registry signing root"]')!;
    const reference = review.querySelector("a")!;
    expect(review.textContent).toContain("Official Branespace Registry");
    expect(review.textContent).toContain(official.baseUrl);
    expect(review.textContent).toContain("OFFICIAL_ROOT_SHA256");
    expect(reference.href).toBe("https://github.com/branespaceai/branespace/blob/ccd01ca01730a0224f64ddfeeb42cca58e214bd9/branespace/app/services/extensions/registry_acquisition/sources.py#L25");
    expect(reference.rel).toBe("noopener noreferrer");
    expect(reference.target).toBe("_blank");
    expect(button(details(), "Install").disabled).toBe(true);
    expect(t.trust).not.toHaveBeenCalled();
    expect(t.acquire).not.toHaveBeenCalled();
    button(details(), "Trust this signing root").click();
    await vi.waitFor(() => expect(button(details(), "Install").disabled).toBe(false));
    expect(t.trust.mock.calls).toEqual([[{ sourceId: "official", expectedRevision: official.revision, expectedRootSha256: root }]]);
    const install = button(details(), "Install");
    install.click(); install.click();
    expect(t.acquire.mock.calls).toEqual([[{ sourceId: "official", expectedRevision: "confirmed", pluginId: fresh, version: "1.0.0" }]]);
    t.pending.resolve({ pluginId: fresh, version: "1.0.0", sourceRevision: "installed", runtimeReconciliation: "not_required" });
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

  test("closing an unverified official root requires an explicit new check on reopening", async () => {
    const t = await reviewStarter({ ...verified, acquisitionAvailable: false });
    const unverified = "f".repeat(64);
    t.probe.mockResolvedValueOnce({ sourceId: team.sourceId, sourceRevision: official.revision, rootSha256: root });
    (await vi.waitFor(() => button(document.body, "Check package signing root"))).click();
    await vi.waitFor(() => expect(button(document.body, "Check package signing root").disabled).toBe(false));
    expect(document.querySelector('[aria-label="Confirm registry signing root"]')).toBeNull();
    t.probe.mockResolvedValueOnce({ sourceId: official.sourceId, sourceRevision: official.revision, rootSha256: unverified });
    (await vi.waitFor(() => button(document.body, "Check package signing root"))).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain(unverified));
    expect(document.body.textContent).toContain("close this dialog");
    const replace = button(document.body, "Replace release");
    expect(replace.disabled).toBe(true);
    button(replace.closest(".plugin-detail-dialog")!, "Close").click();
    expect(document.querySelector('[aria-label="Confirm registry signing root"]')).toBeNull();
    button(document.body, "Review registry release").click();
    const check = await vi.waitFor(() => button(document.body, "Check package signing root"));
    expect(document.body.textContent).not.toContain(unverified);
    expect(button(document.body, "Replace release").disabled).toBe(true);
    expect(t.probe).toHaveBeenCalledTimes(2);
    expect(t.pages).toHaveBeenCalledTimes(2);
    check.click();
    await vi.waitFor(() => expect(document.body.textContent).toContain(root));
    expect(t.probe).toHaveBeenCalledTimes(3);
    expect(t.trust).not.toHaveBeenCalled();
    expect(t.acquire).not.toHaveBeenCalled();
    expect(t.lifecycle).not.toHaveBeenCalled();
  });

  test("a custom registry using the official display name has no official reference and can be declined", async () => {
    const baseUrl = "https://registry.branespace.ai.example";
    const t = setup([{ ...team, displayName: official.displayName, baseUrl, apiBaseUrl: baseUrl + "/api/registry/v1",
      allowInsecureHttp: false }]);
    t.browse(1);
    await vi.waitFor(() => expect(t.counts()).toEqual(["95", "10", "76"]));
    t.find("Shumbark");
    button(t.host, "Review install").click();
    (await vi.waitFor(() => button(document.body, "Check package signing root"))).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain(root));
    const review = document.querySelector('[aria-label="Confirm registry signing root"]')!;
    expect(review.textContent).toContain("Custom registry");
    expect(review.textContent).toContain(baseUrl);
    expect(review.textContent).toContain("separate trusted channel");
    expect(review.textContent).toContain("close this dialog");
    expect(review.querySelector("a")).toBeNull();
    buttonByAriaLabel(document.body, "Close plugin details").click();
    expect(document.querySelector(".plugin-detail-dialog")).toBeNull();
    expect(t.trust).not.toHaveBeenCalled();
    expect(t.acquire).not.toHaveBeenCalled();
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
    t.pending.resolve({ pluginId: fresh, version: "1.0.0", sourceRevision: "installed", runtimeReconciliation: "managed_reconnect" });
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
