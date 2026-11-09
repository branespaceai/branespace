import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { fetchActivatedSettingsCatalog, fetchPluginInventory } from "../../bridge/plugins/pluginSystemClient";
import type { RoutingChoices, RoutingProfileOperations } from "../../contracts/routing/routingProfiles";
import { activeDisposers, lifecycleOperations, onboardingOperations, setupSystemSurfaceFixtures } from "../system/composition/systemSurfaceFixtures";
import { changeProfileControl, profileButton, profileStep, profileValue } from "../system/profiles/configuration/profileTestControls";
import { ProductSurfaceHost } from "./SurfaceHost";
import { memoryInventory } from "./surfaceHost.test.fixture";

vi.mock("../workspace/composition/ShellCompositionWorkspace", () => ({ ShellCompositionWorkspace: () => <textarea aria-label="Message draft">Keep this message</textarea> }));
vi.mock("./SystemMenu", () => ({ SystemMenu: (props: { onOpenSection: (section: string) => void }) =>
  <button onClick={() => props.onOpenSection("profiles")}>Open profiles</button> }));
vi.mock("../../bridge/plugins/pluginSystemClient", async importOriginal => ({
  ...await importOriginal<typeof import("../../bridge/plugins/pluginSystemClient")>(),
  fetchPluginInventory: vi.fn(), fetchActivatedSettingsCatalog: vi.fn(),
}));

const pluginId = "example.router";
const choices: RoutingChoices = {
  compactionProviders: [{ providerId: "example.compactor", providerPluginId: "example.compactor" }],
  routers: [{ routerProviderId: "example.router.route", routerPluginId: pluginId, displayName: "Task router",
    routerManifestDigest: "manifest", routerRuntimeArtifactRevision: "runtime", routerSettingsRevision: "settings",
    classifier: { providerId: "example.model", providerPluginId: "example.model", modelId: "classifier", dataEgressClass: "local" } }],
  destinations: [{ family: "agent.run.composition_preset.model_only.v1", presetId: "writing", presetRevision: "writing-r1", displayName: "Writing", modelId: "writer" }],
};

const button = (label: string) => profileButton(document.body, label);
const control = (label: string) => {
  const element = document.querySelector<HTMLElement>(`[aria-label="${label}"]:not([type="radio"])`);
  if (!element) throw new Error(`Missing field: ${label}`);
  return element;
};
const change = async (label: string, value: string) => { changeProfileControl(control(label), value); await tick(); };
const tick = () => new Promise(resolve => setTimeout(resolve, 0));

describe("router settings return to the owning profile draft", () => {
  setupSystemSurfaceFixtures();
  beforeEach(() => {
    const inventory = memoryInventory();
    vi.mocked(fetchPluginInventory).mockResolvedValue({ ...inventory, entries: [{ ...inventory.entries[0]!, pluginId, name: "Task router" }] });
    vi.mocked(fetchActivatedSettingsCatalog).mockResolvedValue({ activatedPluginCount: 1, settingsSchemaCount: 1, connectionTypeCount: 0,
      lifecycleError: null, activationError: null, connectionTypes: [],
      schemas: [{ pluginId, schema: { type: "object", properties: { guidance: { type: "string", title: "Routing guidance" } } } }],
    });
  });
  afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

  async function draft(available = true) {
    const routing = {
      listProfiles: vi.fn().mockResolvedValue({ profiles: [], limit: 50, returnedCount: 0, nextAfterProfileId: null }),
      listChoices: vi.fn().mockResolvedValue(available ? choices : { ...choices, routers: [{ ...choices.routers[0]!, routerPluginId: "removed.router" }] }), inspectProfile: vi.fn(), createProfile: vi.fn(), replaceProfile: vi.fn(),
      deleteProfile: vi.fn(), review: vi.fn(), authorize: vi.fn(),
    } satisfies RoutingProfileOperations;
    const settings = { listPluginSettings: vi.fn().mockResolvedValue({ snapshots: [{ pluginId, revision: "settings", settings: { guidance: "Choose a destination" } }] }), replacePluginSettings: vi.fn() };
    const host = document.createElement("div"); document.body.append(host);
    activeDisposers.push(render(() => <ProductSurfaceHost onboarding={{ ...onboardingOperations({}), ...lifecycleOperations({}) }}
      agenticHost={undefined} pluginLifecycle={undefined} pluginRegistries={undefined} pluginSettings={settings} routingProfiles={routing} />, host));
    button("Open profiles").click();
    await vi.waitFor(() => expect(button("Create profile").disabled).toBe(false));
    button("Create profile").click();
    await change("Profile name", "Unfinished routing draft");
    document.querySelector<HTMLInputElement>('input[type="radio"][value="routing"]')!.click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Create routing profile"));
    await vi.waitFor(() => expect(routing.listChoices).toHaveBeenCalledOnce());
    await tick();
    await change("Router", "example.router.route");
    expect(profileValue(control("Router"))).toBe("example.router.route");
    await change("Context compaction", "example.compactor");
    await change("Routing context strategy", "recent");
    await change("Recent context tokens", "12345");
    await change("Preparation time budget (seconds)", "217");
    button("Next").click(); await tick();
    control("Writing · writer").click(); await tick();
    await change("When to use Writing", "Keep this purpose description");
    await change("If the router is unsure", "profile_1");
    button("Previous").click();
    return { routing, settings, wizard: document.querySelector('.profile-subdialog--wizard')!, trigger: button("Open router settings") };
  }

  async function expectDraft(wizard: Element) {
    expect(document.querySelector('.profile-subdialog--wizard')).toBe(wizard);
    expect(document.querySelector('.system-modal[role="dialog"]')).not.toBeNull();
    expect(profileValue(control("Profile name"))).toBe("Unfinished routing draft");
    expect(profileValue(control("Router"))).toBe("example.router.route");
    expect(profileValue(control("Context compaction"))).toBe("example.compactor");
    expect(profileValue(control("Routing context strategy"))).toBe("recent");
    expect(profileValue(control("Recent context tokens"))).toBe("12345");
    expect(profileValue(control("Preparation time budget (seconds)"))).toBe("217");
    expect(button("Go to profile step").textContent).toContain("Name and router");
    button("Next").click(); await tick();
    expect((control("Writing · writer") as HTMLInputElement).checked).toBe(true);
    expect(profileValue(control("When to use Writing"))).toBe("Keep this purpose description");
    expect(profileValue(control("If the router is unsure"))).toBe("profile_1");
    profileStep(document.body, "Name and router").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  }

  test.each(["close button", "Escape"])("%s closes only module settings and preserves every draft field", async closeWith => {
    const state = await draft();
    state.trigger.focus(); state.trigger.click();
    await vi.waitFor(() => expect(button("Close module settings")).toBeTruthy());
    if (closeWith === "close button") button("Close module settings").click();
    else document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await vi.waitFor(() => expect(document.querySelector('[aria-label="Close module settings"]')).toBeNull());
    await tick();
    expect(document.querySelector('.system-modal[role="dialog"]')).not.toBeNull();
    expect(document.activeElement).toBe(state.trigger);
    await expectDraft(state.wizard);
    expect(document.body.textContent).not.toContain("Close profile setup?");
    expect(state.routing.createProfile).not.toHaveBeenCalled();
    expect(state.routing.replaceProfile).not.toHaveBeenCalled();
    expect(state.routing.authorize).not.toHaveBeenCalled();
    expect(state.settings.replacePluginSettings).not.toHaveBeenCalled();
    expect((control("Message draft") as HTMLTextAreaElement).value).toBe("Keep this message");
  });

  test("unavailable module navigation keeps the profile draft open", async () => {
    const state = await draft(false);
    state.trigger.focus(); state.trigger.click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Module settings are unavailable"));
    expect(document.querySelector('.system-modal[role="dialog"]')).not.toBeNull();
    expect(document.activeElement).toBe(state.trigger);
    await expectDraft(state.wizard);
    expect(state.routing.createProfile).not.toHaveBeenCalled();
  });
});
