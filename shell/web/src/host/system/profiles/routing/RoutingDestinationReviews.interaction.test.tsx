import { render } from "solid-js/web";
import { createSignal } from "solid-js";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { AgenticHostOperations, AgenticViewOperations, ModelOnlyRunAuthority } from "../../../../contracts/agents/agentic";
import type { CompositionPreset } from "../../../../contracts/onboarding/onboarding";
import { ROUTING_PROFILE_FAMILY, type RoutingProfile, type RoutingProfileOperations, type RoutingProfileReview } from "../../../../contracts/routing/routingProfiles";
import { SystemProfilesPanel, type SetupProfileRequest } from "../catalog/SystemProfilesPanel";
import { onboardingOperations } from "../../composition/systemSurfaceFixtures";
import { CHOICES, OPTIONS, TOOL_OPTIONS, UUID, fixtureProfile } from "../../../../../test-support/functionTools";
import { GRANT_PROFILE, GRANT_REVIEW } from "../../../../../test-support/functionToolGrants";
import { FunctionToolCatalogReadinessError, FunctionToolProfileToolsChangedError, type FunctionToolGrantOperations, type FunctionToolGrantReview } from "../../../../contracts/functionTools/functionToolGrants";
import type { FunctionToolProfileOperations } from "../../../../contracts/functionTools/functionTools";
import type { RunRequestControlsSource } from "../../../../contracts/agents/runRequestControls";
import type { RoutingProfileNavigationRequest } from "../../../../contracts/routing/profileNavigation";
import { chooseProfileOption, profileControl } from "../configuration/profileTestControls";
import { defaultCatalog, sequentialPresetV5, toolAuthority } from "../../../../modules/agentic/interactionFixtures/profiles.test.fixture";

const COMPACTION_PROVIDER = vi.hoisted(() => ({ providerId: "fixture.compactor", providerPluginId: "fixture.compactor.plugin", capabilityName: "context.compact", riskClass: "high" }));
const COMPACTION_SELECTION = { compactionProviderId: COMPACTION_PROVIDER.providerId, compactionProviderPluginId: COMPACTION_PROVIDER.providerPluginId };
vi.mock("../../../../bridge/agents/agenticClient", async importOriginal => ({
  ...(await importOriginal<typeof import("../../../../bridge/agents/agenticClient")>()),
  agenticRuntimeOperations: { listProviders: vi.fn().mockResolvedValue({ runtimeStarted: true, lifecycleError: null, activationError: null, agentProviders: [], modelProviders: [], embeddingProviders: [], memoryRecallProviders: [], memoryObserveProviders: [], compactionProviders: [COMPACTION_PROVIDER] }) },
}));
const BASIC: CompositionPreset = { presetId: "basic", revision: "r1", displayName: "Writing", agentProviderId: "engine", agentProviderPluginId: "engine-plugin", modelProviderId: "model", modelProviderPluginId: "model-plugin", modelId: "writer", availability: "available", availabilityReason: null };
const NATIVE = sequentialPresetV5({ presetId: "native-agent", displayName: "Weather and images", imageGenerationProviderId: "ai.branespace.provider.openai.image", imageGenerationProviderPluginId: "ai.branespace.provider.openai", imageGenerationModelId: "gpt-image-1", webSearchProviderId: "ai.branespace.provider.openai.web_search", webSearchProviderPluginId: "ai.branespace.provider.openai", webSearchModelId: "gpt-5.6" });
const PROFILE: RoutingProfile = {
  compactionProviderId: "fixture.compactor", compactionProviderPluginId: "fixture.compactor.plugin",
  family: ROUTING_PROFILE_FAMILY, profileId: "router", revision: "r1", status: "active", displayName: "Choose for me",
  routerProviderId: "router-provider", routerPluginId: "router-plugin", routerManifestDigest: "manifest", routerRuntimeArtifactRevision: "runtime", routerSettingsRevision: "settings",
  candidates: [{ alias: "basic", family: "agent.run.composition_preset.model_only.v1", presetId: BASIC.presetId, presetRevision: BASIC.revision, description: "Writing" },
    { alias: "agent", family: GRANT_PROFILE.family, presetId: GRANT_PROFILE.presetId, presetRevision: GRANT_PROFILE.revision, description: "Agent" },
    { alias: "native", family: NATIVE.family, presetId: NATIVE.presetId, presetRevision: NATIVE.revision, description: "Web and images" }],
  fallbackAlias: "basic", createdAt: "2026-10-01", updatedAt: "2026-10-01", deletedAt: null,
};
const AUTHORITY: ModelOnlyRunAuthority = {
  operation: "inspect", state: "missing", reason: "Missing", agentProviderId: "engine", agentProviderPluginId: "engine-plugin", modelProviderId: "model", modelProviderPluginId: "model-plugin", modelId: "writer", providerClass: "cloud_api", dataEgressClass: "external", connectionTypeId: null,
  callerPluginId: "engine-plugin", capabilityName: "model.infer", riskClass: "high", executionProfile: "agent.run.single_move.conversation_history.model_only.v1", bindingDigest: "binding",
  requiredGrants: [{ kind: "leaf_model", state: "missing", authorityScopeSchemaId: "model.infer.authority_scope.v1", authorityScopeDigest: "model-scope" }, { kind: "conversation_history", state: "missing", authorityScopeSchemaId: "agent.run.conversation_context_egress_authority_scope.v2", authorityScopeDigest: "context-scope" }],
  conjunctionActive: false, alreadyGranted: false, reactivated: false, grantFound: false, alreadyRevoked: false,
};
const REVIEW: RoutingProfileReview = { profile: PROFILE, reviewId: "review", expiresInSeconds: 600,
  requirements: [{ role: "routing_disclosure", callerPluginId: "shell", capabilityName: "profile.route", riskClass: "high", authorityScopeSchemaId: "scope", authorityScopeDigest: "digest", grantStatus: "active", grantRevision: 1, destination: "Router", dataEgressClass: "local_process" }],
  destinations: PROFILE.candidates.map(item => ({ ...item, displayName: item.alias === "native" ? NATIVE.displayName : item.alias === "agent" ? GRANT_PROFILE.displayName : BASIC.displayName, state: "current", reason: null, permissionReviewPath: "review" })),
};
const disposers: (() => void)[] = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); vi.restoreAllMocks(); });
function button(label: string) { const value = [...document.body.querySelectorAll<HTMLButtonElement>("button")].find(item => (item.getAttribute("aria-label") ?? item.textContent?.trim()) === label); if (!value) throw new Error(`Missing ${label}`); return value; }
function savedToolReview(profile: ReturnType<typeof fixtureProfile>): FunctionToolGrantReview {
  const requirements = GRANT_REVIEW.requirements.map(item => ({ ...item, toolBindingId: item.toolBindingId === null ? null : profile.functionToolBindings[0]!.bindingId }));
  const model = requirements[0]!;
  return { ...GRANT_REVIEW, presetRevision: profile.revision, requirements: [
    ...requirements.slice(0, 2),
    { ...model, requirementId: UUID("c"), role: "context_compaction", destination: profile.compactionProviderId!, effectClass: "private_context_retention", dataEgressClass: "none",
      grant: { ...model.grant, capabilityName: "context.compact", riskClass: "high", authorityScopeSchemaId: "context.compact.authority_scope.v1", authorityScopeDigest: `sha256:${"c".repeat(64)}` } },
    { ...model, requirementId: UUID("d"), role: "compaction_summary",
      grant: { ...model.grant, callerPluginId: profile.compactionProviderPluginId!, riskClass: "high", authorityScopeSchemaId: "model.infer.authority_scope.v1", authorityScopeDigest: `sha256:${"d".repeat(64)}` } },
    ...requirements.slice(2),
  ] };
}
function fixture(setup?: SetupProfileRequest, toolProfile = GRANT_PROFILE, basic = BASIC) {
  const granted = new Set<string>();
  const [request, setRequest] = createSignal<RoutingProfileNavigationRequest | undefined>(setup ? undefined : { id: "review", target: { profileId: PROFILE.profileId, expectedRevision: PROFILE.revision } });
  const [setupRequest, setSetupRequest] = createSignal(setup);
  const onSetupClose = vi.fn(() => setSetupRequest(undefined));
  const onOpenConnectionTools = vi.fn();
  const toolProfiles = {
    inspectFunctionToolProfile: vi.fn<FunctionToolProfileOperations["inspectFunctionToolProfile"]>().mockResolvedValue(toolProfile),
    listFunctionToolProfiles: vi.fn<FunctionToolProfileOperations["listFunctionToolProfiles"]>().mockResolvedValue({ presets: [toolProfile], limit: 50, returnedCount: 1, nextAfterPresetId: null }),
    listFunctionToolLeafDependents: vi.fn(), createFunctionToolProfile: vi.fn(), deleteFunctionToolProfile: vi.fn(),
    replaceFunctionToolProfile: vi.fn<FunctionToolProfileOperations["replaceFunctionToolProfile"]>(),
    listFunctionToolCompositionOptions: vi.fn().mockResolvedValue(CHOICES),
    listFunctionToolOptions: vi.fn<FunctionToolProfileOperations["listFunctionToolOptions"]>().mockImplementation(async query => ({ ...OPTIONS,
      presetId: query.presetId ?? null, presetRevision: query.presetRevision ?? null, options: [TOOL_OPTIONS[0]!],
    })),
  } satisfies FunctionToolProfileOperations;
  const grants = {
    refreshFunctionToolCatalogs: vi.fn().mockResolvedValue(undefined), listRememberedToolConsents: vi.fn().mockResolvedValue({ approvals: [], nextCursor: null }), revokeRememberedToolConsent: vi.fn(),
    inspectFunctionToolGrants: vi.fn<FunctionToolGrantOperations["inspectFunctionToolGrants"]>().mockResolvedValue(GRANT_REVIEW),
    authorizeFunctionToolGrants: vi.fn<FunctionToolGrantOperations["authorizeFunctionToolGrants"]>().mockResolvedValue({ presetId: GRANT_PROFILE.presetId, presetRevision: GRANT_PROFILE.revision, operation: "authorize_all", duplicate: false }),
    revokeFunctionToolGrant: vi.fn(),
  } satisfies FunctionToolGrantOperations;
  const controls = { revision: 1, policyRevision: 1, selectionRevision: null, controls: { computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null } };
  const runControls: RunRequestControlsSource = { getSnapshot: () => controls, refresh: vi.fn(async () => controls), subscribe: () => ({ dispose() {} }) };
  const view = {
    listModelOnlyCompositionPresets: vi.fn(async () => ({ presets: [basic, ...defaultCatalog().presets], defaultPresetId: null })),
    listSequentialCompositionPresets: vi.fn(async () => ({ presets: [NATIVE], defaultPresetId: null })),
    inspectModelOnlyRunAuthority: vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>(async ({ selection }) => {
      const state = granted.has(selection.executionProfile) ? "active" : "missing";
      if ("conversationAuthorityAgentProviderId" in selection) {
        const native = toolAuthority("inspect", selection.executionProfile, { leaf_model: state, conversation_history: state, memory_retention: state, memory_embedding: state, image_generation: state, web_search: state });
        return { ...native, requiredGrants: native.requiredGrants.filter(item => !item.kind.startsWith("memory_")) };
      }
      return { ...AUTHORITY, modelId: basic.modelId, modelProviderId: basic.modelProviderId, modelProviderPluginId: basic.modelProviderPluginId, executionProfile: selection.executionProfile, conjunctionActive: granted.has(selection.executionProfile), requiredGrants: AUTHORITY.requiredGrants.map(item => ({ ...item, state })) };
    }),
    grantModelOnlyRunAuthority: vi.fn<AgenticViewOperations["grantModelOnlyRunAuthority"]>(async ({ selection }) => { granted.add(selection.executionProfile); return { ...AUTHORITY, operation: "grant", conjunctionActive: true, executionProfile: selection.executionProfile }; }),
  };
  const routing = { listProfiles: vi.fn(async () => ({ profiles: [PROFILE], limit: 50, returnedCount: 1, nextAfterProfileId: null })), inspectProfile: vi.fn(async () => PROFILE), review: vi.fn(async () => REVIEW), authorize: vi.fn(), listChoices: vi.fn().mockResolvedValue({ routers: [{ ...PROFILE, displayName: "Task router", classifier: null }],
    destinations: PROFILE.candidates.map(candidate => ({ ...candidate, displayName: candidate.alias === "native" ? NATIVE.displayName : candidate.alias === "agent" ? GRANT_PROFILE.displayName : BASIC.displayName, modelId: candidate.alias === "native" ? NATIVE.modelId : candidate.alias === "agent" ? GRANT_PROFILE.modelId : BASIC.modelId })) }),
    createProfile: vi.fn(), replaceProfile: vi.fn().mockResolvedValue({ profile: { ...PROFILE, revision: "r2" }, changed: true }), deleteProfile: vi.fn() } satisfies RoutingProfileOperations;
  const host = { bindAgenticView: vi.fn(() => view as unknown as AgenticViewOperations) } as unknown as AgenticHostOperations;
  const node = document.createElement("div"); document.body.append(node);
  disposers.push(render(() => <SystemProfilesPanel profiles={undefined} loading={false} error={undefined} agenticHost={host} operations={onboardingOperations({ listCompositionPresets: view.listModelOnlyCompositionPresets, listSequentialCompositionPresets: view.listSequentialCompositionPresets, listEmbeddingTargetPresets: vi.fn().mockResolvedValue({ presets: [], defaultPresetId: null }) })}
    functionTools={{ profiles: toolProfiles, grants, connections: undefined, remoteTools: undefined }} runControls={runControls}
    routingProfiles={routing} routingDetailsRequest={request()} setupProfileRequest={setupRequest()} onSetupProfileClose={onSetupClose} onOpenConnectionTools={onOpenConnectionTools} />, node));
  return { view, routing, grants, granted, setRequest, setSetupRequest, onSetupClose, toolProfiles, onOpenConnectionTools };
}
async function openDestination() {
  await vi.waitFor(() => expect(button("Review permissions for Writing").disabled).toBe(false));
  const origin = button("Review permissions for Writing"); origin.focus(); origin.click();
  await vi.waitFor(() => expect(document.body.querySelector('[aria-label="Basic destination access"]')).not.toBeNull());
  return origin;
}
describe("router destination review round trip", () => {
  test("update setup opens a native Agent through its own catalogue and permission owner", async () => {
    const { setRequest, setSetupRequest, view, toolProfiles } = fixture(); setRequest(undefined);
    await vi.waitFor(() => expect(button(`View details for ${NATIVE.displayName}`).disabled).toBe(false));
    toolProfiles.inspectFunctionToolProfile.mockClear();
    setSetupRequest({ id: "update-native", profileId: NATIVE.presetId, expectedRevision: NATIVE.revision,
      family: "agent.run.composition_preset.sequential_trusted_host.v5", mode: "permissions" });
    await vi.waitFor(() => expect(button("Allow model, context and native tools").disabled).toBe(false));
    expect(view.listSequentialCompositionPresets).toHaveBeenCalled();
    expect(toolProfiles.inspectFunctionToolProfile).not.toHaveBeenCalled();
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(button("Back to setup")).toBeTruthy();
  });
  test("update setup refuses a changed native Agent revision instead of opening another profile family", async () => {
    const { setRequest, setSetupRequest, toolProfiles } = fixture(); setRequest(undefined);
    await vi.waitFor(() => expect(button(`View details for ${NATIVE.displayName}`).disabled).toBe(false));
    toolProfiles.inspectFunctionToolProfile.mockClear();
    setSetupRequest({ id: "update-native", profileId: NATIVE.presetId, expectedRevision: "stale",
      family: "agent.run.composition_preset.sequential_trusted_host.v5", mode: "permissions" });
    await vi.waitFor(() => expect(document.body.textContent).toContain("This profile changed. Return to setup"));
    expect(toolProfiles.inspectFunctionToolProfile).not.toHaveBeenCalled();
  });
  test("ordinary Agent details keep Allow and Done outside the scrolling permission list", async () => {
    const { setRequest, view } = fixture(); setRequest(undefined);
    await vi.waitFor(() => expect(button(`View details for ${NATIVE.displayName}`).disabled).toBe(false));
    button(`View details for ${NATIVE.displayName}`).click();
    await vi.waitFor(() => expect(button("Allow model, context and native tools").disabled).toBe(false));
    const approve = button("Allow model, context and native tools");
    expect(approve.closest(".profile-access-footer")).not.toBeNull();
    expect(button("Done").closest(".profile-access-footer")).not.toBeNull();
    expect(document.body.querySelector('[aria-label="Agent permissions"]')?.contains(approve)).toBe(false);
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    button("Done").click();
    expect(document.body.querySelector('[aria-label="Agent permissions"]')).toBeNull();
  });
  test.each(["text", "files"])("native Agent %s permissions open in the shared footer and return the exact scope to the router", async scope => {
    const { view, routing, grants } = fixture();
    await vi.waitFor(() => expect(button(`Review permissions for ${NATIVE.displayName}`).disabled).toBe(false));
    const origin = button(`Review permissions for ${NATIVE.displayName}`); origin.focus(); origin.click();
    await vi.waitFor(() => expect(document.body.querySelector('[aria-label="Agent destination access"]')).not.toBeNull());
    if (scope === "files") {
      chooseProfileOption(profileControl(document.body, "Conversation input"), "files");
      await vi.waitFor(() => expect(button("Allow model, context and native tools").disabled).toBe(false));
    }
    const approve = button("Allow model, context and native tools");
    expect(approve.closest(".profile-access-footer")).not.toBeNull();
    expect([...document.body.querySelectorAll("button")].filter(item => item.textContent === "Back to router")).toHaveLength(1);
    expect(document.body.querySelector('[aria-label="Agent destination access"]')?.textContent).toContain("Web search");
    expect(document.body.querySelector('[aria-label="Agent destination access"]')?.textContent).toContain("Image generation");
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled(); approve.click();
    await vi.waitFor(() => expect(button("Back to router").dataset.variant).toBe("primary"));
    button("Back to router").click(); await vi.waitFor(() => expect(document.activeElement).toBe(origin));
    expect(origin.closest("tr")?.textContent).toContain("Allowed at last review");
    expect(origin.closest("tr")?.textContent).toContain(`${scope === "files" ? "Text and selected files" : "Text"} · Model, context and native tools`);
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledTimes(scope === "files" ? 2 : 1); expect(grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(routing.authorize).not.toHaveBeenCalled(); expect(routing.replaceProfile).not.toHaveBeenCalled();
  });
  test("a repaired Agent opens its version update from the router row, then permissions for the saved version", async () => {
    const profile = fixtureProfile({ ...COMPACTION_SELECTION, functionToolBindings: [{ ...TOOL_OPTIONS[0]!, ordinal: 1 }] });
    const saved = { ...profile, revision: `rev_${"f".repeat(32)}` };
    const current = fixture(undefined, profile);
    current.toolProfiles.replaceFunctionToolProfile.mockResolvedValue({ preset: saved, changed: true });
    current.grants.inspectFunctionToolGrants.mockRejectedValueOnce(new FunctionToolProfileToolsChangedError());
    current.grants.inspectFunctionToolGrants.mockResolvedValue(savedToolReview(saved));
    current.grants.authorizeFunctionToolGrants.mockResolvedValue({ presetId: saved.presetId, presetRevision: saved.revision, operation: "authorize_all", duplicate: false });
    await vi.waitFor(() => expect(button(`Review permissions for ${profile.displayName}`).disabled).toBe(false));
    button(`Review permissions for ${profile.displayName}`).click(); button("Review current permissions").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Tools or their model provider changed."));
    button("Review profile tools").click();
    await vi.waitFor(() => expect(button("Next").disabled).toBe(false));
    button("Next").click(); button("Save and review permissions").click();
    await vi.waitFor(() => expect(button("Allow 6 permissions").disabled).toBe(false));
    expect(document.activeElement?.textContent).toBe("Confirm this profile’s access");
    expect(current.toolProfiles.replaceFunctionToolProfile).toHaveBeenCalledOnce();
    expect(current.grants.inspectFunctionToolGrants).toHaveBeenLastCalledWith(expect.objectContaining({ presetId: saved.presetId, expectedRevision: saved.revision }));
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    button("Allow 6 permissions").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Access allowed"));
    expect(current.grants.authorizeFunctionToolGrants).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ presetId: saved.presetId, expectedPresetRevision: saved.revision }));
    current.routing.review.mockResolvedValue({ ...REVIEW, destinations: REVIEW.destinations.map(item => item.alias === "agent" ? { ...item, state: "unavailable", reason: "routing_destination_revision_changed" } : item) });
    button("Back to router").click();
    const update = await vi.waitFor(() => button(`Review new version for ${profile.displayName}`));
    expect(update.closest("tr")?.textContent).toContain("New version");
    expect(() => button(`Review permissions for ${profile.displayName}`)).toThrow();
    expect(button("Review permissions for Writing").disabled).toBe(false);
    expect(document.body.querySelector('[aria-label="Profile permissions"]')).toBeNull();
    expect(current.routing.review).toHaveBeenCalledTimes(2);
    expect(current.routing.review).toHaveBeenLastCalledWith(expect.objectContaining({ profileId: PROFILE.profileId, expectedRevision: PROFILE.revision }));
    expect(document.body.querySelector('[aria-label="Destination profile permissions"]')?.textContent).not.toContain("Allowed at last review");
    expect(button("Edit routing profile").disabled).toBe(false);
    const candidates = PROFILE.candidates.map(item => item.alias === "agent" ? { ...item, presetRevision: saved.revision } : item);
    const router = { ...PROFILE, revision: "r2", candidates };
    const destinations = REVIEW.destinations.map((item, index) => ({ ...item, ...candidates[index]! }));
    current.routing.listChoices.mockResolvedValue({ routers: [{ ...PROFILE, classifier: null }], compactionProviders: [COMPACTION_PROVIDER],
      destinations: destinations.map(item => ({ ...item, modelId: item.alias })) });
    current.routing.replaceProfile.mockResolvedValue({ profile: router, changed: true });
    current.routing.review.mockResolvedValue({ ...REVIEW, profile: router, destinations });
    current.toolProfiles.inspectFunctionToolProfile.mockResolvedValue(saved);
    current.grants.inspectFunctionToolGrants.mockClear();
    update.click();
    await vi.waitFor(() => expect(button("Use current version and continue").disabled).toBe(false));
    expect(document.querySelector('[aria-label="Updated destination profiles"]')?.textContent).toContain(saved.displayName);
    button("Use current version and continue").click();
    expect(current.routing.replaceProfile).not.toHaveBeenCalled();
    expect(current.grants.inspectFunctionToolGrants).not.toHaveBeenCalled();
    button("Save and review access").click();
    await vi.waitFor(() => expect(button(`Review permissions for ${saved.displayName}`).disabled).toBe(false));
    expect(current.routing.replaceProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ ...COMPACTION_SELECTION, expectedRevision: PROFILE.revision, candidates, fallbackAlias: PROFILE.fallbackAlias }));
    expect(current.routing.review).toHaveBeenLastCalledWith(expect.objectContaining({ expectedRevision: router.revision }));
    button(`Review permissions for ${saved.displayName}`).click(); button("Review current permissions").click();
    await vi.waitFor(() => expect(current.grants.inspectFunctionToolGrants).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ presetId: saved.presetId, expectedRevision: saved.revision })));
    expect(current.grants.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
    expect(current.routing.authorize).not.toHaveBeenCalled();
  });

  test("a plugin release warning opens the marked agent directly at its tool review", async () => {
    const current = fixture();
    current.routing.review.mockResolvedValue({ ...REVIEW, destinations: REVIEW.destinations.map(item => item.alias === "agent"
      ? { ...item, state: "unavailable", reason: "routing_destination_tools_changed" } : item) });
    await vi.waitFor(() => expect(button("Refresh routing review").disabled).toBe(false));
    button("Refresh routing review").click();
    await vi.waitFor(() => expect(button(`Review tools for ${GRANT_PROFILE.displayName}`).disabled).toBe(false));
    button(`Review tools for ${GRANT_PROFILE.displayName}`).click();
    await vi.waitFor(() => expect(document.querySelector('[role="dialog"][aria-label="Edit run profile"]') ?? [...document.querySelectorAll('[role="dialog"]')].find(node => node.querySelector("h2")?.textContent === "Edit run profile")).toBeTruthy());
    expect(document.body.textContent).toContain("Tools & connections");
    expect(current.toolProfiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.routing.authorize).not.toHaveBeenCalled();
  });

  test("cancelling destination tools repair returns to the same router review without saving", async () => {
    const current = fixture();
    current.grants.inspectFunctionToolGrants.mockRejectedValue(new FunctionToolProfileToolsChangedError());
    await vi.waitFor(() => expect(button(`Review permissions for ${GRANT_PROFILE.displayName}`).disabled).toBe(false));
    button(`Review permissions for ${GRANT_PROFILE.displayName}`).click(); button("Review current permissions").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Tools or their model provider changed."));
    button("Review profile tools").click();
    await vi.waitFor(() => expect(button("Cancel").disabled).toBe(false));
    button("Cancel").click();
    await vi.waitFor(() => expect(button("Close setup")).toBeDefined()); button("Close setup").click();
    await vi.waitFor(() => expect(button("Back to router")).toBeDefined());
    button("Back to router").click();
    expect(current.toolProfiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(current.routing.review).toHaveBeenCalledOnce();
    expect(current.routing.replaceProfile).not.toHaveBeenCalled();
  });

  test("returns to the same router with confirmed destination access and restored focus", async () => {
    const { view, routing } = fixture();
    const origin = await openDestination();
    expect(origin.isConnected).toBe(true);
    button("Allow model and conversation access").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Model and conversation access is allowed for Text."));
    button("Back to router").click();
    await vi.waitFor(() => expect(document.activeElement).toBe(origin));
    const destinations = document.body.querySelector('[aria-label="Destination profile permissions"]')!;
    expect(destinations.textContent).toContain("Allowed at last review");
    expect(destinations.textContent).toContain("Text · Model and conversation access");
    expect(origin.dataset.variant).toBe("secondary");
    expect(document.body.querySelector('[aria-label="Basic Inference permissions"]')).toBeNull();
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledOnce();
    expect(routing.authorize).not.toHaveBeenCalled();
  });
  test("closing without allowing shows missing permissions, and a reopened review reads again", async () => {
    const { view } = fixture(); const origin = await openDestination();
    button("Close profile details").click();
    await vi.waitFor(() => expect(document.activeElement).toBe(origin));
    expect(origin.closest("tr")?.textContent).toContain("Needs permission");
    expect(origin.dataset.variant).toBe("primary");
    await openDestination();
    expect(view.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(2);
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });
  test.each(["uncertain grant", "failed readback"])("%s never marks the destination allowed", async scenario => {
    const { view } = fixture(); const origin = await openDestination();
    if (scenario === "uncertain grant") view.grantModelOnlyRunAuthority.mockRejectedValue(new Error("private failure"));
    else view.inspectModelOnlyRunAuthority.mockResolvedValueOnce(AUTHORITY).mockRejectedValue(new Error("private failure"));
    button("Allow model and conversation access").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Access could not be confirmed"));
    button("Back to router").click();
    expect(origin.closest("tr")?.textContent).toContain("Review unavailable");
    expect(origin.closest("tr")?.textContent).not.toContain("Allowed at last review");
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledOnce();
    expect(document.body.textContent).not.toContain("private failure");
  });
  test("a vision-capable Gemma destination opens with both scopes and grants them only on Allow", async () => {
    const { view } = fixture(undefined, GRANT_PROFILE, { ...BASIC, modelId: "gemma4:latest", supportsImageInput: true });
    const origin = await openDestination();
    expect(profileControl(document.body, "Conversation input").textContent).toContain("Text and selected files");
    expect(view.inspectModelOnlyRunAuthority.mock.calls.map(([input]) => input.selection.executionProfile)).toEqual([
      "agent.run.single_move.conversation_history.model_only.v1",
      "agent.run.single_move.conversation_history.contextual.v1",
    ]);
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(button("Allow model and conversation access").disabled).toBe(false));
    button("Allow model and conversation access").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Model and conversation access is allowed for Text and selected files."));
    button("Back to router").click();
    expect(origin.closest("tr")?.textContent).toContain("Text and selected files · Model and conversation access");
    expect(origin.closest("tr")?.textContent).toContain("Allowed at last review");
    expect(view.grantModelOnlyRunAuthority.mock.calls.map(([input]) => input.selection.executionProfile)).toEqual([
      "agent.run.single_move.conversation_history.model_only.v1",
      "agent.run.single_move.conversation_history.contextual.v1",
    ]);
  });
  test("Agent permissions report their confirmed receipt and return to the same router", async () => {
    const { grants } = fixture();
    await vi.waitFor(() => expect(button(`Review permissions for ${GRANT_PROFILE.displayName}`).disabled).toBe(false));
    const origin = button(`Review permissions for ${GRANT_PROFILE.displayName}`); origin.focus(); origin.click();
    button("Review current permissions").click();
    await vi.waitFor(() => expect(button("Allow 4 permissions").disabled).toBe(false));
    button("Allow 4 permissions").click();
    await vi.waitFor(() => expect(button("Back to router").dataset.variant).toBe("primary"));
    button("Back to router").click();
    await vi.waitFor(() => expect(document.activeElement).toBe(origin));
    expect(origin.closest("tr")?.textContent).toContain("Allowed at last review");
    expect(origin.closest("tr")?.textContent).toContain("Profile model, context and tools");
    expect(grants.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
  });
  test("closing a pending Agent check records unavailable and ignores its late result", async () => {
    const { grants } = fixture(); let release!: (value: typeof GRANT_REVIEW) => void;
    grants.inspectFunctionToolGrants.mockImplementation(() => new Promise(resolve => { release = resolve; }));
    await vi.waitFor(() => expect(button(`Review permissions for ${GRANT_PROFILE.displayName}`).disabled).toBe(false));
    const origin = button(`Review permissions for ${GRANT_PROFILE.displayName}`); origin.focus(); origin.click();
    button("Review current permissions").click();
    await vi.waitFor(() => expect(grants.inspectFunctionToolGrants).toHaveBeenCalledOnce());
    button("Back to router").click();
    expect(origin.closest("tr")?.textContent).toContain("Review unavailable");
    release({ ...GRANT_REVIEW, requirements: GRANT_REVIEW.requirements.map(item => ({ ...item, grantStatus: "active" })) });
    await new Promise(resolve => window.setTimeout(resolve, 0));
    expect(origin.closest("tr")?.textContent).toContain("Review unavailable");
    expect(grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });
  test("replacing router navigation closes its destination and cannot transfer its result", async () => {
    const { setRequest, routing } = fixture(); await openDestination();
    const replacement = { ...PROFILE, profileId: "replacement", displayName: "Replacement router" };
    routing.inspectProfile.mockResolvedValue(replacement); routing.review.mockResolvedValue({ ...REVIEW, profile: replacement });
    setRequest({ id: "replacement", target: { profileId: replacement.profileId, expectedRevision: replacement.revision } });
    await vi.waitFor(() => expect(document.body.textContent).toContain("Replacement router"));
    expect(document.body.querySelector('[aria-label="Basic Inference permissions"]')).toBeNull();
    const row = button("Review permissions for Writing").closest("tr")!;
    expect(row.textContent).toContain("Not reviewed");
    expect(row.textContent).not.toContain("Allowed at last review");
  });
});

const basicSetup = (mode: SetupProfileRequest["mode"]): SetupProfileRequest => ({ id: "setup", family: "agent.run.composition_preset.model_only.v1", profileId: BASIC.presetId, expectedRevision: BASIC.revision, mode });
describe("Finish update saved profile navigation", () => {
  test("setup reviews the missing text permission even when access with files is already allowed", async () => {
    const { view, granted, onSetupClose } = fixture(basicSetup("permissions"), GRANT_PROFILE, { ...BASIC, supportsImageInput: true });
    granted.add("agent.run.single_move.conversation_history.contextual.v1");
    await vi.waitFor(() => expect(button("Allow model and conversation access").disabled).toBe(false));
    expect(document.body.textContent).toContain("Conversation input: Text");
    expect(document.body.querySelector('[aria-label="Conversation input"]')).toBeNull();
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    button("Allow model and conversation access").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Model and conversation access is allowed for Text."));
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ selection: expect.objectContaining({ executionProfile: "agent.run.single_move.conversation_history.model_only.v1" }) }));
    button("Back to setup").click();
    expect(onSetupClose).toHaveBeenCalledOnce();
    expect(granted.has("agent.run.single_move.conversation_history.model_only.v1")).toBe(true);
    expect(granted.has("agent.run.single_move.conversation_history.contextual.v1")).toBe(true);
  });
  test("opens exact Basic permissions and returns to setup without granting on open", async () => {
    const { view, onSetupClose } = fixture(basicSetup("permissions"));
    await vi.waitFor(() => expect(button("Allow model and conversation access").disabled).toBe(false));
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    button("Back to setup").click();
    expect(onSetupClose).toHaveBeenCalledOnce();
    expect(document.body.querySelector('[aria-label="Basic destination access"]')).toBeNull();
  });
  test.each(["basic", "agent"] as const)("opens %s editor, and cancel returns to setup", async family => {
    const request = family === "basic" ? basicSetup("edit") : { id: "agent-edit", family: GRANT_PROFILE.family, profileId: GRANT_PROFILE.presetId, expectedRevision: GRANT_PROFILE.revision, mode: "edit" as const };
    const { onSetupClose, grants, view } = fixture(request);
    await vi.waitFor(() => expect(document.body.textContent).toContain("Edit run profile"));
    button("Cancel profile changes").click(); button("Close setup").click();
    expect(onSetupClose).toHaveBeenCalledOnce();
    expect(grants.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });
  test("changed-tool setup starts on the tool picker and cancel returns to setup", async () => {
    const profile = fixtureProfile({ ...COMPACTION_SELECTION, functionToolBindings: [{ ...TOOL_OPTIONS[0]!, ordinal: 1 }] });
    const current = fixture({ id: "changed-tools", family: profile.family, profileId: profile.presetId,
      expectedRevision: profile.revision, mode: "edit", initialStep: "tools" }, profile);
    await vi.waitFor(() => expect(document.querySelector(".profile-wizard__intro h3")?.textContent).toBe("Tools & connections"));
    button("Cancel profile changes").click(); button("Close setup").click();
    expect(current.onSetupClose).toHaveBeenCalledOnce();
    expect(current.toolProfiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
  });
  test("setup repair save continues to exact saved permissions before returning to setup", async () => {
    const profile = fixtureProfile({ ...COMPACTION_SELECTION, functionToolBindings: [{ ...TOOL_OPTIONS[0]!, ordinal: 1 }] });
    const saved = { ...profile, revision: `rev_${"f".repeat(32)}` };
    const current = fixture({ id: "agent-save", family: profile.family, profileId: profile.presetId, expectedRevision: profile.revision, mode: "edit" }, profile);
    current.toolProfiles.replaceFunctionToolProfile.mockResolvedValue({ preset: saved, changed: true });
    current.grants.inspectFunctionToolGrants.mockResolvedValue(savedToolReview(saved));
    for (let step = 0; step < 5; step += 1) {
      await vi.waitFor(() => expect(button("Next").disabled).toBe(false)); button("Next").click();
    }
    button("Save and review permissions").click();
    await vi.waitFor(() => expect(button("Allow 6 permissions").disabled).toBe(false));
    expect(current.onSetupClose).not.toHaveBeenCalled();
    expect(current.grants.inspectFunctionToolGrants).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ presetId: saved.presetId, expectedRevision: saved.revision }));
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    current.toolProfiles.inspectFunctionToolProfile.mockResolvedValue(saved);
    current.setSetupRequest({ id: "reopened-after-save", family: saved.family, profileId: saved.presetId, expectedRevision: saved.revision, mode: "permissions" });
    await vi.waitFor(() => expect(button("Review current permissions").disabled).toBe(false));
    expect(current.grants.inspectFunctionToolGrants).toHaveBeenCalledOnce();
    expect(document.body.textContent).not.toContain("Profile changes saved.");
    button("Back to setup").click(); expect(current.onSetupClose).toHaveBeenCalledOnce();
    expect(current.toolProfiles.replaceFunctionToolProfile).toHaveBeenCalledOnce();
  });
  test("opens Agent permissions without performing discovery or approval", async () => {
    const { grants, onSetupClose } = fixture({ id: "agent", family: GRANT_PROFILE.family, profileId: GRANT_PROFILE.presetId, expectedRevision: GRANT_PROFILE.revision, mode: "permissions" });
    await vi.waitFor(() => expect(button("Review current permissions").disabled).toBe(false));
    expect(grants.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    button("Back to setup").click();
    expect(onSetupClose).toHaveBeenCalledOnce();
  });
  test.each(["authorization_required", "oauth_recovery_required"] as const)("an Agent %s detour keeps the setup workflow pending", async (reason) => {
    const target = { sourceId: GRANT_PROFILE.functionToolBindings[0]!.sourceId, connectionId: "conn_" + "a".repeat(32) };
    const profile = { ...GRANT_PROFILE, functionToolBindings: GRANT_PROFILE.functionToolBindings.map(tool => ({ ...tool, connectionId: target.connectionId })) };
    const { grants, onSetupClose, onOpenConnectionTools, toolProfiles } = fixture({ id: "agent-connection", family: profile.family, profileId: profile.presetId, expectedRevision: profile.revision, mode: "permissions" }, profile);
    await vi.waitFor(() => expect(button("Review current permissions").disabled).toBe(false));
    grants.refreshFunctionToolCatalogs.mockRejectedValueOnce(new FunctionToolCatalogReadinessError(reason, undefined, target));
    button("Review current permissions").click();
    await vi.waitFor(() => expect(button("Open connection setup").disabled).toBe(false));
    if (reason === "oauth_recovery_required") expect(document.body.textContent).toContain("Check sign-in result");
    button("Open connection setup").click();
    await vi.waitFor(() => expect(onOpenConnectionTools).toHaveBeenCalledExactlyOnceWith(target));
    expect(toolProfiles.inspectFunctionToolProfile).toHaveBeenCalledTimes(2);
    expect(onSetupClose).not.toHaveBeenCalled();
    expect(grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });
  test("rejects a stale saved revision and retains a return action", async () => {
    const { view, onSetupClose } = fixture({ ...basicSetup("permissions"), expectedRevision: "old" });
    await vi.waitFor(() => expect(document.body.textContent).toContain("This profile changed"));
    expect(view.inspectModelOnlyRunAuthority).not.toHaveBeenCalled();
    button("Back to setup").click();
    expect(onSetupClose).toHaveBeenCalledOnce();
  });
  test("ignores an old profile read after the selected setup item changes", async () => {
    const { setSetupRequest, toolProfiles, view } = fixture({ ...basicSetup("permissions"), expectedRevision: "old" });
    await vi.waitFor(() => expect(document.body.textContent).toContain("This profile changed"));
    let release!: (profile: typeof GRANT_PROFILE) => void;
    vi.mocked(toolProfiles.inspectFunctionToolProfile).mockImplementation(() => new Promise(resolve => { release = resolve; }));
    setSetupRequest({ id: "agent", family: GRANT_PROFILE.family, profileId: GRANT_PROFILE.presetId, expectedRevision: GRANT_PROFILE.revision, mode: "permissions" });
    await vi.waitFor(() => expect(toolProfiles.inspectFunctionToolProfile).toHaveBeenCalledOnce());
    const signal = vi.mocked(toolProfiles.inspectFunctionToolProfile).mock.calls[0]![0].signal;
    setSetupRequest({ ...basicSetup("permissions"), id: "basic-now" });
    expect(signal?.aborted).toBe(true);
    await vi.waitFor(() => expect(view.inspectModelOnlyRunAuthority).toHaveBeenCalledOnce());
    release(GRANT_PROFILE);
    await new Promise(resolve => window.setTimeout(resolve, 0));
    expect(document.body.textContent).toContain("Allow model and conversation access");
    expect(document.body.textContent).not.toContain("Review current permissions");
  });
  test("reviews the exact saved Router revision before returning to setup", async () => {
    const { routing, onSetupClose } = fixture({ id: "router-edit", family: PROFILE.family, profileId: PROFILE.profileId, expectedRevision: PROFILE.revision, mode: "edit" });
    const saved = { ...PROFILE, revision: "r2" };
    routing.review.mockResolvedValue({ ...REVIEW, profile: saved });
    await vi.waitFor(() => expect(document.body.textContent).toContain("Edit routing profile"));
    await vi.waitFor(() => expect(document.body.textContent).toContain("Classifier:"));
    button("Next").click(); button("Next").click(); button("Save and review access").click();
    await vi.waitFor(() => expect(button("Done").disabled).toBe(false));
    expect(onSetupClose).not.toHaveBeenCalled();
    expect(routing.replaceProfile).toHaveBeenCalledWith(expect.objectContaining({ profileId: PROFILE.profileId, expectedRevision: PROFILE.revision }));
    expect(routing.review).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ profileId: saved.profileId, expectedRevision: saved.revision }));
    expect(routing.authorize).not.toHaveBeenCalled();
    button("Done").click();
    expect(onSetupClose).toHaveBeenCalledOnce();
    expect(routing.authorize).not.toHaveBeenCalled();
  });
  test("closing a pending Router inspection cannot reopen the child", async () => {
    const { routing, setSetupRequest, onSetupClose } = fixture({ ...basicSetup("permissions"), expectedRevision: "old" });
    await vi.waitFor(() => expect(document.body.textContent).toContain("This profile changed"));
    let release!: (profile: typeof PROFILE) => void;
    routing.inspectProfile.mockImplementation(() => new Promise(resolve => { release = resolve; }));
    setSetupRequest({ id: "router", family: PROFILE.family, profileId: PROFILE.profileId, expectedRevision: PROFILE.revision, mode: "permissions" });
    await vi.waitFor(() => expect(routing.inspectProfile).toHaveBeenCalledOnce());
    button("Close routing profile details").click();
    expect(onSetupClose).toHaveBeenCalledOnce();
    release(PROFILE); await new Promise(resolve => window.setTimeout(resolve, 0));
    expect(document.body.querySelector('[role="dialog"]')).toBeNull();
    expect(routing.review).not.toHaveBeenCalled();
  });
});
