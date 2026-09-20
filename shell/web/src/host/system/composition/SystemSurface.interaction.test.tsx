import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import { GRANT_PROFILE } from "../../../../test-support/functionToolGrants";
import type { AgenticRunDefaultsSource } from "../../../contracts/agents/agenticRunDefaults";
import type { FunctionToolGrantOperations } from "../../../contracts/functionTools/functionToolGrants";
import type { FunctionToolProfileOperations } from "../../../contracts/functionTools/functionTools";
import type { PluginLifecycleOperations } from "../../../contracts/plugins/pluginLifecycle";
import type { PluginSettingsOperations } from "../../../contracts/plugins/pluginSettings";
import type { SystemSectionRequest } from "./SystemSurface";
import { SystemSurface } from "./SystemSurface";
import {
  PLUGIN_ID,
  activeDisposers,
  authorityOperations,
  blockedAuthority,
  buttonByLabel,
  clickButton,
  describedTooltip,
  fetchMock,
  jsonResponse,
  lifecycleOperations,
  onboardingOperations,
  profileCategorySelect,
  readProjection,
  renderSystem,
  selectProfileCategory,
  settingsList,
  settingsSnapshot,
  setupSystemSurfaceFixtures,
  waitFor,
  waitForElement,
} from "./systemSurfaceFixtures";

describe("SystemSurface Core projection boundary", () => {
  setupSystemSurfaceFixtures();

  test("routes a composer request through Profiles to exact Details without checking permissions", async () => {
    const profiles = {
      inspectFunctionToolProfile: vi.fn().mockResolvedValue(GRANT_PROFILE),
      listFunctionToolProfiles: vi.fn().mockResolvedValue({ presets: [], limit: 50, returnedCount: 0, nextAfterPresetId: null }),
      listFunctionToolLeafDependents: vi.fn(), createFunctionToolProfile: vi.fn(),
      replaceFunctionToolProfile: vi.fn(), deleteFunctionToolProfile: vi.fn(),
      listFunctionToolCompositionOptions: vi.fn(), listFunctionToolOptions: vi.fn(),
    } satisfies FunctionToolProfileOperations;
    const grants = {
      refreshFunctionToolCatalogs: vi.fn(), inspectFunctionToolGrants: vi.fn(),
      authorizeFunctionToolGrants: vi.fn(), revokeFunctionToolGrant: vi.fn(),
      listRememberedToolConsents: vi.fn(), revokeRememberedToolConsent: vi.fn(),
    } satisfies FunctionToolGrantOperations;
    const [request, setRequest] = createSignal<SystemSectionRequest>();
    const onClose = vi.fn(() => setRequest(undefined));
    const savedDefaults = { revision: 1, defaults: {
      computerAllowance: 3, delegationLifetimeSeconds: 420, responseOperators: null,
    } };
    const runDefaults = {
      getSnapshot: () => savedDefaults,
      refresh: vi.fn().mockResolvedValue(savedDefaults),
      subscribe: () => ({ dispose() {} }),
    } satisfies AgenticRunDefaultsSource;
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => <SystemSurface pluginLifecycle={undefined}
      pluginSettings={undefined} functionToolProfiles={profiles} functionToolGrants={grants}
      agenticRunDefaults={runDefaults}
      sectionRequest={request()} onClose={onClose} />, host));
    setRequest({ id: 1, section: "profiles", profileDetails: {
      presetId: GRANT_PROFILE.presetId, expectedRevision: GRANT_PROFILE.revision,
      computerAllowance: 3, delegationLifetimeSeconds: 420,
    } });
    await waitFor(() => document.body.querySelector(".profile-details") !== null);
    expect(host.querySelector("#system-tab-profiles")?.getAttribute("aria-selected")).toBe("true");
    expect(document.body.textContent).toContain("Saved Run limits: 3 computer actions · 7 minutes.");
    expect(profiles.inspectFunctionToolProfile).toHaveBeenCalledExactlyOnceWith({
      presetId: GRANT_PROFILE.presetId, signal: expect.any(AbortSignal),
    });
    for (const operation of Object.values(grants)) expect(operation).not.toHaveBeenCalled();
    expect(runDefaults.refresh).not.toHaveBeenCalled();
    clickButton(document.body, "Back to conversation");
    expect(onClose).toHaveBeenCalledOnce();
    expect(document.body.querySelector(".profile-details")).toBeNull();
  });

  test("renders backend lifecycle phases separately and profiles as inspection only", async () => {
    const { host } = renderSystem(undefined);

    await waitFor(() => host.textContent?.includes("Example plugin"));
    const header = host.querySelector<HTMLElement>(".system-surface__hero");
    expect(
      header?.querySelector("#system-surface-title")?.textContent,
    ).toBe("Branespace Settings");
    expect(header?.querySelector(".system-surface__eyebrow")).toBeNull();
    expect(header?.textContent).not.toContain(
      "Manage registries, plugins, provider settings, and profiles.",
    );
    expect(
      Array.from(
        host.querySelectorAll<HTMLElement>(
          '.system-tabs [role="tab"]',
        ),
        (tab) => tab.textContent,
      ),
    ).toEqual([
      "Overview",
      "Health",
      "Registries",
      "Plugins",
      "Connections",
      "Browsers",
      "Data Authority",
      "Permissions",
      "Profiles",
      "Settings",
    ]);
    expect(
      host.querySelector("#system-panel-overview .system-health"),
    ).toBeNull();
    expect(host.querySelectorAll(".system-chart")).toHaveLength(2);
    expect(host.textContent).toContain("Plugin lifecycle");
    expect(host.textContent).toContain("Published contracts");
    const overviewTooltipTriggers = host.querySelectorAll<HTMLElement>(
      ".system-metric, .system-funnel__row, .system-composition-datum",
    );
    expect(overviewTooltipTriggers).toHaveLength(12);
    for (const trigger of overviewTooltipTriggers) {
      const descriptionId = trigger.getAttribute("aria-describedby");
      const tooltip = descriptionId
        ? document.getElementById(descriptionId)
        : null;
      expect(tooltip?.getAttribute("role")).toBe("tooltip");
      expect(host.contains(tooltip)).toBe(false);
      expect(tooltip?.closest(".system-surface, .system-panel, .system-chart"))
        .toBeNull();
    }

    overviewTooltipTriggers[0]?.focus();
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    const visibleTooltipId = overviewTooltipTriggers[0]?.getAttribute(
      "aria-describedby",
    );
    expect(document.getElementById(visibleTooltipId ?? "")?.getAttribute(
      "aria-hidden",
    )).toBe("false");
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(document.getElementById(visibleTooltipId ?? "")?.getAttribute(
      "aria-hidden",
    )).toBe("true");

    clickButton(host, "Health");
    const healthPanel = host.querySelector<HTMLElement>("#system-panel-health");
    expect(healthPanel?.hidden).toBe(false);
    expect(
      Array.from(
        healthPanel?.querySelectorAll(".system-health__table thead th") ?? [],
        (heading) => heading.textContent,
      ),
    ).toEqual(["Check", "Status"]);
    expect(healthPanel?.querySelector("tbody th")?.textContent).toBe("database");
    expect(healthPanel?.querySelector("tbody td")?.textContent).toBe("Pass");
    clickButton(host, "Plugins");

    const card = host.querySelector<HTMLElement>(".plugin-card");
    expect(card?.textContent).toContain("Example plugin");
    expect(card?.textContent).toContain(
      "Available from a configured plugin source; not installed.",
    );
    expect(card?.querySelector(".plugin-phases")).toBeNull();
    const lifecycleHelp = buttonByLabel(host, "About plugin lifecycle");
    lifecycleHelp.focus();
    await waitFor(() =>
      describedTooltip(lifecycleHelp)?.textContent?.includes(
        "reconnects automatically",
      ),
    );
    expect(describedTooltip(lifecycleHelp)?.textContent).toContain(
      "Installed Branespace reconnects automatically after a changed enable, disable, activation, or replacement command",
    );
    expect(describedTooltip(lifecycleHelp)?.textContent).toContain(
      "source development runs may ask you to restart the development server",
    );
    buttonByLabel(host, "Actions and details for Example plugin").click();
    await Promise.resolve();
    const pluginMenu = document.querySelector<HTMLElement>(
      '.plugin-card-menu__panel[role="menu"]',
    );
    expect(pluginMenu).not.toBeNull();
    expect(card?.contains(pluginMenu)).toBe(false);
    expect(pluginMenu?.textContent).toContain("Open details");
    expect(pluginMenu?.textContent).not.toContain("SourceYes");
    const install = buttonByLabel(pluginMenu!, "Install");
    expect(install.disabled).toBe(true);
    clickButton(pluginMenu!, "Open details");
    await Promise.resolve();
    const details = host.querySelector<HTMLDialogElement>(
      ".plugin-detail-dialog",
    );
    expect(details?.textContent).toContain("SourceYes");
    expect(details?.textContent).toContain("InstalledNo");
    expect(details?.textContent).toContain("EnabledNo");
    expect(details?.textContent).toContain("ActivatedNo");
    expect(details?.textContent).toContain("RuntimeNot loaded");
    buttonByLabel(details!, "Close plugin details").click();
    await Promise.resolve();
    expect(host.textContent).toContain("Command authority is unavailable");

    clickButton(host, "Profiles");
    const category = profileCategorySelect(host);
    expect(category.value).toBe("run");
    expect(Array.from(category.options, (option) => option.textContent)).toEqual([
      "Run profiles · 0",
      "Embedding profiles · 0",
      "Memory collections · 0",
      "Capability contracts · 1",
    ]);
    selectProfileCategory(host, "contracts");
    clickButton(host, "Details");
    expect(host.textContent).toContain("model-only.v1");
    expect(host.textContent).toContain("Capability contracts");

    expect(fetchMock.mock.calls.map(([input]) => String(input))).toEqual([
      "/api/v1/plugins",
      "/api/v1/plugins/preflight",
      "/api/v1/plugins/runtime",
      "/api/v1/activated-plugin-contracts",
      "/api/v1/plugin-contracts",
      "/api/v1/status",
      "/api/v1/plugins/runtime",
    ]);
    for (const [, init] of fetchMock.mock.calls) {
      expect(init).toMatchObject({ cache: "no-store", credentials: "omit" });
    }
  });

  test("keeps profile management compact and exposes persistent guidance through accessible help", async () => {
    const { host } = renderSystem(undefined);

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Profiles");

    expect(host.querySelector(".profiles-agenda__heading")).toBeNull();
    expect(host.querySelector(".profile-inventory__header")).toBeNull();
    expect(host.querySelector(".profile-boundary-note")).toBeNull();
    expect(host.querySelector(".profile-panel-toolbar h4")).toBeNull();

    const createProfile = buttonByLabel(host, "Create profile");
    const agendaToolbar = host.querySelector(".profile-agenda-toolbar");
    const runPanel = host.querySelector('[aria-label="Run profiles"]');
    expect(runPanel?.classList.contains("profile-agenda-panel")).toBe(false);
    expect(agendaToolbar?.contains(createProfile)).toBe(true);
    expect(runPanel?.contains(createProfile)).toBe(false);
    expect(runPanel?.querySelector(".profile-panel-toolbar")).toBeNull();
    const createDescriptionId = createProfile.getAttribute("aria-describedby");
    const createTooltip = createDescriptionId
      ? document.getElementById(createDescriptionId)
      : null;
    createProfile.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));
    await waitFor(() => createTooltip?.textContent?.includes("Basic Inference or Agent"));
    expect(
      host.querySelector('button[aria-label="About run profiles"]'),
    ).toBeNull();
    expect(createTooltip?.textContent).toContain(
      "Add MCP connections and tools to any Agent profile",
    );

    selectProfileCategory(host, "embedding");
    const embeddingPanel = host.querySelector(
      '[aria-label="Embedding target presets"]',
    );
    expect(embeddingPanel?.querySelector(".system-chart__eyebrow")).toBeNull();
    expect(embeddingPanel?.querySelector(".profile-inventory__header")).toBeNull();
    expect(embeddingPanel?.querySelector(".profile-boundary-note")).toBeNull();
    const createEmbedding = buttonByLabel(host, "Create embedding target");
    expect(agendaToolbar?.contains(createEmbedding)).toBe(true);
    expect(embeddingPanel?.contains(createEmbedding)).toBe(false);
    expect(
      embeddingPanel?.querySelector(".profile-panel-toolbar"),
    ).toBeNull();

    const help = host.querySelector<HTMLButtonElement>(
      'button[aria-label="About embedding profiles"]',
    );
    const descriptionId = help?.getAttribute("aria-describedby");
    const tooltip = descriptionId
      ? document.getElementById(descriptionId)
      : null;
    help?.focus();
    await waitFor(() =>
      tooltip?.textContent?.includes("Embedding profiles are independent"),
    );
    expect(help).not.toBeNull();
    expect(tooltip?.getAttribute("role")).toBe("tooltip");
    expect(tooltip?.textContent).toContain(
      "Embedding profiles are independent from inference",
    );
    expect(tooltip?.textContent).toContain("never mutates existing corpora");

    selectProfileCategory(host, "contracts");
    const contractsPanel = host.querySelector(
      '[aria-label="Capability contract profiles"]',
    );
    const contractsHelp = host.querySelector<HTMLButtonElement>(
      'button[aria-label="About capability contract profiles"]',
    );
    expect(contractsHelp).not.toBeNull();
    expect(agendaToolbar?.contains(contractsHelp)).toBe(true);
    expect(contractsPanel?.contains(contractsHelp)).toBe(false);
    expect(
      contractsPanel?.querySelector(".profile-panel-toolbar"),
    ).toBeNull();
    expect(host.textContent).not.toContain("Create embedding target");
  });

  test("keeps plugin settings compact while preserving revision and safety guidance", async () => {
    const { host } = renderSystem(undefined);

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Settings");

    const panel = host.querySelector<HTMLElement>("#system-panel-settings");
    const toolbar = panel?.querySelector<HTMLElement>(
      '.plugin-settings-toolbar[aria-label="Plugin settings controls"]',
    );
    const navigation = panel?.querySelector<HTMLElement>(
      'nav[aria-label="Plugins with settings"]',
    );
    expect(panel).not.toBeNull();
    expect(panel?.querySelector(".system-section-heading")).toBeNull();
    expect(panel?.querySelector(".system-note")).toBeNull();
    expect(toolbar).not.toBeNull();
    expect(navigation).not.toBeNull();
    expect(navigation?.textContent).not.toContain(PLUGIN_ID);

    const help = panel?.querySelector<HTMLButtonElement>(
      'button[aria-label="About plugin settings"]',
    );
    const helpTooltip = describedTooltip(help);
    help?.focus();
    await waitFor(() => helpTooltip?.textContent?.includes("Secrets are references"));
    expect(helpTooltip?.textContent).toContain("Secrets are references");
    expect(helpTooltip?.textContent).toContain("never paste raw credentials");
    expect(helpTooltip?.textContent).toContain("never retried automatically");
    expect(
      panel?.querySelector('button[aria-label="Refresh plugin settings"]'),
    ).not.toBeNull();

    const plugin = navigation?.querySelector<HTMLButtonElement>(
      'button[aria-current="true"]',
    );
    expect(plugin?.getAttribute("aria-label")).toBe("Example plugin settings");
    expect(plugin?.hasAttribute("aria-describedby")).toBe(false);
    expect(describedTooltip(plugin)).toBeNull();
    expect(
      panel?.querySelector(".settings-document__plugin-id")?.textContent,
    ).toBe(PLUGIN_ID);

    const editor = panel?.querySelector<HTMLTextAreaElement>(
      'textarea[aria-label="Complete settings document for Example plugin"]',
    );
    expect(editor).not.toBeNull();
    expect(panel?.textContent).not.toContain("Complete settings document");
    expect(panel?.querySelector(".system-chart__eyebrow")).toBeNull();

    const fields = panel?.querySelector<HTMLButtonElement>(
      'button[aria-label="Accepted settings fields"]',
    );
    expect(fields?.textContent).toContain("1 field");
    fields?.focus();
    await waitFor(() => describedTooltip(fields)?.textContent?.includes("mode"));
    expect(describedTooltip(fields)?.textContent).toContain("mode");

    const revision = panel?.querySelector<HTMLElement>(".settings-revision");
    expect(revision?.getAttribute("aria-label")).toBe(
      "Core revision new document",
    );
    revision?.focus();
    await waitFor(() =>
      describedTooltip(revision)?.textContent?.includes("compare-and-swap"),
    );
    expect(describedTooltip(revision)?.textContent).toContain(
      "compare-and-swap",
    );

    const save = buttonByLabel(panel!, "Save current revision");
    save.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));
    await waitFor(() =>
      describedTooltip(save)?.textContent?.includes("never retried automatically"),
    );
    expect(describedTooltip(save)?.textContent).toContain(
      "never retried automatically",
    );
    expect(panel?.querySelector(".settings-document__actions")).toBeNull();
  });

  test("distinguishes a Core state reload from a required process restart", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { restartPending: true })),
    );
    const { host } = renderSystem(undefined);

    await waitFor(() => host.textContent?.includes("Branespace restart required"));

    expect(
      host.querySelector<HTMLButtonElement>(
        'button[aria-label="Refresh system settings"]',
      )?.disabled,
    ).toBe(false);
    expect(host.textContent).toContain("restart branespace serve when running from source");
    expect(host.textContent).toContain(
      "refreshing the browser does not restart them",
    );
  });

  test("keeps refreshed system projections visibly busy without showing false-empty settings", async () => {
    const { host } = renderSystem(undefined);

    await waitFor(() => host.textContent?.includes("Example plugin"));
    await waitFor(
      () => !buttonByLabel(host, "Refresh system settings").disabled,
    );
    let releaseRefresh: (() => void) | undefined;
    const refreshGate = new Promise<void>((resolve) => {
      releaseRefresh = resolve;
    });
    fetchMock.mockImplementation(async (input) => {
      await refreshGate;
      return jsonResponse(readProjection(String(input)));
    });

    clickButton(host, "Refresh system settings");

    await waitFor(() => fetchMock.mock.calls.length >= 10);
    const overview = host.querySelector<HTMLElement>(
      '#system-panel-overview:not([hidden])',
    );
    const overviewStatus = overview?.querySelector<HTMLElement>(
      '.ui-loading-indicator[role="status"]',
    );
    expect(overviewStatus?.textContent).toBe(
      "Refreshing Core system projections…",
    );
    expect(
      overviewStatus?.classList.contains("ui-loading-indicator--linear"),
    ).toBe(true);

    clickButton(host, "Settings");
    const settings = host.querySelector<HTMLElement>(
      '#system-panel-settings:not([hidden])',
    );
    const settingsStatus = settings?.querySelector<HTMLElement>(
      '.ui-loading-indicator[role="status"]',
    );
    expect(settingsStatus?.textContent).toBe(
      "Refreshing activated settings schemas from Core…",
    );
    expect(settings?.textContent).not.toContain(
      "No activated plugin currently declares a settings schema.",
    );

    releaseRefresh?.();
    await waitFor(
      () =>
        !settings?.textContent?.includes(
          "Refreshing activated settings schemas from Core…",
        ),
    );
  });

  test("keeps provider-catalog failures visible in profile workflows", async () => {
    const providerMessage = "Unable to reach the local branespace node.";
    const operations = onboardingOperations({
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
    });
    const { host } = renderSystem(undefined, undefined, operations);

    clickButton(host, "Profiles");
    await waitFor(() => !buttonByLabel(host, "Refresh profiles").disabled);
    fetchMock.mockImplementation(async (input) => {
      if (String(input) === "/api/v1/plugins/runtime") {
        throw new Error(providerMessage);
      }
      return jsonResponse(readProjection(String(input)));
    });
    buttonByLabel(host, "Refresh profiles").click();
    await waitFor(() => host.textContent?.includes(providerMessage));

    clickButton(host, "Create profile");
    const runEditor = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    const runAlert = await waitForElement<HTMLElement>(runEditor, '[role="alert"]');
    expect(runAlert.textContent).toBe(providerMessage);
    expect(
      Array.from(host.querySelectorAll('[role="alert"]')).filter(
        (candidate) => candidate.textContent === providerMessage,
      ),
    ).toEqual([runAlert]);
    clickButton(runEditor, "Cancel");

    selectProfileCategory(host, "embedding");
    const embeddingCreate = buttonByLabel(host, "Create embedding target");
    expect(embeddingCreate.disabled).toBe(true);
    const embeddingAlert = Array.from(
      host.querySelectorAll<HTMLElement>('[role="alert"]'),
    ).find((candidate) => candidate.textContent === providerMessage);
    expect(embeddingAlert).not.toBeUndefined();
    expect(embeddingAlert?.textContent).toBe(providerMessage);
    expect(embeddingAlert?.closest('[role="dialog"]')).toBeNull();
  });

  test("opens the exact section requested by the product System menu", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const [request, setRequest] = createSignal<
      { id: number; section: "overview" | "plugins" | "profiles" } | undefined
    >();
    const disposeSolid = render(
      () => (
        <SystemSurface
          pluginLifecycle={undefined}
          pluginSettings={undefined}
          sectionRequest={request()}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    setRequest({ id: 1, section: "plugins" });
    await waitFor(
      () =>
        host
          .querySelector("#system-tab-plugins")
          ?.getAttribute("aria-selected") === "true",
    );
    setRequest({ id: 2, section: "profiles" });
    await waitFor(
      () =>
        host
          .querySelector("#system-tab-profiles")
          ?.getAttribute("aria-selected") === "true",
    );
  });

  test("opens Connections from a generic data-authority blocker action", async () => {
    const domainRecordAuthorities = authorityOperations({
      listDomainRecordAuthorities: vi.fn().mockResolvedValue({
        authorities: [blockedAuthority("connection_unavailable")],
      }),
    });
    const { host } = renderSystem(
      undefined,
      undefined,
      undefined,
      undefined,
      domainRecordAuthorities,
    );

    clickButton(host, "Data Authority");
    await waitFor(() => host.textContent?.includes("Manage location"));
    await waitFor(
      () =>
        host.querySelector(".domain-authority-inventory__module")
          ?.textContent === "Example plugin",
    );
    expect(
      host.querySelector(".domain-authority-inventory__module")?.textContent,
    ).toBe("Example plugin");
    expect(
      host.querySelector(".domain-authority-inventory__secondary")?.textContent,
    ).toContain(PLUGIN_ID);
    clickButton(host, "Manage location");
    expect(
      host.querySelector(".system-agenda-dialog__header h4")?.textContent,
    ).toBe("Example plugin data location");
    await waitFor(() => host.textContent?.includes("Open connections"));
    clickButton(host, "Open connections");

    expect(
      host
        .querySelector("#system-tab-connections")
        ?.getAttribute("aria-selected"),
    ).toBe("true");
    expect(
      host.querySelector<HTMLElement>("#system-panel-connections")?.hidden,
    ).toBe(false);
    expect(host.querySelector(".system-agenda-dialog-layer")).toBeNull();
  });

  test("opens the declaring module settings from its exact blocker", async () => {
    const pluginSettings = {
      listPluginSettings: vi
        .fn<PluginSettingsOperations["listPluginSettings"]>()
        .mockResolvedValue(settingsList(settingsSnapshot("revision-1", "safe"))),
      replacePluginSettings: vi.fn(),
    };
    const domainRecordAuthorities = authorityOperations({
      listDomainRecordAuthorities: vi.fn().mockResolvedValue({
        authorities: [blockedAuthority("settings_required")],
      }),
    });
    const { host } = renderSystem(
      pluginSettings,
      undefined,
      undefined,
      undefined,
      domainRecordAuthorities,
    );

    clickButton(host, "Data Authority");
    await waitFor(() => host.textContent?.includes("Manage location"));
    clickButton(host, "Manage location");
    await waitFor(() => host.textContent?.includes("Open module settings"));
    clickButton(host, "Open module settings");

    expect(
      host.querySelector("#system-tab-settings")?.getAttribute("aria-selected"),
    ).toBe("true");
    expect(
      host
        .querySelector(`[aria-label="Example plugin settings"]`)
        ?.getAttribute("aria-current"),
    ).toBe("true");
    expect(host.querySelector(".system-agenda-dialog-layer")).toBeNull();
  });

  test("refreshes Core projections after onboarding expands the runtime", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const [revision, setRevision] = createSignal(0);
    const disposeSolid = render(
      () => (
        <SystemSurface
          coreConfigurationRevision={revision()}
          pluginLifecycle={undefined}
          pluginSettings={undefined}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Example plugin"));
    const initialFetchCount = fetchMock.mock.calls.length;
    setRevision(1);
    await waitFor(() => fetchMock.mock.calls.length === initialFetchCount + 5);
  });

  test("refreshes durable projections when locked command authority becomes available", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const operations = lifecycleOperations({});
    const [availableOperations, setAvailableOperations] =
      createSignal<PluginLifecycleOperations | undefined>(operations);
    const disposeSolid = render(
      () => (
        <SystemSurface
          pluginLifecycle={availableOperations()}
          pluginSettings={undefined}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Example plugin"));
    const initialFetchCount = fetchMock.mock.calls.length;
    setAvailableOperations(undefined);
    await Promise.resolve();
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );

    setAvailableOperations(operations);

    await waitFor(() => fetchMock.mock.calls.length === initialFetchCount + 5);
    await waitFor(() => host.textContent?.includes("Installed v1.0.0"));
  });
});
