import { createSignal } from "solid-js";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { PluginLifecycleProjection } from "../../../../contracts/plugins/pluginSystem";
import {
  button,
  buttonByAriaLabel,
  choosePluginOption,
  disposers,
  filterInput,
  healthyPlugin,
  inventory,
  openMenu,
  plugin,
  pluginOption,
  renderPanel,
  selectedFilter,
  setInput,
  verifiedInventory,
} from "../manager/pluginManager.test.fixture";

function named(entry: PluginLifecycleProjection, name: string): PluginLifecycleProjection {
  return { ...entry, name };
}

function host(): HTMLElement {
  const element = document.createElement("div");
  element.setAttribute("role", "dialog");
  document.body.append(element);
  return element;
}

function cardNames(root: ParentNode): string[] {
  return [...root.querySelectorAll(".plugin-card h4")].map((heading) => heading.textContent ?? "");
}

/** Each group's heading (null when hidden) with its cards, in rendered order. */
function groups(root: ParentNode): Array<[string | null, string[]]> {
  return [...root.querySelectorAll<HTMLElement>(".plugin-group")].map((group) => [
    group.querySelector(".plugin-group__heading")?.textContent?.replace(/\s+/g, " ").trim() ?? null,
    cardNames(group),
  ]);
}

function card(root: ParentNode, name: string): HTMLElement {
  const found = [...root.querySelectorAll<HTMLElement>(".plugin-card")]
    .find((item) => item.querySelector("h4")?.textContent === name);
  if (found === undefined) throw new Error(`Card not found: ${name}`);
  return found;
}

function status(root: ParentNode, name: string): [string | undefined, string | undefined] {
  const line = card(root, name).querySelector<HTMLElement>(".plugin-status");
  return [line?.textContent ?? undefined, line?.dataset.tone];
}

function search(root: ParentNode): HTMLInputElement | null {
  return root.querySelector<HTMLInputElement>('input[type="search"]');
}

describe("plugin catalog order, status lines and toolbar", () => {
  beforeEach(() => vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} }));
  afterEach(() => {
    vi.unstubAllGlobals();
    disposers.splice(0).reverse().forEach((dispose) => dispose());
    document.body.replaceChildren();
  });

  test("leads with release changes and plugins that need attention, then lists the rest A to Z", async () => {
    const root = host();
    const onAction = vi.fn();
    renderPanel(root, verifiedInventory([
      named(healthyPlugin(1), "zeta"),
      named(healthyPlugin(2), "Plugin 10"),
      named(healthyPlugin(3), "Plugin 2"),
      named(plugin(4, { installed: true, enabled: true }), "Beta"),
      { ...named(healthyPlugin(5), "Delta"), sourceVersion: "1.1.0" },
    ]), onAction);

    expect(groups(root)).toEqual([
      ["Release changes 1", ["Delta"]],
      ["Needs attention 1", ["Beta"]],
      ["Other plugins 3", ["Plugin 2", "Plugin 10", "zeta"]],
    ]);
    // A release difference keeps exact versions and never claims an update direction.
    expect(status(root, "Delta")).toEqual(["Local source v1.1.0", "warning"]);
    // Replacing can leave the plugin disabled, so the card leads to details and their warning, not straight to it.
    const review = card(root, "Delta").querySelector<HTMLButtonElement>(".plugin-card__action")!;
    expect([review.textContent, review.getAttribute("aria-label")]).toEqual(["Review", "Review Delta"]);
    review.click();
    await Promise.resolve();
    const details = document.querySelector<HTMLElement>(".plugin-detail-dialog");
    expect(details?.querySelector(".plugin-detail-dialog__status-note")?.textContent)
      .toBe("Local source release 1.1.0 differs from installed release 1.0.0. Review the exact replacement before applying it.");
    expect(button(details!, "Replace release")).toBeDefined();
    expect(onAction).not.toHaveBeenCalled();
  });

  test("counts each whole group in its heading when the list is longer than one page", () => {
    const root = host();
    const waiting = Array.from({ length: 199 }, (_, index) => named(plugin(index, { installed: true, enabled: true }), `Ready ${index}`));
    renderPanel(root, verifiedInventory([...waiting,
      named(healthyPlugin(300), "Quiet A"), named(healthyPlugin(301), "Quiet B"), named(healthyPlugin(302), "Quiet C")]));

    expect(groups(root).map(([heading, names]) => [heading, names.length])).toEqual([["Needs attention 199", 199], ["Other plugins 3", 1]]);
    expect(button(root, "Show 2 more")).toBeDefined();
  });

  test("keeps cards that still match mounted while a search narrows the list", () => {
    const root = host();
    renderPanel(root, verifiedInventory([named(healthyPlugin(1), "Alpha"), named(healthyPlugin(2), "Albedo"), named(healthyPlugin(3), "Beta")]));
    const alpha = card(root, "Alpha");

    setInput(search(root), "al");
    expect(cardNames(root)).toEqual(["Albedo", "Alpha"]);
    expect(card(root, "Alpha")).toBe(alpha);
  });

  test("shows no group heading when every card belongs to one group", () => {
    const root = host();
    renderPanel(root, verifiedInventory([named(healthyPlugin(1), "Beta"), named(healthyPlugin(2), "alpha")]));

    expect(groups(root)).toEqual([[null, ["alpha", "Beta"]]]);
  });

  test("keeps a verified card quiet and gives a card that needs the owner one line and its next step", () => {
    const root = host();
    const onAction = vi.fn();
    const ready = named(plugin(2, { installed: true, enabled: true }), "Ready plugin");
    renderPanel(root, verifiedInventory([named(healthyPlugin(1), "Quiet plugin"), ready]), onAction);

    const quiet = card(root, "Quiet plugin");
    expect(quiet.querySelector(".plugin-card__status")).toBeNull();
    expect(quiet.querySelector(".plugin-card__action")).toBeNull();
    expect(quiet.querySelector(".plugin-card__open")?.getAttribute("aria-describedby")?.split(" ")).toHaveLength(1);

    const lit = card(root, "Ready plugin");
    expect(status(root, "Ready plugin")).toEqual(["Ready to activate", "accent"]);
    expect(lit.querySelector(".plugin-card__action")?.getAttribute("aria-label")).toBe("Activate Ready plugin");
    expect(lit.querySelector(".plugin-card__open")?.getAttribute("aria-describedby")?.split(" "))
      .toContain(lit.querySelector(".plugin-card__status")?.id);
    button(lit, "Activate").click();
    expect(onAction).toHaveBeenCalledExactlyOnceWith(ready, "activate");
  });

  test("names the card's step as its menu does while Core waits for confirmation or works", () => {
    const ready = named(plugin(1, { installed: true, enabled: true }), "Ready plugin");
    const pending = { ...named(healthyPlugin(2), "Pending plugin"), runtimeReconciliationRequired: true };
    const confirming = host();
    renderPanel(confirming, verifiedInventory([ready, pending]), vi.fn(), undefined, {
      activationConfirmation: ready.pluginId,
    });
    const working = host();
    renderPanel(working, verifiedInventory([ready, pending]), vi.fn(), undefined, { busyPluginId: pending.pluginId });

    expect(card(confirming, "Ready plugin").querySelector(".plugin-card__action")?.textContent).toBe("Confirm activation");
    expect(card(confirming, "Ready plugin").textContent).toContain("Select Confirm activation to proceed");
    // The notice sits above the footer, so the footer stays on the card's bottom edge.
    expect(card(confirming, "Ready plugin").lastElementChild?.classList.contains("plugin-card__status")).toBe(true);
    expect(status(confirming, "Pending plugin")).toEqual(["Reload to apply", "accent"]);
    expect(card(confirming, "Pending plugin").querySelector(".plugin-card__action")?.textContent).toBe("Reload");
    const busy = card(working, "Pending plugin").querySelector<HTMLButtonElement>(".plugin-card__action");
    expect([busy?.textContent, busy?.disabled]).toEqual(["Working…", true]);
    expect(card(working, "Ready plugin").querySelector<HTMLButtonElement>(".plugin-card__action")?.disabled).toBe(true);
  });

  test("shows a failed runtime load in the danger tone instead of calling it activated", () => {
    const root = host();
    renderPanel(root, verifiedInventory([named(healthyPlugin(1, {
      runtimeLoaded: false, runtimeState: "failed_import", runtimeDetail: "Import failed.",
    }), "Broken plugin")]));

    expect(status(root, "Broken plugin")).toEqual(["Failed to load", "danger"]);
    expect(groups(root)).toEqual([["Needs attention 1", ["Broken plugin"]]]);
  });

  test("counts matches only while searching and keeps rare tools in the options menu", async () => {
    const root = host();
    const onCheckAllSetup = vi.fn();
    renderPanel(root, verifiedInventory([named(healthyPlugin(1), "Alpha"), named(healthyPlugin(2), "Beta")]),
      vi.fn(), undefined, { onCheckAllSetup });

    const announcement = root.querySelector('.plugin-search__announcement[aria-live="polite"]');
    expect(root.querySelector(".system-search__count")).toBeNull();
    // The live region exists before the first keystroke, so the first count is read out too.
    expect(announcement?.textContent).toBe("");
    setInput(search(root), "alp");
    expect(root.querySelector(".system-search__count")?.textContent).toBe("1 of 2");
    expect(announcement?.textContent).toBe("1 of 2 plugins match");
    setInput(search(root), "");
    expect(root.querySelector(".system-search__count")).toBeNull();
    expect(announcement?.textContent).toBe("");

    choosePluginOption(root, "Check all setup");
    expect(onCheckAllSetup).toHaveBeenCalledOnce();
    await new Promise((resolve) => setTimeout(resolve, 0));
    const check = pluginOption(root, "Check for updates");
    // Without registry operations Core cannot be asked, so the option stays visible but unavailable.
    expect(check.getAttribute("aria-disabled")).toBe("true");
    expect(check.querySelector(".plugin-options-menu__description")?.textContent)
      .toBe("Registry authority is unavailable until the Shell is launched from Core.");
  });

  test("opens its menus inside whichever window now holds the panel", async () => {
    // Settings keeps this content while closed and reopens it inside a new window element.
    const first = host();
    const panel = document.createElement("div");
    first.append(panel);
    renderPanel(panel, verifiedInventory([named(healthyPlugin(1), "Alpha")]));
    const menuIn = () => document.querySelector('[role="menu"]')?.closest('[role="dialog"]');

    pluginOption(panel, "Check for updates");
    expect(menuIn()).toBe(first);
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    openMenu(panel, "Alpha");
    expect(menuIn()).toBe(first);
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    const second = host();
    second.append(panel);
    first.remove();

    pluginOption(panel, "Check for updates");
    expect(menuIn()).toBe(second);
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    openMenu(panel, "Alpha");
    expect(menuIn()).toBe(second);
  });

  test("keeps the options menu closed when the list empties and fills again", async () => {
    const root = host();
    const entries = [named(healthyPlugin(1), "Alpha")];
    const [current, setCurrent] = createSignal(verifiedInventory(entries));
    renderPanel(root, current);
    pluginOption(root, "Check for updates");
    expect(document.querySelector('[role="menu"]')).not.toBeNull();

    setCurrent(verifiedInventory([]));
    await new Promise((resolve) => setTimeout(resolve, 0));
    setCurrent(verifiedInventory(entries));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(document.querySelector('[role="menu"]')).toBeNull();
    expect(buttonByAriaLabel(root, "Plugin options").getAttribute("aria-expanded")).toBe("false");
  });

  test("offers Update all and Resume update setup only when there is something to do", () => {
    const quiet = host();
    renderPanel(quiet, verifiedInventory([named(healthyPlugin(1), "Alpha")]), vi.fn(), undefined, {
      onUpdateAll: vi.fn(), localUpdateCount: 0, onResumeUpdateSetup: vi.fn(),
    });
    const onUpdateAll = vi.fn();
    const pending = host();
    renderPanel(pending, verifiedInventory([named(healthyPlugin(1), "Alpha")]), vi.fn(), undefined, {
      onUpdateAll, localUpdateCount: 2, pendingUpdateSetup: true, onResumeUpdateSetup: vi.fn(),
    });

    expect([...quiet.querySelectorAll("button")].map((item) => item.textContent?.trim()))
      .not.toEqual(expect.arrayContaining([expect.stringMatching(/^(Update all|Resume update setup)/)]));
    button(pending, "Update all (2)").click();
    expect(onUpdateAll).toHaveBeenCalledOnce();
    expect(button(pending, "Resume update setup").disabled).toBe(false);
  });

  test("leaves shared contract packages out of Available, says when a search matches one, and lists them last in All", async () => {
    const root = host();
    const shared = { ...named(plugin(3), "Core Contracts"), sourceOnly: true, description: "Defines shared invoice contracts." };
    renderPanel(root, verifiedInventory([named(healthyPlugin(1), "Alpha"), named(plugin(2), "Gamma"), shared]));
    const count = (view: string) => filterInput(root, view).labels?.[0]?.querySelector(".br-tab-count")?.textContent;

    expect([count("all"), count("installed"), count("available")]).toEqual(["3", "1", "1"]);
    filterInput(root, "available").click();
    await Promise.resolve();
    expect(cardNames(root)).toEqual(["Gamma"]);
    expect(card(root, "Gamma").querySelector(".plugin-version")?.textContent).toBe("v1.0.0");

    setInput(search(root), "invoice");
    expect(root.querySelector(".system-empty")?.textContent).toBe("No available plugins match “invoice”.");
    expect(root.querySelector(".plugin-shared-hint")?.textContent).toContain("1 shared contract package also matches.");
    button(root, "Show in All").click();
    await Promise.resolve();
    expect(selectedFilter(root)?.value).toBe("all");
    // The button that had focus is gone, so focus stays with the search being refined.
    expect(document.activeElement).toBe(search(root));
    expect(groups(root)).toEqual([["Shared contracts 1", ["Core Contracts"]]]);
    expect(root.querySelector(".plugin-group__note")?.textContent).toBe("Definitions other plugins build on. There is nothing to install.");
    expect(root.querySelector(".plugin-shared-hint")).toBeNull();

    setInput(search(root), "");
    expect(groups(root)).toEqual([["Plugins 2", ["Alpha", "Gamma"]], ["Shared contracts 1", ["Core Contracts"]]]);
    expect(card(root, "Gamma").querySelector(".plugin-version")?.textContent).toBe("v1.0.0 · Not installed");
    expect(card(root, "Core Contracts").querySelector(".plugin-version")?.textContent).toBe("v1.0.0");
    expect(card(root, "Core Contracts").querySelector(".plugin-status")).toBeNull();
  });

  test("says everything is installed when Available has nothing left to offer", async () => {
    const root = host();
    renderPanel(root, verifiedInventory([named(healthyPlugin(1), "Alpha"), { ...named(plugin(2), "Core Contracts"), sourceOnly: true }]));

    filterInput(root, "available").click();
    await Promise.resolve();
    expect(root.querySelector(".system-empty")?.textContent).toBe("Everything your local sources offer is installed.");
  });

  test("does not call a filter empty when Core could not report what is installed", async () => {
    const root = host();
    const unknown = (index: number) => ({ ...named(plugin(index), `Unknown ${index}`), installed: null, enabled: null });
    renderPanel(root, inventory([unknown(1), unknown(2)]));

    expect(groups(root)).toEqual([["Needs attention 2", ["Unknown 1", "Unknown 2"]]]);
    for (const view of ["installed", "available"]) {
      filterInput(root, view).click();
      await Promise.resolve();
      expect(root.querySelector(".system-empty")?.textContent)
        .toBe("Core could not report whether 2 plugins are installed. All lists them.");
    }
    setInput(search(root), "unknown 1");
    expect(root.querySelector(".system-empty")?.textContent)
      .toBe("No available plugins match “unknown 1”. Core could not report whether 2 plugins are installed. All lists them.");
  });

  test("does not call Available complete when Core could not read every source", async () => {
    const root = host();
    renderPanel(root, { ...verifiedInventory([named(healthyPlugin(1), "Alpha")]), sourceErrorCount: 1 });

    filterInput(root, "available").click();
    await Promise.resolve();
    expect(root.querySelector(".system-empty")?.textContent).toBe("Nothing else can be installed from the local sources Core could read.");
  });

  test("finds plugins by their description and status as well as their name", () => {
    const root = host();
    renderPanel(root, verifiedInventory([
      { ...named(healthyPlugin(1), "Ledger"), summary: "Bookkeeping.", description: "Reconciles bank statements." },
      named(plugin(2, { installed: true, enabled: true }), "Router"),
      named(healthyPlugin(3), "Other"),
    ]));

    setInput(search(root), "bank statements");
    expect(cardNames(root)).toEqual(["Ledger"]);
    setInput(search(root), "ready to activate");
    expect(cardNames(root)).toEqual(["Router"]);
  });
});
