import { renderModuleMenu, activateMenuItem } from "../composition/moduleMenu.test.fixture";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import { fetchActivatedSettingsCatalog } from "../../../bridge/plugins/pluginSystemClient";
import { DefaultConnectionCredentialMutationError, type DefaultConnectionCredentialOperations } from "../../../contracts/connections/defaultConnectionCredential";
import type { ActivatedSettingsCatalog, PluginInventory } from "../../../contracts/plugins/pluginSystem";
import type { PluginViewOperations, PluginViewTypeCatalog, PluginViewTypeDescriptor } from "../../../contracts/plugins/pluginViews";
import type { PluginSettingsOperations } from "../../../contracts/plugins/pluginSettings";
import type { ChannelSetupCatalog, ChannelSetupOperations } from "../../../contracts/channels/channelSetup";
import { DeclaredModuleHost, type DeclaredModuleOpenRequest } from "./DeclaredModuleHost";

vi.mock("../../../bridge/plugins/pluginSystemClient", () => ({ fetchActivatedSettingsCatalog: vi.fn() }));
vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} unobserve() {} });
const disposers: (() => void)[] = [];
const ids = ["example.search", "example.calendar"];

describe("declared module settings", () => {
  afterEach(() => {
    disposers.splice(0).reverse().forEach((dispose) => dispose());
    document.body.replaceChildren();
    vi.clearAllMocks();
  });

  test.each(["menu", "module"] as const)("defers closed catalogs until %s is requested", async (trigger) => {
    const views = { listPluginViewTypes: vi.fn().mockResolvedValue({ schemaVersion: 1, viewTypes: [] }),
      readPluginViewAsset: vi.fn() } satisfies PluginViewOperations;
    const state = mount({ credentials: authority(), menuOpen: false, pluginViews: views });
    await Promise.resolve();
    expect(fetchActivatedSettingsCatalog).not.toHaveBeenCalled();
    expect(views.listPluginViewTypes).not.toHaveBeenCalled();
    if (trigger === "menu") state.setMenuOpen(true);
    else state.setModuleRequest({ id: 1, pluginId: ids[1]! });
    await waitFor(() => trigger === "menu" ? !!findMenuItem("Search service") : !!findButton("Save credential"));
    expect(fetchActivatedSettingsCatalog).toHaveBeenCalledTimes(1);
    expect(views.listPluginViewTypes).toHaveBeenCalledTimes(1);
  });

  test.each([0, 1])("derives plugin %s and its credential coordinate without provider registration", async (index) => {
    const credentials = authority();
    mount({ credentials });
    await waitFor(() => !!findMenuItem(index === 0 ? "Search service" : "Calendar service"));
    activateMenuItem(menuItem(index === 0 ? "Search service" : "Calendar service"));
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

  test("opens the declaring plugin from a settings navigation request", async () => {
    const state = mount({ credentials: authority() });
    await waitFor(() => !!findMenuItem("Search service"));
    state.setModuleRequest({ id: 1, pluginId: ids[1]! });
    await waitFor(() => !!findButton("Save credential"));
    expect(document.querySelector(".br-dialog-window__title")?.textContent).toBe("Calendar service");
    document.querySelector<HTMLButtonElement>('[aria-label="Close module settings"]')!.click();
    await waitFor(() => document.querySelector('input[type="password"]') === null);
    state.setModuleRequest({ id: 2, pluginId: "unknown.plugin" });
    await waitFor(() => state.unavailable.mock.calls.length === 1);
    expect(state.unavailable).toHaveBeenCalledWith("unknown.plugin");
    expect(document.querySelector('input[type="password"]')).toBeNull();
  });

  test("opens a request after a System menu visit whose catalog reads all returned", async () => {
    const reads = catalogReads();
    const state = mount({ menuOpen: false, credentials: authority(), channels: reads.channels, pluginViews: reads.pluginViews });
    reads.deferSettings();
    state.setMenuOpen(true);
    expect(reads.pending()).toEqual(catalogReadKinds);
    await reads.answer();
    state.setMenuOpen(false);
    await requestCalendar(state, reads, 1);
  });

  test("opens a request after a module window closed", async () => {
    const reads = catalogReads();
    const state = mount({ menuOpen: false, credentials: authority(), channels: reads.channels, pluginViews: reads.pluginViews });
    reads.deferSettings();
    await requestCalendar(state, reads, 1);
    document.querySelector<HTMLButtonElement>('[aria-label="Close module settings"]')!.click();
    await waitFor(() => document.querySelector(".br-dialog-window__title") === null);
    await requestCalendar(state, reads, 2);
  });

  test.each(catalogReadKinds)("opens a request after the System menu closed during its %s read", async (kind) => {
    const reads = catalogReads();
    const state = mount({ menuOpen: false, credentials: authority(), channels: reads.channels, pluginViews: reads.pluginViews });
    reads.deferSettings();
    state.setMenuOpen(true);
    await reads.answer(catalogReadKinds.filter((other) => other !== kind));
    expect(reads.pending()).toEqual([kind]);
    state.setMenuOpen(false);
    await requestCalendar(state, reads, 1);
  });

  test("clears secrets, aborts requests and closes on lifecycle drift or safe mode", async () => {
    const state = mount({ credentials: authority() });
    await waitFor(() => !!findMenuItem("Search service"));
    for (const drift of [{ enabled: false }, { activated: false }, { runtimeLoaded: false }, { preflightState: "blocked" }]) {
      activateMenuItem(menuItem("Search service"));
      await waitFor(() => !!findButton("Save credential"));
      const input = document.querySelector<HTMLInputElement>('input[type="password"]')!;
      input.value = "do-not-retain";
      state.setInventory(inventory(drift));
      await waitFor(() => document.querySelector('input[type="password"]') === null);
      expect(input.value).toBe("");
      state.setInventory(inventory());
      await waitFor(() => !!findMenuItem("Search service"));
    }
    activateMenuItem(menuItem("Search service"));
    state.setSafeMode(true);
    await waitFor(() => document.querySelector('input[type="password"]') === null);
  });

  test.each(["refused", "outcome_unknown"] as const)("preserves %s without replay", async (outcome) => {
    const credentials = authority();
    vi.mocked(credentials.configureDefaultConnectionCredential).mockRejectedValue(new DefaultConnectionCredentialMutationError(outcome, "sensitive-error-must-not-render"));
    mount({ credentials });
    await waitFor(() => !!findMenuItem("Search service"));
    activateMenuItem(menuItem("Search service"));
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
    await waitFor(() => !!findMenuItem("Search service"));
    activateMenuItem(menuItem("Search service"));
    await waitFor(() => findButton("Save settings")?.disabled === false);
    const input = document.querySelector<HTMLInputElement>('input[aria-label="Count"]')!;
    input.value = "3";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    button("Save settings").click();
    await waitFor(() => document.body.textContent!.includes("Settings saved."));
    expect(settings.replacePluginSettings).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ pluginId: ids[0], expectedRevision: "current", settings: { count: 3 } }));
  });

  test("keeps drafts when switching tabs and routes header and footer actions to the active form", async () => {
    const settings: PluginSettingsOperations = {
      listPluginSettings: vi.fn().mockResolvedValue({ snapshots: [{ pluginId: ids[0], revision: "current", settings: { count: 2 } }] }),
      replacePluginSettings: vi.fn(),
    };
    mount({ credentials: authority(), settings });
    await waitFor(() => !!findMenuItem("Search service"));
    activateMenuItem(menuItem("Search service"));
    await waitFor(() => findButton("Save settings")?.disabled === false);
    const dialog = document.querySelector('[role="dialog"]')!;
    expect(dialog.querySelector('.br-dialog-window__header [aria-label="Refresh settings"]')).not.toBeNull();
    expect(button("Save settings").closest(".br-dialog-window__footer")).not.toBeNull();
    const count = document.querySelector<HTMLInputElement>('input[aria-label="Count"]')!;
    count.value = "7";
    count.dispatchEvent(new Event("input", { bubbles: true }));
    const tabs = [...dialog.querySelectorAll<HTMLButtonElement>('[role="tab"]')];
    tabs.find(tab => tab.textContent === "Credentials")!.click();
    await waitFor(() => !!findButton("Save credential"));
    expect(findButton("Save settings")).toBeUndefined();
    expect(dialog.querySelector('.br-dialog-window__header [aria-label="Refresh status"]')).not.toBeNull();
    const save = button("Save credential");
    expect(save.closest(".br-dialog-window__footer")).not.toBeNull();
    expect(save.form).toBe(document.querySelector<HTMLInputElement>('input[type="password"]')!.form);
    tabs.find(tab => tab.textContent === "Settings")!.click();
    await waitFor(() => !!findButton("Save settings"));
    expect(count.value).toBe("7");
    expect(findButton("Save credential")).toBeUndefined();
    expect(settings.replacePluginSettings).not.toHaveBeenCalled();
  });

  test("shows credential field validation and circular progress inside the active footer button", async () => {
    const credentials = authority();
    let finish!: (value: Awaited<ReturnType<typeof credentials.configureDefaultConnectionCredential>>) => void;
    vi.mocked(credentials.configureDefaultConnectionCredential).mockImplementation(() => new Promise(resolve => { finish = resolve; }));
    mount({ credentials });
    await waitFor(() => !!findMenuItem("Search service"));
    activateMenuItem(menuItem("Search service"));
    await waitFor(() => findButton("Save credential")?.disabled === false);
    const input = document.querySelector<HTMLInputElement>('input[type="password"]')!;
    button("Save credential").click();
    expect(input.getAttribute("aria-invalid")).toBe("true");
    expect(document.body.textContent).toContain("Enter a non-empty value without surrounding whitespace.");
    expect(credentials.configureDefaultConnectionCredential).not.toHaveBeenCalled();
    input.value = "disposable-test-value";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    button("Save credential").click();
    const save = button("Save credential");
    expect(input.value).toBe("");
    expect(save.disabled).toBe(true);
    expect(save.getAttribute("aria-busy")).toBe("true");
    expect(save.querySelector(".ui-async-button__spinner")).not.toBeNull();
    finish({ schemaVersion: 2, connectionTypeId: `${ids[0]}.account`, requirementName: "token",
      configured: true, operation: "created", managedProfileReconciliation: "completed" });
    await waitFor(() => findButton("Replace credential")?.disabled === false);
    expect(button("Replace credential").querySelector(".ui-async-button__spinner")).toBeNull();
  });

  test("keeps a plugin draft after a revision conflict and never retries its write", async () => {
    const settings: PluginSettingsOperations = {
      listPluginSettings: vi.fn()
        .mockResolvedValueOnce({ snapshots: [{ pluginId: ids[0], revision: "current", settings: { count: 2 } }] })
        .mockResolvedValueOnce({ snapshots: [{ pluginId: ids[0], revision: "remote", settings: { count: 4 } }] }),
      replacePluginSettings: vi.fn().mockRejectedValue(new ApiClientError("Conflict", "http", 409)),
    };
    mount({ settings });
    await waitFor(() => !!findMenuItem("Search service"));
    activateMenuItem(menuItem("Search service"));
    await waitFor(() => findButton("Save settings")?.disabled === false);
    button("Settings document").click();
    const editor = document.querySelector<HTMLTextAreaElement>('textarea[aria-label="Complete settings document"]')!;
    editor.value = '{"count":3,"nested":{"enabled":true}}';
    editor.dispatchEvent(new Event("input", { bubbles: true }));
    button("Save settings").click();
    await waitFor(() => document.body.textContent!.includes("Core has a newer revision."));
    expect(editor.value).toBe('{"count":3,"nested":{"enabled":true}}');
    expect(settings.replacePluginSettings).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      pluginId: ids[0], expectedRevision: "current", settings: { count: 3, nested: { enabled: true } },
    }));
    expect(settings.listPluginSettings).toHaveBeenCalledTimes(2);
  });

  test("keeps an edited plugin draft on refresh failure and requires a successful read before saving", async () => {
    const settings: PluginSettingsOperations = {
      listPluginSettings: vi.fn()
        .mockResolvedValueOnce({ snapshots: [{ pluginId: ids[0], revision: "current", settings: { count: 2 } }] })
        .mockRejectedValueOnce(new Error("Unavailable"))
        .mockResolvedValueOnce({ snapshots: [{ pluginId: ids[0], revision: "remote", settings: { count: 4 } }] }),
      replacePluginSettings: vi.fn().mockResolvedValue({ pluginId: ids[0], revision: "next", settings: { count: 3 } }),
    };
    mount({ settings });
    await waitFor(() => !!findMenuItem("Search service"));
    activateMenuItem(menuItem("Search service"));
    await waitFor(() => findButton("Save settings")?.disabled === false);
    button("Settings document").click();
    const editor = document.querySelector<HTMLTextAreaElement>('textarea[aria-label="Complete settings document"]')!;
    editor.value = '{"count":3}';
    editor.dispatchEvent(new Event("input", { bubbles: true }));
    button("Refresh settings").click();
    await waitFor(() => document.body.textContent!.includes("Settings could not be read."));
    expect(editor.value).toBe('{"count":3}');
    expect(button("Save settings").disabled).toBe(true);
    expect(settings.replacePluginSettings).not.toHaveBeenCalled();
    button("Refresh settings").click();
    await waitFor(() => !button("Save settings").disabled);
    expect(editor.value).toBe('{"count":3}');
    button("Save settings").click();
    await waitFor(() => document.body.textContent!.includes("Settings saved."));
    expect(settings.replacePluginSettings).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      pluginId: ids[0], expectedRevision: "remote", settings: { count: 3 },
    }));
  });

  test("optional secrets use Connections instead of the required-credential command", async () => {
    const declarations = catalog();
    const credentials = authority();
    mount({ credentials, catalog: { ...declarations, connectionTypes: declarations.connectionTypes.map((connection) => ({
      ...connection, secretRequirements: connection.secretRequirements.map((requirement) => ({ ...requirement, required: false })),
    })) } });
    await waitFor(() => !!findMenuItem("Search service"));
    activateMenuItem(menuItem("Search service"));
    expect(findButton("Manage connections and required fields")).toBeDefined();
    expect(document.querySelector('input[type="password"]')).toBeNull();
    expect(credentials.inspectDefaultConnectionCredential).not.toHaveBeenCalled();
  });

  test.each([false, true])("a module view owns its approval footer and returns to its launcher (settings present: %s)", async hasSettings => {
    const digest = `sha256:${"a".repeat(64)}`;
    const view: PluginViewTypeDescriptor = {declaringPluginId: ids[1]!, pluginName: "Calendar service", pluginVersion: "1.0.0",
      viewTypeId: "example.calendar.v2", title: "Calendar manager", description: "Own plugin view", declarationDigest: digest,
      manifestDigest: digest, activationLifecycleRevision: 1, runtimeArtifactRevision: digest, recordAccess: [],
      bridgeVersion: 2, placement: "system.module", operationAccess: [],
      assets: [{role: "script", path: "calendar.js", sizeBytes: 1, contentDigest: digest}]};
    const pluginViews: PluginViewOperations = { listPluginViewTypes: vi.fn().mockResolvedValue({schemaVersion: 1, viewTypes: [view]}),
      readPluginViewAsset: vi.fn().mockRejectedValue(new Error("The view asset is unavailable.")) };
    const settings: PluginSettingsOperations = {
      listPluginSettings: vi.fn().mockResolvedValue({ snapshots: [{ pluginId: ids[1], revision: "current", settings: { count: 2 } }] }),
      replacePluginSettings: vi.fn(),
    };
    const schemas = hasSettings ? [{ ...catalog().schemas[0]!, pluginId: ids[1]! }] : [];
    mount({pluginViews, settings: hasSettings ? settings : undefined, catalog: {...catalog(), schemas, connectionTypes: []}});
    await waitFor(() => !!findMenuItem("Calendar service"));
    expect(menuItem("Calendar service").getAttribute("aria-disabled")).not.toBe("true");
    expect(findMenuItem("Search service")).toBeUndefined();
    activateMenuItem(menuItem("Calendar service"));
    const launcher = button("Open Calendar manager");
    if (hasSettings) {
      await waitFor(() => findButton("Save settings")?.disabled === false);
      const field = document.querySelector<HTMLInputElement>('input[aria-label="Count"]')!;
      field.value = "7";
      field.dispatchEvent(new Event("input", { bubbles: true }));
    }
    launcher.focus(); launcher.click();
    const review = button("Authorize and open").closest('[role="dialog"]')!;
    const footer = review.querySelector("footer")!;
    expect(review.querySelector("h2")?.textContent).toBe("Open Calendar manager?");
    expect(footer.contains(button("Authorize and open"))).toBe(true);
    expect(footer.contains(button("Cancel"))).toBe(true);
    expect(footer.textContent).not.toContain("Save settings");
    button("Installed release details").click();
    await waitFor(() => review.textContent!.includes("calendar.js"));
    expect(pluginViews.readPluginViewAsset).not.toHaveBeenCalled();
    button("Cancel").click();
    await waitFor(() => document.activeElement === launcher);
    expect(pluginViews.readPluginViewAsset).not.toHaveBeenCalled();
    if (hasSettings) expect(document.querySelector<HTMLInputElement>('input[aria-label="Count"]')?.value).toBe("7");
    launcher.click();
    button("Authorize and open").click();
    await waitFor(() => document.body.textContent!.includes("The view asset is unavailable."));
    expect(pluginViews.readPluginViewAsset).toHaveBeenCalledOnce();
    expect(findButton("Authorize and open")).toBeUndefined();
    button("Close view").click();
    expect(settings.replacePluginSettings).not.toHaveBeenCalled();
  });

  test("a verified channel contract exposes a generic manager without settings or a plugin-specific registration", async () => {
    const digest = `sha256:${"b".repeat(64)}`;
    const channels: ChannelSetupOperations = {
      listChannelSetup: vi.fn().mockResolvedValue({ modules: [{ plugin_id: ids[1], title: "Calendar service", provider_id: `${ids[1]}.receive`,
        runtime_revision: "runtime-one", manifest_digest: digest }], profiles: [], routes: [] }),
      channelSetupCommand: vi.fn().mockResolvedValue({ status: "ok", message: "This Mac was checked", native: {
        schema_version: 1, supported: false, helper_state: "unavailable", settings_json: "", checks: [], actions: [], message: "Unavailable on this host",
      } }),
    };
    const currentInventory = { ...inventory(), activatedRuntimeIdentities: [{ pluginId: ids[1]!, manifestDigest: digest, runtimeArtifactRevision: "runtime-one" }] };
    const state = mount({ channels, inventory: currentInventory, catalog: { ...catalog(), schemas: [], connectionTypes: [] } });
    await waitFor(() => !!findMenuItem("Calendar service"));
    expect(findMenuItem("Search service")).toBeUndefined();
    activateMenuItem(menuItem("Calendar service"));
    await waitFor(() => document.body.textContent!.includes("Unavailable on this host"));
    expect(channels.channelSetupCommand).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ operation: "inspect_native", pluginId: ids[1] }));
    state.setInventory({ ...currentInventory, activatedRuntimeIdentities: [{ pluginId: ids[1]!, manifestDigest: digest, runtimeArtifactRevision: "changed" }] });
    await waitFor(() => document.querySelector('[aria-label="Message channel setup"]') === null);
    expect(vi.mocked(channels.channelSetupCommand).mock.calls).toHaveLength(1);
  });

  test("a stale channel catalog cannot expose an unverified module", async () => {
    const channels: ChannelSetupOperations = {
      listChannelSetup: vi.fn().mockResolvedValue({ modules: [{ plugin_id: ids[1], title: "Calendar service", provider_id: `${ids[1]}.receive`,
        runtime_revision: "not-in-inventory", manifest_digest: `sha256:${"b".repeat(64)}` }], profiles: [], routes: [] }),
      channelSetupCommand: vi.fn(),
    };
    mount({ channels, catalog: { ...catalog(), schemas: [], connectionTypes: [] } });
    await waitFor(() => vi.mocked(channels.listChannelSetup).mock.calls.length === 1);
    expect(findMenuItem("Calendar service")).toBeUndefined();
    expect(channels.channelSetupCommand).not.toHaveBeenCalled();
  });

  test("a background inventory refresh preserves the active form and entered value", async () => {
    const state = mount({ credentials: authority() });
    await waitFor(() => !!findMenuItem("Search service"));
    activateMenuItem(menuItem("Search service"));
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
    await waitFor(() => !!findMenuItem("Search service"));
    activateMenuItem(menuItem("Search service"));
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
function mount(options: { menuOpen?: boolean; credentials?: DefaultConnectionCredentialOperations; settings?: PluginSettingsOperations; pluginViews?: PluginViewOperations; channels?: ChannelSetupOperations; inventory?: PluginInventory; catalog?: ActivatedSettingsCatalog }) {
  vi.mocked(fetchActivatedSettingsCatalog).mockResolvedValue(options.catalog ?? catalog());
  const [currentInventory, setInventory] = createSignal(options.inventory ?? inventory());
  const [loading, setLoading] = createSignal(false);
  const [menuOpen, setMenuOpen] = createSignal(options.menuOpen);
  const [moduleRequest, setModuleRequest] = createSignal<DeclaredModuleOpenRequest>();
  const unavailable = vi.fn();
  const [safeMode, setSafeMode] = createSignal(false);
  const [credentials, setCredentials] = createSignal<DefaultConnectionCredentialOperations | undefined>(options.credentials);
  const root = document.createElement("div"); document.body.append(root);
  disposers.push(render(() => <DeclaredModuleHost menuOpen={menuOpen()} renderMenu={renderModuleMenu} inventory={currentInventory()} inventoryLoading={loading()}
    moduleRequest={moduleRequest()} onModuleRequestUnavailable={unavailable}
    safeMode={safeMode()} pluginViews={options.pluginViews} channels={options.channels} settings={options.settings} credentials={credentials()} onOpenConnections={() => {}}
    onRequestCloseMenu={() => {}} onRequestRestoreFocus={() => {}} />, root));
  return { setMenuOpen, setInventory, setSafeMode, setCredentials, setLoading, setModuleRequest, unavailable };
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
const catalogReadKinds = ["channels", "settings", "views"] as const;
type CatalogRead = typeof catalogReadKinds[number];
/** Catalog reads that only the test answers; an aborted read rejects as fetch does. */
function catalogReads() {
  const pending: { readonly kind: CatalogRead; answer(): void }[] = [];
  function read<T>(kind: CatalogRead, signal: AbortSignal | undefined, value: T): Promise<T> {
    return new Promise<T>((resolve, reject) => {
      const entry = { kind, answer: () => { finish(); resolve(value); } };
      const abort = () => { finish(); reject(new DOMException("The operation was aborted.", "AbortError")); };
      const finish = () => { pending.splice(pending.indexOf(entry), 1); signal?.removeEventListener("abort", abort); };
      pending.push(entry);
      signal?.addEventListener("abort", abort, { once: true });
    });
  }
  return {
    channels: { listChannelSetup: (options) => read<ChannelSetupCatalog>("channels", options?.signal, { modules: [], profiles: [], routes: [] }),
      channelSetupCommand: vi.fn() } satisfies ChannelSetupOperations,
    pluginViews: { listPluginViewTypes: (options) => read<PluginViewTypeCatalog>("views", options?.signal, { schemaVersion: 1, viewTypes: [] }),
      readPluginViewAsset: vi.fn() } satisfies PluginViewOperations,
    /** Replaces the answered settings catalog that mount installs. */
    deferSettings() { vi.mocked(fetchActivatedSettingsCatalog).mockImplementation((options) => read("settings", options?.signal, catalog())); },
    pending: () => pending.map((entry) => entry.kind).sort(),
    async answer(kinds: readonly CatalogRead[] = catalogReadKinds) {
      for (const entry of pending.filter((item) => kinds.includes(item.kind))) entry.answer();
      await new Promise((resolve) => setTimeout(resolve, 0));
    },
  };
}
/** The window must wait for the reads this request starts, then open over their answers. */
async function requestCalendar(state: ReturnType<typeof mount>, reads: ReturnType<typeof catalogReads>, id: number) {
  state.setModuleRequest({ id, pluginId: ids[1]! });
  expect(reads.pending()).toEqual(catalogReadKinds);
  expect(document.querySelector(".br-dialog-window__title")).toBeNull();
  await reads.answer();
  await waitFor(() => !!findButton("Save credential"));
  expect(document.querySelector(".br-dialog-window__title")?.textContent).toBe("Calendar service");
  expect(state.unavailable).not.toHaveBeenCalled();
}
function findButton(label: string) { return [...document.querySelectorAll("button")].find((item) => (item.getAttribute("aria-label") ?? item.textContent?.trim()) === label); }
function button(label: string) { const match = findButton(label); if (!match) throw new Error(`Missing ${label}`); return match; }
async function waitFor(predicate: () => boolean) {
  for (let index = 0; index < 100; index++) { if (predicate()) return; await new Promise((resolve) => setTimeout(resolve, 5)); }
  throw new Error("Module state did not settle");
}

function findMenuItem(label: string): HTMLElement | undefined {
  return [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')].find(item => item.textContent?.trim() === label);
}
function menuItem(label: string): HTMLElement {
  const item = findMenuItem(label);
  if (!item) throw new Error(`Missing menu item ${label}`);
  return item;
}
