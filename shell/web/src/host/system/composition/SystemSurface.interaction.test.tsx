import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { ApiClientError } from "../../../bridge/transport/apiClient";
import {
  ManagedRuntimeGenerationUnchangedError,
  ManagedRuntimeHoldUnavailableError,
  ManagedRuntimeReconciliationPendingError,
} from "../../../bridge/authority/stableShellAuthority";
import type {
  AgenticHostOperations,
  ModelOptionCatalog,
} from "../../../contracts/agents/agentic";
import type { AgenticRunDefaultsSource } from "../../../contracts/agents/agenticRunDefaults";
import type {
  ManagedRuntimeReconciler,
  PluginLifecycleOperations,
} from "../../../contracts/plugins/pluginLifecycle";
import type {
  DomainRecordAuthority,
  DomainRecordAuthorityOperations,
} from "../../../contracts/records/domainRecordAuthorities";
import type {
  PluginSettingsList,
  PluginSettingsOperations,
  PluginSettingsSnapshot,
} from "../../../contracts/plugins/pluginSettings";
import type { OnboardingOperations } from "../../../contracts/onboarding/onboarding";
import type { PluginInventory } from "../../../contracts/plugins/pluginSystem";
import { SystemSurface } from "./SystemSurface";
import type { SystemSectionRequest } from "./SystemSurface";
import type { FunctionToolProfileOperations } from "../../../contracts/functionTools/functionTools";
import type { FunctionToolGrantOperations } from "../../../contracts/functionTools/functionToolGrants";
import { GRANT_PROFILE } from "../../../../test-support/functionToolGrants";

const PLUGIN_ID = "ai.branespace.example";
const DIGEST = `sha256:${"a".repeat(64)}`;
const COMPUTER_SELECTION_ID = `sha256:${"b".repeat(64)}`;
const FULL_RESTART_RECOVERY_MESSAGE =
  "Branespace restarted and restored the workspace. The earlier plugin command outcome was not verified. Review the current plugin state before making another change.";
const SEQUENTIAL_AGENT_PROVIDER_ID =
  "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host";
const activeDisposers: Array<() => void> = [];
let fetchMock: ReturnType<typeof vi.fn<typeof fetch>>;

describe("SystemSurface Core projection boundary", () => {
  beforeEach(() => {
    document.body.replaceChildren();
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      callback(0);
      return 1;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    fetchMock = vi.fn<typeof fetch>(async (input) =>
      jsonResponse(readProjection(String(input))),
    );
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    for (const dispose of activeDisposers.splice(0)) {
      dispose();
    }
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });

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
    expect(plugin?.getAttribute("aria-label")).toBe("Example settings");
    expect(plugin?.hasAttribute("aria-describedby")).toBe(false);
    expect(describedTooltip(plugin)).toBeNull();
    expect(
      panel?.querySelector(".settings-document__plugin-id")?.textContent,
    ).toBe(PLUGIN_ID);

    const editor = panel?.querySelector<HTMLTextAreaElement>(
      'textarea[aria-label="Complete settings document for Example"]',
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

  test("shows profile catalog progress until all initial profile data settles", async () => {
    const runtimeGate = deferred<void>();
    fetchMock.mockImplementation(async (input) => {
      if (String(input).includes("/api/v1/plugins/runtime")) {
        await runtimeGate.promise;
      }
      return jsonResponse(readProjection(String(input)));
    });
    const compositionPending = deferred<
      Awaited<ReturnType<OnboardingOperations["listCompositionPresets"]>>
    >();
    const sequentialPending = deferred<
      Awaited<
        ReturnType<OnboardingOperations["listSequentialCompositionPresets"]>
      >
    >();
    const embeddingPending = deferred<
      Awaited<ReturnType<OnboardingOperations["listEmbeddingTargetPresets"]>>
    >();
    const operations = onboardingOperations({
      listCompositionPresets: vi.fn(() => compositionPending.promise),
      listSequentialCompositionPresets: vi.fn(
        () => sequentialPending.promise,
      ),
      listEmbeddingTargetPresets: vi.fn(() => embeddingPending.promise),
    });
    const { host } = renderSystem(undefined, undefined, operations);

    clickButton(host, "Profiles");
    const profiles = host.querySelector<HTMLElement>(
      '#system-panel-profiles:not([hidden]) .profiles-agenda',
    );
    await waitFor(
      () =>
        profiles?.textContent?.includes("Loading profile catalogs from Core…"),
    );
    const indicator = profiles?.querySelector<HTMLElement>(
      '.ui-loading-indicator[role="status"]',
    );
    expect(indicator?.classList.contains("ui-loading-indicator--linear")).toBe(
      true,
    );
    expect(profiles?.getAttribute("aria-busy")).toBe("true");
    expect(profileCategorySelect(host).options[0]?.textContent).toBe(
      "Run profiles · …",
    );
    expect(profiles?.textContent).not.toContain("No run profiles yet");

    compositionPending.resolve({ defaultPresetId: null, presets: [] });
    sequentialPending.resolve({ defaultPresetId: null, presets: [] });
    embeddingPending.resolve({ defaultPresetId: null, presets: [] });
    await Promise.resolve();
    expect(profiles?.getAttribute("aria-busy")).toBe("true");

    runtimeGate.resolve();
    await waitFor(() => profiles?.getAttribute("aria-busy") === "false");

    expect(profiles?.querySelector(".ui-loading-indicator")).toBeNull();
    expect(profileCategorySelect(host).options[0]?.textContent).toBe(
      "Run profiles · 0",
    );
    expect(profiles?.textContent).toContain("No run profiles yet");
  });

  test("shows accessible progress while discovering provider model options", async () => {
    const pendingCatalog = deferred<ModelOptionCatalog>();
    const listModelOptions = vi.fn(() => pendingCatalog.promise);
    const agenticHost: AgenticHostOperations = {
      sessionWorkspace: {} as AgenticHostOperations["sessionWorkspace"],
      bindAgenticView: () =>
        ({ listModelOptions }) as unknown as ReturnType<
          AgenticHostOperations["bindAgenticView"]
        >,
    };
    const operations = onboardingOperations({
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
    });
    const { host } = renderSystem(
      undefined,
      undefined,
      operations,
      agenticHost,
    );

    clickButton(host, "Profiles");
    await waitFor(() => !buttonByLabel(host, "Create profile").disabled);
    clickButton(host, "Create profile");
    await waitFor(() => !buttonByLabel(host, "Load available models").disabled);
    clickButton(host, "Load available models");

    await waitFor(() => listModelOptions.mock.calls.length === 1);
    const profiles = host.querySelector<HTMLElement>(
      '#system-panel-profiles:not([hidden]) .profiles-agenda',
    );
    const editor = profiles?.querySelector<HTMLFormElement>(
      ".profile-editor-form",
    );
    const indicator = editor?.querySelector<HTMLElement>(
      '.ui-loading-indicator[role="status"]',
    );
    expect(indicator?.textContent).toBe("Loading compatible choices…");
    expect(indicator?.getAttribute("aria-live")).toBe("polite");
    expect(indicator?.classList.contains("ui-loading-indicator--linear")).toBe(
      true,
    );
    expect(editor?.getAttribute("aria-busy")).toBe("true");

    pendingCatalog.resolve({
      state: "ready",
      reason: null,
      requestedProviderId: "ai.branespace.provider.openai.default",
      providerId: "ai.branespace.provider.openai.default",
      providerPluginId: "ai.branespace.provider.openai",
      capabilityName: "model.infer",
      providerClass: "remote_service",
      dataEgressClass: "external",
      connectionTypeId: "openai-api-key",
      providerArtifactDigest: DIGEST,
      options: [{ modelId: "gpt-5.6", availability: "available" }],
    });
    await waitFor(() => editor?.getAttribute("aria-busy") === "false");

    expect(editor?.querySelector(".ui-loading-indicator")).toBeNull();
    expect(
      host.querySelector<HTMLSelectElement>(
        'select[aria-label="Inference model ID"]',
      )?.value,
    ).toBe("gpt-5.6");
  });

  test.each(["run", "embedding"] as const)("preserves the selected %s model when refreshing its catalog", async (kind) => {
    const read = vi.fn(async (providerId: string) => ({
      state: "ready", reason: null, requestedProviderId: providerId,
      providerId, providerPluginId: "ai.branespace.provider.openai",
      capabilityName: kind === "run" ? "model.infer" : "model.embed",
      providerClass: "remote_service", dataEgressClass: "external",
      connectionTypeId: "openai-api-key", providerArtifactDigest: DIGEST,
      options: [{ modelId: "catalog-first", availability: "available", dimensions: 1536, vectorSpaceDigest: DIGEST }],
    }));
    const agenticHost: AgenticHostOperations = {
      sessionWorkspace: {} as AgenticHostOperations["sessionWorkspace"],
      bindAgenticView: () => ({ listModelOptions: read, listEmbeddingModelOptions: read }) as unknown as ReturnType<AgenticHostOperations["bindAgenticView"]>,
    };
    const { host } = renderSystem(undefined, undefined, onboardingOperations({}), agenticHost);
    clickButton(host, "Profiles");
    await waitFor(() => !buttonByLabel(host, "Create profile").disabled);
    if (kind === "embedding") selectProfileCategory(host, "embedding");
    clickButton(host, kind === "run" ? "Create profile" : "Create embedding target");
    const label = kind === "run" ? "Inference model ID" : "Embedding model ID";
    setInputValue(await waitForElement<HTMLInputElement>(host, `input[aria-label="${label}"]`), "chosen-model");
    clickButton(host, kind === "run" ? "Load available models" : "Discover models");
    await waitFor(() => read.mock.calls.length === 1);
    const select = await waitForElement<HTMLSelectElement>(host, `select[aria-label="${label}"]`);
    expect(select.value).toBe("chosen-model");
    expect(select.selectedOptions[0]?.textContent).toContain("Not in the latest list");
    expect([...select.options].some((item) => item.value === "catalog-first")).toBe(true);
  });

  test("keeps profile creation progress inside the owning editor dialog", async () => {
    const created = compositionPreset();
    const refreshPending = deferred<
      Awaited<ReturnType<OnboardingOperations["listCompositionPresets"]>>
    >();
    const listCompositionPresets = vi
      .fn<OnboardingOperations["listCompositionPresets"]>()
      .mockResolvedValueOnce({ defaultPresetId: null, presets: [] })
      .mockImplementationOnce(() => refreshPending.promise);
    const createCompositionPreset = vi
      .fn<OnboardingOperations["createCompositionPreset"]>()
      .mockResolvedValue(created);
    const operations = onboardingOperations({
      listCompositionPresets,
      createCompositionPreset,
      setDefaultCompositionPreset: vi.fn().mockResolvedValue(undefined),
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
    });
    const { host } = renderSystem(undefined, undefined, operations);

    await waitFor(() => listCompositionPresets.mock.calls.length === 1);
    clickButton(host, "Profiles");
    await waitFor(() => !buttonByLabel(host, "Create profile").disabled);
    clickButton(host, "Create profile");
    await waitForRunProviderSelection(host);
    setInputValue(
      await waitForElement<HTMLInputElement>(
        host,
        'input[aria-label="Inference model ID"]',
      ),
      "gpt-5.6-terra",
    );
    setInputValue(
      await waitForElement<HTMLInputElement>(
        host,
        'input[aria-label="Profile name"]',
      ),
      "Visible progress",
    );
    const dialog = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    finishProfileWizard(dialog).click();

    await waitFor(() => listCompositionPresets.mock.calls.length === 2);
    const editor = dialog.querySelector<HTMLFormElement>(
      ".profile-editor-form",
    );
    const indicator = editor?.querySelector<HTMLElement>(
      '.ui-loading-indicator[role="status"]',
    );
    expect(indicator?.textContent).toBe(
      "Saving profile…",
    );
    expect(indicator?.classList.contains("ui-loading-indicator--linear")).toBe(
      true,
    );
    expect(editor?.getAttribute("aria-busy")).toBe("true");
    expect(
      host.querySelector(
        '#system-panel-profiles:not([hidden]) .profiles-agenda > .ui-loading-indicator',
      ),
    ).toBeNull();

    refreshPending.resolve({
      defaultPresetId: created.presetId,
      presets: [created],
    });
    await waitFor(() => host.querySelector('[role="dialog"]') === null);
    expect(createCompositionPreset).toHaveBeenCalledTimes(1);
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
        .querySelector(`[aria-label="Example settings"]`)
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

  test("preserves an owned lifecycle result across command-authority rollover", async () => {
    const installResult = {
      operation: "install" as const,
      pluginId: PLUGIN_ID,
      version: "1.0.0",
      state: "installed" as const,
      activated: null,
      alreadyApplied: false,
      manifestDigest: null,
      runtimeArtifactRevision: null,
      runtimeReconciliation: "not_required" as const,
      failureCode: null,
      failureDetail: null,
    };
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockResolvedValue(installResult);
    const operations = lifecycleOperations({ installPlugin });
    const [availableOperations, setAvailableOperations] =
      createSignal<PluginLifecycleOperations | undefined>(operations);
    const reconciliationPending = deferred<
      Awaited<ReturnType<ManagedRuntimeReconciler>>
    >();
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind !== "mutation") {
        throw new Error("unexpected verification retry");
      }
      await installPlugin(request.options);
      return reconciliationPending.promise;
    });
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <SystemSurface
          pluginLifecycle={availableOperations()}
          reconcileManagedRuntime={reconcile}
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
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Install");

    await waitFor(() => installPlugin.mock.calls.length === 1);
    expect(installPlugin).toHaveBeenCalledWith({
      plugin: expect.objectContaining({
        pluginId: PLUGIN_ID,
        sourceVersion: "1.0.0",
        sourceManifestDigest: DIGEST,
        lifecycleVersion: null,
        lifecycleState: null,
      }),
      signal: expect.any(AbortSignal),
    });
    setAvailableOperations(undefined);
    await Promise.resolve();
    setAvailableOperations(operations);
    reconciliationPending.resolve({
      result: installResult,
      responseLost: false,
      resolution: "verified",
    });
    await waitFor(() => host.textContent?.includes("Install completed"));
    expect(installPlugin).toHaveBeenCalledTimes(1);
    expect(reconcile).toHaveBeenCalledOnce();
  });
  test("offers an explicit replacement when the local source release differs", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockResolvedValue({
        operation: "install",
        pluginId: PLUGIN_ID,
        version: "1.0.0", state: "installed",
        activated: null,
        alreadyApplied: false, manifestDigest: null, runtimeArtifactRevision: null,
        runtimeReconciliation: "not_required",
        failureCode: null,
        failureDetail: null,
      });
    const { host } = renderSystem(
      undefined,
      lifecycleOperations({ installPlugin }),
    );

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Replace release");

    await waitFor(() => installPlugin.mock.calls.length === 1);
    expect(installPlugin).toHaveBeenCalledWith({
      plugin: expect.objectContaining({
        sourceVersion: "1.1.0",
        lifecycleVersion: "1.0.0",
        lifecycleState: "enabled",
      }),
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.textContent?.includes("Replace release completed"));
    expect(host.textContent).not.toContain("Restart the Branespace development server to apply the runtime change");
  });

  test("clears an owned generation error after a full restart restores command authority", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockResolvedValue({
        operation: "install",
        pluginId: PLUGIN_ID,
        version: "1.0.0",
        state: "installed",
        activated: null,
        alreadyApplied: false,
        manifestDigest: null,
        runtimeArtifactRevision: null,
        runtimeReconciliation: "managed_reconnect",
        failureCode: null,
        failureDetail: null,
      });
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind === "mutation") await installPlugin(request.options);
      throw new ManagedRuntimeGenerationUnchangedError();
    });
    const operations = lifecycleOperations({ installPlugin });
    const [availableOperations, setAvailableOperations] =
      createSignal<PluginLifecycleOperations | undefined>(operations);
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <SystemSurface
          pluginLifecycle={availableOperations()}
          reconcileManagedRuntime={reconcile}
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
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Replace release");

    await waitFor(() =>
      host.textContent?.includes("Branespace did not retry the command"),
    );
    expect(host.textContent).toContain("Restart Branespace before continuing");
    expect(host.textContent).not.toContain("Retry runtime verification");
    expect(reconcile).toHaveBeenCalledOnce();
    expect(installPlugin).toHaveBeenCalledOnce();

    const fetchCountBeforeRestartRecovery = fetchMock.mock.calls.length;
    setAvailableOperations(undefined);
    await Promise.resolve();
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input))),
    );
    setAvailableOperations(operations);

    await waitFor(
      () => fetchMock.mock.calls.length === fetchCountBeforeRestartRecovery + 5,
    );
    await waitFor(
      () => !buttonByLabel(host, "Refresh system settings").disabled,
    );
    expect(host.textContent).not.toContain("Branespace did not retry the command");
    expect(host.textContent).not.toContain("Restart Branespace before continuing");
  });

  test("does not offer verification retry when another page owns the durable hold", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const installPlugin = vi.fn<PluginLifecycleOperations["installPlugin"]>();
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async () => {
      throw new ManagedRuntimeHoldUnavailableError();
    });
    const operations = lifecycleOperations({ installPlugin });
    const [availableOperations, setAvailableOperations] =
      createSignal<PluginLifecycleOperations | undefined>(operations);
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <SystemSurface
          pluginLifecycle={availableOperations()}
          reconcileManagedRuntime={reconcile}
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
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Replace release");

    await waitFor(() => host.textContent?.includes("No plugin command was sent"));
    expect(host.textContent).toContain("Another Branespace page");
    expect(host.textContent).not.toContain("Retry runtime verification");
    expect(reconcile).toHaveBeenCalledOnce();
    expect(installPlugin).not.toHaveBeenCalled();
    expect(buttonByLabel(host, "Refresh system settings").disabled).toBe(true);

    const fetchCountBeforeRecovery = fetchMock.mock.calls.length;
    setAvailableOperations(undefined);
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input))),
    );
    setAvailableOperations(operations);

    await waitFor(() => fetchMock.mock.calls.length === fetchCountBeforeRecovery + 5);
    expect(fetchMock.mock.calls.length).toBe(fetchCountBeforeRecovery + 5);
    await waitFor(
      () => !buttonByLabel(host, "Refresh system settings").disabled,
    );
    expect(host.textContent).not.toContain("Wait a moment, then reload this page");
  });

  test("reports full-product recovery without claiming the prior command was verified", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockResolvedValue({
        operation: "install",
        pluginId: PLUGIN_ID,
        version: "1.1.0",
        state: "installed",
        activated: null,
        alreadyApplied: false,
        manifestDigest: null,
        runtimeArtifactRevision: null,
        runtimeReconciliation: "managed_reconnect",
        failureCode: null,
        failureDetail: null,
      });
    const acknowledge = vi.fn(async () => {});
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind !== "mutation") {
        throw new Error("unexpected verification retry");
      }
      await installPlugin(request.options);
      return {
        result: undefined,
        responseLost: true as const,
        resolution: "full_restart_recovered",
        recoveryNotice: {
          resolution: "full_restart_recovered",
          message: FULL_RESTART_RECOVERY_MESSAGE,
          acknowledge,
        },
      };
    });
    const { host } = renderSystem(
      undefined,
      lifecycleOperations({ installPlugin }),
      undefined,
      undefined,
      undefined,
      undefined,
      reconcile,
    );

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Replace release");

    await waitFor(() =>
      host.textContent?.includes(
        "The earlier plugin command outcome was not verified",
      ),
    );
    expect(host.textContent).toContain("Review the current plugin state");
    expect(host.textContent).not.toContain(
      "verified the requested runtime state",
    );
    expect(host.textContent).not.toContain("Retry runtime verification");
    expect(reconcile).toHaveBeenCalledOnce();
    expect(installPlugin).toHaveBeenCalledOnce();
    expect(host.textContent).not.toContain("Dismiss recovery notice");
    expect(acknowledge).not.toHaveBeenCalled();
  });

  test("retires explicit verification retry when the runtime generation stays unchanged", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockResolvedValue({
        operation: "install",
        pluginId: PLUGIN_ID,
        version: "1.0.0",
        state: "installed",
        activated: null,
        alreadyApplied: false,
        manifestDigest: null,
        runtimeArtifactRevision: null,
        runtimeReconciliation: "managed_reconnect",
        failureCode: null,
        failureDetail: null,
      });
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind === "mutation") {
        await installPlugin(request.options);
        throw new ManagedRuntimeReconciliationPendingError("not ready");
      }
      throw new ManagedRuntimeGenerationUnchangedError();
    });
    const { host } = renderSystem(
      undefined,
      lifecycleOperations({ installPlugin }),
      undefined,
      undefined,
      undefined,
      undefined,
      reconcile,
    );

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Replace release");

    await waitFor(() => host.textContent?.includes("Retry runtime verification"));
    clickButton(host, "Retry runtime verification");
    await waitFor(() =>
      host.textContent?.includes("Branespace did not retry the command"),
    );
    expect(host.textContent).toContain("Restart Branespace before continuing");
    expect(host.textContent).not.toContain("Retry runtime verification");
    expect(reconcile).toHaveBeenCalledTimes(2);
    expect(installPlugin).toHaveBeenCalledOnce();
  });

  test.each([
    {
      label: "response-lost state verification",
      outcome: {
        result: undefined,
        responseLost: true as const,
        resolution: "verified" as const,
      },
      expected: "verified the requested runtime state",
      forbidden: "Replace release completed",
    },
    {
      label: "full-product restart recovery",
      outcome: {
        result: undefined,
        responseLost: true as const,
        resolution: "full_restart_recovered" as const,
        recoveryNotice: {
          resolution: "full_restart_recovered" as const,
          message: FULL_RESTART_RECOVERY_MESSAGE,
          acknowledge: vi.fn(async () => {}),
        },
      },
      expected: "The earlier plugin command outcome was not verified",
      forbidden: "verified the requested runtime state",
    },
  ])(
    "reports $label neutrally after explicit verification retry",
    async ({ outcome, expected, forbidden }) => {
      fetchMock.mockImplementation(async (input) =>
        jsonResponse(readProjection(String(input), { updatePending: true })),
      );
      const installPlugin = vi
        .fn<PluginLifecycleOperations["installPlugin"]>()
        .mockResolvedValue({
          operation: "install",
          pluginId: PLUGIN_ID,
          version: "1.1.0",
          state: "installed",
          activated: null,
          alreadyApplied: false,
          manifestDigest: null,
          runtimeArtifactRevision: null,
          runtimeReconciliation: "managed_reconnect",
          failureCode: null,
          failureDetail: null,
        });
      const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
        if (request.kind === "mutation") {
          await installPlugin(request.options);
          throw new ManagedRuntimeReconciliationPendingError("not ready");
        }
        return outcome;
      });
      const { host } = renderSystem(
        undefined,
        lifecycleOperations({ installPlugin }),
        undefined,
        undefined,
        undefined,
        undefined,
        reconcile,
      );

      await waitFor(() => host.textContent?.includes("Example plugin"));
      clickButton(host, "Plugins");
      clickButton(host, "Actions and details for Example plugin");
      await Promise.resolve();
      clickButton(document, "Replace release");
      await waitFor(() =>
        host.textContent?.includes("Retry runtime verification"),
      );
      clickButton(host, "Retry runtime verification");

      await waitFor(() => host.textContent?.includes(expected));
      expect(host.textContent).not.toContain(forbidden);
      expect(host.textContent).not.toContain("Retry runtime verification");
      expect(reconcile).toHaveBeenCalledTimes(2);
      expect(installPlugin).toHaveBeenCalledOnce();
    },
  );

  test("keeps candidate inventory private until managed reconciliation accepts it", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const result = {
      operation: "install" as const,
      pluginId: PLUGIN_ID,
      version: "1.1.0",
      state: "installed",
      activated: null,
      alreadyApplied: false,
      manifestDigest: null,
      runtimeArtifactRevision: null,
      runtimeReconciliation: "managed_reconnect" as const,
      failureCode: null,
      failureDetail: null,
    };
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockResolvedValue(result);
    const candidateGeneration = "20000000-0000-4000-8000-000000000002";
    let candidateVerified = false;
    let candidateSignal: AbortSignal | undefined;
    let rejectedCandidateSignalAborted = false;
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind !== "mutation") {
        throw new Error("unexpected verification retry");
      }
      const submitted = request.options.plugin;
      await installPlugin(request.options);
      const candidate: PluginInventory = {
        runtimeGenerationId: candidateGeneration,
        sourceDiscoveredCount: 1,
        sourceErrorCount: 0,
        sourceConflictCount: 0,
        lifecycleRecordCount: 1,
        lifecycleError: null,
        activationError: null,
        runtimeSourceErrorCount: 0,
        runtimeSourceConflictCount: 0,
        runtimeLifecycleError: null,
        runtimeActivationError: null,
        runtimeStarted: true,
        activatedRuntimeIdentityOmittedCount: 0,
        activatedRuntimeIdentities: [],
        entries: [
          {
            ...submitted,
            name: "Unverified candidate",
            lifecycleVersion: result.version,
            lifecycleState: "installed",
            enabled: false,
            activated: false,
            runtimeLoaded: false,
            runtimeState: "skipped_not_activated",
            runtimeDetail: null,
          },
        ],
      };
      await expect(
        request.verify(
          {
            inspectPluginInventory: async (options) => {
              options?.signal?.addEventListener(
                "abort",
                () => {
                  rejectedCandidateSignalAborted = true;
                },
                { once: true },
              );
              throw new Error("one candidate read failed early");
            },
          },
          candidateGeneration,
          result,
        ),
      ).rejects.toThrow("one candidate read failed early");
      candidateVerified = await request.verify(
        {
          inspectPluginInventory: async (options) => {
            candidateSignal = options?.signal;
            return candidate;
          },
        },
        candidateGeneration,
        result,
      );
      throw new ManagedRuntimeReconciliationPendingError("not ready");
    });
    const { host } = renderSystem(
      undefined,
      lifecycleOperations({ installPlugin }),
      undefined,
      undefined,
      undefined,
      undefined,
      reconcile,
    );

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Replace release");

    await waitFor(() => host.textContent?.includes("Retry runtime verification"));
    expect(candidateVerified).toBe(true);
    expect(candidateSignal?.aborted).toBe(true);
    expect(rejectedCandidateSignalAborted).toBe(true);
    expect(host.textContent).toContain("Example plugin");
    expect(host.textContent).not.toContain("Unverified candidate");
    expect(buttonByLabel(host, "Refresh system settings").disabled).toBe(true);
    expect(installPlugin).toHaveBeenCalledOnce();
  });

  test("accepts an activated view-only artifact with no Python runtime entrypoint", async () => {
    fetchMock.mockImplementation(async (input) => {
      const path = String(input);
      const projection = readProjection(path, { restartPending: true });
      if (path === "/api/v1/plugins") {
        const plugin = (
          projection as { entries: Array<{ activated: boolean }> }
        ).entries[0];
        if (plugin !== undefined) plugin.activated = false;
      }
      return jsonResponse(projection);
    });
    const result = {
      operation: "activate" as const,
      pluginId: PLUGIN_ID,
      version: "1.0.0",
      state: null,
      activated: true,
      alreadyApplied: false,
      manifestDigest: DIGEST,
      runtimeArtifactRevision: COMPUTER_SELECTION_ID,
      runtimeReconciliation: "managed_reconnect" as const,
      failureCode: null,
      failureDetail: null,
    };
    const activatePlugin = vi
      .fn<PluginLifecycleOperations["activatePlugin"]>()
      .mockResolvedValue(result);
    const candidateGeneration = "20000000-0000-4000-8000-000000000002";
    let candidateVerified = false;
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind !== "mutation" || request.operation !== "activate") {
        throw new Error("unexpected reconciliation request");
      }
      const submitted = request.options.plugin;
      await activatePlugin(request.options);
      const candidate: PluginInventory = {
        runtimeGenerationId: candidateGeneration,
        sourceDiscoveredCount: 1,
        sourceErrorCount: 0,
        sourceConflictCount: 0,
        lifecycleRecordCount: 1,
        lifecycleError: null,
        activationError: null,
        runtimeSourceErrorCount: 0,
        runtimeSourceConflictCount: 0,
        runtimeLifecycleError: null,
        runtimeActivationError: null,
        runtimeStarted: true,
        activatedRuntimeIdentityOmittedCount: 0,
        activatedRuntimeIdentities: [
          {
            pluginId: PLUGIN_ID,
            manifestDigest: DIGEST,
            runtimeArtifactRevision: COMPUTER_SELECTION_ID,
          },
        ],
        entries: [
          {
            ...submitted,
            activated: true,
            runtimeLoaded: false,
            runtimeState: "skipped_no_runtime_entrypoint",
            runtimeDetail: "No Python runtime entrypoint is declared.",
          },
        ],
      };
      const knownResponseVerified = await request.verify(
        {
          inspectPluginInventory: async () => candidate,
        },
        candidateGeneration,
        result,
      );
      const lostResponseVerified = await request.verify(
        {
          inspectPluginInventory: async () => candidate,
        },
        candidateGeneration,
        undefined,
      );
      candidateVerified = knownResponseVerified && lostResponseVerified;
      if (!candidateVerified) {
        throw new ManagedRuntimeReconciliationPendingError("not ready");
      }
      return { result, responseLost: false, resolution: "verified" };
    });
    const { host } = renderSystem(
      undefined,
      lifecycleOperations({ activatePlugin }),
      undefined,
      undefined,
      undefined,
      undefined,
      reconcile,
    );

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Activate");
    await waitFor(() => host.textContent?.includes("Confirm activation"));
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Confirm activation");

    await waitFor(() => host.textContent?.includes("Activate completed"));
    expect(candidateVerified).toBe(true);
    expect(reconcile).toHaveBeenCalledOnce();
    expect(activatePlugin).toHaveBeenCalledOnce();
  });

  test("fences a projection refresh already in flight when the managed hold begins", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const result = {
      operation: "install" as const,
      pluginId: PLUGIN_ID,
      version: "1.1.0",
      state: "installed",
      activated: null,
      alreadyApplied: false,
      manifestDigest: null,
      runtimeArtifactRevision: null,
      runtimeReconciliation: "managed_reconnect" as const,
      failureCode: null,
      failureDetail: null,
    };
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockResolvedValue(result);
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind !== "mutation") {
        throw new Error("unexpected verification retry");
      }
      await installPlugin(request.options);
      throw new ManagedRuntimeReconciliationPendingError("not ready");
    });
    const { host } = renderSystem(
      undefined,
      lifecycleOperations({ installPlugin }),
      undefined,
      undefined,
      undefined,
      undefined,
      reconcile,
    );
    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Open details");
    await Promise.resolve();

    const stalePlugins = readProjection("/api/v1/plugins", {
      updatePending: true,
    }) as { entries: Array<{ name: string }> };
    stalePlugins.entries[0]!.name = "Stale refresh result";
    const refreshGate = deferred<Response>();
    let delayedRefreshStarted = false;
    fetchMock.mockImplementation(async (input) => {
      const path = String(input);
      if (path === "/api/v1/plugins" && !delayedRefreshStarted) {
        delayedRefreshStarted = true;
        return refreshGate.promise;
      }
      return jsonResponse(readProjection(path, { updatePending: true }));
    });
    const replace = buttonByLabel(host, "Replace release");
    const invokeReplace = (
      replace as HTMLButtonElement & { $$click?: () => void }
    ).$$click;
    expect(invokeReplace).toBeTypeOf("function");
    buttonByLabel(host, "Refresh system settings").click();
    await waitFor(() => delayedRefreshStarted);
    invokeReplace?.();
    await waitFor(() => reconcile.mock.calls.length === 1);
    refreshGate.resolve(jsonResponse(stalePlugins));
    await waitFor(() => host.textContent?.includes("Retry runtime verification"));
    await Promise.resolve();
    expect(host.textContent).toContain("Example plugin");
    expect(host.textContent).not.toContain("Stale refresh result");
    expect(buttonByLabel(host, "Refresh system settings").disabled).toBe(true);
    expect(installPlugin).toHaveBeenCalledOnce();
  });

  test("refreshes lifecycle identity after a coordinated definite conflict", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockRejectedValue(
        new ApiClientError("Plugin lifecycle identity conflict.", "http", 409),
      );
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind !== "mutation") {
        throw new Error("unexpected verification retry");
      }
      return {
        result: await installPlugin(request.options),
        responseLost: false,
        resolution: "verified",
      };
    });
    const { host } = renderSystem(
      undefined,
      lifecycleOperations({ installPlugin }),
      undefined,
      undefined,
      undefined,
      undefined,
      reconcile,
    );

    await waitFor(() => host.textContent?.includes("Example plugin"));
    const initialFetchCount = fetchMock.mock.calls.length;
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Replace release");

    await waitFor(() =>
      host.textContent?.includes("newer plugin lifecycle identity"),
    );
    await waitFor(() => fetchMock.mock.calls.length === initialFetchCount + 5);
    expect(buttonByLabel(host, "Refresh system settings").disabled).toBe(false);
    expect(reconcile).toHaveBeenCalledOnce();
    expect(installPlugin).toHaveBeenCalledOnce();
  });

  test("replaces the complete settings document against the current revision", async () => {
    const listPluginSettings = vi.fn<
      PluginSettingsOperations["listPluginSettings"]
    >().mockResolvedValue(settingsList(settingsSnapshot("revision-1", "safe")));
    const replacePluginSettings = vi.fn<
      PluginSettingsOperations["replacePluginSettings"]
    >().mockResolvedValue(settingsSnapshot("revision-2", "fast"));
    const operations = { listPluginSettings, replacePluginSettings };
    const { host } = renderSystem(operations);

    await waitFor(() => listPluginSettings.mock.calls.length === 1);
    clickButton(host, "Settings");
    const editor = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    await waitFor(() => editor.value.includes('"safe"'));
    setInputValue(editor, '{"mode":"fast","nested":{"enabled":true}}');
    clickButton(host, "Save current revision");

    await waitFor(() => replacePluginSettings.mock.calls.length === 1);
    expect(replacePluginSettings).toHaveBeenCalledWith({
      pluginId: PLUGIN_ID,
      expectedRevision: "revision-1",
      settings: { mode: "fast", nested: { enabled: true } },
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.textContent?.includes("Settings saved"));
    expect(editor.value).toContain('"mode": "fast"');
    expect(host.textContent).toContain("revision-2");
  });

  test("refreshes a conflicting revision while preserving the draft and never auto-retries", async () => {
    const listPluginSettings = vi
      .fn<PluginSettingsOperations["listPluginSettings"]>()
      .mockResolvedValueOnce(settingsList(settingsSnapshot("revision-1", "safe")))
      .mockResolvedValueOnce(settingsList(settingsSnapshot("revision-2", "remote")));
    const replacePluginSettings = vi
      .fn<PluginSettingsOperations["replacePluginSettings"]>()
      .mockRejectedValueOnce(
        new ApiClientError("Core returned a revision conflict.", "http", 409),
      );
    const { host } = renderSystem({ listPluginSettings, replacePluginSettings });

    await waitFor(() => listPluginSettings.mock.calls.length === 1);
    clickButton(host, "Settings");
    const editor = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    await waitFor(() => editor.value.includes('"safe"'));
    const localDraft = '{"mode":"mine"}';
    setInputValue(editor, localDraft);
    clickButton(host, "Save current revision");

    await waitFor(() => listPluginSettings.mock.calls.length === 2);
    await waitFor(() => host.textContent?.includes("newer settings revision"));
    expect(replacePluginSettings).toHaveBeenCalledTimes(1);
    expect(editor.value).toBe(localDraft);
    expect(host.textContent).toContain("revision-2");
    await Promise.resolve();
    expect(replacePluginSettings).toHaveBeenCalledTimes(1);
  });

  test("reconciles an ambiguous embedding-default write without replaying it", async () => {
    const onRunProfilesChanged = vi.fn();
    const listEmbeddingTargetPresets = vi
      .fn<OnboardingOperations["listEmbeddingTargetPresets"]>()
      .mockResolvedValue(embeddingPresetList());
    const setDefaultEmbeddingTargetPreset = vi
      .fn<OnboardingOperations["setDefaultEmbeddingTargetPreset"]>()
      .mockRejectedValueOnce(
        new ApiClientError(
          "Embedding preset default outcome is unknown; refetch before another command.",
          "http",
          503,
        ),
      );
    const operations = onboardingOperations({
      listEmbeddingTargetPresets,
      setDefaultEmbeddingTargetPreset,
    });
    const { host } = renderSystem(
      undefined,
      undefined,
      operations,
      undefined,
      undefined,
      onRunProfilesChanged,
    );

    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 1);
    clickButton(host, "Profiles");
    selectProfileCategory(host, "embedding");
    await waitFor(() => host.textContent?.includes("Organization embeddings"));
    clickButton(host, "Set default");

    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 2);
    await waitFor(() => host.textContent?.includes("outcome is unknown"));
    expect(setDefaultEmbeddingTargetPreset).toHaveBeenCalledTimes(1);
    expect(setDefaultEmbeddingTargetPreset).toHaveBeenCalledWith({
      presetId: "embed_preset_00000000000000000000000000000001",
      expectedRevision: "rev_00000000000000000000000000000001",
      signal: expect.any(AbortSignal),
    });
    expect(onRunProfilesChanged).not.toHaveBeenCalled();
    await Promise.resolve();
    expect(setDefaultEmbeddingTargetPreset).toHaveBeenCalledTimes(1);
  });

  test("keeps embedding mutation feedback in its owning dialog and clears stale feedback", async () => {
    const panelMessage = "The embedding default could not be changed.";
    const createMessage = "That embedding target name is already in use.";
    const editMessage = "That embedding target revision is no longer current.";
    const deleteMessage = "That embedding target cannot be deleted.";
    const refreshMessage =
      "Change saved, but profiles could not be refreshed. Refresh profiles to inspect the saved state.";
    const listEmbeddingTargetPresets = vi
      .fn<OnboardingOperations["listEmbeddingTargetPresets"]>()
      .mockResolvedValue(embeddingPresetList());
    const setDefaultEmbeddingTargetPreset = vi
      .fn<OnboardingOperations["setDefaultEmbeddingTargetPreset"]>()
      .mockRejectedValueOnce(new ApiClientError(panelMessage, "http", 422));
    const createEmbeddingTargetPreset = vi
      .fn<OnboardingOperations["createEmbeddingTargetPreset"]>()
      .mockRejectedValueOnce(new ApiClientError(createMessage, "http", 422));
    const replaceEmbeddingTargetPreset = vi
      .fn<OnboardingOperations["replaceEmbeddingTargetPreset"]>()
      .mockRejectedValueOnce(new ApiClientError(editMessage, "http", 409));
    const deleteEmbeddingTargetPreset = vi
      .fn<OnboardingOperations["deleteEmbeddingTargetPreset"]>()
      .mockRejectedValueOnce(new ApiClientError(deleteMessage, "http", 422));
    const operations = onboardingOperations({
      listEmbeddingTargetPresets,
      setDefaultEmbeddingTargetPreset,
      createEmbeddingTargetPreset,
      replaceEmbeddingTargetPreset,
      deleteEmbeddingTargetPreset,
    });
    const { host } = renderSystem(undefined, undefined, operations);

    const alertsWithMessage = (message: string) =>
      Array.from(host.querySelectorAll<HTMLElement>('[role="alert"]')).filter(
        (candidate) => candidate.textContent === message,
      );

    async function expectOwnedDialogAlert(
      dialog: HTMLElement,
      message: string,
    ): Promise<void> {
      const alert = await waitForElement<HTMLElement>(dialog, '[role="alert"]');
      expect(alert.textContent).toBe(message);
      expect(alert.closest('[role="dialog"]')).toBe(dialog);
      expect(alertsWithMessage(message)).toEqual([alert]);
    }

    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 1);
    clickButton(host, "Profiles");
    selectProfileCategory(host, "embedding");
    await waitFor(() => host.textContent?.includes("Organization embeddings"));
    await waitFor(() => !buttonByLabel(host, "Create embedding target").disabled);

    clickButton(host, "Set default");
    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 2);
    await waitFor(() => alertsWithMessage(panelMessage).length === 1);
    const panelAlert = alertsWithMessage(panelMessage)[0];
    expect(panelAlert.textContent).toBe(panelMessage);
    expect(panelAlert.closest('[role="dialog"]')).toBeNull();

    clickButton(host, "Create embedding target");
    const createDialog = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    await waitFor(() => !host.textContent?.includes(panelMessage));
    expect(createDialog.querySelector('[role="alert"]')).toBeNull();
    setInputValue(
      await waitForElement<HTMLInputElement>(
        createDialog,
        'input[aria-label="Embedding model ID"]',
      ),
      "org-embed-v2",
    );
    setInputValue(
      await waitForElement<HTMLInputElement>(
        createDialog,
        'input[aria-label="Embedding preset name"]',
      ),
      "Duplicate embeddings",
    );
    finishProfileWizard(createDialog).click();

    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 3);
    await expectOwnedDialogAlert(createDialog, createMessage);
    clickButton(createDialog, "Cancel");
    await waitFor(
      () =>
        host.querySelector('[role="dialog"]') === null &&
        !host.textContent?.includes(createMessage),
    );

    await waitFor(
      () => !buttonByLabel(host, "Edit Organization embeddings").disabled,
    );
    clickButton(host, "Edit Organization embeddings");
    const editDialog = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    expect(editDialog.querySelector('[role="alert"]')).toBeNull();
    finishProfileWizard(editDialog).click();

    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 4);
    await expectOwnedDialogAlert(editDialog, editMessage);
    clickButton(editDialog, "Cancel");
    await waitFor(
      () =>
        host.querySelector('[role="dialog"]') === null &&
        !host.textContent?.includes(editMessage),
    );

    clickButton(host, "Delete Organization embeddings");
    const deleteDialog = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    expect(deleteDialog.querySelector('[role="alert"]')).toBeNull();
    clickButton(deleteDialog, "Delete target");

    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 5);
    await expectOwnedDialogAlert(deleteDialog, deleteMessage);
    clickButton(deleteDialog, "Cancel");
    await waitFor(
      () =>
        host.querySelector('[role="dialog"]') === null &&
        alertsWithMessage(deleteMessage).length === 0,
    );

    listEmbeddingTargetPresets.mockRejectedValueOnce(new Error("Fixture read unavailable"));
    createEmbeddingTargetPreset.mockResolvedValueOnce(
      embeddingPresetList().presets[0]!,
    );
    clickButton(host, "Create embedding target");
    const successfulCreateDialog = await waitForElement<HTMLElement>(
      host,
      '[role="dialog"]',
    );
    setInputValue(
      await waitForElement<HTMLInputElement>(
        successfulCreateDialog,
        'input[aria-label="Embedding model ID"]',
      ),
      "org-embed-v2",
    );
    setInputValue(
      await waitForElement<HTMLInputElement>(
        successfulCreateDialog,
        'input[aria-label="Embedding preset name"]',
      ),
      "New embeddings",
    );
    finishProfileWizard(successfulCreateDialog).click();
    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 6);
    await waitFor(
      () =>
        host.querySelector('[role="dialog"]') === null &&
        alertsWithMessage(refreshMessage).length === 1,
    );
    expect(
      alertsWithMessage(refreshMessage)[0]?.closest('[role="dialog"]'),
    ).toBeNull();
    expect(createEmbeddingTargetPreset).toHaveBeenCalledTimes(2);
    expect(setDefaultEmbeddingTargetPreset).toHaveBeenCalledTimes(2);
    expect(replaceEmbeddingTargetPreset).toHaveBeenCalledTimes(1);
    expect(deleteEmbeddingTargetPreset).toHaveBeenCalledTimes(1);
  });

  test("creates an Agentic profile and preserves a failed post-create refresh", async () => {
    const onRunProfilesChanged = vi.fn();
    const refreshMessage =
      "Change saved, but profiles could not be refreshed. Refresh profiles to inspect the saved state.";
    const listCompositionPresets = vi
      .fn<OnboardingOperations["listCompositionPresets"]>()
      .mockResolvedValueOnce({ defaultPresetId: null, presets: [] })
      .mockRejectedValueOnce(new Error("Fixture read unavailable"));
    const createCompositionPreset = vi
      .fn<OnboardingOperations["createCompositionPreset"]>()
      .mockResolvedValue(compositionPreset());
    const setDefaultCompositionPreset = vi
      .fn<OnboardingOperations["setDefaultCompositionPreset"]>()
      .mockResolvedValue(undefined);
    const operations = onboardingOperations({
      listCompositionPresets,
      createCompositionPreset,
      setDefaultCompositionPreset,
      listEmbeddingTargetPresets: vi
        .fn<OnboardingOperations["listEmbeddingTargetPresets"]>()
        .mockResolvedValue({ defaultPresetId: null, presets: [] }),
    });
    const { host } = renderSystem(
      undefined,
      undefined,
      operations,
      undefined,
      undefined,
      onRunProfilesChanged,
    );

    await waitFor(() => listCompositionPresets.mock.calls.length === 1);
    clickButton(host, "Profiles");
    await waitFor(() => !buttonByLabel(host, "Create profile").disabled);
    clickButton(host, "Create profile");
    await waitForRunProviderSelection(host);
    const modelInput = await waitForElement<HTMLInputElement>(
      host,
      'input[aria-label="Inference model ID"]',
    );
    setInputValue(modelInput, "gpt-5.5");
    const nameInput = await waitForElement<HTMLInputElement>(
      host,
      'input[aria-label="Profile name"]',
    );
    const familyPicker = await waitForElement<HTMLFieldSetElement>(
      host,
      ".profile-type-cards",
    );
    expect(
      Array.from(
        familyPicker.form?.querySelectorAll(
          'input[aria-label="Profile name"], .profile-type-cards',
        ) ?? [],
      ),
    ).toEqual([nameInput, familyPicker]);
    setInputValue(nameInput, "Research preset");
    const editor = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    finishProfileWizard(editor).click();

    await waitFor(() => setDefaultCompositionPreset.mock.calls.length === 1);
    await waitFor(() => listCompositionPresets.mock.calls.length === 2);
    await waitFor(() => host.textContent?.includes(refreshMessage));
    const refreshAlerts = Array.from(
      host.querySelectorAll<HTMLElement>('[role="alert"]'),
    ).filter((candidate) => candidate.textContent === refreshMessage);
    expect(refreshAlerts).toHaveLength(1);
    expect(refreshAlerts[0]?.closest('[role="dialog"]')).toBeNull();
    expect(host.querySelector('[role="dialog"]')).toBeNull();
    expect(createCompositionPreset).toHaveBeenCalledWith({
      displayName: "Research preset",
      agentProviderId: "ai.branespace.core.agentic_engine.agent_run",
      agentProviderPluginId: "ai.branespace.core.agentic_engine",
      modelProviderId: "ai.branespace.provider.openai.default",
      modelProviderPluginId: "ai.branespace.provider.openai",
      modelId: "gpt-5.5",
      signal: expect.any(AbortSignal),
    });
    expect(setDefaultCompositionPreset).toHaveBeenCalledWith({
      presetId: "preset_00000000000000000000000000000001",
      expectedRevision: "rev_00000000000000000000000000000001",
      signal: expect.any(AbortSignal),
    });
    expect(createCompositionPreset).toHaveBeenCalledTimes(1);
    expect(setDefaultCompositionPreset).toHaveBeenCalledTimes(1);
    expect(onRunProfilesChanged).toHaveBeenCalledTimes(1);
    expect(nameInput.value).toBe("");
  });

  test("keeps a run-profile validation failure inside its open editor dialog", async () => {
    const onRunProfilesChanged = vi.fn();
    const validationMessage = "That profile name is already in use.";
    const listCompositionPresets = vi
      .fn<OnboardingOperations["listCompositionPresets"]>()
      .mockResolvedValue({ defaultPresetId: null, presets: [] });
    const createCompositionPreset = vi
      .fn<OnboardingOperations["createCompositionPreset"]>()
      .mockRejectedValueOnce(
        new ApiClientError(validationMessage, "http", 422),
      );
    const operations = onboardingOperations({
      listCompositionPresets,
      createCompositionPreset,
      listEmbeddingTargetPresets: vi
        .fn<OnboardingOperations["listEmbeddingTargetPresets"]>()
        .mockResolvedValue({ defaultPresetId: null, presets: [] }),
    });
    const { host } = renderSystem(
      undefined,
      undefined,
      operations,
      undefined,
      undefined,
      onRunProfilesChanged,
    );

    await waitFor(() => listCompositionPresets.mock.calls.length === 1);
    clickButton(host, "Profiles");
    await waitFor(() => !buttonByLabel(host, "Create profile").disabled);
    clickButton(host, "Create profile");
    await waitForRunProviderSelection(host);
    setInputValue(
      await waitForElement<HTMLInputElement>(
        host,
        'input[aria-label="Inference model ID"]',
      ),
      "gpt-5.5",
    );
    setInputValue(
      await waitForElement<HTMLInputElement>(
        host,
        'input[aria-label="Profile name"]',
      ),
      "Duplicate profile",
    );
    const editor = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    finishProfileWizard(editor).click();

    await waitFor(() => listCompositionPresets.mock.calls.length === 2);
    const alert = await waitForElement<HTMLElement>(editor, '[role="alert"]');
    expect(alert.textContent).toBe(validationMessage);
    expect(alert.closest('[role="dialog"]')).toBe(editor);
    expect(
      Array.from(host.querySelectorAll('[role="alert"]')).filter(
        (candidate) => candidate.textContent === validationMessage,
      ),
    ).toEqual([alert]);
    expect(createCompositionPreset).toHaveBeenCalledTimes(1);
    expect(onRunProfilesChanged).not.toHaveBeenCalled();
  });

  test.each([
    [
      "definitive",
      422,
      "The created profile could not be selected as the default.",
    ],
    [
      "ambiguous",
      503,
      "Composition preset default outcome is unknown; refetch before another command.",
    ],
  ] as const)(
    "invalidates a confirmed Agentic creation after its %s default-write failure",
    async (_outcome, status, failureMessage) => {
      const onRunProfilesChanged = vi.fn();
      const created = compositionPreset();
      const reconciliationPending = deferred<
        Awaited<ReturnType<OnboardingOperations["listCompositionPresets"]>>
      >();
      const listCompositionPresets = vi
        .fn<OnboardingOperations["listCompositionPresets"]>()
        .mockResolvedValueOnce({ defaultPresetId: null, presets: [] })
        .mockImplementationOnce(() => reconciliationPending.promise);
      const createCompositionPreset = vi
        .fn<OnboardingOperations["createCompositionPreset"]>()
        .mockResolvedValue(created);
      const setDefaultCompositionPreset = vi
        .fn<OnboardingOperations["setDefaultCompositionPreset"]>()
        .mockRejectedValueOnce(
          new ApiClientError(failureMessage, "http", status),
        );
      const operations = onboardingOperations({
        listCompositionPresets,
        createCompositionPreset,
        setDefaultCompositionPreset,
        listEmbeddingTargetPresets: vi
          .fn<OnboardingOperations["listEmbeddingTargetPresets"]>()
          .mockResolvedValue({ defaultPresetId: null, presets: [] }),
      });
      const { host } = renderSystem(
        undefined,
        undefined,
        operations,
        undefined,
        undefined,
        onRunProfilesChanged,
      );

      await waitFor(() => listCompositionPresets.mock.calls.length === 1);
      clickButton(host, "Profiles");
      await waitFor(() => !buttonByLabel(host, "Create profile").disabled);
      clickButton(host, "Create profile");
      await waitForRunProviderSelection(host);
      const modelInput = await waitForElement<HTMLInputElement>(
        host,
        'input[aria-label="Inference model ID"]',
      );
      setInputValue(modelInput, "gpt-5.5");
      const nameInput = await waitForElement<HTMLInputElement>(
        host,
        'input[aria-label="Profile name"]',
      );
      setInputValue(nameInput, "OpenAI research");
      const editor = await waitForElement<HTMLElement>(host, '[role="dialog"]');
      finishProfileWizard(editor).click();

      await waitFor(() => setDefaultCompositionPreset.mock.calls.length === 1);
      await waitFor(() => listCompositionPresets.mock.calls.length === 2);
      expect(onRunProfilesChanged).not.toHaveBeenCalled();
      reconciliationPending.resolve({
        defaultPresetId: null,
        presets: [created],
      });
      await waitFor(() => onRunProfilesChanged.mock.calls.length === 1);
      await waitFor(() => host.textContent?.includes(failureMessage));
      expect(host.textContent).toContain("OpenAI research");
      expect(createCompositionPreset).toHaveBeenCalledTimes(1);
      expect(setDefaultCompositionPreset).toHaveBeenCalledTimes(1);
      expect(onRunProfilesChanged).toHaveBeenCalledTimes(1);
      expect(onRunProfilesChanged.mock.invocationCallOrder[0]!).toBeGreaterThan(
        setDefaultCompositionPreset.mock.invocationCallOrder[0]!,
      );
      expect(onRunProfilesChanged.mock.invocationCallOrder[0]!).toBeGreaterThan(
        listCompositionPresets.mock.invocationCallOrder[1]!,
      );
      await Promise.resolve();
      expect(createCompositionPreset).toHaveBeenCalledTimes(1);
      expect(setDefaultCompositionPreset).toHaveBeenCalledTimes(1);
      expect(onRunProfilesChanged).toHaveBeenCalledTimes(1);
    },
  );

  test("identifies and deletes only the selected broken run profile after confirmation", async () => {
    const healthy = compositionPreset();
    const broken = {
      ...compositionPreset(),
      presetId: "preset_00000000000000000000000000000002",
      displayName: "Old broken profile",
      modelId: "retired-model",
      revision: "rev_00000000000000000000000000000002",
      availability: "unavailable" as const,
      availabilityReason: "The saved provider model is no longer available.",
    };
    const listCompositionPresets = vi
      .fn<OnboardingOperations["listCompositionPresets"]>()
      .mockResolvedValueOnce({
        defaultPresetId: healthy.presetId,
        presets: [healthy, broken],
      })
      .mockResolvedValue({
        defaultPresetId: healthy.presetId,
        presets: [healthy],
      });
    const deleteCompositionPreset = vi
      .fn<OnboardingOperations["deleteCompositionPreset"]>()
      .mockResolvedValue(undefined);
    const operations = onboardingOperations({
      listCompositionPresets,
      deleteCompositionPreset,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
    });
    const { host } = renderSystem(undefined, undefined, operations);

    await waitFor(() => listCompositionPresets.mock.calls.length === 1);
    clickButton(host, "Profiles");
    const healthyRow = await waitForElement<HTMLElement>(
      host,
      `[data-profile-id="${healthy.presetId}"]`,
    );
    const brokenRow = await waitForElement<HTMLElement>(
      host,
      `[data-profile-id="${broken.presetId}"]`,
    );
    expect(healthyRow?.textContent).toContain("OpenAI research");
    expect(healthyRow?.textContent).toContain("Default for Basic Inference");
    expect(brokenRow?.textContent).toContain("Old broken profile");
    expect(brokenRow?.textContent).toContain("Unavailable");

    clickButton(host, "Delete Old broken profile");
    expect(host.textContent).toContain("Delete Old broken profile?");
    expect(host.textContent).toContain("Durable history is preserved");
    clickButton(host, "Cancel");
    expect(deleteCompositionPreset).not.toHaveBeenCalled();

    clickButton(host, "Delete Old broken profile");
    clickButton(host, "Delete profile");

    await waitFor(() => deleteCompositionPreset.mock.calls.length === 1);
    expect(deleteCompositionPreset).toHaveBeenCalledWith({
      presetId: broken.presetId,
      expectedRevision: broken.revision,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => listCompositionPresets.mock.calls.length === 2);
    await waitFor(
      () =>
        host.querySelector(`[data-profile-id="${broken.presetId}"]`) === null,
    );
    expect(
      host.querySelector(`[data-profile-id="${healthy.presetId}"]`),
    ).not.toBeNull();
  });

  test("edits the selected run profile with its exact Core revision", async () => {
    const original = compositionPreset();
    const updated = {
      ...original,
      displayName: "Primary research",
      modelId: "gpt-5.6",
      revision: "rev_00000000000000000000000000000003",
    };
    const listCompositionPresets = vi
      .fn<OnboardingOperations["listCompositionPresets"]>()
      .mockResolvedValueOnce({
        defaultPresetId: original.presetId,
        presets: [original],
      })
      .mockResolvedValue({
        defaultPresetId: updated.presetId,
        presets: [updated],
      });
    const replaceCompositionPreset = vi
      .fn<OnboardingOperations["replaceCompositionPreset"]>()
      .mockResolvedValue(updated);
    const operations = onboardingOperations({
      listCompositionPresets,
      replaceCompositionPreset,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
    });
    const { host } = renderSystem(undefined, undefined, operations);

    clickButton(host, "Profiles");
    await waitForElement(
      host,
      `[data-profile-id="${original.presetId}"]`,
    );
    clickButton(host, "Edit OpenAI research");
    await waitForRunProviderSelection(host);
    const name = await waitForElement<HTMLInputElement>(
      host,
      'input[aria-label="Profile name"]',
    );
    const model = await waitForElement<HTMLInputElement>(
      host,
      'input[aria-label="Inference model ID"]',
    );
    expect(name.value).toBe("OpenAI research");
    expect(model.value).toBe("gpt-5.5");
    setInputValue(name, "Primary research");
    setInputValue(model, "gpt-5.6");
    const editor = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    finishProfileWizard(editor).click();

    await waitFor(() => replaceCompositionPreset.mock.calls.length === 1);
    expect(replaceCompositionPreset).toHaveBeenCalledWith({
      presetId: original.presetId,
      expectedRevision: original.revision,
      displayName: "Primary research",
      agentProviderId: original.agentProviderId,
      agentProviderPluginId: original.agentProviderPluginId,
      modelProviderId: original.modelProviderId,
      modelProviderPluginId: original.modelProviderPluginId,
      modelId: "gpt-5.6",
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => listCompositionPresets.mock.calls.length === 2);
    await waitFor(() => host.textContent?.includes("Primary research"));
  });

  test("creates a durable autonomous profile from Core-compatible capability options", async () => {
    const created = sequentialCompositionPreset();
    const onRunProfilesChanged = vi.fn();
    const defaultWritePending = deferred<void>();
    const refreshPending = deferred<
      Awaited<
        ReturnType<OnboardingOperations["listSequentialCompositionPresets"]>
      >
    >();
    const listSequentialCompositionPresets = vi
      .fn<OnboardingOperations["listSequentialCompositionPresets"]>()
      .mockResolvedValueOnce({ defaultPresetId: null, presets: [] })
      .mockImplementationOnce(() => refreshPending.promise);
    const listSequentialCompositionOptions = vi
      .fn<OnboardingOperations["listSequentialCompositionOptions"]>()
      .mockResolvedValue({
        hostGenerationId: "00000000-0000-4000-8000-000000000001",
        agentProviderId: SEQUENTIAL_AGENT_PROVIDER_ID,
        modelOptions: [
          {
            modelProviderId: "ai.branespace.provider.openai.default",
            modelId: "gpt-5.6",
            modelProviderClass: "remote_service",
            modelDataEgressClass: "external",
          },
        ],
        memoryDisabledAvailable: true,
        memoryBoundOptions: [],
        computerOptions: [
          {
            computerSelectionId: COMPUTER_SELECTION_ID,
            resourceReference: "00000000-0000-4000-8000-000000000002",
            descriptor: {
              display_label: "This Mac",
              platform_family: "macos",
              architecture: "arm64",
            },
          },
        ],
      });
    const createSequentialCompositionPreset = vi
      .fn<OnboardingOperations["createSequentialCompositionPreset"]>()
      .mockResolvedValue(created);
    const setDefaultSequentialCompositionPreset = vi
      .fn<OnboardingOperations["setDefaultSequentialCompositionPreset"]>()
      .mockImplementationOnce(() => defaultWritePending.promise);
    const operations = onboardingOperations({
      listCompositionPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
      listSequentialCompositionPresets,
      listSequentialCompositionOptions,
      createSequentialCompositionPreset,
      setDefaultSequentialCompositionPreset,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
    });
    const { host } = renderSystem(
      undefined,
      undefined,
      operations,
      undefined,
      undefined,
      onRunProfilesChanged,
    );

    clickButton(host, "Profiles");
    await waitFor(() => !buttonByLabel(host, "Create profile").disabled);
    expect(listSequentialCompositionOptions).not.toHaveBeenCalled();
    clickButton(host, "Create profile");
    const sequentialFamily = await waitForElement<HTMLInputElement>(
      host,
      'input[name="run-profile-family"][value="sequential"]',
    );
    sequentialFamily.click();
    expect(listSequentialCompositionOptions).not.toHaveBeenCalled();
    const agentProvider = await waitForElement<HTMLSelectElement>(
      host,
      'select[aria-label="Agent provider"]',
    );
    agentProvider.value = SEQUENTIAL_AGENT_PROVIDER_ID;
    agentProvider.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => listSequentialCompositionOptions.mock.calls.length === 1);
    expect(host.textContent).toContain("This Mac");
    const name = await waitForElement<HTMLInputElement>(
      host,
      'input[aria-label="Profile name"]',
    );
    setInputValue(name, "Research workstation");
    const editor = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    finishProfileWizard(editor).click();

    await waitFor(() => setDefaultSequentialCompositionPreset.mock.calls.length === 1);
    expect(onRunProfilesChanged).not.toHaveBeenCalled();
    expect(listSequentialCompositionPresets).toHaveBeenCalledTimes(1);
    defaultWritePending.resolve();
    await waitFor(() => onRunProfilesChanged.mock.calls.length === 1);
    await waitFor(() => listSequentialCompositionPresets.mock.calls.length === 2);
    expect(onRunProfilesChanged).toHaveBeenCalledTimes(1);
    expect(onRunProfilesChanged.mock.invocationCallOrder[0]!).toBeGreaterThan(
      setDefaultSequentialCompositionPreset.mock.invocationCallOrder[0]!,
    );
    const indicator = editor.querySelector<HTMLElement>(
      '.ui-loading-indicator[role="status"]',
    );
    expect(indicator?.textContent).toBe(
      "Saving profile…",
    );
    expect(editor.querySelector(".profile-editor-form")?.getAttribute(
      "aria-busy",
    )).toBe("true");
    expect(
      host.querySelector(
        '#system-panel-profiles:not([hidden]) .profiles-agenda > .ui-loading-indicator',
      ),
    ).toBeNull();
    expect(createSequentialCompositionPreset).toHaveBeenCalledWith({
      displayName: "Research workstation",
      agentProviderId: SEQUENTIAL_AGENT_PROVIDER_ID,
      agentProviderPluginId: "ai.branespace.core.agentic_engine",
      modelProviderId: "ai.branespace.provider.openai.default",
      modelProviderPluginId: "ai.branespace.provider.openai",
      modelId: "gpt-5.6",
      memoryMode: "disabled",
      memoryPluginId: null,
      memoryRecallProviderId: null,
      memoryObserveProviderId: null,
      memoryScopeId: null,
      computerResourceReference: "00000000-0000-4000-8000-000000000002",
      imageGenerationProviderId: null,
      imageGenerationProviderPluginId: null,
      imageGenerationModelId: null,
      webSearchProviderId: null,
      webSearchProviderPluginId: null,
      webSearchModelId: null,
      signal: expect.any(AbortSignal),
    });
    refreshPending.resolve({
      defaultPresetId: created.presetId,
      presets: [created],
    });
    await waitFor(() => host.querySelector('[role="dialog"]') === null);
    expect(host.textContent).toContain("Research workstation");
    expect(onRunProfilesChanged).toHaveBeenCalledTimes(1);
  });

  test("edits a current autonomous profile while preserving native-tool bindings", async () => {
    const preset = nativeToolSequentialCompositionPreset();
    const replaceSequentialCompositionPreset = vi.fn<
      OnboardingOperations["replaceSequentialCompositionPreset"]
    >().mockResolvedValue(preset);
    const operations = onboardingOperations({
      listSequentialCompositionPresets: vi.fn().mockResolvedValue({
        defaultPresetId: preset.presetId,
        presets: [preset],
      }),
      listSequentialCompositionOptions: vi
        .fn()
        .mockResolvedValue(sequentialCompositionOptions()),
      replaceSequentialCompositionPreset,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
    });
    const { host } = renderSystem(undefined, undefined, operations);

    clickButton(host, "Profiles");
    const row = await waitForElement<HTMLElement>(
      host,
      `[data-profile-id="${preset.presetId}"]`,
    );

    expect(row.textContent).not.toContain("managed");
    clickButton(row, `Edit ${preset.displayName}`);
    const editor = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    await waitFor(() => editor.textContent?.includes("This Mac"));
    finishProfileWizard(editor).click();

    await waitFor(() => replaceSequentialCompositionPreset.mock.calls.length === 1);
    expect(replaceSequentialCompositionPreset).toHaveBeenCalledWith(
      expect.objectContaining({
        presetId: preset.presetId,
        expectedRevision: preset.revision,
        computerResourceReference:
          "00000000-0000-4000-8000-000000000002",
        imageGenerationProviderId: preset.imageGenerationProviderId,
        imageGenerationProviderPluginId:
          preset.imageGenerationProviderPluginId,
        imageGenerationModelId: preset.imageGenerationModelId,
        webSearchProviderId: preset.webSearchProviderId,
        webSearchProviderPluginId: preset.webSearchProviderPluginId,
        webSearchModelId: preset.webSearchModelId,
      }),
    );
  });

  test("requires an explicit computer choice when repairing a stale v4 profile", async () => {
    const preset = legacyV4SequentialCompositionPreset();
    const current = nativeToolSequentialCompositionPreset();
    const replaceSequentialCompositionPreset = vi
      .fn<OnboardingOperations["replaceSequentialCompositionPreset"]>()
      .mockResolvedValue({ ...current, presetId: preset.presetId });
    const options = sequentialCompositionOptions();
    const alternateSelectionId = `sha256:${"c".repeat(64)}`;
    const operations = onboardingOperations({
      listSequentialCompositionPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [preset],
      }),
      listSequentialCompositionOptions: vi.fn().mockResolvedValue({
        ...options,
        computerOptions: [
          ...options.computerOptions,
          {
            ...options.computerOptions[0]!,
            computerSelectionId: alternateSelectionId,
            resourceReference: "00000000-0000-4000-8000-000000000003",
            descriptor: {
              ...options.computerOptions[0]!.descriptor,
              display_label: "Other Mac",
            },
          },
        ],
      }),
      replaceSequentialCompositionPreset,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
    });
    const { host } = renderSystem(undefined, undefined, operations);

    clickButton(host, "Profiles");
    const row = await waitForElement<HTMLElement>(
      host,
      `[data-profile-id="${preset.presetId}"]`,
    );
    expect(
      row.querySelector(`[aria-label="Edit ${preset.displayName}"]`),
    ).not.toBeNull();
    expect(
      row.querySelector(`[aria-label="Make default ${preset.displayName}"]`),
    ).toBeNull();
    clickButton(row, `Edit ${preset.displayName}`);
    const editor = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    const computer = await waitForElement<HTMLSelectElement>(
      editor,
      'select[aria-label="Computer resource"]',
    );
    expect(computer.value).toBe("");
    expect(finishProfileWizard(editor).disabled).toBe(true);

    computer.value = alternateSelectionId;
    computer.dispatchEvent(new Event("change", { bubbles: true }));
    expect(finishProfileWizard(editor).disabled).toBe(false);
    finishProfileWizard(editor).click();

    await waitFor(() => replaceSequentialCompositionPreset.mock.calls.length === 1);
    expect(replaceSequentialCompositionPreset).toHaveBeenCalledWith(
      expect.objectContaining({
        presetId: preset.presetId,
        expectedRevision: preset.revision,
        computerResourceReference:
          "00000000-0000-4000-8000-000000000003",
        imageGenerationProviderId: preset.imageGenerationProviderId,
        webSearchProviderId: preset.webSearchProviderId,
      }),
    );
  });
});

function renderSystem(
  pluginSettings: PluginSettingsOperations | undefined,
  pluginLifecycle: PluginLifecycleOperations | undefined = undefined,
  compositionPresets: OnboardingOperations | undefined = undefined,
  agenticHost: AgenticHostOperations | undefined = undefined,
  domainRecordAuthorities: DomainRecordAuthorityOperations | undefined = undefined,
  onRunProfilesChanged: (() => void) | undefined = undefined,
  reconcileManagedRuntime: ManagedRuntimeReconciler | undefined = undefined,
) {
  const host = document.createElement("div");
  document.body.append(host);
  const disposeSolid = render(
    () => (
      <SystemSurface
        agenticHost={agenticHost}
        compositionPresets={compositionPresets}
        domainRecordAuthorities={domainRecordAuthorities}
        pluginLifecycle={pluginLifecycle}
        reconcileManagedRuntime={reconcileManagedRuntime}
        pluginSettings={pluginSettings}
        onRunProfilesChanged={onRunProfilesChanged}
      />
    ),
    host,
  );
  const dispose = () => {
    disposeSolid();
    host.remove();
  };
  activeDisposers.push(dispose);
  return { host, dispose };
}

function authorityOperations(
  overrides: Partial<DomainRecordAuthorityOperations>,
): DomainRecordAuthorityOperations {
  return {
    listDomainRecordAuthorities: vi.fn().mockResolvedValue({ authorities: [] }),
    inspectDomainRecordAuthority: vi.fn(),
    selectExternalDomainRecordAuthority: vi.fn(),
    selectLocalDomainRecordAuthority: vi.fn(),
    ...overrides,
  };
}

function blockedAuthority(blockerCode: string): DomainRecordAuthority {
  return {
    pluginId: PLUGIN_ID,
    pluginVersion: "1.0.0",
    manifestDigest: DIGEST,
    settingsRevision: "revision-1",
    selectedModeId: "local",
    recordTypeIds: ["ai.branespace.example.record.v1"],
    disclosureCodes: [
      "remote_canonical_ownership",
      "user_owned_remote_egress",
      "remote_record_mutation",
      "no_synchronization",
      "dataset_switch",
    ],
    modes: [
      {
        modeId: "local",
        kind: "core_local",
        selected: true,
        ready: true,
        blockerCodes: [],
      },
      {
        modeId: "remote",
        kind: "external_provider",
        selected: false,
        ready: false,
        blockerCodes: [blockerCode],
      },
    ],
  };
}

function readProjection(
  path: string,
  options: { restartPending?: boolean; updatePending?: boolean } = {},
): unknown {
  const lifecyclePresent =
    options.restartPending === true || options.updatePending === true;
  const sourceVersion = options.updatePending ? "1.1.0" : "1.0.0";
  if (path === "/api/v1/status") {
    return {
      healthy: true,
      checks: [{ name: "database", state: "pass", detail: "ready" }],
    };
  }
  if (path === "/api/v1/plugins") {
    return {
      app_home: "/not-rendered",
      source_roots: ["/not-rendered"],
      source_discovered_count: 1,
      source_error_count: 0,
      source_conflict_count: 0,
      source_errors: [],
      source_conflicts: [],
      lifecycle_record_count: lifecyclePresent ? 1 : 0,
      lifecycle_error: null,
      activation_error: null,
      entries: [
        {
          plugin_id: PLUGIN_ID,
          name: "Example plugin",
          version: sourceVersion,
          source_discovered: true,
          manifest_path: "/not-rendered/plugin.json",
          source_version: sourceVersion,
          source_manifest_digest: DIGEST,
          installed: lifecyclePresent,
          lifecycle_version: lifecyclePresent ? "1.0.0" : null,
          lifecycle_state: lifecyclePresent ? "enabled" : null,
          enabled: lifecyclePresent,
          activated: lifecyclePresent,
          runtime_loaded: false,
        },
      ],
    };
  }
  if (path === "/api/v1/plugins/preflight") {
    return {
      app_home: "/not-rendered",
      source_roots: ["/not-rendered"],
      source_discovered_count: 1,
      source_error_count: 0,
      source_conflict_count: 0,
      source_errors: [],
      source_conflicts: [],
      lifecycle_record_count: lifecyclePresent ? 1 : 0,
      lifecycle_error: null,
      eligible_count: lifecyclePresent ? 1 : 0,
      blocked_count: 0,
      skipped_count: 0,
      entries: lifecyclePresent
        ? [
            {
              plugin_id: PLUGIN_ID,
              name: "Example plugin",
              lifecycle_state: "enabled",
              lifecycle_version: "1.0.0",
              preflight_state: "eligible",
              manifest_version: sourceVersion,
              manifest_path: "/not-rendered/plugin.json",
              blockers: [],
            },
          ]
        : [],
    };
  }
  if (path === "/api/v1/plugins/runtime") {
    return {
      runtime_generation_id: "10000000-0000-4000-8000-000000000001",
      source_roots: ["/not-rendered"],
      source_error_count: 0,
      source_conflict_count: 0,
      loaded_plugin_count: 3,
      skipped_not_activated_count: 1,
      skipped_no_runtime_entrypoint_count: 0,
      failed_import_count: 0,
      failed_entrypoint_count: 0,
      failed_provider_validation_count: 0,
      active_provider_count: 4,
      provider_handler_count: 4,
      provider_contract_sidecar_count: 0,
      provider_contract_sidecar_omitted_count: 0,
      app_lifecycle_hook_count: 0,
      started: true,
      activated_plugin_count: 3,
      activated_plugin_omitted_count: 0,
      lifecycle_error: null,
      activation_error: null,
      app_lifecycle_ready_delivery: {
        signal_name: "app.lifecycle.ready",
        delivered_count: 0,
        skipped_count: 0,
        failed_count: 0,
        hook_results: [],
      },
      active_providers: [
        {
          provider_id: "ai.branespace.core.agentic_engine.agent_run",
          provider_plugin_id: "ai.branespace.core.agentic_engine",
          capability_name: "agent.run",
          risk_class: "high",
          handler_registered: true,
        },
        {
          provider_id: SEQUENTIAL_AGENT_PROVIDER_ID,
          provider_plugin_id: "ai.branespace.core.agentic_engine",
          capability_name: "agent.run",
          risk_class: "high",
          handler_registered: true,
        },
        {
          provider_id: "ai.branespace.provider.openai.default",
          provider_plugin_id: "ai.branespace.provider.openai",
          capability_name: "model.infer",
          risk_class: "high",
          handler_registered: true,
        },
        {
          provider_id: "ai.branespace.enterprise.embedding",
          provider_plugin_id: "ai.branespace.enterprise.provider",
          capability_name: "model.embed",
          risk_class: "high",
          handler_registered: true,
        },
      ],
      provider_contract_sidecars: [],
      plugin_results: [
        {
          plugin_id: PLUGIN_ID,
          state: "skipped_not_activated",
          detail: "Plugin is not activated.",
          provider_ids: [],
          provider_handler_ids: [],
        },
        {
          plugin_id: "ai.branespace.core.agentic_engine",
          state: "loaded",
          detail: "Runtime loaded.",
          provider_ids: [
            "ai.branespace.core.agentic_engine.agent_run",
            SEQUENTIAL_AGENT_PROVIDER_ID,
          ],
          provider_handler_ids: [
            "ai.branespace.core.agentic_engine.agent_run",
            SEQUENTIAL_AGENT_PROVIDER_ID,
          ],
        },
        {
          plugin_id: "ai.branespace.provider.openai",
          state: "loaded",
          detail: "Runtime loaded.",
          provider_ids: ["ai.branespace.provider.openai.default"],
          provider_handler_ids: ["ai.branespace.provider.openai.default"],
        },
        {
          plugin_id: "ai.branespace.enterprise.provider",
          state: "loaded",
          detail: "Runtime loaded.",
          provider_ids: ["ai.branespace.enterprise.embedding"],
          provider_handler_ids: ["ai.branespace.enterprise.embedding"],
        },
      ],
      activated_plugins: [
        {
          plugin_id: "ai.branespace.core.agentic_engine",
          manifest_digest: DIGEST,
          runtime_artifact_revision: COMPUTER_SELECTION_ID,
        },
        {
          plugin_id: "ai.branespace.provider.openai",
          manifest_digest: DIGEST,
          runtime_artifact_revision: COMPUTER_SELECTION_ID,
        },
        {
          plugin_id: "ai.branespace.enterprise.provider",
          manifest_digest: DIGEST,
          runtime_artifact_revision: COMPUTER_SELECTION_ID,
        },
      ],
      app_lifecycle_hooks: [],
    };
  }
  if (path === "/api/v1/activated-plugin-contracts") {
    return {
      activated_plugin_count: 1,
      settings_schema_count: 1,
      lifecycle_error: null,
      activation_error: null,
      settings_schemas: [
        {
          plugin_id: PLUGIN_ID,
          schema: {
            type: "object",
            properties: { mode: { type: "string" } },
            additionalProperties: false,
          },
        },
      ],
      connection_type_count: 0,
      connection_types: [],
    };
  }
  if (path === "/api/v1/plugin-contracts") {
    return {
      capability_contract_catalog_structurally_valid: true,
      capability_contract_all_references_resolved: true,
      capability_contract_packages: [
        {
          source_root: "/not-rendered",
          manifest_path: "/not-rendered/contract.json",
          declared_steward_plugin_id: PLUGIN_ID,
          contract_id: "agent.run.model-only.v1",
          capability_name: "agent.run",
          contract_digest: DIGEST,
          profile_id: "model-only.v1",
          media_type: "application/json",
          semantic_profile_digest: DIGEST,
          request_schema_id: "agent.run.request.v1",
          request_schema_language: "json-schema",
          request_schema_digest: DIGEST,
          response_schema_id: "agent.run.response.v1",
          response_schema_language: "json-schema",
          response_schema_digest: DIGEST,
        },
      ],
    };
  }
  throw new Error(`Unexpected Core projection request: ${path}`);
}

function settingsList(snapshot: PluginSettingsSnapshot): PluginSettingsList {
  return { limit: 100, returnedCount: 1, snapshots: [snapshot] };
}

function settingsSnapshot(
  revision: string,
  mode: string,
): PluginSettingsSnapshot {
  return {
    pluginId: PLUGIN_ID,
    pluginVersion: "1.0.0",
    manifestDigest: DIGEST,
    revision,
    settings: { mode },
    createdAt: "2026-08-19T00:00:00Z",
    updatedAt: "2026-08-19T00:00:00Z",
  };
}

function sequentialCompositionPreset() {
  return {
    family: "agent.run.composition_preset.sequential_trusted_host.v5" as const,
    executionProfile:
      "agent.run.sequential.conversation_tools_trusted_host.v4" as const,
    presetId: "preset_11111111111111111111111111111111",
    displayName: "Research workstation",
    agentProviderId: SEQUENTIAL_AGENT_PROVIDER_ID,
    agentProviderPluginId: "ai.branespace.core.agentic_engine",
    modelProviderId: "ai.branespace.provider.openai.default",
    modelProviderPluginId: "ai.branespace.provider.openai",
    modelId: "gpt-5.6",
    memoryMode: "disabled" as const,
    memoryPluginId: null,
    memoryRecallProviderId: null,
    memoryObserveProviderId: null,
    memoryScopeId: null,
    computerSelectionId: COMPUTER_SELECTION_ID,
    imageGenerationProviderId: null,
    imageGenerationProviderPluginId: null,
    imageGenerationModelId: null,
    webSearchProviderId: null,
    webSearchProviderPluginId: null,
    webSearchModelId: null,
    revision: "rev_11111111111111111111111111111111",
    availability: "available" as const,
    availabilityReason: null,
  };
}

function nativeToolSequentialCompositionPreset() {
  return {
    ...sequentialCompositionPreset(),
    displayName: "Native tools workstation",
    imageGenerationProviderId: "ai.branespace.provider.openai.image",
    imageGenerationProviderPluginId: "ai.branespace.provider.openai",
    imageGenerationModelId: "gpt-image-1",
    webSearchProviderId: "ai.branespace.provider.openai.web_search",
    webSearchProviderPluginId: "ai.branespace.provider.openai",
    webSearchModelId: "gpt-5.6",
  };
}

function legacyV4SequentialCompositionPreset() {
  const { computerSelectionId: _computerSelectionId, ...current } =
    nativeToolSequentialCompositionPreset();
  return {
    ...current,
    family: "agent.run.composition_preset.sequential_trusted_host.v4" as const,
    computerResourceReference: "00000000-0000-4000-8000-000000000099",
    availability: "unavailable" as const,
    availabilityReason: "Computer selection needs updating.",
  };
}

function sequentialCompositionOptions() {
  return {
    hostGenerationId: "00000000-0000-4000-8000-000000000001",
    agentProviderId: SEQUENTIAL_AGENT_PROVIDER_ID,
    modelOptions: [
      {
        modelProviderId: "ai.branespace.provider.openai.default",
        modelId: "gpt-5.6",
        modelProviderClass: "remote_service",
        modelDataEgressClass: "external",
      },
    ],
    memoryDisabledAvailable: true,
    memoryBoundOptions: [],
    computerOptions: [
      {
        computerSelectionId: COMPUTER_SELECTION_ID,
        resourceReference: "00000000-0000-4000-8000-000000000002",
        descriptor: {
          display_label: "This Mac",
          platform_family: "macos",
          architecture: "arm64",
        },
      },
    ],
  };
}

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function clickButton(root: ParentNode, label: string): void {
  buttonByLabel(root, label).click();
}

function profileCategorySelect(root: ParentNode): HTMLSelectElement {
  const select = root.querySelector<HTMLSelectElement>(
    'select[aria-label="Profile category"]',
  );
  if (select === null) throw new Error("Missing profile category selector");
  return select;
}

function selectProfileCategory(root: ParentNode, value: string): void {
  const select = profileCategorySelect(root);
  select.value = value;
  select.dispatchEvent(new Event("change", { bubbles: true }));
}

function buttonByLabel(root: ParentNode, label: string): HTMLButtonElement {
  const button = Array.from(root.querySelectorAll("button")).find(
    (candidate) =>
      candidate.textContent?.trim() === label ||
      candidate.getAttribute("aria-label") === label,
  );
  if (button === undefined) {
    throw new Error(`Missing button: ${label}`);
  }
  return button;
}

function describedTooltip(
  element: Element | null | undefined,
): HTMLElement | null {
  const descriptionId = element?.getAttribute("aria-describedby");
  return descriptionId ? document.getElementById(descriptionId) : null;
}

function lifecycleOperations(
  overrides: Partial<PluginLifecycleOperations>,
): PluginLifecycleOperations {
  const rejected = vi.fn(() => Promise.reject(new Error("unexpected operation")));
  return {
    installPlugin: overrides.installPlugin ?? rejected,
    enablePlugin: overrides.enablePlugin ?? rejected,
    disablePlugin: overrides.disablePlugin ?? rejected,
    activatePlugin: overrides.activatePlugin ?? rejected,
  };
}

function onboardingOperations(
  overrides: Partial<OnboardingOperations>,
): OnboardingOperations {
  const unexpected = vi.fn(() => Promise.reject(new Error("unexpected operation")));
  return {
    inspectOnboarding: overrides.inspectOnboarding ?? unexpected,
    prepareProvider: overrides.prepareProvider ?? unexpected,
    applyOnboarding: overrides.applyOnboarding ?? unexpected,
    onboardConnection: overrides.onboardConnection ?? unexpected,
    listCompositionPresets:
      overrides.listCompositionPresets ??
      vi.fn().mockResolvedValue({ defaultPresetId: null, presets: [] }),
    createCompositionPreset: overrides.createCompositionPreset ?? unexpected,
    setDefaultCompositionPreset:
      overrides.setDefaultCompositionPreset ?? unexpected,
    replaceCompositionPreset: overrides.replaceCompositionPreset ?? unexpected,
    deleteCompositionPreset: overrides.deleteCompositionPreset ?? unexpected,
    clearDefaultCompositionPreset:
      overrides.clearDefaultCompositionPreset ?? unexpected,
    listSequentialCompositionPresets:
      overrides.listSequentialCompositionPresets ??
      vi.fn().mockResolvedValue({ defaultPresetId: null, presets: [] }),
    createSequentialCompositionPreset:
      overrides.createSequentialCompositionPreset ?? unexpected,
    setDefaultSequentialCompositionPreset:
      overrides.setDefaultSequentialCompositionPreset ?? unexpected,
    replaceSequentialCompositionPreset:
      overrides.replaceSequentialCompositionPreset ?? unexpected,
    deleteSequentialCompositionPreset:
      overrides.deleteSequentialCompositionPreset ?? unexpected,
    clearDefaultSequentialCompositionPreset:
      overrides.clearDefaultSequentialCompositionPreset ?? unexpected,
    listSequentialCompositionOptions:
      overrides.listSequentialCompositionOptions ?? unexpected,
    listEmbeddingTargetPresets:
      overrides.listEmbeddingTargetPresets ?? unexpected,
    createEmbeddingTargetPreset:
      overrides.createEmbeddingTargetPreset ?? unexpected,
    setDefaultEmbeddingTargetPreset:
      overrides.setDefaultEmbeddingTargetPreset ?? unexpected,
    replaceEmbeddingTargetPreset:
      overrides.replaceEmbeddingTargetPreset ?? unexpected,
    deleteEmbeddingTargetPreset:
      overrides.deleteEmbeddingTargetPreset ?? unexpected,
    clearDefaultEmbeddingTargetPreset:
      overrides.clearDefaultEmbeddingTargetPreset ?? unexpected,
  };
}

function embeddingPresetList() {
  return {
    defaultPresetId: null,
    presets: [
      {
        presetId: "embed_preset_00000000000000000000000000000001",
        displayName: "Organization embeddings",
        embeddingProviderId: "ai.branespace.enterprise.embedding",
        embeddingProviderPluginId: "ai.branespace.enterprise.provider",
        embeddingModelId: "org-embed-v1",
        revision: "rev_00000000000000000000000000000001",
        availability: "available" as const,
        availabilityReason: null,
        resolvedVectorSpaceDigest: DIGEST,
      },
    ],
  };
}

function compositionPreset() {
  return {
    presetId: "preset_00000000000000000000000000000001",
    displayName: "OpenAI research",
    agentProviderId: "ai.branespace.core.agentic_engine.agent_run",
    agentProviderPluginId: "ai.branespace.core.agentic_engine",
    modelProviderId: "ai.branespace.provider.openai.default",
    modelProviderPluginId: "ai.branespace.provider.openai",
    modelId: "gpt-5.5",
    revision: "rev_00000000000000000000000000000001",
    availability: "available" as const,
    availabilityReason: null,
  };
}

function setInputValue(
  input: HTMLInputElement | HTMLTextAreaElement,
  value: string,
): void {
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

async function waitForElement<T extends Element>(
  root: ParentNode,
  selector: string,
): Promise<T> {
  let element: T | null = null;
  await waitFor(() => {
    element = root.querySelector<T>(selector);
    return element !== null;
  });
  if (element === null) {
    throw new Error(`Missing element: ${selector}`);
  }
  return element;
}

async function waitForRunProviderSelection(root: ParentNode): Promise<void> {
  await waitFor(
    () =>
      root.querySelector<HTMLSelectElement>('select[aria-label="Agent provider"]')
        ?.value === "ai.branespace.core.agentic_engine.agent_run" &&
      root.querySelector<HTMLSelectElement>(
        'select[aria-label="Inference provider"]',
      )?.value === "ai.branespace.provider.openai.default",
  );
}

async function waitFor(assertion: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 50; attempt += 1) {
    if (assertion()) {
      return;
    }
    await new Promise((resolve) => window.setTimeout(resolve, 0));
  }
  throw new Error("Timed out waiting for System interaction state.");
}

function deferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

function finishProfileWizard(host: HTMLElement) {
  buttonByLabel(host, "Review").click();
  return buttonByLabel(host, "Finish");
}
