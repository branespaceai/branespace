import { createSignal } from "solid-js";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { readCssSource } from "../../../../styles/foundation/cssSource.test.fixture";
import type { SkillDescriptor, SkillOperations } from "../../../../contracts/agents/skills";
import type {
  ActivatedSettingsCatalog,
  ContractProfile,
  ContractProfileCatalog,
  PluginLifecycleProjection,
} from "../../../../contracts/plugins/pluginSystem";
import {
  button,
  buttonByAriaLabel,
  disposers,
  healthyPlugin,
  inventory,
  plugin,
  renderPanel,
  setInput,
  verifiedInventory,
} from "./pluginManager.test.fixture";

function named(entry: PluginLifecycleProjection, name: string): PluginLifecycleProjection {
  return { ...entry, name };
}

function host(): HTMLElement {
  const element = document.createElement("div");
  element.setAttribute("role", "dialog");
  document.body.append(element);
  return element;
}

async function settle(): Promise<void> {
  for (let index = 0; index < 4; index++) await Promise.resolve();
}

async function waitFor(predicate: () => boolean): Promise<void> {
  for (let index = 0; index < 50; index++) {
    if (predicate()) return;
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
  throw new Error("Plugin details did not settle.");
}

async function openDetails(root: ParentNode, name: string): Promise<HTMLElement> {
  buttonByAriaLabel(root, `Open details for ${name}`).click();
  await settle();
  const details = document.querySelector<HTMLElement>(".plugin-detail-dialog");
  if (details === null) throw new Error(`Details did not open for ${name}`);
  return details;
}

function chip(details: ParentNode): [string | undefined, string | undefined] {
  const badge = details.querySelector<HTMLElement>(".plugin-status-chip");
  return [badge?.textContent ?? undefined, badge?.dataset.tone];
}

function steps(details: ParentNode): string[] {
  return [...details.querySelectorAll<HTMLElement>(".plugin-lifecycle-track__step")].map((step) =>
    `${step.querySelector(".plugin-lifecycle-track__label")?.textContent} ${step.dataset.state}`);
}

/** The marks that tell problem and unknown steps apart without colour. */
function marks(details: ParentNode): string[] {
  return [...details.querySelectorAll(".plugin-lifecycle-track__mark")].map((mark) => mark.textContent ?? "");
}

function note(details: ParentNode): string | undefined {
  return details.querySelector(".plugin-detail-dialog__status-note")?.textContent ?? undefined;
}

function headings(details: ParentNode): string[] {
  return [...details.querySelectorAll("h4")].map((heading) => heading.textContent ?? "");
}

/** Each "Adds to Branespace" row as [label, value, action]. */
function additions(details: ParentNode): string[][] {
  return [...details.querySelectorAll('table[aria-label="Adds to Branespace"] tr')].map((row) => [
    row.querySelector("th")?.textContent ?? "",
    row.querySelector("td span")?.textContent ?? "",
    row.querySelector("td button")?.textContent ?? "",
  ]);
}

function settingsCatalog(pluginId: string): ActivatedSettingsCatalog {
  return {
    activatedPluginCount: 1, settingsSchemaCount: 1, connectionTypeCount: 1, lifecycleError: null, activationError: null,
    schemas: [{ pluginId, schema: { type: "object", properties: { count: { type: "integer" } } } }],
    connectionTypes: [{
      pluginId, connectionTypeId: `${pluginId}.account`, displayName: "Example account", aliases: [],
      settingsSchema: { type: "object", properties: {} }, secretRequirements: [], advertisedRoles: [],
      defaultRecommended: true, digest: `sha256:${"1".repeat(64)}`,
    }],
  };
}

function contractProfiles(pluginId: string): ContractProfileCatalog {
  const profile = (capabilityName: string, profileId: string, stewardPluginId = pluginId): ContractProfile => ({
    profileId, contractId: `${capabilityName}.v1`, capabilityName, stewardPluginId, mediaType: "application/json",
    contractDigest: `sha256:${"2".repeat(64)}`, requestSchemaId: "request", responseSchemaId: "response",
  });
  return {
    structurallyValid: true, allReferencesResolved: true,
    profiles: [profile("example.read", "p1"), profile("example.read", "p2"), profile("example.write", "p3"),
      profile("other.read", "p4", "ai.branespace.other")],
  };
}

function skill(pluginId: string, name: string): SkillDescriptor {
  return {
    id: `${pluginId}/${name}`, plugin_id: pluginId, plugin_version: "1.0.0", name, description: `${name} skill`,
    manifest_digest: `sha256:${"3".repeat(64)}`, runtime_artifact_revision: `sha256:${"4".repeat(64)}`,
  };
}

function skills(list: SkillOperations["list"]): SkillOperations {
  return { list: vi.fn(list), read: vi.fn(), save: vi.fn() };
}

describe("plugin details page", () => {
  beforeEach(() => vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} }));
  afterEach(() => {
    vi.unstubAllGlobals();
    disposers.splice(0).reverse().forEach((dispose) => dispose());
    document.body.replaceChildren();
  });

  test("shows a verified plugin as Active with every step done and nothing else to read", async () => {
    const root = host();
    renderPanel(root, verifiedInventory([named(healthyPlugin(1), "Quiet plugin")]));
    const details = await openDetails(root, "Quiet plugin");

    expect(chip(details)).toEqual(["Active", "success"]);
    expect(steps(details)).toEqual(["Installed done", "Enabled done", "Activated done", "Running done"]);
    // jsdom applies these rules outside their cascade layer.
    const style = document.createElement("style");
    style.textContent = readCssSource("system/system-plugins.css")
      .replace("@layer br.layout {", "").replace(/}\s*$/, "");
    document.body.append(style);
    const track = details.querySelector(".plugin-lifecycle-track")!;
    expect(getComputedStyle(track).flexWrap).toBe("wrap");
    for (const label of track.querySelectorAll(".plugin-lifecycle-track__label")) {
      expect(getComputedStyle(label).overflowWrap).toBe("normal");
    }
    // Screen readers hear each step's state; sighted readers see it in the chip's style.
    expect([...details.querySelectorAll(".plugin-lifecycle-track .br-sr-only")].map((item) => item.textContent))
      .toEqual(["(done)", "(done)", "(done)", "(done)"]);
    expect(details.querySelector(".plugin-detail-dialog__status-note")).toBeNull();
    expect(headings(details)).not.toContain("About");
    expect(headings(details)).not.toContain("Adds to Branespace");
    expect(details.querySelector(".plugin-detail-dialog__artwork")).toBeNull();
    expect(details.textContent).toContain("v1.0.0");
  });

  test("keeps a verified activation with no runtime out of Needs attention and explains it in details", async () => {
    const root = host();
    const target = named(healthyPlugin(1, {
      runtimeLoaded: false, runtimeState: "skipped_no_runtime_entrypoint", runtimeDetail: null,
    }), "Conversation contracts");
    const failed = named(healthyPlugin(2, {
      runtimeLoaded: false, runtimeState: "failed_import",
    }), "Failed provider");
    const onAction = vi.fn();
    renderPanel(root, { ...inventory([target, failed]), activatedRuntimeIdentities: [{
      pluginId: target.pluginId, manifestDigest: target.sourceManifestDigest!, runtimeArtifactRevision: null,
    }] }, onAction);
    const attention = root.querySelector('[aria-label="Needs attention (1)"]');
    expect(attention?.textContent).toContain("Failed to load");
    expect(attention?.textContent).not.toContain(target.name);
    const card = buttonByAriaLabel(root, `Open details for ${target.name}`).closest(".plugin-card");
    expect(card?.querySelector(".plugin-status")).toBeNull();

    const details = await openDetails(root, target.name);
    expect(chip(details)).toEqual(["Active", "success"]);
    expect(steps(details)).toEqual(["Installed done", "Enabled done", "Activated done", "No runtime needed done"]);
    expect(note(details)).toBeUndefined();
    button(details, "Technical details").click();
    await settle();
    const runtimeRow = [...details.querySelectorAll("tr")].find((row) => row.querySelector("th")?.textContent === "Runtime");
    expect(runtimeRow?.querySelector("td")?.textContent).toBe("No runtime needed");
    expect(onAction).not.toHaveBeenCalled();
  });

  test.each([
    ["a failed runtime load", healthyPlugin(1, { runtimeLoaded: false, runtimeState: "failed_import", runtimeDetail: "Import failed." }),
      ["Failed to load", "danger"], ["Installed done", "Enabled done", "Activated done", "Failed to load problem"], ["!"],
      "Activated, but Core could not load its runtime: Import failed."],
    ["a release waiting for a reload", { ...healthyPlugin(1), runtimeReconciliationRequired: true },
      ["Reload to apply", "accent"], ["Installed done", "Enabled done", "Activated done", "Reload to apply waiting"], [],
      "Activated release is ready to load. Choose Reload activated release to apply it."],
    ["an enabled plugin Core cannot activate yet", { ...plugin(1, { installed: true, enabled: true }), preflightState: "blocked" },
      ["Can't activate yet", "warning"], ["Installed done", "Enabled done", "Activated problem", "Running waiting"], ["!"],
      "Installed and enabled; activation needs attention. Open details for next steps."],
    ["a disabled plugin", plugin(1, { installed: true }),
      ["Disabled", "muted"], ["Installed done", "Disabled waiting", "Activated waiting", "Running waiting"], [],
      "Installed but disabled."],
  ])("names %s in the chip, marks the track and keeps Core's explanation", async (_case, entry, expectedChip, expectedSteps, expectedMarks, expectedNote) => {
    const root = host();
    renderPanel(root, verifiedInventory([named(entry, "Lit plugin")]));
    const details = await openDetails(root, "Lit plugin");

    expect(chip(details)).toEqual(expectedChip);
    expect(steps(details)).toEqual(expectedSteps);
    expect(marks(details)).toEqual(expectedMarks);
    expect(note(details)).toBe(expectedNote);
  });

  test("calls a loaded runtime Core has not confirmed unknown, not pending", async () => {
    const root = host();
    // No runtime identity in the inventory: Core reports the runtime loaded but cannot tie it to this release.
    renderPanel(root, inventory([named(healthyPlugin(1), "Unconfirmed plugin")]));
    const details = await openDetails(root, "Unconfirmed plugin");

    expect(chip(details)).toEqual(["Load not confirmed", "muted"]);
    expect(steps(details)).toEqual(["Installed done", "Enabled done", "Activated done", "Running unknown"]);
    expect(marks(details)).toEqual(["?"]);
    expect(note(details)).toBe("Activated; the loaded runtime has not been confirmed for this release.");
  });

  test("walks a plugin that is not installed without inventing progress", async () => {
    const root = host();
    renderPanel(root, inventory([{ ...named(plugin(1), "New plugin"), description: "Adds a calendar." }]));
    const details = await openDetails(root, "New plugin");

    expect(chip(details)).toEqual(["Not installed", "muted"]);
    expect(steps(details)).toEqual(["Installed waiting", "Enabled waiting", "Activated waiting", "Running waiting"]);
    expect(headings(details)).toContain("About");
    expect(details.textContent).toContain("Adds a calendar.");
  });

  test("lists what an activated plugin adds and leaves details before going there", async () => {
    const root = host();
    const target = named(healthyPlugin(1), "Busy plugin");
    const opened = {
      onOpenModuleSettings: vi.fn(), onOpenConnections: vi.fn(), onOpenContracts: vi.fn(), onOpenSkills: vi.fn(),
    };
    renderPanel(root, verifiedInventory([target]), vi.fn(), undefined, {
      settingsCatalog: settingsCatalog(target.pluginId),
      contractProfiles: contractProfiles(target.pluginId),
      skillOperations: skills(async () => [skill(target.pluginId, "draft"), skill("ai.branespace.other", "elsewhere")]),
      ...opened,
    });
    const rows = [
      ["Settings", "Module settings", "Open settings"],
      ["Connections", "Example account", "Open Connections"],
      ["Contracts", "2 capability contracts", "View in Profiles"],
      ["Skills", "$draft", "Open Skills"],
    ];

    for (const [action, callback, args] of [
      ["Open settings", opened.onOpenModuleSettings, [target.pluginId]],
      ["Open Connections", opened.onOpenConnections, []],
      ["View in Profiles", opened.onOpenContracts, []],
      ["Open Skills", opened.onOpenSkills, []],
    ] as const) {
      const details = await openDetails(root, "Busy plugin");
      await waitFor(() => additions(details).length === rows.length);
      expect(additions(details)).toEqual(rows);
      button(details, action).click();
      await settle();
      expect(document.querySelector(".plugin-detail-dialog")).toBeNull();
      // Navigation waits until the window has closed and released focus, so the destination keeps it.
      expect(callback).not.toHaveBeenCalled();
      await waitFor(() => callback.mock.calls.length > 0);
      expect(callback).toHaveBeenCalledExactlyOnceWith(...args);
    }
  });

  test("returns focus to the card before module settings open, so closing them lands there", async () => {
    const root = host();
    const target = named(healthyPlugin(1), "Busy plugin");
    let focusedWhenOpened: Element | null = null;
    renderPanel(root, verifiedInventory([target]), vi.fn(), undefined, {
      settingsCatalog: settingsCatalog(target.pluginId),
      onOpenModuleSettings: () => { focusedWhenOpened = document.activeElement; },
    });
    const origin = buttonByAriaLabel(root, "Open details for Busy plugin");
    origin.focus();
    const details = await openDetails(root, "Busy plugin");

    button(details, "Open settings").click();
    await waitFor(() => focusedWhenOpened !== null);
    expect(focusedWhenOpened).toBe(origin);
  });

  test.each([
    ["a failed runtime", { runtimeLoaded: false, runtimeState: "failed_import" }, settingsCatalog],
    ["no runtime to load", { runtimeLoaded: false, runtimeState: "skipped_no_runtime_entrypoint" }, settingsCatalog],
    ["a schema without fields", {}, (pluginId: string) => ({
      ...settingsCatalog(pluginId), schemas: [{ pluginId, schema: { type: "object", properties: {} } }] })],
  ])("offers module settings only where System > Modules can open them, not with %s", async (_case, overrides, catalog) => {
    const root = host();
    const target = named(healthyPlugin(1, overrides), "Settings plugin");
    renderPanel(root, verifiedInventory([target]), vi.fn(), undefined, {
      settingsCatalog: catalog(target.pluginId), onOpenModuleSettings: vi.fn(), onOpenConnections: vi.fn(),
    });
    const details = await openDetails(root, "Settings plugin");

    expect(additions(details).map(([label]) => label)).toEqual(["Connections"]);
  });

  test("says when skills could not be read instead of showing none", async () => {
    const root = host();
    const target = named(healthyPlugin(1), "Skilled plugin");
    renderPanel(root, verifiedInventory([target]), vi.fn(), undefined, {
      skillOperations: skills(async () => { throw new Error("Skills are unavailable."); }), onOpenSkills: vi.fn(),
    });
    const details = await openDetails(root, "Skilled plugin");

    await waitFor(() => additions(details).length === 1);
    expect(additions(details)).toEqual([["Skills", "Skills could not be read.", ""]]);
  });

  test.each([
    ["while Core's inventory read failed", {}, { error: "Core is unavailable." }],
    ["while Core reports a runtime lifecycle error", { runtimeLifecycleError: "Runtime lifecycle unavailable." }, {}],
  ])("offers no module settings %s", async (_case, inventoryOverrides, extra) => {
    const root = host();
    const target = named(healthyPlugin(1), "Settings plugin");
    renderPanel(root, { ...verifiedInventory([target]), ...inventoryOverrides }, vi.fn(), undefined, {
      settingsCatalog: settingsCatalog(target.pluginId), onOpenModuleSettings: vi.fn(), onOpenConnections: vi.fn(), ...extra,
    });
    const details = await openDetails(root, "Settings plugin");

    expect(additions(details).map(([label]) => label)).toEqual(["Connections"]);
  });

  test("closing a newly installed plugin returns to the filtered Available list", async () => {
    const root = host();
    const [current, setCurrent] = createSignal(inventory([plugin(1), plugin(2)]));
    renderPanel(root, current);
    const search = root.querySelector<HTMLInputElement>('input[type="search"]')!;
    expect(search.placeholder).toBe("Search available plugins");
    setInput(search, "Plugin");
    await openDetails(root, "Plugin 1");
    setCurrent(inventory([healthyPlugin(1), plugin(2)]));
    await settle();
    button(document.querySelector(".plugin-detail-dialog")!, "Close").click();
    await waitFor(() => document.activeElement === search);
    expect(search.value).toBe("Plugin");
    expect(search.placeholder).toBe("Search available plugins");
    await openDetails(root, "Plugin 2");
  });

  test("finds the plugin's card again when a refresh rebuilt the cards", async () => {
    const root = host();
    const entries = () => [named(healthyPlugin(1), "Alpha"), named(healthyPlugin(2), "Beta")];
    const [current, setCurrent] = createSignal(verifiedInventory(entries()));
    let focusedWhenOpened: Element | null = null;
    renderPanel(root, current, vi.fn(), undefined, {
      settingsCatalog: settingsCatalog(entries()[1]!.pluginId),
      onOpenModuleSettings: () => { focusedWhenOpened = document.activeElement; },
    });
    const card = () => buttonByAriaLabel(root, "Open details for Beta");
    const first = card();
    first.focus();
    await openDetails(root, "Beta");
    // Lifecycle actions refresh the inventory, which brings new plugin objects and new cards.
    setCurrent(verifiedInventory(entries()));
    await settle();
    expect(first.isConnected).toBe(false);
    buttonByAriaLabel(document.body, "Close plugin details").click();
    await waitFor(() => document.activeElement === card());

    const details = await openDetails(root, "Beta");
    setCurrent(verifiedInventory(entries()));
    await settle();
    button(details, "Open settings").click();
    await waitFor(() => focusedWhenOpened !== null);
    expect(focusedWhenOpened).toBe(card());
  });

  test("reads skills again when the open plugin is activated or replaced", async () => {
    const root = host();
    const idle = named(plugin(1, { installed: true, enabled: true }), "Growing plugin");
    const active = { ...named(healthyPlugin(1), "Growing plugin") };
    const [current, setCurrent] = createSignal(verifiedInventory([idle]));
    const list = vi.fn(async () => [skill(idle.pluginId, "draft")]);
    renderPanel(root, current, vi.fn(), undefined, { skillOperations: skills(list), onOpenSkills: vi.fn() });
    const details = await openDetails(root, "Growing plugin");
    expect(list).not.toHaveBeenCalled();

    setCurrent(verifiedInventory([active]));
    await waitFor(() => additions(details).length === 1);
    expect(additions(details)).toEqual([["Skills", "$draft", "Open Skills"]]);
    expect(list).toHaveBeenCalledOnce();

    // The same release refreshed is not read again; a replaced release is.
    setCurrent(verifiedInventory([{ ...active }]));
    await settle();
    expect(list).toHaveBeenCalledOnce();
    setCurrent(verifiedInventory([{ ...active, lifecycleVersion: "1.1.0", sourceVersion: "1.1.0" }]));
    await waitFor(() => list.mock.calls.length === 2);
  });

  test("reads nothing for a plugin that is not activated", async () => {
    const root = host();
    const list = vi.fn(async () => [skill("ai.branespace.example.1", "draft")]);
    renderPanel(root, verifiedInventory([named(plugin(1, { installed: true }), "Idle plugin")]), vi.fn(), undefined, {
      settingsCatalog: settingsCatalog("ai.branespace.example.1"), skillOperations: skills(list),
    });
    const details = await openDetails(root, "Idle plugin");

    expect(list).not.toHaveBeenCalled();
    expect(headings(details)).not.toContain("Adds to Branespace");
  });

  test("steps through plugins in list order and returns focus to the card that opened details", async () => {
    const root = host();
    renderPanel(root, verifiedInventory([
      named(healthyPlugin(1), "Gamma"), named(healthyPlugin(2), "Alpha"), named(healthyPlugin(3), "Beta"),
    ]));
    const origin = buttonByAriaLabel(root, "Open details for Beta");
    origin.focus();
    const title = () => document.querySelector(".plugin-detail-dialog h2")?.firstChild?.textContent;
    const step = async (label: string) => { buttonByAriaLabel(document.body, label).click(); await settle(); };
    // The ends stay focusable (aria-disabled), so a keyboard user stepping to the end keeps focus there.
    const disabled = (label: string) => {
      const control = buttonByAriaLabel(document.body, label);
      expect(control.disabled).toBe(false);
      return control.getAttribute("aria-disabled") === "true";
    };
    const announced = () => document.querySelector(".plugin-detail-dialog .br-sr-only[role=\"status\"]")?.textContent;

    await openDetails(root, "Beta");
    expect([title(), disabled("Previous plugin"), disabled("Next plugin"), announced()]).toEqual(["Beta", false, false, ""]);
    await step("Next plugin");
    expect([title(), disabled("Next plugin"), announced()]).toEqual(["Gamma", true, "Gamma, Active"]);
    await step("Next plugin");
    expect(title()).toBe("Gamma");
    await step("Previous plugin");
    await step("Previous plugin");
    expect([title(), disabled("Previous plugin"), announced()]).toEqual(["Alpha", true, "Alpha, Active"]);

    buttonByAriaLabel(document.body, "Close plugin details").click();
    await waitFor(() => document.activeElement === origin);
  });

  test("dismisses the message of the plugin it steps away from", async () => {
    const root = host();
    const dismiss = vi.fn();
    const entries = [named(healthyPlugin(1), "Alpha"), named(healthyPlugin(2), "Beta")];
    renderPanel(root, verifiedInventory(entries), vi.fn(), undefined, { onDismissLifecycleFeedback: dismiss });
    await openDetails(root, "Alpha");
    dismiss.mockClear();

    buttonByAriaLabel(document.body, "Next plugin").click();
    await settle();
    expect(dismiss.mock.calls).toEqual([[entries[0]!.pluginId], [entries[1]!.pluginId]]);
  });

  test("holds previous and next while Core works on a plugin", async () => {
    const root = host();
    const entries = [named(healthyPlugin(1), "Alpha"), named(healthyPlugin(2), "Beta"), named(healthyPlugin(3), "Gamma")];
    renderPanel(root, verifiedInventory(entries), vi.fn(), undefined, { busyPluginId: entries[0]!.pluginId });
    await openDetails(root, "Beta");

    expect(buttonByAriaLabel(document.body, "Previous plugin").getAttribute("aria-disabled")).toBe("true");
    expect(buttonByAriaLabel(document.body, "Next plugin").getAttribute("aria-disabled")).toBe("true");
  });
});
