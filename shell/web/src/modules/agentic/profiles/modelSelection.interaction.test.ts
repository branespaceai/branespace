import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import type { AgenticViewOperations } from "../../../contracts/agents/agentic";
import { completedSubmission } from "../interactionFixtures/sessions.test.fixture";
import { authority, MODEL_ID, SEQUENTIAL_AGENT_PROVIDER, AGENT_PLUGIN, MODEL_PROVIDER, MODEL_PLUGIN, AGENT_PROVIDER, defaultCatalog, sequentialPresetV5 } from "../interactionFixtures/profiles.test.fixture";
import { waitForElement, waitFor, queryButton, deferred } from "../interactionFixtures/browser.test.fixture";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic } = createWorkspaceFixture();


  test("uses the saved model even when the adapter advertises alternatives and exposes no model selector", async () => {
    const submitModelOnlyRun = vi.fn<AgenticViewOperations["submitModelOnlyRun"]>().mockResolvedValue(completedSubmission());
    const inspectModelOnlyRunAuthority = vi.fn(
      async ({ selection }: Parameters<AgenticViewOperations["inspectModelOnlyRunAuthority"]>[0]) =>
        authority("inspect", "active", selection.modelId, selection.executionProfile),
    );
    const { host, operations } = await renderAgentic({ submitModelOnlyRun, inspectModelOnlyRunAuthority });
    expect(host.querySelector(".agentic-field--model")).toBeNull();
    expect(host.querySelector(".agentic-profile-issue")).toBeNull();
    expect(operations.listModelOptions).toHaveBeenCalledOnce();
    expect(operations.listProviderAccountModels).toHaveBeenCalledOnce();
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Use this saved profile's model.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(() => submitModelOnlyRun.mock.calls.length === 1);
    expect(submitModelOnlyRun.mock.calls[0]?.[0].intent.modelId).toBe(MODEL_ID);
    expect(inspectModelOnlyRunAuthority).toHaveBeenLastCalledWith({
      selection: expect.objectContaining({
        agentProviderId: SEQUENTIAL_AGENT_PROVIDER,
        expectedAgentProviderPluginId: AGENT_PLUGIN,
        modelProviderId: MODEL_PROVIDER,
        expectedModelProviderPluginId: MODEL_PLUGIN,
        modelId: MODEL_ID,
        executionProfile: "agent.run.sequential.conversation_tools_trusted_host.v4",
        conversationAuthorityAgentProviderId: AGENT_PROVIDER,
      }), signal: expect.any(AbortSignal),
    });
    expect(defaultCatalog().presets[0]?.modelId).toBe(MODEL_ID);
  });

  test.each(["recommended", "adapter_supported", "account_available"] as const)("uses the available profile’s exact saved model marked %s in the account catalog without exposing alternatives", async (classification) => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue(completedSubmission());
    const listModelOptions = vi.fn<AgenticViewOperations["listModelOptions"]>();
    const listProviderAccountModels = vi.fn(async () => ({
      state: "ready" as const,
      reason: null,
      requestedProviderId: MODEL_PROVIDER,
      providerId: MODEL_PROVIDER,
      providerPluginId: MODEL_PLUGIN,
      capabilityName: "model.infer",
      providerClass: "cloud_api",
      dataEgressClass: "external_provider",
      connectionTypeId: "ai.branespace.provider.openai.connection.account",
      providerArtifactDigest: `sha256:${"d".repeat(64)}`,
      models: [
        {
          modelId: "gpt-5.6",
          classification,
          ownedBy: "openai",
          createdAt: 3,
        },
        {
          modelId: "gpt-4.1",
          classification: "adapter_supported" as const,
          ownedBy: "openai",
          createdAt: 2,
        },
        {
          modelId: "text-embedding-3-small",
          classification: "account_available" as const,
          ownedBy: "openai",
          createdAt: 1,
        },
      ],
    }));
    const { host, operations } = await renderAgentic({
      submitModelOnlyRun,
      listModelOptions,
      listProviderAccountModels,
      inspectModelOnlyRunAuthority: vi.fn(
        async ({ selection }) =>
          authority(
            "inspect",
            "active",
            selection.modelId,
            selection.executionProfile,
          ),
      ),
    });

    expect(host.querySelector(".agentic-field--model")).toBeNull();
    expect(host.querySelector(".agentic-profile-issue")).toBeNull();
    expect(listModelOptions).not.toHaveBeenCalled();
    expect(listProviderAccountModels).toHaveBeenCalledOnce();
    expect(operations.inspectModelOnlyRunAuthority).toHaveBeenCalledWith({
      selection: expect.objectContaining({ modelId: MODEL_ID }), signal: expect.any(AbortSignal),
    });

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Use the saved account-visible model.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();

    await waitFor(() => submitModelOnlyRun.mock.calls.length === 1);
    expect(submitModelOnlyRun.mock.calls[0]?.[0].intent.modelId).toBe(MODEL_ID);
    expect(defaultCatalog().presets[0]?.modelId).toBe("gpt-5.6");
  });

  test("preserves the draft and new profile's saved model when an older account catalog finishes late", async () => {
    type AccountCatalog = Awaited<ReturnType<AgenticViewOperations["listProviderAccountModels"]>>;
    const first = sequentialPresetV5();
    const second = sequentialPresetV5({ presetId: `preset_${"8".repeat(32)}`, revision: `rev_${"8".repeat(32)}`, modelId: "gpt-5.5" });
    const catalog = (modelIds: readonly string[]): AccountCatalog => ({
      state: "ready", reason: null, requestedProviderId: MODEL_PROVIDER, providerId: MODEL_PROVIDER,
      providerPluginId: MODEL_PLUGIN, capabilityName: "model.infer", providerClass: "cloud_api",
      dataEgressClass: "external_provider", connectionTypeId: "ai.branespace.provider.openai.connection.account",
      providerArtifactDigest: `sha256:${"d".repeat(64)}`,
      models: modelIds.map((modelId) => ({ modelId, classification: "recommended", ownedBy: "openai", createdAt: 1 })),
    });
    const older = deferred<AccountCatalog>();
    const listProviderAccountModels = vi.fn<AgenticViewOperations["listProviderAccountModels"]>()
      .mockResolvedValueOnce(catalog([first.modelId, second.modelId]))
      .mockReturnValueOnce(older.promise)
      .mockResolvedValueOnce(catalog([second.modelId]));
    let invalidate: ((preferredPresetId?: string) => void) | undefined;
    const { host, operations } = await renderAgentic({
      sequentialCatalog: { defaultPresetId: first.presetId, presets: [first, second] }, listProviderAccountModels,
      subscribeCoreConfigurationInvalidation: (listener) => { invalidate = listener; return { dispose: vi.fn() }; },
    });
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Keep this draft across the profile refresh.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    invalidate?.(first.presetId);
    await waitFor(() => listProviderAccountModels.mock.calls.length === 2);
    invalidate?.(second.presetId);
    await waitFor(() => listProviderAccountModels.mock.calls.length === 3 &&
      host.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden === true);
    older.resolve(catalog([]));
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.value).toBe(second.presetId);
    expect(host.querySelector(".agentic-field--model")).toBeNull();
    expect(host.querySelector(".agentic-profile-issue")).toBeNull();
    expect(goal.value).toBe("Keep this draft across the profile refresh.");
    expect(operations.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(2);
    expect(operations.inspectModelOnlyRunAuthority).toHaveBeenLastCalledWith({
      selection: expect.objectContaining({ modelId: second.modelId }), signal: expect.any(AbortSignal),
    });
    expect(queryButton(host, "Send")?.disabled).toBe(false);
    queryButton(host, "Send")?.click();
    await waitFor(() => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1);
    expect(operations.submitAgentSessionTurn).toHaveBeenCalledWith(expect.objectContaining({
      sequentialPresetId: second.presetId, modelId: second.modelId,
      goalTextBlocks: ["Keep this draft across the profile refresh."],
    }));
  });

  test("never submits a saved model absent from the authoritative account catalog", async () => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue(completedSubmission());
    const inspectModelOnlyRunAuthority = vi.fn(
      async ({ selection }: Parameters<AgenticViewOperations["inspectModelOnlyRunAuthority"]>[0]) =>
        authority(
          "inspect",
          "active",
          selection.modelId,
          selection.executionProfile,
        ),
    );
    const listProviderAccountModels = vi.fn(async () => ({
      state: "ready" as const,
      reason: null,
      requestedProviderId: MODEL_PROVIDER,
      providerId: MODEL_PROVIDER,
      providerPluginId: MODEL_PLUGIN,
      capabilityName: "model.infer",
      providerClass: "cloud_api",
      dataEgressClass: "external_provider",
      connectionTypeId: "ai.branespace.provider.openai.connection.account",
      providerArtifactDigest: `sha256:${"d".repeat(64)}`,
      models: [
        {
          modelId: "gpt-5.5",
          classification: "recommended" as const,
          ownedBy: "openai",
          createdAt: 3,
        },
      ],
    }));
    const { host } = await renderAgentic({
      submitModelOnlyRun,
      inspectModelOnlyRunAuthority,
      listProviderAccountModels,
    });

    expect(host.querySelector(".agentic-field--model")).toBeNull();
    const message = host.querySelector<HTMLElement>(".agentic-profile-issue")!;
    expect(message.textContent).toContain("Saved model unavailable");
    expect(message.querySelector("a")?.textContent).toBe("Settings → Profiles");
    queryButton(message, "Details")!.click();
    expect(message.textContent).toContain("missing from your provider’s model list");
    expect(listProviderAccountModels).toHaveBeenCalledOnce();
    expect(inspectModelOnlyRunAuthority).not.toHaveBeenCalled();
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Keep my draft until I repair the saved profile.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    queryButton(host, "Send")?.click();
    await Promise.resolve();
    expect(submitModelOnlyRun).not.toHaveBeenCalled();
    expect(goal.value).toBe("Keep my draft until I repair the saved profile.");
  });

  test("blocks the saved model for an empty account catalog without substituting", async () => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue(completedSubmission());
    const listProviderAccountModels = vi.fn(async () => ({
      state: "ready" as const,
      reason: null,
      requestedProviderId: MODEL_PROVIDER,
      providerId: MODEL_PROVIDER,
      providerPluginId: MODEL_PLUGIN,
      capabilityName: "model.infer",
      providerClass: "cloud_api",
      dataEgressClass: "external_provider",
      connectionTypeId: "ai.branespace.provider.openai.connection.account",
      providerArtifactDigest: `sha256:${"d".repeat(64)}`,
      models: [],
    }));
    const listModelOptions = vi.fn<AgenticViewOperations["listModelOptions"]>();
    const inspectModelOnlyRunAuthority = vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>();
    const { host } = await renderAgentic({
      submitModelOnlyRun,
      listProviderAccountModels, listModelOptions, inspectModelOnlyRunAuthority,
    });

    expect(host.querySelector(".agentic-field--model")).toBeNull();
    const message = host.querySelector<HTMLElement>(".agentic-profile-issue")!;
    expect(message.textContent).toContain("Saved model unavailable");
    expect(message.querySelector("a")?.textContent).toBe("Settings → Profiles");
    queryButton(message, "Details")!.click();
    expect(message.textContent).toContain("missing from your provider’s model list");
    expect(listProviderAccountModels).toHaveBeenCalledOnce();
    expect(listModelOptions).not.toHaveBeenCalled();
    expect(inspectModelOnlyRunAuthority).not.toHaveBeenCalled();
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "This must not run.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(submitModelOnlyRun).not.toHaveBeenCalled();
  });

  test.each(["unavailable", "indeterminate"] as const)("keeps Send blocked before account discovery when Core reports the exact profile %s", async (availability) => {
    const preset = sequentialPresetV5({ availability, availabilityReason: "The exact profile could not be confirmed." });
    const listProviderAccountModels = vi.fn<AgenticViewOperations["listProviderAccountModels"]>();
    const inspectModelOnlyRunAuthority = vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>();
    const submitModelOnlyRun = vi.fn<AgenticViewOperations["submitModelOnlyRun"]>();
    const { host } = await renderAgentic({
      sequentialCatalog: { defaultPresetId: preset.presetId, presets: [preset] },
      listProviderAccountModels, inspectModelOnlyRunAuthority, submitModelOnlyRun,
    });
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Keep this draft.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(listProviderAccountModels).not.toHaveBeenCalled();
    expect(inspectModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(submitModelOnlyRun).not.toHaveBeenCalled();
  });
});
