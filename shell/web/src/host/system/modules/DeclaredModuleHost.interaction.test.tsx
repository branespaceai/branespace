import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import { fetchActivatedSettingsCatalog } from "../../../bridge/plugins/pluginSystemClient";
import { DefaultConnectionCredentialMutationError, type DefaultConnectionCredentialOperations } from "../../../contracts/connections/defaultConnectionCredential";
import type { ActivatedSettingsCatalog, PluginInventory } from "../../../contracts/plugins/pluginSystem";
import type { PluginViewOperations, PluginViewTypeDescriptor } from "../../../contracts/plugins/pluginViews";
import type { PluginSettingsOperations } from "../../../contracts/plugins/pluginSettings";
import { DeclaredModuleHost } from "./DeclaredModuleHost";

vi.mock("../../../bridge/plugins/pluginSystemClient", () => ({ fetchActivatedSettingsCatalog: vi.fn() }));
const disposers: (() => void)[] = [];
const ids = ["example.search", "example.calendar"];

describe("declared module settings", () => {
  afterEach(() => {
    disposers.splice(0).reverse().forEach((dispose) => dispose());
    document.body.replaceChildren();
    vi.clearAllMocks();
  });

  test.each([0, 1])("derives plugin %s and its credential coordinate without provider registration", async (index) => {
    const credentials = authority();
    mount({ credentials });
    await waitFor(() => !!findButton(index === 0 ? "Search service" : "Calendar service"));
    button(index === 0 ? "Search service" : "Calendar service").click();
    await waitFor(() => !!findButton("Save credential"));
    const input = document.querySelector<HTMLInputElement>('input[type="password"]')!;
    input.value = "ephemeral-example-value";
    input.form!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    expect(input.value).toBe("");
    await waitFor(() => !!findButton("Replace credential"));
    expect(credentials.configureDefaultConnectionCredential).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      connectionTypeId: `${ids[index]}.account`, requirementName: "token", secretValue: "ephemeral-example-value",
    }));
    expect(document.body.textContent).not.toContain("ephemeral-example-value");
  });

  test("clears secrets, aborts requests and closes on lifecycle drift or safe mode", async () => {
    const state = mount({ credentials: authority() });
    await waitFor(() => !!findButton("Search service"));
    for (const drift of [{ enabled: false }, { activated: false }, { runtimeLoaded: false }, { preflightState: "blocked" }]) {
      button("Search service").click();
      await waitFor(() => !!findButton("Save credential"));
      const input = document.querySelector<HTMLInputElement>('input[type="password"]')!;
      input.value = "do-not-retain";
      state.setInventory(inventory(drift));
      await waitFor(() => document.querySelector('input[type="password"]') === null);
      expect(input.value).toBe("");
      state.setInventory(inventory());
      await waitFor(() => !!findButton("Search service"));
    }
    button("Search service").click();
    state.setSafeMode(true);
    await waitFor(() => document.querySelector('input[type="password"]') === null);
  });

  test.each(["refused", "outcome_unknown"] as const)("preserves %s without replay", async (outcome) => {
    const credentials = authority();
    vi.mocked(credentials.configureDefaultConnectionCredential).mockRejectedValue(new DefaultConnectionCredentialMutationError(outcome, "sensitive-error-must-not-render"));
    mount({ credentials });
    await waitFor(() => !!findButton("Search service"));
    button("Search service").click();
    await waitFor(() => !!findButton("Save credential"));
    const input = document.querySelector<HTMLInputElement>('input[type="password"]')!;
    input.value = "do-not-retain";
    input.form!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await waitFor(() => document.body.textContent!.includes(outcome === "refused" ? "Credential not saved" : "Credential outcome is uncertain"));
    expect(credentials.configureDefaultConnectionCredential).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).not.toContain("sensitive-error-must-not-render");
    expect(input.value).toBe("");
  });

  test("uses settings compare-and-swap and keeps credential material out of settings", async () => {
    const settings: PluginSettingsOperations = {
      listPluginSettings: vi.fn().mockResolvedValue({ snapshots: [{ pluginId: ids[0], revision: "current", settings: { count: 2 } }] }),
      replacePluginSettings: vi.fn().mockResolvedValue({ pluginId: ids[0], revision: "next", settings: { count: 3 } }),
    };
    mount({ credentials: authority(), settings });
    await waitFor(() => !!findButton("Search service"));
    button("Search service").click();
    await waitFor(() => !findButton("Save current revision")?.disabled);
    const input = document.querySelector<HTMLInputElement>('input[aria-label="Count"]')!;
    input.value = "3";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    button("Save current revision").click();
    await waitFor(() => document.body.textContent!.includes("Settings saved."));
    expect(settings.replacePluginSettings).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ pluginId: ids[0], expectedRevision: "current", settings: { count: 3 } }));
  });

  test("optional secrets use Connections instead of the required-credential command", async () => {
    const declarations = catalog();
    const credentials = authority();
    mount({ credentials, catalog: { ...declarations, connectionTypes: declarations.connectionTypes.map((connection) => ({
      ...connection, secretRequirements: connection.secretRequirements.map((requirement) => ({ ...requirement, required: false })),
    })) } });
    await waitFor(() => !!findButton("Search service"));
    button("Search service").click();
    expect(findButton("Manage connections and required fields")).toBeDefined();
    expect(document.querySelector('input[type="password"]')).toBeNull();
    expect(credentials.inspectDefaultConnectionCredential).not.toHaveBeenCalled();
  });

  test("an independently declared custom module opens without settings or credential authority", async () => {
    const digest = `sha256:${"a".repeat(64)}`;
    const view: PluginViewTypeDescriptor = {declaringPluginId: ids[1]!, pluginName: "Calendar service", pluginVersion: "1.0.0",
      viewTypeId: "example.calendar.v2", title: "Calendar manager", description: "Own plugin view", declarationDigest: digest,
      manifestDigest: digest, activationLifecycleRevision: 1, runtimeArtifactRevision: digest, recordAccess: [],
      bridgeVersion: 2, placement: "system.module", operationAccess: [],
      assets: [{role: "script", path: "calendar.js", sizeBytes: 1, contentDigest: digest}]};
    const pluginViews: PluginViewOperations = {listPluginViewTypes: vi.fn().mockResolvedValue({schemaVersion: 1, viewTypes: [view]}), readPluginViewAsset: vi.fn()};
    mount({pluginViews, catalog: {...catalog(), schemas: [], connectionTypes: []}});
    await waitFor(() => !!findButton("Calendar service"));
    expect(button("Calendar service").disabled).toBe(false);
    expect(findButton("Search service")).toBeUndefined();
    button("Calendar service").click();
    button("Open Calendar manager").click();
    await waitFor(() => document.body.textContent!.includes("Open Calendar manager?"));
    expect(pluginViews.readPluginViewAsset).not.toHaveBeenCalled();
    button("Cancel").click();
    expect(pluginViews.readPluginViewAsset).not.toHaveBeenCalled();
  });

  test("a background inventory refresh preserves the active form and entered value", async () => {
    const state = mount({ credentials: authority() });
    await waitFor(() => !!findButton("Search service"));
    button("Search service").click();
    await waitFor(() => !!findButton("Save credential"));
    const input = document.querySelector<HTMLInputElement>('input[type="password"]')!;
    input.value = "not-yet-submitted";
    state.setLoading(true);
    expect(document.querySelector('input[type="password"]')).toBe(input);
    state.setInventory(inventory()); state.setLoading(false);
    expect(input.value).toBe("not-yet-submitted");
  });

  test("closes a form when command authority is replaced", async () => {
    const state = mount({ credentials: authority() });
    await waitFor(() => !!findButton("Search service"));
    button("Search service").click();
    await waitFor(() => !!findButton("Save credential"));
    state.setCredentials(undefined);
    await waitFor(() => document.querySelector('input[type="password"]') === null);
  });
});

function authority(): DefaultConnectionCredentialOperations {
  return {
    inspectDefaultConnectionCredential: vi.fn().mockResolvedValue({ configured: false }),
    configureDefaultConnectionCredential: vi.fn().mockResolvedValue({ configured: true, operation: "created", managedProfileReconciliation: "completed" }),
  };
}
function mount(options: { credentials?: DefaultConnectionCredentialOperations; settings?: PluginSettingsOperations; pluginViews?: PluginViewOperations; catalog?: ActivatedSettingsCatalog }) {
  vi.mocked(fetchActivatedSettingsCatalog).mockResolvedValue(options.catalog ?? catalog());
  const [currentInventory, setInventory] = createSignal(inventory());
  const [loading, setLoading] = createSignal(false);
  const [safeMode, setSafeMode] = createSignal(false);
  const [credentials, setCredentials] = createSignal<DefaultConnectionCredentialOperations | undefined>(options.credentials);
  const root = document.createElement("div"); document.body.append(root);
  disposers.push(render(() => <DeclaredModuleHost inventory={currentInventory()} inventoryLoading={loading()}
    safeMode={safeMode()} pluginViews={options.pluginViews} settings={options.settings} credentials={credentials()} onOpenConnections={() => {}}
    onRequestCloseMenu={() => {}} onRequestRestoreFocus={() => {}} />, root));
  return { setInventory, setSafeMode, setCredentials, setLoading };
}
function catalog(): ActivatedSettingsCatalog {
  return { activatedPluginCount: 2, settingsSchemaCount: 1, connectionTypeCount: 2, lifecycleError: null, activationError: null,
    schemas: [{ pluginId: ids[0], schema: { type: "object", properties: { count: { type: "integer", title: "Count" } } } }],
    connectionTypes: ids.map((id) => ({ pluginId: id, connectionTypeId: `${id}.account`, displayName: `${id} account`, aliases: [],
      settingsSchema: { type: "object", properties: {} }, secretRequirements: [{ name: "token", kind: "api_key", required: true, displayName: "API credential" }],
      advertisedRoles: [], defaultRecommended: true, digest: `sha256:${"1".repeat(64)}` })),
  };
}
function inventory(overrides: Partial<PluginInventory["entries"][number]> = {}): PluginInventory {
  return {
    runtimeGenerationId: "10000000-0000-4000-8000-000000000001", sourceDiscoveredCount: 2, sourceErrorCount: 0, sourceConflictCount: 0,
    lifecycleRecordCount: 2, lifecycleError: null, activationError: null, runtimeSourceErrorCount: 0, runtimeSourceConflictCount: 0,
    runtimeLifecycleError: null, runtimeActivationError: null, runtimeStarted: true, activatedRuntimeIdentityOmittedCount: 0, activatedRuntimeIdentities: [],
    entries: ids.map((id, index) => ({ pluginId: id, name: index === 0 ? "Search service" : "Calendar service", version: "1.0.0", sourceDiscovered: true,
      sourceVersion: "1.0.0", sourceManifestDigest: null, installed: true, lifecycleVersion: "1.0.0", lifecycleState: "enabled", enabled: true, activated: true,
      runtimeLoaded: true, preflightState: "eligible", preflightBlockers: [], runtimeState: "loaded", runtimeDetail: null, ...overrides })),
  };
}
function findButton(label: string) { return [...document.querySelectorAll("button")].find((item) => item.textContent?.trim() === label); }
function button(label: string) { const match = findButton(label); if (!match) throw new Error(`Missing ${label}`); return match; }
async function waitFor(predicate: () => boolean) {
  for (let index = 0; index < 100; index++) { if (predicate()) return; await new Promise((resolve) => setTimeout(resolve, 5)); }
  throw new Error("Module state did not settle");
}
