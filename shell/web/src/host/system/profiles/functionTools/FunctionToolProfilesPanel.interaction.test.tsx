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
import type { FunctionToolProfileDetailsNavigationRequest } from "../../../../contracts/functionTools/profileNavigation";
import { FunctionToolProfileToolsChangedError } from "../../../../contracts/functionTools/functionToolGrants";
import { SystemProfilesPanel } from "../catalog/SystemProfilesPanel";
import { createFunctionToolProfilesController } from "./functionToolProfilesController";
import { FunctionToolLeafDependents } from "./FunctionToolLeafDependents";
import { createOnboardingOperations } from "../../../../bridge/onboarding/onboardingClient";
import type { TrustedRouteClient } from "../../../../bridge/transport/trustedRouteClient";
import {
  GRANT_PROFILE,
  GRANT_REVIEW,
} from "../../../../../test-support/functionToolGrants";

vi.mock("../../../../bridge/agents/agenticClient", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../../bridge/agents/agenticClient")>()),
  agenticRuntimeOperations: {
    listProviders: vi.fn().mockResolvedValue({
      runtimeStarted: true,
      lifecycleError: null,
      activationError: null,
      agentProviders: [{ providerId: "fixture.agent.default", providerPluginId: "fixture.agent" }],
      modelProviders: [{ providerId: "fixture.model.default", providerPluginId: "fixture.model" }],
      embeddingProviders: [],
      memoryRecallProviders: [],
      memoryObserveProviders: [],
    }),
  },
}));
const disposers: (() => void)[] = [];
afterEach(() => {
  disposers.splice(0).forEach((dispose) => dispose());
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

function plainAgent(overrides: Partial<SequentialCompositionPresetV5> = {}): SequentialCompositionPresetV5 {
  const { functionToolBindings: _bindings, functionToolBindingSetDigest: _digest, ...preset } = fixtureProfile();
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
  profileDetailsRequest?: FunctionToolProfileDetailsNavigationRequest) {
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
    refreshFunctionToolCatalogs: vi.fn().mockResolvedValue(undefined),
    listRememberedToolConsents: vi.fn().mockResolvedValue({ approvals: [], nextCursor: null }),
    revokeRememberedToolConsent: vi.fn(),
    inspectFunctionToolGrants: vi.fn().mockResolvedValue({ ...GRANT_REVIEW, ...savedLimits }),
    authorizeFunctionToolGrants: vi.fn(),
    revokeFunctionToolGrant: vi.fn(),
  };
  const changed = vi.fn();
  const defaultsSnapshot = { revision: 1, defaults: {
    ...savedLimits, responseOperators: null,
  } };
  const runDefaults = { getSnapshot: () => defaultsSnapshot,
    refresh: vi.fn().mockResolvedValue(defaultsSnapshot), subscribe: () => ({ dispose() {} }) };
  const openSettings = vi.fn();
  const closeDetails = vi.fn();
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(
    render(
      () => (
        <SystemProfilesPanel
          profiles={undefined}
          loading={false}
          error={undefined}
          operations={old as unknown as OnboardingOperations}
          agenticHost={undefined}
          onRunProfilesChanged={changed}
          profileDetailsRequest={profileDetailsRequest}
          onProfileDetailsClose={closeDetails}
          agenticRunDefaults={runDefaults}
          onOpenAgenticSettings={openSettings}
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
  return { host, old, profiles, changed, grants, runDefaults, openSettings, closeDetails };
}
function button(host: HTMLElement, name: string) {
  const item = [...host.querySelectorAll<HTMLButtonElement>("button")].find(
    (item) =>
      (item.getAttribute("aria-label") ?? item.textContent?.trim()) === name,
  );
  if (!item) throw new Error(`Button missing: ${name}`);
  return item;
}
function change(host: HTMLElement, label: string, value: string) {
  const item = host.querySelector<HTMLInputElement | HTMLSelectElement>(
    `[aria-label="${label}"]`,
  )!;
  item.value = value;
  item.dispatchEvent(
    new Event(item.tagName === "INPUT" ? "input" : "change", { bubbles: true }),
  );
}

describe("function-tool profiles in Settings", () => {
  test("a tools-changed warning in grid Details opens the same existing profile at Tools", async () => {
    const { host, profiles, grants, changed } = fixture([GRANT_PROFILE]);
    await vi.waitFor(() => expect(host.querySelector(`[data-profile-id="${PRESET_ID}"]`)).not.toBeNull());
    button(host, `View details for ${GRANT_PROFILE.displayName}`).click();
    grants.inspectFunctionToolGrants.mockRejectedValueOnce(new FunctionToolProfileToolsChangedError());
    button(host, "Review current permissions").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Tools changed."));
    button(host, "Review profile tools").click();
    await vi.waitFor(() => expect(host.querySelector('[aria-current="step"]')?.textContent).toContain("Tools & connections"));
    expect(host.querySelector<HTMLInputElement>('input[aria-label="Profile name"]')?.value).toBe(GRANT_PROFILE.displayName);
    expect(host.querySelector(".profile-details")).toBeNull();
    expect(host.querySelectorAll(".function-tool-selected > li")).toHaveLength(1);
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(changed).not.toHaveBeenCalled();
  });

  test("unknown recovery save opens the saved grid for inspection without closing Settings or retrying", async () => {
    const profile = fixtureProfile({ functionToolBindings: [{ ...TOOL_OPTIONS[0]!, ordinal: 1 }] });
    const current = fixture([profile], [], undefined, { id: 31, target: {
      presetId: profile.presetId, expectedRevision: profile.revision, mode: "tools", computerAllowance: 16, delegationLifetimeSeconds: 1800,
    } });
    current.profiles.listFunctionToolOptions.mockResolvedValue({ ...OPTIONS, presetId: profile.presetId, presetRevision: profile.revision, options: [TOOL_OPTIONS[0]!] });
    current.profiles.replaceFunctionToolProfile.mockRejectedValueOnce(new FunctionToolProfileMutationError("outcome_unknown"));
    await vi.waitFor(() => expect(current.profiles.listFunctionToolOptions).toHaveBeenCalledOnce());
    await vi.waitFor(() => expect(button(current.host, "Next").disabled).toBe(false));
    button(current.host, "Next").click();
    button(current.host, "Finish").click();
    await vi.waitFor(() => expect(current.host.textContent).toContain("Inspect saved profiles"));
    button(current.host, "Inspect saved profiles").click();
    await vi.waitFor(() => expect(current.host.querySelector(".function-tool-editor")).toBeNull());
    expect(current.host.querySelector(`[data-profile-id="${profile.presetId}"]`)).not.toBeNull();
    expect(current.closeDetails).not.toHaveBeenCalled();
    expect(current.profiles.replaceFunctionToolProfile).toHaveBeenCalledOnce();
    expect(current.profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("a navigation recovery save refreshes the same profile and notifies the composer once", async () => {
    const profile = fixtureProfile({ functionToolBindings: [{ ...TOOL_OPTIONS[0]!, ordinal: 1 }] });
    const current = fixture([profile], [], undefined, { id: 32, target: {
      presetId: profile.presetId, expectedRevision: profile.revision, mode: "tools", computerAllowance: 16, delegationLifetimeSeconds: 1800,
    } });
    current.profiles.listFunctionToolOptions.mockResolvedValue({ ...OPTIONS, presetId: profile.presetId, presetRevision: profile.revision, options: [TOOL_OPTIONS[0]!] });
    await vi.waitFor(() => expect(current.profiles.listFunctionToolOptions).toHaveBeenCalledOnce());
    await vi.waitFor(() => expect(button(current.host, "Next").disabled).toBe(false));
    button(current.host, "Next").click();
    button(current.host, "Finish").click();
    await vi.waitFor(() => expect(current.changed).toHaveBeenCalledOnce());
    expect(current.closeDetails).toHaveBeenCalledOnce();
    expect(current.profiles.replaceFunctionToolProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ presetId: profile.presetId, expectedRevision: profile.revision }));
    expect(current.host.querySelectorAll(`[data-profile-id="${profile.presetId}"]`)).toHaveLength(1);
    expect(current.profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test.each([
    ["indeterminate", "function_tool_run_review_required", "Active", "active"],
    ["available", null, "Active", "active"],
    ["unavailable", "function_tool_runtime_unavailable", "Unavailable", "unavailable"],
    ["unavailable", "function_tool_run_review_required", "Unavailable", "unavailable"],
    ["indeterminate", "inspection_failed", "Unknown", "unknown"],
  ] as const)("presents %s / %s consistently as %s without exposing status codes", async (availability, availabilityReason, label, state) => {
    const { host, grants } = fixture([fixtureProfile({ availability, availabilityReason })]);
    await vi.waitFor(() => expect(host.querySelector(`[data-profile-id="${PRESET_ID}"]`)).not.toBeNull());
    const badge = host.querySelector('.profile-availability')!;
    expect(badge.textContent).toBe(label);
    expect(badge.getAttribute('data-status')).toBe(state);
    expect(badge.getAttribute('title') ?? '').not.toContain(availabilityReason ?? "function_tool_run_review_required");
    button(host, `View details for ${DRAFT.displayName}`).click();
    const details = host.querySelector('.profile-details')!;
    const statusTerm = [...details.querySelectorAll('dt')].find((term) => term.textContent === 'Status')!;
    expect(statusTerm.nextElementSibling?.textContent).toBe(label);
    expect(details.querySelector('.system-callout')?.textContent ?? '').not.toContain(availabilityReason ?? "function_tool_run_review_required");
    expect(host.textContent).not.toContain('Checked before each run');
    const diagnostic = details.querySelector<HTMLDetailsElement>('.profile-technical-details')!;
    expect(diagnostic.open).toBe(false);
    if (availabilityReason) expect(diagnostic.textContent).toContain(availabilityReason);
    expect(grants.inspectFunctionToolGrants).not.toHaveBeenCalled();
    expect(grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("shows one Agent row and count when refreshes overlap an in-place tool upgrade", async () => {
    const original = plainAgent();
    const upgraded = fixtureProfile({ revision: `rev_${"3".repeat(32)}` });
    const { host, old, profiles } = fixture([], [original]);
    await vi.waitFor(() => expect(host.querySelector('[data-profile-id]')).not.toBeNull());
    await vi.waitFor(() => expect(button(host, "Refresh profiles").disabled).toBe(false));
    let finish!: (value: { defaultPresetId: string; presets: [] }) => void;
    old.listSequentialCompositionPresets.mockImplementationOnce(
      () => new Promise((resolve) => { finish = resolve; }),
    );
    profiles.listFunctionToolProfiles.mockResolvedValue({ presets: [upgraded], nextAfterPresetId: null });
    button(host, "Refresh profiles").click();
    await vi.waitFor(() => expect(host.textContent).toContain("selected tools"));
    expect(button(host, "Refresh profiles").disabled).toBe(true);
    expect(host.querySelectorAll(`[data-profile-id="${PRESET_ID}"]`)).toHaveLength(1);
    expect(host.querySelector('select[aria-label="Profile category"]')?.textContent).toContain("Run profiles · 1");
    finish({ defaultPresetId: PRESET_ID, presets: [] });
    await vi.waitFor(() => expect(button(host, "Refresh profiles").disabled).toBe(false));
    expect(host.querySelectorAll(`[data-profile-id="${PRESET_ID}"]`)).toHaveLength(1);
    expect(host.querySelector('select[aria-label="Profile category"]')?.textContent).toContain("Run profiles · 1");
    expect(host.querySelector('[role="alert"]')).toBeNull();
  });
  test("keeps saved provider selections visible after asynchronous choices arrive", async () => {
    const { host, profiles } = fixture([GRANT_PROFILE]);
    let finish!: (value: typeof CHOICES) => void;
    profiles.listFunctionToolCompositionOptions.mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    await vi.waitFor(() =>
      expect(
        host.querySelector(`[data-profile-id="${PRESET_ID}"]`),
      ).not.toBeNull(),
    );
    button(host, `Edit ${DRAFT.displayName}`).click();
    await vi.waitFor(() =>
      expect(
        profiles.listFunctionToolCompositionOptions,
      ).toHaveBeenCalledOnce(),
    );
    finish(CHOICES);
    await vi.waitFor(() => {
      const value = (label: string) =>
        host.querySelector<HTMLSelectElement>(`select[aria-label="${label}"]`)!
          .selectedOptions[0]!.value;
      expect(value("Agent provider")).toBe(DRAFT.agentProviderId);
      expect(value("Function-tool model")).toContain(DRAFT.modelId);
      expect(value("Function-tool computer")).toBe(
        GRANT_PROFILE.computerSelectionId,
      );
    });
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
  });

  test("puts access first, uses saved module limits, and keeps tool identities behind details", async () => {
    const { host, grants, runDefaults, openSettings } = fixture([GRANT_PROFILE], [],
      { computerAllowance: 8, delegationLifetimeSeconds: 600 });
    await vi.waitFor(() => expect(host.querySelector(`[data-profile-id="${PRESET_ID}"]`)).not.toBeNull());
    button(host, `View details for ${DRAFT.displayName}`).click();
    const details = host.querySelector('.profile-details')!;
    expect(details.firstElementChild?.getAttribute('aria-label')).toBe('Profile permissions');
    expect(details.querySelectorAll('input[type="number"]')).toHaveLength(0);
    const tools = details.querySelector<HTMLDetailsElement>('.profile-selected-tools')!;
    expect(tools.open).toBe(false);
    expect(tools.querySelector('table')?.getAttribute('aria-label')).toBe('Selected profile tools');
    expect(tools.textContent).not.toContain(GRANT_PROFILE.functionToolBindings[0]!.sourceId);
    tools.querySelector('summary')!.click();
    button(host, `Details for ${GRANT_PROFILE.functionToolBindings[0]!.publicName}`).click();
    expect(tools.textContent).toContain(GRANT_PROFILE.functionToolBindings[0]!.sourceId);
    button(host, 'Run settings').click();
    expect(openSettings).toHaveBeenCalledOnce();
    button(host, 'Review current permissions').click();
    await vi.waitFor(() => expect(grants.inspectFunctionToolGrants).toHaveBeenCalledOnce());
    expect(runDefaults.refresh).toHaveBeenCalled();
    expect(grants.inspectFunctionToolGrants).toHaveBeenCalledWith(expect.objectContaining({
      computerAllowance: 8, delegationLifetimeSeconds: 600,
    }));
    expect(grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("keeps Profile details open until an in-flight permission command settles", async () => {
    const { host, grants } = fixture([GRANT_PROFILE]);
    let finish!: () => void;
    grants.authorizeFunctionToolGrants.mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          finish = resolve;
        }),
    );
    await vi.waitFor(() =>
      expect(
        host.querySelector(`[data-profile-id="${PRESET_ID}"]`),
      ).not.toBeNull(),
    );
    button(host, `View details for ${DRAFT.displayName}`).click();
    button(host, "Review current permissions").click();
    await vi.waitFor(() =>
      expect(host.textContent).toContain("Allow 4 permissions"),
    );
    button(host, "Allow 4 permissions").click();
    await vi.waitFor(() => expect(grants.authorizeFunctionToolGrants).toHaveBeenCalledOnce());
    expect(button(host, "Close profile details").disabled).toBe(true);
    expect(button(host, "Done").disabled).toBe(true);
    const dialog = host.querySelector('[role="dialog"]')!;
    dialog.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
    );
    expect(host.querySelector('[role="dialog"]')).toBe(dialog);
    finish();
    await vi.waitFor(() => expect(button(host, "Done").disabled).toBe(false));
    button(host, "Done").click();
    expect(host.querySelector('[role="dialog"]')).toBeNull();
  });

  test("reads shared MCP dependencies only on request and follows a page with no matches", async () => {
    const { host, profiles } = fixture([fixtureProfile()]);
    await vi.waitFor(() =>
      expect(
        host.querySelector(`[data-profile-id="${PRESET_ID}"]`),
      ).not.toBeNull(),
    );
    button(host, `View details for ${DRAFT.displayName}`).click();
    expect(profiles.listFunctionToolLeafDependents).not.toHaveBeenCalled();
    const after = `preset_${"4".repeat(32)}`;
    profiles.listFunctionToolLeafDependents.mockResolvedValueOnce({
      ...DEPENDENCIES,
      profiles: [],
      examinedProfileCount: 50,
      nextAfterPresetId: after,
    });
    host.querySelector('.profile-selected-tools > summary')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    button(host, "Details for Remote lookup").click();
    button(host, "Show profiles sharing permission for Remote lookup").click();
    await vi.waitFor(() =>
      expect(host.textContent).toContain("No matching profiles on this page"),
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
    button(host, "Next dependency page").click();
    await vi.waitFor(() =>
      expect(host.textContent).toContain("<script>Shared profile</script>"),
    );
    expect(host.querySelector("script")).toBeNull();
    expect(profiles.listFunctionToolLeafDependents).toHaveBeenLastCalledWith(
      expect.objectContaining({ afterPresetId: after }),
    );
    expect(host.textContent).toContain(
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
    button(host, "Show profiles sharing permission for Remote lookup").click();
    expect(read).toHaveBeenCalledTimes(1);
    setOperations(undefined);
    resolve(DEPENDENCIES);
    await Promise.resolve();
    expect(read.mock.calls[0]![0].signal.aborted).toBe(true);
    expect(host.querySelector("section")).toBeNull();
    expect(
      button(host, "Show profiles sharing permission for Remote lookup")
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
    await vi.waitFor(() => expect(button(host, "Create profile").disabled).toBe(false));
    button(host, "Create profile").click();
    expect([...host.querySelectorAll(".profile-type-cards strong")].map((item) => item.textContent))
      .toEqual(["Basic Inference", "Agent"]);
    host.querySelector<HTMLInputElement>('input[value="sequential"]')!.click();
    change(host, "Profile name", DRAFT.displayName);
    change(host, "Agent provider", DRAFT.agentProviderId);
    await vi.waitFor(() => expect(button(host, "Tools & connections").disabled).toBe(false));
    button(host, "Tools & connections").click();
    if (withTools) {
      button(host, "Browse installed tools").click();
      await vi.waitFor(() => expect(host.querySelector('[aria-label="Select tool Read notes"]')).not.toBeNull());
      host.querySelector<HTMLInputElement>('[aria-label="Select tool Read notes"]')!.click();
    }
    button(host, "Review").click();
    expect(button(host, "Finish").disabled).toBe(false);
    button(host, "Finish").click();
    await vi.waitFor(() => expect(host.querySelector('[role="dialog"]')).toBeNull());
    expect(host.textContent).toContain("Default for Agent runs");
    expect(host.querySelectorAll(`[data-profile-id="${PRESET_ID}"]`)).toHaveLength(1);
    expect(old.setDefaultSequentialCompositionPreset).toHaveBeenCalledWith(expect.objectContaining({ presetId: PRESET_ID }));
    expect(profiles.createFunctionToolProfile).toHaveBeenCalledTimes(withTools ? 1 : 0);
    expect(old.createSequentialCompositionPreset).toHaveBeenCalledTimes(withTools ? 0 : 1);
    if (withTools) expect(profiles.createFunctionToolProfile).toHaveBeenCalledWith(expect.objectContaining({
      displayName: DRAFT.displayName, bindingIds: [TOOL_OPTIONS[0]!.bindingId], snapshotId: OPTIONS.snapshotId,
    }));
  });

  test("adds tools to an existing Agent without losing its identity, native selections or default", async () => {
    const original = plainAgent({ webSearchProviderId: "fixture.web", webSearchProviderPluginId: "fixture.model", webSearchModelId: "web-model" });
    const { host, old, profiles } = fixture([], [original]);
    profiles.listFunctionToolOptions.mockResolvedValue({ ...OPTIONS, presetId: PRESET_ID, presetRevision: REVISION, options: [TOOL_OPTIONS[0]!] });
    await vi.waitFor(() => expect(button(host, `Edit ${DRAFT.displayName}`).disabled).toBe(false));
    button(host, `Edit ${DRAFT.displayName}`).click();
    await vi.waitFor(() => expect(button(host, "Tools & connections").disabled).toBe(false));
    button(host, "Tools & connections").click();
    button(host, "Browse installed tools").click();
    await vi.waitFor(() => expect(host.querySelector('[aria-label="Select tool Read notes"]')).not.toBeNull());
    host.querySelector<HTMLInputElement>('[aria-label="Select tool Read notes"]')!.click();
    button(host, "Review").click();
    expect(button(host, "Finish").disabled).toBe(false);
    button(host, "Finish").click();
    await vi.waitFor(() => expect(host.querySelector('[role="dialog"]')).toBeNull());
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
    expect(host.textContent).not.toContain("default correlation");
    expect(host.querySelectorAll(`[data-profile-id="${PRESET_ID}"]`)).toHaveLength(1);
    expect(host.querySelector('select[aria-label="Profile category"]')?.textContent).toContain("Run profiles · 1");
    expect(host.textContent).toContain("Default for Agent runs");
    button(host, "Refresh profiles").click();
    await vi.waitFor(() => expect(button(host, "Refresh profiles").disabled).toBe(false));
    expect(host.textContent).not.toContain("default correlation");
    expect(host.querySelectorAll(`[data-profile-id="${PRESET_ID}"]`)).toHaveLength(1);
    button(host, `Edit ${DRAFT.displayName}`).click();
    await vi.waitFor(() => expect(host.querySelector('[role="dialog"]')).not.toBeNull());
    expect(host.textContent).toContain("Read notes");
  });

  test("reports a confirmed edit separately from a failed profile refresh and does not repeat the save", async () => {
    const { host, old, profiles } = fixture([], [plainAgent()]);
    profiles.listFunctionToolOptions.mockResolvedValue({ ...OPTIONS, presetId: PRESET_ID, presetRevision: REVISION, options: [TOOL_OPTIONS[0]!] });
    await vi.waitFor(() => expect(button(host, `Edit ${DRAFT.displayName}`).disabled).toBe(false));
    button(host, `Edit ${DRAFT.displayName}`).click();
    await vi.waitFor(() => expect(button(host, "Tools & connections").disabled).toBe(false));
    button(host, "Tools & connections").click();
    button(host, "Browse installed tools").click();
    await vi.waitFor(() => expect(host.querySelector('[aria-label="Select tool Read notes"]')).not.toBeNull());
    host.querySelector<HTMLInputElement>('[aria-label="Select tool Read notes"]')!.click();
    button(host, "Review").click();
    old.listSequentialCompositionPresets.mockRejectedValueOnce(new Error("Fixture read unavailable"));
    button(host, "Finish").click();
    await vi.waitFor(() => expect(host.querySelector('[role="dialog"]')).toBeNull());
    expect(host.textContent).toContain("Change saved, but profiles could not be refreshed.");
    expect(host.querySelectorAll('[role="alert"]')).toHaveLength(1);
    expect(host.textContent).not.toContain("Fixture read unavailable");
    expect(host.querySelectorAll(`[data-profile-id="${PRESET_ID}"]`)).toHaveLength(1);
    expect(host.querySelector('select[aria-label="Profile category"]')?.textContent).toContain("Run profiles · 1");
    expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledOnce();
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    button(host, "Refresh profiles").click();
    await vi.waitFor(() => expect(button(host, "Refresh profiles").disabled).toBe(false));
    expect(host.textContent).not.toContain("could not be refreshed");
    expect(host.textContent).toContain("Default for Agent runs");
    expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledOnce();
  });

  test("changing conversation inputs requires selected tools to be reviewed again", async () => {
    const { host, profiles } = fixture([], [plainAgent()]);
    profiles.listFunctionToolOptions.mockResolvedValue({ ...OPTIONS, options: [TOOL_OPTIONS[0]!] });
    await vi.waitFor(() => expect(button(host, `Edit ${DRAFT.displayName}`).disabled).toBe(false));
    button(host, `Edit ${DRAFT.displayName}`).click();
    await vi.waitFor(() => expect(button(host, "Tools & connections").disabled).toBe(false));
    button(host, "Tools & connections").click();
    button(host, "Browse installed tools").click();
    await vi.waitFor(() => expect(host.querySelector('[aria-label="Select tool Read notes"]')).not.toBeNull());
    host.querySelector<HTMLInputElement>('[aria-label="Select tool Read notes"]')!.click();
    change(host, "Conversation inputs for tools", OPTIONAL_CONTEXT_FUNCTION_TOOLS);
    button(host, "Review").click();
    expect(button(host, "Finish").disabled).toBe(true);
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    button(host, "Tools & connections").click();
    button(host, "Remove tool Read notes").click();
    button(host, "Review").click();
    expect(button(host, "Finish").disabled).toBe(false);
  });

  test("an existing Agent with tools can become the default and clear it", async () => {
    const { host, old } = fixture([fixtureProfile()]);
    await vi.waitFor(() => expect(button(host, `Make default ${DRAFT.displayName}`).disabled).toBe(false));
    button(host, `Make default ${DRAFT.displayName}`).click();
    await vi.waitFor(() => expect(button(host, `Clear default for ${DRAFT.displayName}`).disabled).toBe(false));
    expect(old.setDefaultSequentialCompositionPreset).toHaveBeenCalledWith(expect.objectContaining({ presetId: PRESET_ID, expectedRevision: REVISION }));
    button(host, `Clear default for ${DRAFT.displayName}`).click();
    await vi.waitFor(() => expect(host.textContent).toContain("Not default"));
    expect(old.clearDefaultSequentialCompositionPreset).toHaveBeenCalledOnce();
  });

  test("inspects ordered saved tools and deletes only the new family with explicit revision-fenced confirmation", async () => {
    const { host, profiles, old, changed } = fixture([fixtureProfile()]);
    await vi.waitFor(() =>
      expect(
        host.querySelector(`[data-profile-id="${PRESET_ID}"]`),
      ).not.toBeNull(),
    );
    button(host, `View details for ${DRAFT.displayName}`).click();
    expect(host.textContent).toContain("Selected tools · 2");
    expect(host.textContent).toContain(
      "This profile is unavailable. Review its settings, plugins and connections.",
    );
    button(host, "Done").click();
    button(host, `Delete ${DRAFT.displayName}`).click();
    expect(profiles.deleteFunctionToolProfile).not.toHaveBeenCalled();
    button(host, "Delete profile").click();
    await vi.waitFor(() =>
      expect(host.querySelector(`[data-profile-id="${PRESET_ID}"]`)).toBeNull(),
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
