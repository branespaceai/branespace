import { profileButton, profileStep, profileControl, changeProfileControl, profileValue } from "../configuration/profileTestControls";
import { createRoot, createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import {
  CHOICES,
  DRAFT,
  DEPENDENCIES,
  OPTIONS,
  PRESET_ID,
  REVISION,
  TOOL_OPTIONS,
  fixtureProfile,
  wire,
} from "../../../../../test-support/functionTools";
import {
  OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  FunctionToolProfileMutationError,
  type FunctionToolProfile,
  type FunctionToolProfileOperations,
  type FunctionToolProfilePage,
  type FunctionToolLeafDependents as DependencyPage,
} from "../../../../contracts/functionTools/functionTools";
import type { OnboardingOperations, SequentialCompositionPresetV5 } from "../../../../contracts/onboarding/onboarding";
import type { PluginInventory } from "../../../../contracts/plugins/pluginSystem";
import { inventory, plugin } from "../../plugins/manager/pluginManager.test.fixture";
import type { AgentDebuggerOperations } from "../../../../contracts/agents/agentDebugger";
import type { RunRequestControlsSource } from "../../../../contracts/agents/runRequestControls";
import { debuggerOverview } from "../debugger/agentDebugger.test.fixture";
import type { FunctionToolProfileDetailsNavigationRequest } from "../../../../contracts/functionTools/profileNavigation";
import { FunctionToolCatalogReadinessError, FunctionToolProfileToolsChangedError, type FunctionToolGrantOperations } from "../../../../contracts/functionTools/functionToolGrants";
import { SystemProfilesPanel } from "../catalog/SystemProfilesPanel";
import { createFunctionToolProfilesController } from "./functionToolProfilesController";
import { FunctionToolLeafDependents } from "./FunctionToolLeafDependents";
import { createOnboardingOperations } from "../../../../bridge/onboarding/onboardingClient";
import { createFunctionToolGrantOperations } from "../../../../bridge/functionTools/authority/functionToolGrantClient";
import { fetchJson } from "../../../../bridge/transport/apiClient";
import type { TrustedRouteClient } from "../../../../bridge/transport/trustedRouteClient";
import { COMPACTION_PROVIDER, COMPACTION_SELECTION } from "./functionToolProfileEditor.test.fixture";
import {
  GRANT_PROFILE,
  GRANT_REVIEW,
} from "../../../../../test-support/functionToolGrants";

vi.mock("../../../../bridge/agents/agenticClient", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../../bridge/agents/agenticClient")>()),
  agenticRuntimeOperations: {
    listProviders: vi.fn(async () => ({
      runtimeStarted: true,
      lifecycleError: null,
      activationError: null,
      agentProviders: [{ providerId: "fixture.agent.default", providerPluginId: "fixture.agent" }],
      modelProviders: [{ providerId: "fixture.model.default", providerPluginId: "fixture.model" }],
      embeddingProviders: [],
      memoryRecallProviders: [],
      memoryObserveProviders: [],
      compactionProviders: [COMPACTION_PROVIDER],
    })),
  },
}));
const disposers: (() => void)[] = [];
afterEach(() => {
  disposers.splice(0).forEach((dispose) => dispose());
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

function plainAgent(overrides: Partial<SequentialCompositionPresetV5> = {}): SequentialCompositionPresetV5 {
  const { functionToolBindings: _bindings, functionToolBindingSetDigest: _digest, ...preset } = fixtureProfile(COMPACTION_SELECTION);
  return fixtureFields({ ...preset, family: "agent.run.composition_preset.sequential_trusted_host.v5" as const,
    executionProfile: "agent.run.sequential.conversation_tools_trusted_host.v4" as const }, overrides);
}

function fixtureFields<T extends object>(preset: T, input: Partial<T>): T {
  return { ...preset, ...Object.fromEntries(Object.entries(input).filter(([key]) => key in preset)) };
}

function savedToolProfile(input: Partial<FunctionToolProfile> & { readonly bindingIds?: readonly string[] }): FunctionToolProfile {
  const preset = fixtureFields(fixtureProfile(), input);
  return { ...preset, functionToolBindings: (input.bindingIds ?? preset.functionToolBindings.map((item) => item.bindingId))
    .map((bindingId, index) => ({ ...TOOL_OPTIONS.find((item) => item.bindingId === bindingId)!,
      ordinal: index + 1, catalogOperationId: null, connectionId: null })) };
}

function fixture(initial: readonly FunctionToolProfile[] = [], initialAgents: readonly SequentialCompositionPresetV5[] = [],
  savedLimits = { computerAllowance: 16, delegationLifetimeSeconds: 1800 },
  profileDetailsRequest?: FunctionToolProfileDetailsNavigationRequest, agentDebugger?: AgentDebuggerOperations,
  getInventory?: () => PluginInventory) {
  let agents = initialAgents;
  let savedTools = initial;
  let agentDefault: string | null = initialAgents[0]?.presetId ?? null;
  // Exercise the real response decoder used after a save, including defaults
  // whose profile has moved from the workspace list to the tool-profile list.
  const catalogClient = {
    get: vi.fn<TrustedRouteClient["get"]>(async (path) => {
      if (path.startsWith("/api/v1/agent-run-sequential-function-tool-composition-presets/")) {
        const preset = savedTools.find((item) => path.endsWith(`/${item.presetId}`));
        if (!preset) throw new Error("Profile not found");
        return wire(preset);
      }
      const selected = [...savedTools, ...agents].find((item) => item.presetId === agentDefault);
      return {
        family: "agent.run.composition_preset.sequential_trusted_host.v1",
        execution_profile: "agent.run.sequential.trusted_host.v1",
        limit: 100, returned_count: agents.length, next_after_preset_id: null,
        presets: wire(agents), default: selected ? {
          preset_id: selected.presetId, preset_revision: selected.revision, set_at: "2026-09-07T00:00:00Z",
        } : null,
      };
    }),
    post: vi.fn(), put: vi.fn(), delete: vi.fn(), postBinary: vi.fn(), postWithoutBody: vi.fn(),
  } satisfies TrustedRouteClient;
  const catalog = createOnboardingOperations(catalogClient);
  const old = {
    listCompositionPresets: vi
      .fn()
      .mockResolvedValue({ presets: [], defaultPresetId: null }),
    listSequentialCompositionPresets: vi
      .fn()
      .mockImplementation(catalog.listSequentialCompositionPresets),
    listSequentialCompositionOptions: vi.fn().mockResolvedValue({
      hostGenerationId: CHOICES.hostGenerationId, agentProviderId: DRAFT.agentProviderId,
      modelOptions: [{ modelProviderId: DRAFT.modelProviderId, modelId: DRAFT.modelId,
        modelProviderClass: "local", modelDataEgressClass: "none" }],
      memoryDisabledAvailable: true, memoryBoundOptions: [],
      computerOptions: [{ ...CHOICES.computerOptions[0], descriptor: { display_label: "Fixture computer" } }],
    }),
    listEmbeddingTargetPresets: vi
      .fn()
      .mockResolvedValue({ presets: [], defaultPresetId: null }),
    createCompositionPreset: vi.fn(),
    createSequentialCompositionPreset: vi.fn().mockImplementation(async (input) => {
      const preset = plainAgent(input); agents = [...agents, preset]; return preset;
    }),
    replaceSequentialCompositionPreset: vi.fn().mockImplementation(async (input) => {
      const preset = plainAgent(input); agents = agents.map((item) => item.presetId === preset.presetId ? preset : item); return preset;
    }),
    setDefaultCompositionPreset: vi.fn(),
    setDefaultSequentialCompositionPreset: vi.fn().mockImplementation(async ({ presetId }) => { agentDefault = presetId; }),
    clearDefaultSequentialCompositionPreset: vi.fn().mockImplementation(async () => { agentDefault = null; }),
    deleteSequentialCompositionPreset: vi.fn(),
    listNativeToolOptions: vi.fn().mockResolvedValue({ options: [], catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null }),
    checkNativeToolCompatibility: vi.fn(),
  };
  const profiles = {
    listFunctionToolLeafDependents: vi.fn(),
    listFunctionToolProfiles: vi.fn().mockImplementation(async () => ({
      presets: savedTools,
      limit: 50,
      returnedCount: savedTools.length,
      nextAfterPresetId: null,
    })),
    inspectFunctionToolProfile: vi.fn().mockImplementation(async ({ presetId }) => savedTools.find((profile) => profile.presetId === presetId) ?? fixtureProfile()),
    createFunctionToolProfile: vi.fn().mockImplementation(async (input) => {
      const preset = savedToolProfile(input); savedTools = [...savedTools, preset]; return { preset, changed: true };
    }),
    replaceFunctionToolProfile: vi.fn().mockImplementation(async (input) => {
      const preset = savedToolProfile({ ...input, revision: `rev_${"3".repeat(32)}` });
      agents = agents.filter((item) => item.presetId !== preset.presetId);
      savedTools = [...savedTools.filter((item) => item.presetId !== preset.presetId), preset];
      return { preset, changed: true };
    }),
    deleteFunctionToolProfile: vi.fn().mockResolvedValue({
      preset: fixtureProfile({
        status: "deleted",
        deletedAt: "2026-09-07T00:00:01Z",
        availabilityReason: "preset_deleted",
      }),
      changed: true,
    }),
    listFunctionToolCompositionOptions: vi.fn().mockResolvedValue(CHOICES),
    listFunctionToolOptions: vi
      .fn()
      .mockResolvedValue({ ...OPTIONS, options: [] }),
  } satisfies FunctionToolProfileOperations;
  const grants = {
    inspectFunctionToolAccessStatus: vi.fn<NonNullable<FunctionToolGrantOperations["inspectFunctionToolAccessStatus"]>>().mockResolvedValue(4),
    refreshFunctionToolCatalogs: vi.fn().mockResolvedValue(undefined),
    listRememberedToolConsents: vi.fn().mockResolvedValue({ approvals: [], nextCursor: null }),
    revokeRememberedToolConsent: vi.fn(),
    inspectFunctionToolGrants: vi.fn().mockResolvedValue({ ...GRANT_REVIEW, ...savedLimits }),
    authorizeFunctionToolGrants: vi.fn(),
    revokeFunctionToolGrant: vi.fn(),
  };
  const changed = vi.fn();
  const defaultsSnapshot = { revision: 1, policyRevision: 1, selectionRevision: 1, controls: {
    ...savedLimits, responseOperators: null,
  } };
  const listeners = new Set<() => void>();
  const runControls = {
    getSnapshot: vi.fn<RunRequestControlsSource["getSnapshot"]>(() => defaultsSnapshot),
    refresh: vi.fn().mockResolvedValue(defaultsSnapshot),
    subscribe(listener: () => void) {
      listeners.add(listener);
      return { dispose() { listeners.delete(listener); } };
    },
    notify() { listeners.forEach(listener => listener()); },
  };
  const openSettings = vi.fn();
  const openPlugin = vi.fn();
  const closeDetails = vi.fn();
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(
    render(
      () => (
        <SystemProfilesPanel
          pluginInventory={getInventory?.()}
          onOpenPlugin={openPlugin}
          profiles={undefined}
          loading={false}
          error={undefined}
          operations={old as unknown as OnboardingOperations}
          agenticHost={undefined}
          onRunProfilesChanged={changed}
          agentDebugger={agentDebugger}
          profileDetailsRequest={profileDetailsRequest}
          onProfileDetailsClose={closeDetails}
          runControls={runControls}
          onOpenRunControls={openSettings}
          functionTools={{
            profiles,
            remoteTools: undefined,
            connections: undefined,
            grants,
          }}
        />
      ),
      host,
    ),
  );
  return { host: document.body, old, profiles, changed, grants, runControls, openSettings, openPlugin, closeDetails };
}
const button = profileButton;
function change(_host: HTMLElement, label: string, value: string) {
  changeProfileControl(profileControl(document.body, label), value);
}

describe("function-tool profiles in Settings", () => {
  test.each(["function-tools", "ordinary"])("opens the debugger for the exact %s Agent without enabling capture", async family => {
    const profile = family === "function-tools" ? GRANT_PROFILE : plainAgent();
    const overview = debuggerOverview();
    const operations: AgentDebuggerOperations = {
      inspectProfile: vi.fn().mockResolvedValue({ ...overview, profile: { ...overview.profile,
        presetId: profile.presetId, revision: profile.revision, displayName: profile.displayName }, runs: [] }),
      inspectRequest: vi.fn(), setCapture: vi.fn(), clearCapture: vi.fn(),
    };
    const { host, profiles, old } = fixture(family === "function-tools" ? [GRANT_PROFILE] : [],
      family === "ordinary" ? [plainAgent()] : [], undefined, undefined, operations);
    await vi.waitFor(() => expect(host.querySelectorAll("[data-profile-id]")).toHaveLength(1));
    const open = button(host, `Open Agent debugger for ${profile.displayName}`);
    expect(operations.inspectProfile).not.toHaveBeenCalled();
    open.focus(); open.click();
    await vi.waitFor(() => expect(operations.inspectProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      presetId: profile.presetId, expectedRevision: profile.revision,
    })));
    expect(document.body.textContent).toContain(`Agent debugger · ${profile.displayName}`);
    expect(operations.setCapture).not.toHaveBeenCalled();
    expect(operations.inspectRequest).not.toHaveBeenCalled();
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(old.replaceSequentialCompositionPreset).not.toHaveBeenCalled();
    button(document.body, "Close Agent debugger").click();
    await vi.waitFor(() => expect(document.activeElement).toBe(open));
  });

  test("searches profile names and models without changing saved profiles", async () => {
    const { host, profiles, old } = fixture([GRANT_PROFILE]);
    await vi.waitFor(() => expect(host.querySelectorAll("[data-profile-id]")).toHaveLength(1));
    change(host, "Search profiles", "nothing matches this");
    expect(host.querySelectorAll("[data-profile-id]")).toHaveLength(0);
    expect(host.textContent).toContain("No matching profiles");
    expect(host.querySelector(".profile-inventory__count")?.textContent).toBe("Run profiles: 0 of 1");
    change(host, "Search profiles", GRANT_PROFILE.modelId);
    expect(host.querySelectorAll("[data-profile-id]")).toHaveLength(1);
    expect(host.querySelector(".profile-provider-model code")?.textContent).toBe(`(${GRANT_PROFILE.modelId})`);
    expect(button(host, `Edit ${GRANT_PROFILE.displayName}`).getAttribute("data-variant")).toBe("primary");
    expect(button(host, `Delete ${GRANT_PROFILE.displayName}`).getAttribute("data-variant")).toBe("quiet");
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(old.setDefaultSequentialCompositionPreset).not.toHaveBeenCalled();
  });

  test("a tools-changed warning in grid Details opens the same existing profile at Tools", async () => {
    const { host: _host, profiles, grants, changed } = fixture([GRANT_PROFILE]);
    await vi.waitFor(() => expect(document.body.querySelector(`[data-profile-id="${PRESET_ID}"]`)).not.toBeNull());
    button(document.body, `View details for ${GRANT_PROFILE.displayName}`).click();
    grants.inspectFunctionToolGrants.mockRejectedValueOnce(new FunctionToolProfileToolsChangedError());
    button(document.body, "Review current permissions").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Tools or their model provider changed."));
    button(document.body, "Review profile tools").click();
    await vi.waitFor(() => expect(document.body.querySelector('.profile-wizard__progress')?.textContent).toContain("Tools & connections"));
    expect(document.body.querySelector<HTMLInputElement>('input[aria-label="Profile name"]')?.value).toBe(GRANT_PROFILE.displayName);
    expect(document.body.querySelector(".profile-details")).toBeNull();
    expect(document.body.querySelectorAll(".function-tool-selected > li")).toHaveLength(1);
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(changed).not.toHaveBeenCalled();
  });

  test("unknown recovery save opens the saved grid for inspection without closing Settings or retrying", async () => {
    const profile = fixtureProfile({ ...COMPACTION_SELECTION, functionToolBindings: [{ ...TOOL_OPTIONS[0]!, ordinal: 1 }] });
    const current = fixture([profile], [], undefined, { id: 31, target: {
      presetId: profile.presetId, expectedRevision: profile.revision, mode: "tools", computerAllowance: 16, delegationLifetimeSeconds: 1800,
    } });
    current.profiles.listFunctionToolOptions.mockResolvedValue({ ...OPTIONS, presetId: profile.presetId, presetRevision: profile.revision, options: [TOOL_OPTIONS[0]!] });
    current.profiles.replaceFunctionToolProfile.mockRejectedValueOnce(new FunctionToolProfileMutationError("outcome_unknown"));
    await vi.waitFor(() => expect(current.profiles.listFunctionToolOptions).toHaveBeenCalledOnce());
    await vi.waitFor(() => expect(button(current.host, "Next").disabled).toBe(false));
    button(current.host, "Next").click();
    button(current.host, "Save and review permissions").click();
    await vi.waitFor(() => expect(current.host.textContent).toContain("Inspect saved profiles"));
    button(current.host, "Inspect saved profiles").click();
    await vi.waitFor(() => expect(current.host.querySelector(".function-tool-editor")).toBeNull());
    expect(current.host.querySelector(`[data-profile-id="${profile.presetId}"]`)).not.toBeNull();
    expect(current.closeDetails).not.toHaveBeenCalled();
    expect(current.profiles.replaceFunctionToolProfile).toHaveBeenCalledOnce();
    expect(current.profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("navigation recovery receives native operations from Settings and accepts freshly supported saved tools", async () => {
    const profile = fixtureProfile({ ...COMPACTION_SELECTION, functionToolBindings: [{ ...TOOL_OPTIONS[0]!, ordinal: 1 }],
      imageGenerationProviderId: "image-provider", imageGenerationProviderPluginId: "image-plugin", imageGenerationModelId: "image-model" });
    const current = fixture([profile], [], undefined, { id: 32, target: {
      presetId: profile.presetId, expectedRevision: profile.revision, mode: "tools", computerAllowance: 16, delegationLifetimeSeconds: 1800,
    } });
    current.profiles.listFunctionToolOptions.mockResolvedValue({ ...OPTIONS, presetId: profile.presetId, presetRevision: profile.revision, options: [TOOL_OPTIONS[0]!] });
    current.old.listNativeToolOptions.mockResolvedValue({ options: [{ capabilityName: "image.generate", providerId: "image-provider",
      providerPluginId: "image-plugin", modelId: "image-model", compatibility: "supported" }], catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null });
    await vi.waitFor(() => expect(current.profiles.listFunctionToolOptions).toHaveBeenCalledOnce());
    await vi.waitFor(() => expect(current.old.listNativeToolOptions).toHaveBeenCalledExactlyOnceWith({
      selections: [{ capabilityName: "image.generate", providerId: "image-provider",
        providerPluginId: "image-plugin", modelId: "image-model" }],
      signal: expect.any(AbortSignal),
    }));
    expect(button(current.host, "Cancel").disabled).toBe(false);
    expect(current.host.querySelector('.profile-wizard__progress')?.textContent).toContain("Tools & connections");
    await vi.waitFor(() => expect(button(current.host, "Change model").disabled).toBe(false));
    button(current.host, "Next").click();
    expect(current.host.querySelector('.profile-wizard__progress')?.textContent).toContain("Review");
    button(current.host, "Save and review permissions").click();
    await vi.waitFor(() => expect(current.profiles.replaceFunctionToolProfile).toHaveBeenCalledOnce());
    expect(current.old.listNativeToolOptions).toHaveBeenCalledOnce();
    expect(current.old.checkNativeToolCompatibility).not.toHaveBeenCalled();
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("a navigation recovery save refreshes the profile and a later return refreshes composer readiness", async () => {
    const profile = fixtureProfile({ ...COMPACTION_SELECTION, functionToolBindings: [{ ...TOOL_OPTIONS[0]!, ordinal: 1 }] });
    const current = fixture([profile], [], undefined, { id: 32, target: {
      presetId: profile.presetId, expectedRevision: profile.revision, mode: "tools", computerAllowance: 16, delegationLifetimeSeconds: 1800,
    } });
    current.profiles.listFunctionToolOptions.mockResolvedValue({ ...OPTIONS, presetId: profile.presetId, presetRevision: profile.revision, options: [TOOL_OPTIONS[0]!] });
    await vi.waitFor(() => expect(current.profiles.listFunctionToolOptions).toHaveBeenCalledOnce());
    await vi.waitFor(() => expect(button(current.host, "Next").disabled).toBe(false));
    button(current.host, "Next").click();
    button(current.host, "Save and review permissions").click();
    await vi.waitFor(() => expect(current.changed).toHaveBeenCalledOnce());
    expect(current.closeDetails).not.toHaveBeenCalled();
    expect(current.profiles.replaceFunctionToolProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ presetId: profile.presetId, expectedRevision: profile.revision }));
    expect(current.host.querySelectorAll(`[data-profile-id="${profile.presetId}"]`)).toHaveLength(1);
    await vi.waitFor(() => expect(button(current.host, "Back to conversation").disabled).toBe(false));
    button(current.host, "Back to conversation").click();
    expect(current.closeDetails).toHaveBeenCalledOnce();
    expect(current.changed).toHaveBeenCalledTimes(2);
    expect(current.profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test.each([
    ["indeterminate", "function_tool_run_review_required", "Needs permission", "needs_permission"],
    ["available", null, "Available", "available"],
    ["unavailable", "function_tool_runtime_unavailable", "Unavailable", "unavailable"],
    ["unavailable", "function_tool_run_review_required", "Unavailable", "unavailable"],
    ["indeterminate", "inspection_failed", "Unknown", "unknown"],
  ] as const)("presents %s / %s consistently as %s without exposing status codes", async (availability, availabilityReason, label, state) => {
    const { host: _host, grants } = fixture([fixtureProfile({ availability, availabilityReason })]);
    await vi.waitFor(() => expect(document.body.querySelector(`[data-profile-id="${PRESET_ID}"]`)).not.toBeNull());
    const badge = document.body.querySelector('.profile-availability')!;
    await vi.waitFor(() => expect(badge.textContent).toBe(label));
    expect(badge.getAttribute('data-status')).toBe(state);
    expect(badge.getAttribute('tabindex')).toBe('0');
    expect(badge.getAttribute('aria-describedby')).toBeTruthy();
    if (state === 'available') {
      const explanation = badge.closest('[data-ui-tooltip]')?.getAttribute('data-ui-tooltip');
      expect(explanation).toContain('Open profile details');
      expect(explanation).toContain('permissions');
    }
    expect(badge.getAttribute('title') ?? '').not.toContain(availabilityReason ?? "function_tool_run_review_required");
    button(document.body, `View details for ${DRAFT.displayName}`).click();
    const details = document.body.querySelector('.profile-details')!;
    const statusTerm = [...details.querySelectorAll('th')].find((term) => term.textContent === 'Status')!;
    expect(statusTerm.nextElementSibling?.textContent).toBe(label);
    expect(details.querySelector('.system-callout')?.textContent ?? '').not.toContain(availabilityReason ?? "function_tool_run_review_required");
    expect(document.body.textContent).not.toContain('Checked before each run');
    const diagnostic = details.querySelector<HTMLElement>('.profile-technical-details')!;
    expect(diagnostic.querySelector(".br-accordion__trigger")?.getAttribute("aria-expanded")).toBe("false");
    if (availabilityReason) expect(diagnostic.textContent).toContain(availabilityReason);
    expect(grants.inspectFunctionToolGrants).not.toHaveBeenCalled();
    expect(grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  const checkedProfile = () => fixtureProfile({ ...GRANT_PROFILE, availability: "indeterminate", availabilityReason: "function_tool_run_review_required" });
  test("takes a blocked profile to its provider update and resumes access checks after activation", async () => {
    const profile = checkedProfile();
    const update = { ...plugin(1, { installed: true, enabled: true }), pluginId: profile.modelProviderPluginId,
      name: "Model provider", lifecycleVersion: "1.0.0", sourceVersion: "1.1.0", installedReleaseActivated: true };
    const [catalog, setCatalog] = createSignal(inventory([update]));
    const { host, openPlugin, grants, profiles } = fixture([profile], [], undefined, undefined, undefined, catalog);
    const row = () => host.querySelector<HTMLElement>(`[data-profile-id="${profile.presetId}"]`)!;
    await vi.waitFor(() => expect(row()?.textContent).toContain("Provider update needed"));
    button(row(), `Review plugin update for ${profile.displayName}`).click();
    expect(openPlugin).toHaveBeenCalledWith(update.pluginId);
    button(row(), `View details for ${profile.displayName}`).click();
    await vi.waitFor(() => expect(host.querySelector('[role="dialog"]')?.textContent).toContain("Model provider from 1.0.0 to 1.1.0"));
    expect(grants.inspectFunctionToolAccessStatus).not.toHaveBeenCalled();
    expect(grants.inspectFunctionToolGrants).not.toHaveBeenCalled();
    button(host.querySelector<HTMLElement>('[role="dialog"]')!, "Review plugin update").click();
    expect(openPlugin).toHaveBeenCalledTimes(2);
    grants.inspectFunctionToolAccessStatus.mockResolvedValue(0);
    setCatalog(inventory([{ ...update, activated: true, runtimeLoaded: true, lifecycleVersion: "1.1.0" }]));
    await vi.waitFor(() => expect(row().querySelector(".profile-availability")?.textContent).toBe("Available"));
    expect(grants.inspectFunctionToolAccessStatus).toHaveBeenCalled();
    expect(grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
  });
  test("keeps checking access when a newer provider release is already running or belongs to another profile", async () => {
    const profile = checkedProfile();
    const update = { ...plugin(1, { installed: true, enabled: true }), sourceVersion: "1.1.0", installedReleaseActivated: true };
    const { host } = fixture([profile], [], undefined, undefined, undefined,
      () => inventory([update, { ...update, pluginId: profile.modelProviderPluginId, runtimeLoaded: true }]));
    await vi.waitFor(() => expect(host.querySelector(".profile-availability")?.textContent).toBe("Needs permission"));
  });
  test.each([
    { memoryMode: "bound" as const, memoryPluginId: "fixture.extra", memoryScopeId: "fixture.scope" },
    { webSearchProviderId: "fixture.extra.search", webSearchProviderPluginId: "fixture.extra", webSearchModelId: "search" },
  ])("identifies a pending update to a selected Memory or native tool provider", async selection => {
    const profile = { ...checkedProfile(), ...selection };
    const update = { ...plugin(1, { installed: true, enabled: true }), pluginId: "fixture.extra",
      sourceVersion: "1.1.0", installedReleaseActivated: true };
    const { host, grants } = fixture([profile], [], undefined, undefined, undefined, () => inventory([update]));
    await vi.waitFor(() => expect(host.querySelector(".profile-availability")?.textContent).toBe("Provider update needed"));
    expect(grants.inspectFunctionToolAccessStatus).not.toHaveBeenCalled();
  });
  test("identifies an open Shell session that predates automatic checks", async () => {
    const { grants, host } = fixture([checkedProfile()]);
    Reflect.deleteProperty(grants, "inspectFunctionToolAccessStatus");
    await vi.waitFor(() => expect(host.querySelector("[data-profile-id]")?.textContent).toContain("Reload this page"));
    expect(grants.inspectFunctionToolGrants).not.toHaveBeenCalled();
    expect(grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });
  test.each([true, false])("shows Available after a confirmed review and follows subsequent live checks (previously allowed: %s)", async alreadyAllowed => {
    const { grants, host } = fixture([checkedProfile()]);
    const allowed = { ...GRANT_REVIEW, requirements: GRANT_REVIEW.requirements.map(item => ({
      ...item, grantStatus: "active", grantRevision: 1,
    })) };
    let livePending: number | undefined;
    const client: Pick<TrustedRouteClient, "get" | "post"> = {
      get: (path, options) => fetchJson(path, { ...options, fetchImpl: async () => {
        if (path.includes("/grant-requirements?")) return Response.json(wire(alreadyAllowed ? allowed : GRANT_REVIEW));
        return livePending !== undefined ? Response.json({ preset_id: PRESET_ID, preset_revision: REVISION,
          presenter_session_id: allowed.presenterSessionId, computer_allowance: 16, delegation_lifetime_seconds: 1800,
          pending_permissions: livePending }) : Response.json({ detail: "Not Found" }, { status: 404 });
      } }),
      post: vi.fn().mockResolvedValue({ preset_id: PRESET_ID, preset_revision: REVISION, operation: "authorize_all", duplicate: false }),
    };
    const operations = createFunctionToolGrantOperations(client as TrustedRouteClient, () => allowed.presenterSessionId);
    grants.inspectFunctionToolAccessStatus.mockImplementation(operations.inspectFunctionToolAccessStatus!);
    grants.inspectFunctionToolGrants.mockImplementation(operations.inspectFunctionToolGrants);
    grants.authorizeFunctionToolGrants.mockImplementation(operations.authorizeFunctionToolGrants);
    const row = () => host.querySelector(`[data-profile-id="${PRESET_ID}"]`)!;
    await vi.waitFor(() => expect(row()?.textContent).toContain("Restart the updated Core"));
    expect(grants.inspectFunctionToolGrants).not.toHaveBeenCalled();
    button(row(), `Check permissions for ${DRAFT.displayName}`).click();
    if (!alreadyAllowed) {
      await vi.waitFor(() => expect(button(host, "Allow 4 permissions").disabled).toBe(false));
      button(host, "Allow 4 permissions").click();
    }
    await vi.waitFor(() => expect(host.querySelector(".function-tool-grants__heading")?.textContent).toContain("Access allowed"));
    button(host, "Done").click();
    const badge = () => row().querySelector<HTMLElement>(".profile-availability")!;
    await vi.waitFor(() => expect(badge().textContent).toBe("Available"));
    expect(badge().dataset.status).toBe("available");
    expect(badge().dataset.tone).toBe("success");
    expect(badge().closest("td")?.textContent).toBe("Available");
    button(row(), `View details for ${DRAFT.displayName}`).click();
    const status = [...host.querySelectorAll(".profile-details th")].find(th => th.textContent === "Status");
    expect(status?.nextElementSibling?.textContent).toBe("Available");
    button(host, "Done").click();

    livePending = 1;
    button(host, "Refresh profiles").click();
    await vi.waitFor(() => expect(row().textContent).toContain("Review 1 permission"));
    expect(badge().dataset.tone).toBe("warning");
    livePending = 0;
    button(host, "Refresh profiles").click();
    await vi.waitFor(() => expect(badge().closest("td")?.textContent).toBe("Available"));
    expect(badge().dataset.tone).toBe("success");
    expect(grants.inspectFunctionToolGrants).toHaveBeenCalledTimes(alreadyAllowed ? 1 : 2);
    expect(client.post).toHaveBeenCalledTimes(alreadyAllowed ? 0 : 1);
  });
  test("shows the outstanding count, opens that review directly, and turns green only after confirmed access", async () => {
    const { grants, host } = fixture([checkedProfile()]);
    const row = () => host.querySelector(`[data-profile-id="${PRESET_ID}"]`)!;
    await vi.waitFor(() => expect(row()?.textContent).toContain("Review 4 permissions"));
    expect(grants.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(grants.inspectFunctionToolGrants).not.toHaveBeenCalled();
    const openReview = () => button(row(), `Review 4 permissions for ${DRAFT.displayName}`).click();
    openReview();
    await vi.waitFor(() => expect(button(host, "Allow 4 permissions").disabled).toBe(false));
    expect(grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    button(host, "Done").click();
    await vi.waitFor(() => expect(row().textContent).toContain("Review 4 permissions"));
    openReview();
    await vi.waitFor(() => expect(button(host, "Allow 4 permissions").disabled).toBe(false));
    grants.authorizeFunctionToolGrants.mockImplementationOnce(async () => {
      grants.inspectFunctionToolAccessStatus.mockResolvedValue(0);
    });
    button(host, "Allow 4 permissions").click();
    await vi.waitFor(() => expect(host.querySelector(".function-tool-grants__heading")?.textContent).toContain("Access allowed"));
    const status = [...host.querySelectorAll(".profile-details th")].find(th => th.textContent === "Status")!;
    expect(status.nextElementSibling?.textContent).toBe("Available");
    button(host, "Done").click();
    await vi.waitFor(() => expect(row().querySelector(".profile-availability")?.getAttribute("data-tone")).toBe("success"));
    expect(row().textContent).toContain("Available");
    expect(document.activeElement).toBe(row().querySelector(".profile-availability"));
    grants.inspectFunctionToolAccessStatus.mockResolvedValue(1);
    button(host, "Refresh profiles").click();
    await vi.waitFor(() => expect(row().textContent).toContain("Review 1 permission"));
    expect(grants.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
  });

  test("opens an already available profile without asking for another approval", async () => {
    const { host, grants } = fixture([checkedProfile()]);
    grants.inspectFunctionToolAccessStatus.mockResolvedValue(0);
    await vi.waitFor(() => expect(host.querySelector(".profile-availability")?.textContent).toBe("Available"));
    button(host, `View details for ${DRAFT.displayName}`).click();
    expect(host.querySelector(".profile-details")?.textContent).toContain("All required permissions were allowed at the last check.");
    expect(host.querySelector(".function-tool-grants__steps")).toBeNull();
    expect(button(host, "View permissions")).toBeDefined();
    expect(grants.inspectFunctionToolGrants).not.toHaveBeenCalled();
    expect(grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test.each([
    [new FunctionToolProfileToolsChangedError(), "Tools changed", "Review tools"],
    [new FunctionToolCatalogReadinessError("expired"), "Tool list expired", "Check tools"],
    [new Error("private diagnostic"), "Access unverified", "Check access"],
  ] as const)("gives a visible next action for %s without starting tool discovery", async (error, label, action) => {
    const { grants, host } = fixture([checkedProfile()]);
    grants.inspectFunctionToolAccessStatus.mockRejectedValue(error);
    await vi.waitFor(() => expect(host.querySelector(".profile-availability")?.textContent).toBe(label));
    expect(button(host, `${action} for ${DRAFT.displayName}`).textContent).toBe(action);
    expect(host.textContent).not.toContain("private diagnostic");
    expect(grants.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    if (action === "Review tools") {
      button(host, `${action} for ${DRAFT.displayName}`).click();
      await vi.waitFor(() => expect(host.textContent).toContain("Tools & connections"));
    }
  });

  test("discards a late access result after the saved profile was replaced", async () => {
    const first = checkedProfile();
    const { grants, profiles, host } = fixture([first]);
    let finish!: (count: number) => void;
    grants.inspectFunctionToolAccessStatus.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    await vi.waitFor(() => expect(finish).toBeDefined());
    profiles.listFunctionToolProfiles.mockResolvedValue({ presets: [{ ...first, revision: `rev_${"7".repeat(32)}` }], nextAfterPresetId: null });
    button(host, "Refresh profiles").click();
    await vi.waitFor(() => expect(host.querySelector(".profile-availability")?.textContent).toBe("Needs permission"));
    finish(0);
    await Promise.resolve();
    expect(host.querySelector(".profile-availability")?.textContent).toBe("Needs permission");
  });

  test("checks the saved run limits and drops an old approval when those limits change", async () => {
    const { host, grants, runControls } = fixture([checkedProfile()]);
    let finish!: (count: number) => void;
    grants.inspectFunctionToolAccessStatus.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    await vi.waitFor(() => expect(grants.inspectFunctionToolAccessStatus).toHaveBeenCalledWith(expect.objectContaining({
      presetId: PRESET_ID, expectedRevision: REVISION, computerAllowance: 16, delegationLifetimeSeconds: 1800,
    })));
    const saved = runControls.getSnapshot()!;
    runControls.getSnapshot.mockReturnValue({ ...saved, revision: 2, controls: { ...saved.controls, computerAllowance: 8 } });
    runControls.notify();
    const badge = () => host.querySelector(".profile-availability")?.textContent;
    await vi.waitFor(() => expect(badge()).toBe("Needs permission"));
    expect(grants.inspectFunctionToolAccessStatus).toHaveBeenLastCalledWith(expect.objectContaining({ computerAllowance: 8 }));
    finish(0);
    await Promise.resolve();
    expect(badge()).toBe("Needs permission");
    runControls.getSnapshot.mockReturnValue(undefined);
    runControls.notify();
    expect(badge()).toBe("Access unverified");
    expect(grants.inspectFunctionToolAccessStatus).toHaveBeenCalledTimes(2);
  });

  test("shows one Agent row and count when refreshes overlap an in-place tool upgrade", async () => {
    const original = plainAgent();
    const upgraded = fixtureProfile({ revision: `rev_${"3".repeat(32)}` });
    const { host: _host, old, profiles } = fixture([], [original]);
    await vi.waitFor(() => expect(document.body.querySelector('[data-profile-id]')).not.toBeNull());
    await vi.waitFor(() => expect(button(document.body, "Refresh profiles").disabled).toBe(false));
    let finish!: (value: { defaultPresetId: string; presets: [] }) => void;
    old.listSequentialCompositionPresets.mockImplementationOnce(
      () => new Promise((resolve) => { finish = resolve; }),
    );
    profiles.listFunctionToolProfiles.mockResolvedValue({ presets: [upgraded], nextAfterPresetId: null });
    button(document.body, "Refresh profiles").click();
    await vi.waitFor(() => expect(profiles.listFunctionToolProfiles).toHaveBeenCalledTimes(2));
    expect(button(document.body, "Refresh profiles").disabled).toBe(true);
    expect(document.body.querySelectorAll(`[data-profile-id="${PRESET_ID}"]`)).toHaveLength(1);
    expect(document.body.querySelector('.profile-inventory__count')?.textContent).toContain("Run profiles: 1");
    finish({ defaultPresetId: PRESET_ID, presets: [] });
    await vi.waitFor(() => expect(button(document.body, "Refresh profiles").disabled).toBe(false));
    expect(document.body.querySelectorAll(`[data-profile-id="${PRESET_ID}"]`)).toHaveLength(1);
    expect(document.body.querySelector('.profile-inventory__count')?.textContent).toContain("Run profiles: 1");
    expect(document.body.querySelector('[role="alert"]')).toBeNull();
  });
  test("keeps saved provider selections visible after asynchronous choices arrive", async () => {
    const { host: _host, profiles } = fixture([GRANT_PROFILE]);
    let finish!: (value: typeof CHOICES) => void;
    profiles.listFunctionToolCompositionOptions.mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    await vi.waitFor(() =>
      expect(
        document.body.querySelector(`[data-profile-id="${PRESET_ID}"]`),
      ).not.toBeNull(),
    );
    button(document.body, `Edit ${DRAFT.displayName}`).click();
    await vi.waitFor(() =>
      expect(
        profiles.listFunctionToolCompositionOptions,
      ).toHaveBeenCalledOnce(),
    );
    finish(CHOICES);
    await vi.waitFor(() => {
      const value = (label: string) =>
        profileValue(profileControl(document.body, label));
      expect(value("Agent provider")).toBe(DRAFT.agentProviderId);
      expect(value("Function-tool model")).toContain(DRAFT.modelId);
      expect(value("Function-tool computer")).toBe(
        GRANT_PROFILE.computerSelectionId,
      );
    });
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
  });

  test("puts access first, uses saved module limits, and keeps tool identities behind details", async () => {
    const { host: _host, grants, runControls, openSettings } = fixture([GRANT_PROFILE], [],
      { computerAllowance: 8, delegationLifetimeSeconds: 600 });
    await vi.waitFor(() => expect(document.body.querySelector(`[data-profile-id="${PRESET_ID}"]`)).not.toBeNull());
    button(document.body, `View details for ${DRAFT.displayName}`).click();
    const details = document.body.querySelector('.profile-details')!;
    expect(details.firstElementChild?.getAttribute('aria-label')).toBe('Profile permissions');
    expect(details.querySelectorAll('input[type="number"]')).toHaveLength(0);
    const tools = details.querySelector<HTMLElement>('.profile-selected-tools')!;
    expect(tools.querySelector(".br-accordion__trigger")?.getAttribute("aria-expanded")).toBe("false");
    expect(tools.querySelector('table')?.getAttribute('aria-label')).toBe('Selected profile tools');
    expect(tools.textContent).not.toContain(GRANT_PROFILE.functionToolBindings[0]!.sourceId);
    tools.querySelector<HTMLButtonElement>('.br-accordion__trigger')!.click();
    button(document.body, `Details for ${GRANT_PROFILE.functionToolBindings[0]!.publicName}`).click();
    expect(tools.textContent).toContain(GRANT_PROFILE.functionToolBindings[0]!.sourceId);
    button(document.body, 'Run controls').click();
    expect(openSettings).toHaveBeenCalledOnce();
    button(document.body, 'Review current permissions').click();
    await vi.waitFor(() => expect(grants.inspectFunctionToolGrants).toHaveBeenCalledOnce());
    expect(runControls.refresh).toHaveBeenCalled();
    expect(grants.inspectFunctionToolGrants).toHaveBeenCalledWith(expect.objectContaining({
      computerAllowance: 8, delegationLifetimeSeconds: 600,
    }));
    expect(grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("keeps Profile details open until an in-flight permission command settles", async () => {
    const { host: _host, grants } = fixture([GRANT_PROFILE]);
    let finish!: () => void;
    grants.authorizeFunctionToolGrants.mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          finish = resolve;
        }),
    );
    await vi.waitFor(() =>
      expect(
        document.body.querySelector(`[data-profile-id="${PRESET_ID}"]`),
      ).not.toBeNull(),
    );
    button(document.body, `View details for ${DRAFT.displayName}`).click();
    button(document.body, "Review current permissions").click();
    await vi.waitFor(() =>
      expect(document.body.textContent).toContain("Allow 4 permissions"),
    );
    button(document.body, "Allow 4 permissions").click();
    await vi.waitFor(() => expect(grants.authorizeFunctionToolGrants).toHaveBeenCalledOnce());
    expect(button(document.body, "Close profile details").disabled).toBe(true);
    expect(button(document.body, "Done").disabled).toBe(true);
    const dialog = document.body.querySelector('[role="dialog"]')!;
    dialog.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
    );
    expect(document.body.querySelector('[role="dialog"]')).toBe(dialog);
    finish();
    await vi.waitFor(() => expect(button(document.body, "Done").disabled).toBe(false));
    button(document.body, "Done").click();
    expect(document.body.querySelector('[role="dialog"]')).toBeNull();
  });

  test("reads shared MCP dependencies only on request and follows a page with no matches", async () => {
    const { host: _host, profiles } = fixture([fixtureProfile()]);
    await vi.waitFor(() =>
      expect(
        document.body.querySelector(`[data-profile-id="${PRESET_ID}"]`),
      ).not.toBeNull(),
    );
    button(document.body, `View details for ${DRAFT.displayName}`).click();
    expect(profiles.listFunctionToolLeafDependents).not.toHaveBeenCalled();
    const after = `preset_${"4".repeat(32)}`;
    profiles.listFunctionToolLeafDependents.mockResolvedValueOnce({
      ...DEPENDENCIES,
      profiles: [],
      examinedProfileCount: 50,
      nextAfterPresetId: after,
    });
    document.body.querySelector('.profile-selected-tools .br-accordion__trigger')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    button(document.body, "Details for Remote lookup").click();
    button(document.body, "Show profiles sharing permission for Remote lookup").click();
    await vi.waitFor(() =>
      expect(document.body.textContent).toContain("No matching profiles on this page"),
    );
    expect(profiles.listFunctionToolLeafDependents).toHaveBeenLastCalledWith(
      expect.objectContaining({
        presetId: PRESET_ID,
        expectedRevision: REVISION,
        toolBindingId: TOOL_OPTIONS[1]!.bindingId,
        limit: 50,
      }),
    );
    profiles.listFunctionToolLeafDependents.mockResolvedValueOnce({
      ...DEPENDENCIES,
      profiles: [
        {
          ...DEPENDENCIES.profiles[0]!,
          presetId: `preset_${"5".repeat(32)}`,
          displayName: "<script>Shared profile</script>",
        },
      ],
    });
    button(document.body, "Next dependency page").click();
    await vi.waitFor(() =>
      expect(document.body.textContent).toContain("<script>Shared profile</script>"),
    );
    expect(document.body.querySelector("script")).toBeNull();
    expect(profiles.listFunctionToolLeafDependents).toHaveBeenLastCalledWith(
      expect.objectContaining({ afterPresetId: after }),
    );
    expect(document.body.textContent).toContain(
      "Running work and direct tool use may also depend on this permission",
    );
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(profiles.deleteFunctionToolProfile).not.toHaveBeenCalled();
  });

  test("authority loss discards a late dependency response", async () => {
    let resolve!: (value: DependencyPage) => void;
    const read = vi.fn().mockImplementation(
      () =>
        new Promise<DependencyPage>((done) => {
          resolve = done;
        }),
    );
    const [operations, setOperations] = createSignal<
      FunctionToolProfileOperations | undefined
    >({
      listFunctionToolLeafDependents: read,
    } as unknown as FunctionToolProfileOperations);
    const host = document.createElement("div");
    document.body.append(host);
    disposers.push(
      render(
        () => (
          <FunctionToolLeafDependents
            profile={fixtureProfile()}
            tool={TOOL_OPTIONS[1]!}
            operations={operations()}
          />
        ),
        host,
      ),
    );
    button(document.body, "Show profiles sharing permission for Remote lookup").click();
    expect(read).toHaveBeenCalledTimes(1);
    setOperations(undefined);
    resolve(DEPENDENCIES);
    await Promise.resolve();
    expect(read.mock.calls[0]![0].signal.aborted).toBe(true);
    expect(document.body.querySelector("section")).toBeNull();
    expect(
      button(document.body, "Show profiles sharing permission for Remote lookup")
        .disabled,
    ).toBe(true);
  });

  test("a late inventory read cannot hide a successful save or resurrect a deleted profile", async () => {
    let finishRead!: (page: FunctionToolProfilePage) => void;
    const list = vi.fn().mockImplementation(
      () =>
        new Promise<FunctionToolProfilePage>((resolve) => {
          finishRead = resolve;
        }),
    );
    const remove = vi.fn().mockResolvedValue({
      preset: fixtureProfile({ status: "deleted" }),
      changed: true,
    });
    const controller = createRoot((dispose) => {
      disposers.push(dispose);
      return createFunctionToolProfilesController({
        operations: {
          listFunctionToolProfiles: list,
          deleteFunctionToolProfile: remove,
        } as unknown as FunctionToolProfileOperations,
      });
    });
    await vi.waitFor(() => expect(list).toHaveBeenCalledTimes(1));
    const preset = fixtureProfile();
    controller.saved(preset);
    finishRead({
      presets: [],
      limit: 50,
      returnedCount: 0,
      nextAfterPresetId: null,
    });
    await Promise.resolve();
    expect(controller.presets()).toEqual([preset]);
    expect(list.mock.calls[0]![0].signal.aborted).toBe(true);

    const refresh = controller.refresh();
    await controller.remove(preset);
    finishRead({
      presets: [preset],
      limit: 50,
      returnedCount: 1,
      nextAfterPresetId: null,
    });
    await refresh;
    expect(controller.presets()).toEqual([]);
    expect(list.mock.calls[1]![0].signal.aborted).toBe(true);
    expect(remove).toHaveBeenCalledTimes(1);
  });

  test.each([false, true])("creates an Agent with optional tools (%s) and the shared default", async (withTools) => {
    const { host, old, profiles } = fixture();
    profiles.listFunctionToolOptions.mockResolvedValue({ ...OPTIONS, options: [TOOL_OPTIONS[0]!] });
    await vi.waitFor(() => expect(button(document.body, "Create profile").disabled).toBe(false));
    button(document.body, "Create profile").click();
    expect([...host.querySelectorAll(".profile-type-cards strong")].map((item) => item.textContent))
      .toEqual(["Basic Inference", "Agent", "Router"]);
    document.body.querySelector<HTMLInputElement>('input[value="sequential"]')!.click();
    change(host, "Profile name", DRAFT.displayName);
    change(host, "Agent provider", DRAFT.agentProviderId);
    await vi.waitFor(() => expect(button(document.body, "Go to profile step").disabled).toBe(false));
    change(host, "Context compaction", COMPACTION_PROVIDER.providerId);
    profileStep(document.body, "Tools & connections").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    if (withTools) {
      button(document.body, "Browse tools").click();
      await vi.waitFor(() => expect(document.body.querySelector('[aria-label="Select tool Read notes"]')).not.toBeNull());
      document.body.querySelector<HTMLInputElement>('[aria-label="Select tool Read notes"]')!.click();
    }
    profileStep(document.body, "Review").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(button(document.body, "Finish").disabled).toBe(false);
    button(document.body, "Finish").click();
    await vi.waitFor(() => expect(document.body.querySelector('[role="dialog"]')).toBeNull());
    expect(document.body.querySelector('[data-profile-id="' + PRESET_ID + '"] .profile-default-badge')?.textContent).toBe("Default");
    expect(document.body.querySelectorAll(`[data-profile-id="${PRESET_ID}"]`)).toHaveLength(1);
    expect(old.setDefaultSequentialCompositionPreset).toHaveBeenCalledWith(expect.objectContaining({ presetId: PRESET_ID }));
    expect(profiles.createFunctionToolProfile).toHaveBeenCalledTimes(withTools ? 1 : 0);
    expect(old.createSequentialCompositionPreset).toHaveBeenCalledTimes(withTools ? 0 : 1);
    if (withTools) expect(profiles.createFunctionToolProfile).toHaveBeenCalledWith(expect.objectContaining({
      displayName: DRAFT.displayName, bindingIds: [TOOL_OPTIONS[0]!.bindingId], snapshotId: OPTIONS.snapshotId,
    }));
  });

  test("adds tools to an existing Agent without losing its identity, native selections or default", async () => {
    const original = plainAgent({ webSearchProviderId: "fixture.web", webSearchProviderPluginId: "fixture.model", webSearchModelId: "web-model" });
    const { host: _host, old, profiles } = fixture([], [original]);
    profiles.listFunctionToolOptions.mockResolvedValue({ ...OPTIONS, presetId: PRESET_ID, presetRevision: REVISION, options: [TOOL_OPTIONS[0]!] });
    await vi.waitFor(() => expect(button(document.body, `Edit ${DRAFT.displayName}`).disabled).toBe(false));
    button(document.body, `Edit ${DRAFT.displayName}`).click();
    await vi.waitFor(() => expect(button(document.body, "Go to profile step").disabled).toBe(false));
    profileStep(document.body, "Tools & connections").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    button(document.body, "Browse tools").click();
    await vi.waitFor(() => expect(document.body.querySelector('[aria-label="Select tool Read notes"]')).not.toBeNull());
    document.body.querySelector<HTMLInputElement>('[aria-label="Select tool Read notes"]')!.click();
    profileStep(document.body, "Review").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(button(document.body, "Finish").disabled).toBe(false);
    button(document.body, "Finish").click();
    await vi.waitFor(() => expect(document.body.querySelector('[role="dialog"]')).toBeNull());
    expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledWith(expect.objectContaining({
      presetId: PRESET_ID, expectedRevision: REVISION, displayName: original.displayName,
      agentProviderId: original.agentProviderId, modelId: original.modelId,
      computerResourceReference: CHOICES.computerOptions[0]!.resourceReference,
      webSearchProviderId: original.webSearchProviderId, webSearchModelId: original.webSearchModelId,
      bindingIds: [TOOL_OPTIONS[0]!.bindingId],
    }));
    expect(profiles.listFunctionToolOptions).toHaveBeenCalledWith(expect.objectContaining({ presetId: PRESET_ID, presetRevision: REVISION }));
    expect(old.replaceSequentialCompositionPreset).not.toHaveBeenCalled();
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(document.body.textContent).not.toContain("default correlation");
    expect(document.body.querySelectorAll(`[data-profile-id="${PRESET_ID}"]`)).toHaveLength(1);
    expect(document.body.querySelector('.profile-inventory__count')?.textContent).toContain("Run profiles: 1");
    expect(document.body.querySelector('[data-profile-id="' + PRESET_ID + '"] .profile-default-badge')?.textContent).toBe("Default");
    button(document.body, "Refresh profiles").click();
    await vi.waitFor(() => expect(button(document.body, "Refresh profiles").disabled).toBe(false));
    expect(document.body.textContent).not.toContain("default correlation");
    expect(document.body.querySelectorAll(`[data-profile-id="${PRESET_ID}"]`)).toHaveLength(1);
    button(document.body, `Edit ${DRAFT.displayName}`).click();
    await vi.waitFor(() => expect(document.body.querySelector('[role="dialog"]')).not.toBeNull());
    expect(document.body.textContent).toContain("Read notes");
  });

  test("reports a confirmed edit separately from a failed profile refresh and does not repeat the save", async () => {
    const { host: _host, old, profiles } = fixture([], [plainAgent()]);
    profiles.listFunctionToolOptions.mockResolvedValue({ ...OPTIONS, presetId: PRESET_ID, presetRevision: REVISION, options: [TOOL_OPTIONS[0]!] });
    await vi.waitFor(() => expect(button(document.body, `Edit ${DRAFT.displayName}`).disabled).toBe(false));
    button(document.body, `Edit ${DRAFT.displayName}`).click();
    await vi.waitFor(() => expect(button(document.body, "Go to profile step").disabled).toBe(false));
    profileStep(document.body, "Tools & connections").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    button(document.body, "Browse tools").click();
    await vi.waitFor(() => expect(document.body.querySelector('[aria-label="Select tool Read notes"]')).not.toBeNull());
    document.body.querySelector<HTMLInputElement>('[aria-label="Select tool Read notes"]')!.click();
    profileStep(document.body, "Review").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    old.listSequentialCompositionPresets.mockRejectedValueOnce(new Error("Fixture read unavailable"));
    button(document.body, "Finish").click();
    await vi.waitFor(() => expect(document.body.querySelector('[role="dialog"]')).toBeNull());
    expect(document.body.textContent).toContain("Change saved, but profiles could not be refreshed.");
    expect(document.body.querySelectorAll('[role="alert"]')).toHaveLength(1);
    expect(document.body.textContent).not.toContain("Fixture read unavailable");
    expect(document.body.querySelectorAll(`[data-profile-id="${PRESET_ID}"]`)).toHaveLength(1);
    expect(document.body.querySelector('.profile-inventory__count')?.textContent).toContain("Run profiles: 1");
    expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledOnce();
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    button(document.body, "Refresh profiles").click();
    await vi.waitFor(() => expect(button(document.body, "Refresh profiles").disabled).toBe(false));
    expect(document.body.textContent).not.toContain("could not be refreshed");
    expect(document.body.querySelector('[data-profile-id="' + PRESET_ID + '"] .profile-default-badge')?.textContent).toBe("Default");
    expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledOnce();
  });

  test("changing conversation inputs requires selected tools to be reviewed again", async () => {
    const { host, profiles } = fixture([], [plainAgent()]);
    profiles.listFunctionToolOptions.mockResolvedValue({ ...OPTIONS, options: [TOOL_OPTIONS[0]!] });
    await vi.waitFor(() => expect(button(document.body, `Edit ${DRAFT.displayName}`).disabled).toBe(false));
    button(document.body, `Edit ${DRAFT.displayName}`).click();
    await vi.waitFor(() => expect(button(document.body, "Go to profile step").disabled).toBe(false));
    profileStep(document.body, "Tools & connections").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    button(document.body, "Browse tools").click();
    await vi.waitFor(() => expect(document.body.querySelector('[aria-label="Select tool Read notes"]')).not.toBeNull());
    document.body.querySelector<HTMLInputElement>('[aria-label="Select tool Read notes"]')!.click();
    change(host, "Conversation inputs for tools", OPTIONAL_CONTEXT_FUNCTION_TOOLS);
    profileStep(document.body, "Review").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(button(document.body, "Finish").disabled).toBe(true);
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    profileStep(document.body, "Tools & connections").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    button(document.body, "Remove tool Read notes").click();
    profileStep(document.body, "Review").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(button(document.body, "Finish").disabled).toBe(false);
  });

  test("an existing Agent with tools can become the default and clear it", async () => {
    const { host: _host, old } = fixture([fixtureProfile()]);
    await vi.waitFor(() => expect(button(document.body, `Make default ${DRAFT.displayName}`).disabled).toBe(false));
    button(document.body, `Make default ${DRAFT.displayName}`).click();
    await vi.waitFor(() => expect(button(document.body, `Clear default for ${DRAFT.displayName}`).disabled).toBe(false));
    expect(old.setDefaultSequentialCompositionPreset).toHaveBeenCalledWith(expect.objectContaining({ presetId: PRESET_ID, expectedRevision: REVISION }));
    button(document.body, `Clear default for ${DRAFT.displayName}`).click();
    await vi.waitFor(() => expect(button(document.body, `Make default ${DRAFT.displayName}`).disabled).toBe(false));
    expect(old.clearDefaultSequentialCompositionPreset).toHaveBeenCalledOnce();
  });

  test("inspects ordered saved tools and deletes only the new family with explicit revision-fenced confirmation", async () => {
    const { host: _host, profiles, old, changed } = fixture([fixtureProfile()]);
    await vi.waitFor(() =>
      expect(
        document.body.querySelector(`[data-profile-id="${PRESET_ID}"]`),
      ).not.toBeNull(),
    );
    button(document.body, `View details for ${DRAFT.displayName}`).click();
    expect(document.body.textContent).toContain("Selected tools · 2");
    expect(document.body.textContent).toContain(
      "This profile is unavailable. Review its settings, plugins and connections.",
    );
    button(document.body, "Done").click();
    button(document.body, `Delete ${DRAFT.displayName}`).click();
    expect(profiles.deleteFunctionToolProfile).not.toHaveBeenCalled();
    button(document.body, "Delete profile").click();
    await vi.waitFor(() =>
      expect(document.body.querySelector(`[data-profile-id="${PRESET_ID}"]`)).toBeNull(),
    );
    expect(profiles.deleteFunctionToolProfile).toHaveBeenCalledWith(
      expect.objectContaining({
        presetId: PRESET_ID,
        expectedRevision: REVISION,
      }),
    );
    expect(old.deleteSequentialCompositionPreset).not.toHaveBeenCalled();
    expect(changed).toHaveBeenCalledTimes(1);
  });
});
