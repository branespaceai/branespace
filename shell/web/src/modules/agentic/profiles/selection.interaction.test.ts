import { afterEach, describe, expect, test, vi } from "vitest";
import type { AgenticViewOperations, ModelOnlyCompositionPreset, ModelOnlyRunAuthority } from "../../../contracts/agents/agentic";
import type { SequentialCompositionPresetV5 } from "../../../contracts/onboarding/onboarding";
import { RequestScope } from "../lifecycle/requests";
import { buildWorkspace } from "../workspace/view";
import { ProfileSelectionController } from "./selection";
import { COMPOSER_PROFILE_STORAGE_KEY } from "./preference";
import { UNIFIED_FUNCTION_TOOLS } from "../../../contracts/functionTools/functionTools";
import { authority as grantedAuthority } from "../interactionFixtures/profiles.test.fixture";

const disposers: (() => void)[] = [];
afterEach(() => {
  for (const dispose of disposers.splice(0).reverse()) dispose();
  document.body.replaceChildren();
  vi.restoreAllMocks();
  vi.useRealTimers();
  window.localStorage.removeItem(COMPOSER_PROFILE_STORAGE_KEY);
});

describe("Profile selection owner", () => {
  test("links app conversations to the exact input settings until a compatible profile is available", async () => {
    const { functionToolOperations, CONVERSATION_TOOL_PROFILE } = await import("../../../../test-support/functionToolConversation");
    const tools = functionToolOperations();
    const setup = fixture({ functionTools: tools }, new AbortController().signal);
    setup.elements.goal.value = "Keep this draft";
    setup.controller.startRequestedRefresh();
    await settle(() => !setup.controller.loading);
    const notice = setup.elements.profileLoadNotice.element;
    expect(notice.hidden).toBe(false);
    expect(notice.textContent).toContain("Unified tools, text and files");
    expect(notice.textContent).toContain("Browse tools → Conversation inputs");
    expect(notice.textContent).toContain("Agent & model → Input support");
    const link = notice.querySelector<HTMLAnchorElement>('a[href="?settings=profiles"]')!;
    link.click();
    expect(setup.openProfiles).toHaveBeenCalledExactlyOnceWith(link);
    tools.listFunctionToolProfiles.mockRejectedValueOnce(new Error("Catalog unavailable"));
    await setup.controller.retryProfiles();
    expect(notice.textContent).toContain("Retry");
    expect(notice.textContent).not.toContain("Unified tools, text and files");
    tools.listFunctionToolProfiles.mockResolvedValue({
      presets: [{ ...CONVERSATION_TOOL_PROFILE, executionProfile: UNIFIED_FUNCTION_TOOLS, functionToolBindings: [] }],
      limit: 50, returnedCount: 1, nextAfterPresetId: null,
    });
    await setup.controller.retryProfiles();
    expect(notice.hidden).toBe(true);
    expect(setup.elements.goal.value).toBe("Keep this draft");
    expect(setup.controller.selectedProfile).toBeUndefined();
    expect(tools.inspectFunctionToolGrants).not.toHaveBeenCalled();
    expect(tools.submit).not.toHaveBeenCalled();
  });

  test("offers compatible profiles in an app chat without changing the ordinary composer preference", async () => {
    const { functionToolOperations, CONVERSATION_TOOL_PROFILE } = await import("../../../../test-support/functionToolConversation");
    const tools = functionToolOperations();
    const compatible = { ...CONVERSATION_TOOL_PROFILE, presetId: "studio-agent", executionProfile: UNIFIED_FUNCTION_TOOLS } as const;
    tools.listFunctionToolProfiles.mockResolvedValue({ presets: [compatible], limit: 50, returnedCount: 1, nextAfterPresetId: null });
    window.localStorage.setItem(COMPOSER_PROFILE_STORAGE_KEY, "first");
    const doc = new AbortController();
    const setup = fixture({ functionTools: tools }, doc.signal);
    setup.controller.startRequestedRefresh();
    await settle(() => !setup.controller.loading);
    expect(setup.elements.profile.trigger.textContent).toContain("Choose a compatible profile");
    expect(setup.controller.selectedProfile).toBeUndefined();
    expect(setup.operations.listSequentialCompositionPresets).not.toHaveBeenCalled();
    expect(setup.operations.listModelOnlyCompositionPresets).not.toHaveBeenCalled();
    await setup.controller.chooseProfile("first");
    expect(setup.controller.selectedProfile).toBeUndefined();
    await setup.controller.chooseProfile("studio-agent");
    expect(setup.controller.selectedProfile?.preset.presetId).toBe("studio-agent");
    expect(window.localStorage.getItem(COMPOSER_PROFILE_STORAGE_KEY)).toBe("first");
  });

  test("a document keeps only its chosen profile revision when settings change", async () => {
    const { functionToolOperations, CONVERSATION_TOOL_PROFILE } = await import("../../../../test-support/functionToolConversation");
    const tools = functionToolOperations();
    const first = { ...CONVERSATION_TOOL_PROFILE, presetId: "studio", executionProfile: UNIFIED_FUNCTION_TOOLS } as const;
    const second = { ...first, presetId: "other", modelId: "other-model" };
    const page = { presets: [first, second], limit: 50, returnedCount: 2, nextAfterPresetId: null };
    tools.listFunctionToolProfiles.mockResolvedValue(page);
    window.localStorage.setItem(COMPOSER_PROFILE_STORAGE_KEY, second.presetId);
    const setup = fixture({ functionTools: tools }, new AbortController().signal);
    setup.controller.startRequestedRefresh();
    await settle(() => !setup.controller.loading);
    expect(setup.controller.selectedProfile).toBeUndefined();
    await setup.controller.chooseProfile(first.presetId);
    setup.controller.requestRefresh(second.presetId);
    await settle(() => !setup.controller.loading);
    expect(setup.controller.selectedProfile?.preset.presetId).toBe(first.presetId);
    tools.listFunctionToolProfiles.mockResolvedValue({
      ...page, presets: [{ ...first, revision: "new", modelId: "new-model" }, second],
    });
    await setup.controller.retryProfiles();
    expect(setup.controller.selectedProfile).toBeUndefined();
    expect(setup.elements.profile.trigger.textContent).toContain("Choose a compatible profile");
    expect(window.localStorage.getItem(COMPOSER_PROFILE_STORAGE_KEY)).toBe(second.presetId);
  });
  test("allows a slow catalog to finish and releases its deadline before authority inspection", async () => {
    vi.useFakeTimers();
    const setup = fixture();
    const catalog = deferred<Awaited<ReturnType<AgenticViewOperations["listModelOnlyCompositionPresets"]>>>();
    let catalogSignal: AbortSignal | undefined;
    setup.operations.listModelOnlyCompositionPresets.mockImplementation(({ signal } = {}) => {
      catalogSignal = signal;
      return catalog.promise;
    });
    setup.controller.startRequestedRefresh();
    await vi.advanceTimersByTimeAsync(13_000);
    expect(catalogSignal?.aborted).toBe(false);
    expect(setup.controller.loading).toBe(true);
    expect(setup.elements.profileLoadNotice.element.hidden).toBe(true);
    const inspected = deferred<ModelOnlyRunAuthority>();
    setup.operations.inspectModelOnlyRunAuthority.mockReturnValue(inspected.promise);
    catalog.resolve({ defaultPresetId: "authority-first", presets: [companion("first")] });
    await settle(() => setup.operations.inspectModelOnlyRunAuthority.mock.calls.length === 1);
    await vi.advanceTimersByTimeAsync(7_001);
    expect(catalogSignal?.aborted).toBe(false);
    expect(setup.operations.inspectModelOnlyRunAuthority.mock.calls[0]![0].signal?.aborted).toBe(false);
    inspected.resolve(grantedAuthority("inspect", "active", "model-first", "agent.run.sequential.conversation_tools_trusted_host.v4"));
    await settle(() => !setup.controller.loading);
    expect(setup.controller.currentAuthorityIsActive()).toBe(true);
  });

  test("gives a required companion catalog its own deadline after slow sequential discovery", async () => {
    vi.useFakeTimers();
    const setup = fixture();
    const sequentialRead = deferred<Awaited<ReturnType<NonNullable<AgenticViewOperations["listSequentialCompositionPresets"]>>>>();
    setup.operations.listSequentialCompositionPresets.mockReturnValue(sequentialRead.promise);
    setup.operations.listModelOnlyCompositionPresets.mockImplementationOnce(({ signal } = {}) =>
      new Promise((resolve, reject) => {
        window.setTimeout(() => resolve({ defaultPresetId: "authority-first", presets: [companion("first")] }), 13_000);
        signal?.addEventListener("abort", () => reject(signal.reason), { once: true });
      }));
    setup.controller.startRequestedRefresh();
    await vi.advanceTimersByTimeAsync(8_688);
    expect(setup.operations.listModelOnlyCompositionPresets).not.toHaveBeenCalled();
    sequentialRead.resolve({ defaultPresetId: "first", presets: [sequential("first")] });
    await vi.advanceTimersByTimeAsync(11_312);
    expect(setup.controller.selectedProfile).toBeUndefined();
    expect(setup.operations.inspectModelOnlyRunAuthority).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1_688);
    expect(setup.elements.profile.trigger.value).toBe("first");
    expect(setup.elements.profileLoadNotice.element.hidden).toBe(true);
    expect(setup.operations.inspectModelOnlyRunAuthority).toHaveBeenCalledOnce();
    expect(setup.operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });

  test.each(["replace", "dispose"])("a stale discovery cannot start a companion read after %s", async (action) => {
    const stale = deferred<Awaited<ReturnType<NonNullable<AgenticViewOperations["listSequentialCompositionPresets"]>>>>();
    const setup = fixture();
    setup.operations.listSequentialCompositionPresets.mockReturnValueOnce(stale.promise);
    setup.controller.startRequestedRefresh();
    if (action === "replace") {
      setup.controller.requestRefresh("second");
      await settle(() => setup.controller.selectedProfile?.preset.presetId === "second");
    } else {
      setup.controller.dispose();
    }
    const before = setup.operations.listModelOnlyCompositionPresets.mock.calls.length;
    stale.resolve({ defaultPresetId: "first", presets: [sequential("first")] });
    await new Promise(resolve => window.setTimeout(resolve, 0));
    expect(setup.operations.listModelOnlyCompositionPresets).toHaveBeenCalledTimes(before);
    expect(setup.controller.selectedProfile?.preset.presetId).toBe(action === "replace" ? "second" : undefined);
  });

  test("shares one companion read and keeps the configured Basic default when its source finishes last", async () => {
    const confirmedId = deferred<string | null>();
    const setup = fixture({ readChatOnlyPresetId: () => confirmedId.promise });
    const basic = { ...companion("first"), compactionProviderId: "compactor", compactionProviderPluginId: "compactor-plugin" };
    setup.operations.listModelOnlyCompositionPresets.mockResolvedValue({ defaultPresetId: basic.presetId, presets: [basic] });
    setup.controller.startRequestedRefresh();
    await settle(() => setup.operations.listModelOnlyCompositionPresets.mock.calls.length === 1);
    expect(setup.controller.selectedProfile).toBeUndefined();
    confirmedId.resolve(basic.presetId);
    await settle(() => !setup.controller.loading);
    expect(setup.elements.profile.trigger.value).toBe(basic.presetId);
    expect(setup.operations.listModelOnlyCompositionPresets).toHaveBeenCalledOnce();
    expect(setup.operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });

  test("keeps a verified Standard default selectable if a different catalog source times out", async () => {
    vi.useFakeTimers();
    const setup = fixture({ readChatOnlyPresetId: ({ signal } = {}) => new Promise((_, reject) =>
      signal?.addEventListener("abort", () => reject(signal.reason), { once: true })) });
    setup.operations.inspectModelOnlyRunAuthority.mockResolvedValue(grantedAuthority("inspect", "active", "model-first", "agent.run.sequential.conversation_tools_trusted_host.v4"));
    setup.controller.startRequestedRefresh();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(setup.elements.profile.trigger.value).toBe("first");
    expect(setup.controller.currentAuthorityIsActive()).toBe(true);
    expect(setup.elements.profileLoadNotice.element.textContent).toContain("Some run profiles could not be loaded");
    expect(setup.operations.inspectModelOnlyRunAuthority).toHaveBeenCalledOnce();
    expect(setup.operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });

  test("still bounds a stalled catalog, then clears its warning before the retry's authorization finishes", async () => {
    vi.useFakeTimers();
    const setup = fixture();
    setup.operations.listModelOnlyCompositionPresets.mockImplementationOnce(({ signal } = {}) =>
      new Promise((_, reject) => signal?.addEventListener("abort", () => reject(signal.reason), { once: true })));
    setup.controller.startRequestedRefresh();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(setup.controller.loading).toBe(false);
    expect(setup.elements.profileLoadNotice.element.hidden).toBe(false);
    expect(setup.elements.profileLoadNotice.element.textContent).toContain("Run profiles unavailable");
    expect(setup.controller.currentAuthorityIsActive()).toBe(false);
    const inspected = deferred<ModelOnlyRunAuthority>();
    setup.operations.inspectModelOnlyRunAuthority.mockReturnValue(inspected.promise);
    const retry = setup.controller.retryProfiles();
    await settle(() => setup.operations.inspectModelOnlyRunAuthority.mock.calls.length === 1);
    expect(setup.elements.profileLoadNotice.element.hidden).toBe(true);
    expect(setup.elements.profileLoading.textContent).toContain("authorization");
    expect(setup.controller.loading).toBe(true);
    expect(setup.controller.currentAuthorityIsActive()).toBe(false);
    inspected.resolve(grantedAuthority("inspect", "active", "model-first", "agent.run.sequential.conversation_tools_trusted_host.v4"));
    await retry;
    expect(setup.controller.currentAuthorityIsActive()).toBe(true);
    expect(setup.operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });

  test("remembers deliberate choices across new views without replacing a warm view or saving automatic defaults", async () => {
    const first = fixture();
    first.controller.startRequestedRefresh();
    await settle(() => !first.controller.loading);
    expect(localStorage.getItem(COMPOSER_PROFILE_STORAGE_KEY)).toBeNull();
    const second = fixture();
    second.controller.startRequestedRefresh();
    await settle(() => !second.controller.loading);
    await second.controller.chooseProfile("second");
    expect(localStorage.getItem(COMPOSER_PROFILE_STORAGE_KEY)).toBe("second");
    first.controller.requestRefresh();
    await settle(() => !first.controller.loading);
    expect(first.controller.selectedProfile?.preset.presetId).toBe("first");

    second.controller.dispose();
    const reopened = fixture();
    reopened.operations.listSequentialCompositionPresets.mockResolvedValue({
      defaultPresetId: "first", presets: [sequential("first"), { ...sequential("second"), revision: "new-revision" }],
    });
    reopened.controller.startRequestedRefresh();
    await settle(() => !reopened.controller.loading);
    expect(reopened.elements.profile.trigger.value).toBe("second");
    expect(reopened.controller.selectedProfile?.preset.revision).toBe("new-revision");
    expect(reopened.operations.inspectModelOnlyRunAuthority).toHaveBeenCalledOnce();
    expect(reopened.operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();

    reopened.controller.requestRefresh("first");
    await settle(() => !reopened.controller.loading);
    expect(reopened.controller.selectedProfile?.preset.presetId).toBe("first");
    expect(localStorage.getItem(COMPOSER_PROFILE_STORAGE_KEY)).toBe("second");
  });

  test("a missing remembered profile uses the current default only after a successful catalog read", async () => {
    localStorage.setItem(COMPOSER_PROFILE_STORAGE_KEY, "removed");
    const setup = fixture();
    setup.operations.listSequentialCompositionPresets.mockRejectedValueOnce(new Error("offline"));
    setup.controller.startRequestedRefresh();
    await settle(() => !setup.controller.loading);
    expect(setup.controller.selectedProfile).toBeUndefined();
    expect(localStorage.getItem(COMPOSER_PROFILE_STORAGE_KEY)).toBe("removed");
    await setup.controller.retryProfiles();
    expect(setup.controller.selectedProfile?.preset.presetId).toBe("first");
    expect(localStorage.getItem(COMPOSER_PROFILE_STORAGE_KEY)).toBe("removed");
  });

  test("retains an unavailable remembered profile for review instead of substituting another model", async () => {
    localStorage.setItem(COMPOSER_PROFILE_STORAGE_KEY, "second");
    const setup = fixture();
    setup.operations.listSequentialCompositionPresets.mockResolvedValue({
      defaultPresetId: "first", presets: [sequential("first"), {
        ...sequential("second"), availability: "unavailable", availabilityReason: "Review this profile.",
      }],
    });
    setup.controller.startRequestedRefresh();
    await settle(() => !setup.controller.loading);
    expect(setup.elements.profile.trigger.value).toBe("second");
    expect(setup.controller.currentAuthorityIsActive()).toBe(false);
    expect(setup.operations.listProviderAccountModels).not.toHaveBeenCalled();
    expect(setup.operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });

  test.each(["", " second ", "x".repeat(513)])("ignores malformed stored preference %s", async value => {
    localStorage.setItem(COMPOSER_PROFILE_STORAGE_KEY, value);
    const setup = fixture();
    setup.controller.startRequestedRefresh();
    await settle(() => !setup.controller.loading);
    expect(setup.elements.profile.trigger.value).toBe("first");
  });

  test("blocked browser storage does not prevent loading or choosing a profile", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new DOMException("Blocked", "SecurityError"); });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("Full", "QuotaExceededError"); });
    const setup = fixture();
    setup.controller.startRequestedRefresh();
    await settle(() => !setup.controller.loading);
    await setup.controller.chooseProfile("second");
    expect(setup.elements.profile.trigger.value).toBe("second");
    expect(setup.controller.loading).toBe(false);
  });

  test("unknown selections and disposed views cannot overwrite the remembered choice", async () => {
    const setup = fixture();
    setup.controller.startRequestedRefresh();
    await settle(() => !setup.controller.loading);
    await setup.controller.chooseProfile("second");
    await setup.controller.chooseProfile("foreign-profile");
    expect(setup.elements.profile.trigger.value).toBe("second");
    setup.controller.dispose();
    await setup.controller.chooseProfile("first");
    expect(localStorage.getItem(COMPOSER_PROFILE_STORAGE_KEY)).toBe("second");
  });

  test("keeps loaded profile and model observations when returning to a warm view", async () => {
    const setup = fixture();
    setup.controller.startRequestedRefresh();
    await settle(() => !setup.controller.loading);
    await setup.controller.selectProfile("second");
    const selectedProfile = setup.controller.selectedProfile;
    const profileReads = setup.operations.listSequentialCompositionPresets.mock.calls.length;
    const modelReads = setup.operations.listProviderAccountModels.mock.calls.length;
    const authorityReads = setup.operations.inspectModelOnlyRunAuthority.mock.calls.length;

    setup.state.active = false;
    setup.state.active = true;
    setup.controller.startRequestedRefresh();
    await Promise.resolve();

    expect(setup.controller.loading).toBe(false);
    expect(setup.elements.profileLoading.hidden).toBe(true);
    expect(setup.controller.selectedProfile).toBe(selectedProfile);
    expect(setup.controller.selectedModelId).toBe("model-second");
    expect(setup.operations.listSequentialCompositionPresets).toHaveBeenCalledTimes(profileReads);
    expect(setup.operations.listProviderAccountModels).toHaveBeenCalledTimes(modelReads);
    expect(setup.operations.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(authorityReads);
  });

  test("coalesces inactive configuration invalidations and refreshes exact authority on return", async () => {
    const setup = fixture();
    setup.controller.startRequestedRefresh();
    await settle(() => !setup.controller.loading);
    const revoked = { ...authority("model-first"), state: "revoked" as const, conjunctionActive: false };
    setup.operations.inspectModelOnlyRunAuthority.mockResolvedValue(revoked);

    setup.state.active = false;
    setup.controller.requestRefresh();
    setup.controller.requestRefresh();
    expect(setup.operations.listSequentialCompositionPresets).toHaveBeenCalledTimes(1);
    setup.state.active = true;
    setup.controller.startRequestedRefresh();
    await settle(() => !setup.controller.loading);

    expect(setup.operations.listSequentialCompositionPresets).toHaveBeenCalledTimes(2);
    expect(setup.operations.listProviderAccountModels).toHaveBeenCalledTimes(2);
    expect(setup.operations.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(2);
    expect(setup.controller.authority).toBe(revoked);
    expect(setup.controller.currentAuthorityIsActive()).toBe(false);
  });

  test("a pending first profile load survives switching away and back without a duplicate read", async () => {
    const reply = deferred<Awaited<ReturnType<AgenticViewOperations["listModelOnlyCompositionPresets"]>>>();
    const setup = fixture();
    setup.operations.listModelOnlyCompositionPresets.mockReturnValue(reply.promise);
    setup.controller.startRequestedRefresh();
    setup.state.active = false;
    setup.state.active = true;
    setup.controller.startRequestedRefresh();
    await settle(() => setup.operations.listModelOnlyCompositionPresets.mock.calls.length > 0);
    expect(setup.operations.listModelOnlyCompositionPresets).toHaveBeenCalledTimes(1);
    reply.resolve({ defaultPresetId: "authority-first", presets: [companion("first")] });
    await settle(() => !setup.controller.loading);
    expect(setup.controller.selectedProfile?.preset.presetId).toBe("first");
    expect(setup.operations.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(1);
  });

  test("queues a preferred profile while inactive and resolves its exact companion on activation", async () => {
    const setup = fixture();
    setup.state.active = false;
    setup.controller.requestRefresh("second");
    expect(setup.operations.listSequentialCompositionPresets).not.toHaveBeenCalled();
    setup.state.active = true;
    setup.controller.startRequestedRefresh();
    await settle(() => !setup.controller.loading);
    expect(setup.controller.selectedProfile?.preset.presetId).toBe("second");
    expect(setup.controller.selectedProfile?.companion?.presetId).toBe("authority-second");
    expect(setup.operations.inspectModelOnlyRunAuthority).toHaveBeenCalledExactlyOnceWith({
      selection: expect.objectContaining({ agentProviderId: "sequential-agent", conversationAuthorityAgentProviderId: "agent", modelProviderId: "provider-second", modelId: "model-second" }),
      signal: expect.any(AbortSignal),
    });
    expect(setup.onLoaded).toHaveBeenCalledOnce();
  });

  test.each(["grant", "reconciliation"])("a peer change supersedes a pending %s result", async stage => {
    const setup = fixture();
    setup.controller.startRequestedRefresh();
    await settle(() => !setup.controller.loading);
    const old = deferred<ModelOnlyRunAuthority>();
    if (stage === "grant") {
      setup.operations.grantModelOnlyRunAuthority.mockReturnValueOnce(old.promise);
    } else {
      setup.operations.grantModelOnlyRunAuthority.mockRejectedValueOnce(new Error("Lost response"));
      setup.operations.inspectModelOnlyRunAuthority.mockReturnValueOnce(old.promise);
    }
    const pending = setup.controller.changeAuthority("grant");
    if (stage === "reconciliation") await settle(() => setup.operations.inspectModelOnlyRunAuthority.mock.calls.length === 2);
    setup.state.active = false;
    setup.controller.requestAuthorityRefresh();
    setup.controller.requestAuthorityRefresh();
    old.resolve(authority("model-first"));
    await pending;
    expect(setup.controller.authority).toBeUndefined();
    expect(setup.elements.runDetailsSummary.textContent).toBe("Authorization pending");
    const latest = { ...authority("model-first"), state: "revoked" as const, conjunctionActive: false };
    setup.operations.inspectModelOnlyRunAuthority.mockResolvedValue(latest);
    setup.state.active = true;
    setup.controller.startRequestedRefresh();
    await settle(() => !setup.controller.loading);
    expect(setup.controller.authority).toBe(latest);
    expect(setup.operations.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(stage === "grant" ? 2 : 3);
    expect(setup.operations.grantModelOnlyRunAuthority).toHaveBeenCalledOnce();
  });

  test("a late exact-authority reply cannot replace the newly selected profile's authority", async () => {
    const oldReply = deferred<ModelOnlyRunAuthority>();
    const setup = fixture();
    setup.operations.inspectModelOnlyRunAuthority.mockImplementation(async ({ selection }) =>
      selection.modelId === "model-first" ? oldReply.promise : authority("model-second"));
    setup.controller.startRequestedRefresh();
    await settle(() => setup.operations.inspectModelOnlyRunAuthority.mock.calls.length === 1);
    const selectSecond = setup.controller.selectProfile("second");
    await selectSecond;
    expect(setup.controller.authority?.modelId).toBe("model-second");
    oldReply.resolve(authority("model-first"));
    await settle(() => !setup.controller.loading);
    expect(setup.controller.authority?.modelId).toBe("model-second");
    expect(setup.controller.selectedModelId).toBe("model-second");
    expect(setup.controller.selectedProfile?.preset.presetId).toBe("second");
  });

  test("disposal fences a pending catalog and leaves the mounted DOM untouched", async () => {
    const catalogReply = deferred<Awaited<ReturnType<AgenticViewOperations["listModelOnlyCompositionPresets"]>>>();
    const setup = fixture();
    setup.operations.listModelOnlyCompositionPresets.mockReturnValue(catalogReply.promise);
    setup.controller.startRequestedRefresh();
    setup.controller.dispose();
    const html = setup.elements.root.innerHTML;
    catalogReply.resolve({ defaultPresetId: "authority-first", presets: [companion("first")] });
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
    expect(setup.controller.selectedProfile).toBeUndefined();
    expect(setup.operations.listProviderAccountModels).not.toHaveBeenCalled();
    expect(setup.elements.root.innerHTML).toBe(html);
    expect(setup.onLoaded).not.toHaveBeenCalled();
  });

  test("tool readiness is owned and disposed with the selected profile", async () => {
    const { functionToolOperations, CONVERSATION_TOOL_PROFILE } = await import("../../../../test-support/functionToolConversation");
    const tools = functionToolOperations();
    const setup = fixture({ functionTools: tools });
    setup.operations.listSequentialCompositionPresets.mockResolvedValue({ defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] });
    setup.controller.startRequestedRefresh();
    await settle(() => !setup.controller.loading);
    expect(setup.controller.selectedProfile?.preset.presetId).toBe(CONVERSATION_TOOL_PROFILE.presetId);
    expect(setup.controller.toolProfiles).toBeDefined();
    expect(setup.controller.toolProfiles?.selection?.presetId).toBe(CONVERSATION_TOOL_PROFILE.presetId);
    setup.controller.dispose();
    expect(setup.controller.toolProfiles).toBeUndefined();
    expect(setup.elements.root.querySelector(".agentic-function-profile")).toBeNull();
  });
});

function fixture(overrides: Pick<AgenticViewOperations, "functionTools" | "readChatOnlyPresetId"> = {}, appDocument?: AbortSignal) {
  const operations = {
    listModelOnlyCompositionPresets: vi.fn<AgenticViewOperations["listModelOnlyCompositionPresets"]>(async () => ({
      defaultPresetId: "authority-first", presets: [companion("first"), companion("second")],
    })),
    listSequentialCompositionPresets: vi.fn<NonNullable<AgenticViewOperations["listSequentialCompositionPresets"]>>(async () => ({
      defaultPresetId: "first", presets: [sequential("first"), sequential("second")],
    })),
    listProviderAccountModels: vi.fn<AgenticViewOperations["listProviderAccountModels"]>(async (providerId) => ({ ...modelCatalog(providerId), models: [] })),
    listModelOptions: vi.fn<AgenticViewOperations["listModelOptions"]>(async (providerId) => ({ ...modelCatalog(providerId), options: [] })),
    inspectModelOnlyRunAuthority: vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>(async ({ selection }) => authority(selection.modelId)),
    grantModelOnlyRunAuthority: vi.fn<AgenticViewOperations["grantModelOnlyRunAuthority"]>(),
    revokeModelOnlyRunAuthority: vi.fn<AgenticViewOperations["revokeModelOnlyRunAuthority"]>(),
    ...overrides,
  };
  const scope = new RequestScope(new AbortController().signal);
  const state = { active: true };
  const onLoaded = vi.fn();
  const controller = new ProfileSelectionController({
    appDocument,
    operations,
    request: (deadline) => scope.request(deadline), isActive: () => state.active,
    isRunning: () => false, isUncertain: () => false, hasActiveTurn: () => false,
    attachmentCount: () => 0, abortControlsCheck: vi.fn(), onChange: vi.fn(), onLoaded,
    getRunControls: () => ({ computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null }),
  });
  const openProfiles = vi.fn();
  const elements = buildWorkspace("profile-owner", undefined, undefined, openProfiles);
  document.body.append(elements.root);
  controller.mount(elements);
  disposers.push(() => { controller.dispose(); elements.profile.dispose(); scope.abortAll(); });
  return { controller, operations, elements, onLoaded, state, openProfiles };
}

function companion(id: string): ModelOnlyCompositionPreset {
  return {
    presetId: `authority-${id}`, displayName: id,
    agentProviderId: "agent", agentProviderPluginId: "agent-plugin",
    modelProviderId: `provider-${id}`, modelProviderPluginId: "model-plugin",
    modelId: `model-${id}`, revision: `authority-revision-${id}`,
    availability: "available", availabilityReason: null
  };
}

function sequential(id: string): SequentialCompositionPresetV5 {
  return {
    ...companion(id), presetId: id, agentProviderId: "sequential-agent",
    family: "agent.run.composition_preset.sequential_trusted_host.v5",
    executionProfile: "agent.run.sequential.conversation_tools_trusted_host.v4",
    memoryMode: "disabled", memoryPluginId: null, memoryRecallProviderId: null,
    memoryObserveProviderId: null, memoryScopeId: null,
    computerSelectionId: `sha256:${"a".repeat(64)}`,
    imageGenerationProviderId: null, imageGenerationProviderPluginId: null, imageGenerationModelId: null,
    webSearchProviderId: null, webSearchProviderPluginId: null, webSearchModelId: null
  };
}

function authority(modelId: string): ModelOnlyRunAuthority {
  return {
    operation: "inspect", state: "active", reason: "active", agentProviderId: "agent",
    agentProviderPluginId: "agent-plugin", modelProviderId: "provider", modelProviderPluginId: "model-plugin",
    modelId, providerClass: "cloud_api", dataEgressClass: "external_provider", connectionTypeId: "connection",
    callerPluginId: "agent-plugin", capabilityName: "model.infer", riskClass: "high",
    executionProfile: "agent.run.sequential.conversation_tools_trusted_host.v4",
    bindingDigest: `sha256:${"1".repeat(64)}`, requiredGrants: [], conjunctionActive: true,
    alreadyGranted: false, reactivated: false, grantFound: false, alreadyRevoked: false
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((resolvePromise) => { resolve = resolvePromise; });
  return { promise, resolve };
}

async function settle(done: () => boolean): Promise<void> {
  for (let index = 0; index < 100 && !done(); index += 1) await Promise.resolve();
  expect(done()).toBe(true);
}

function modelCatalog(providerId: string) {
  return {
    state: "unavailable" as const, reason: null, requestedProviderId: providerId,
    providerId: null, providerPluginId: null, capabilityName: null, providerClass: null,
    dataEgressClass: null, connectionTypeId: null, providerArtifactDigest: null
  };
}
