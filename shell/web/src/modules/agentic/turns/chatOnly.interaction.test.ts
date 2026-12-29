import { describe, expect, test, vi } from "vitest";
import type { AgenticViewOperations, ModelOnlyRunAuthority } from "../../../contracts/agents/agentic";
import type { PendingInputOperations, PendingInputSnapshot } from "../../../contracts/agents/pendingInputs";
import { queryButton, selectComposerProfile, waitFor } from "../interactionFixtures/browser.test.fixture";
import { authority, defaultModelOptions, preset, sequentialPresetV5 } from "../interactionFixtures/profiles.test.fixture";
import { completedSessionTurn, completedSubmission, emptySession, sessionWithTurn } from "../interactionFixtures/sessions.test.fixture";
import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";

const basic = preset({ displayName: "Chat with local model", compactionProviderId: "example.compact", compactionProviderPluginId: "example.compaction" });
const catalog = { defaultPresetId: basic.presetId, presets: [basic] };
const emptyAgents = { defaultPresetId: null, presets: [] };
const scope = `sha256:${"5".repeat(64)}`;

function reviewed(operation: "inspect" | "grant", state: "missing" | "active"): ModelOnlyRunAuthority {
  const result = authority(operation, state);
  return { ...result, requiredGrants: [...result.requiredGrants,
    { kind: "context_compaction", state, authorityScopeSchemaId: "context.compact.authority_scope.v1", authorityScopeDigest: scope },
    { kind: "compaction_summary", state, authorityScopeSchemaId: "model.infer.authority_scope.v1", authorityScopeDigest: `sha256:${"6".repeat(64)}` },
  ] };
}

describe("Chat-only composer", () => {
  const { renderAgentic } = createWorkspaceFixture();

  test("keeping commands off lets a Full setup switch explicitly to the same model and authorize a Basic turn", async () => {
    const model = { modelId: "qwen3:0.6b", modelProviderId: "ai.branespace.provider.ollama.local",
      modelProviderPluginId: "ai.branespace.provider.ollama" };
    const runtime = { providerClass: "local_runtime", dataEgressClass: "local_process",
      connectionTypeId: "ai.branespace.provider.ollama.connection.runtime" };
    const agent = sequentialPresetV5({ ...model, displayName: "Agent — qwen3:0.6b" });
    const chat = { ...basic, ...model, displayName: "Ollama inference — qwen3:0.6b" };
    let active = false;
    const read = vi.fn<NonNullable<AgenticViewOperations["readComputerShellReview"]>>().mockResolvedValue("disabled");
    const inspect = vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>(async ({ selection }) => ({
      ...(selection.presetId === chat.presetId ? reviewed("inspect", active ? "active" : "missing")
        : authority("inspect", "active", selection.modelId, selection.executionProfile)), ...model, ...runtime,
    }));
    const grant = vi.fn<AgenticViewOperations["grantModelOnlyRunAuthority"]>(async () => {
      active = true; return { ...reviewed("grant", "active"), ...model, ...runtime };
    });
    const options = { catalog: { defaultPresetId: chat.presetId, presets: [chat] },
      sequentialCatalog: { defaultPresetId: agent.presetId, presets: [agent] },
      listModelOptions: async () => ({ ...defaultModelOptions(), ...runtime, requestedProviderId: model.modelProviderId,
        providerId: model.modelProviderId, providerPluginId: model.modelProviderPluginId,
        options: [{ modelId: model.modelId, availability: "available" as const }] }),
      readChatOnlyPresetId: async () => null, readComputerShellReview: read,
      inspectModelOnlyRunAuthority: inspect, grantModelOnlyRunAuthority: grant };
    const { host, operations } = await renderAgentic(options);
    const goal = host.querySelector("textarea")!;
    goal.value = "Keep this draft"; goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(host.textContent).toContain("PowerShell commands are off");
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(inspect.mock.calls[0]![0].selection.executionProfile).toContain("sequential");
    queryButton(host, "Chat without commands")!.click();
    await waitFor(() => inspect.mock.calls.length === 2 && queryButton(host, "Authorize this profile")?.disabled === false);
    expect(inspect.mock.calls[1]![0].selection).toMatchObject({ presetId: chat.presetId, expectedPresetRevision: chat.revision,
      executionProfile: "agent.run.single_move.conversation_history.model_only.v1", modelId: model.modelId,
      modelProviderId: model.modelProviderId, expectedModelProviderPluginId: model.modelProviderPluginId });
    expect(host.querySelector(".agentic-run-details")?.textContent).not.toMatch(/charg|cost|bill/i);
    expect(goal.value).toBe("Keep this draft");
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(grant).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    queryButton(host, "Authorize this profile")!.click();
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    expect(grant.mock.calls[0]![0].selection).toMatchObject({ presetId: chat.presetId, expectedCompactionScopeDigest: scope });
    queryButton(host, "Send")!.click();
    await waitFor(() => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1);
    expect(vi.mocked(operations.submitAgentSessionTurn!).mock.calls[0]![0]).toEqual({
      sessionId: expect.any(String), presetId: chat.presetId, presetRevision: chat.revision, modelId: model.modelId,
      goalTextBlocks: ["Keep this draft"], attachments: [], attachmentEgressConfirmed: false, signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.textContent?.includes("real model output"));
    const reopened = await renderAgentic(options);
    expect(reopened.host.querySelector(".agentic-profile-trigger")?.textContent).toContain(chat.displayName);
    expect(reopened.host.textContent).not.toContain("PowerShell commands are off");
    expect(read).toHaveBeenCalledOnce();
    expect(grant).toHaveBeenCalledOnce();
    selectComposerProfile(reopened.host, agent.presetId);
    await waitFor(() => !!queryButton(reopened.host, "Chat without commands"));
    expect(read).toHaveBeenLastCalledWith({ presetId: agent.presetId, presetRevision: agent.revision }, expect.any(AbortSignal));
    expect(reopened.operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("a failed refresh removes the previous Agent's command and chat actions", async () => {
    let refresh!: (id: string) => void;
    const read = vi.fn<NonNullable<AgenticViewOperations["readChatOnlyPresetId"]>>().mockResolvedValue(null);
    const { host, operations } = await renderAgentic({ catalog, readChatOnlyPresetId: read,
      readComputerShellReview: async () => "disabled", onReviewWindowsShell: vi.fn(),
      subscribeCoreConfigurationInvalidation(listener) { refresh = listener; return { dispose() {} }; },
    });
    expect(queryButton(host, "Chat without commands")).toBeTruthy();
    expect(queryButton(host, "Review Windows PowerShell")).toBeTruthy();
    vi.mocked(operations.listSequentialCompositionPresets!).mockResolvedValueOnce(emptyAgents);
    read.mockRejectedValueOnce(new Error("offline"));
    refresh(basic.presetId);
    await waitFor(() => host.textContent?.includes("Run profiles unavailable"));
    expect(queryButton(host, "Chat without commands")).toBeFalsy();
    expect(queryButton(host, "Review Windows PowerShell")).toBeFalsy();
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(queryButton(host, "Retry")).toBeTruthy();
  });

  test("a remembered model-only choice never reopens as an Agent if its profile cannot be confirmed", async () => {
    const options = { catalog, readChatOnlyPresetId: async () => null, readComputerShellReview: async () => "disabled" as const };
    let refresh!: (id: string) => void;
    const { host, operations } = await renderAgentic({ ...options,
      subscribeCoreConfigurationInvalidation(listener) { refresh = listener; return { dispose() {} }; },
    });
    refresh(basic.presetId);
    await waitFor(() => vi.mocked(operations.inspectModelOnlyRunAuthority).mock.calls.length === 2 &&
      queryButton(host, "Chat without commands")?.disabled === false);
    queryButton(host, "Chat without commands")!.click();
    await waitFor(() => host.querySelector(".agentic-profile-trigger")?.textContent === basic.displayName);
    for (const change of [
      { readChatOnlyPresetId: async () => { throw new Error("offline"); } },
      { catalog: { ...catalog, presets: [{ ...basic, compactionProviderId: null }] } },
      { catalog: { defaultPresetId: null, presets: [] } },
    ]) {
      const reopened = await renderAgentic({ ...options, ...change, readComputerShellReview: async () => "selected" });
      expect(reopened.host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.value).toBe("");
      expect(reopened.operations.inspectModelOnlyRunAuthority).not.toHaveBeenCalled();
    }
  });

  test.each([{ modelId: "other" }, { modelProviderId: "other" }, { modelProviderPluginId: "other" },
    { compactionProviderId: null }])("commands off cannot substitute a mismatched Basic default %j", async override => {
    const { host, operations } = await renderAgentic({ catalog: { ...catalog, presets: [{ ...basic, ...override }] },
      readChatOnlyPresetId: async () => null, readComputerShellReview: async () => "disabled" });
    expect(host.textContent).toContain("PowerShell commands are off");
    expect(queryButton(host, "Chat without commands")).toBeFalsy();
    expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });

  test("reviews the exact Basic default and sends one ordinary turn after explicit consent", async () => {
    let active = false;
    const inspect = vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>(async () => reviewed("inspect", active ? "active" : "missing"));
    const grant = vi.fn<AgenticViewOperations["grantModelOnlyRunAuthority"]>(async () => { active = true; return reviewed("grant", "active"); });
    const submit = vi.fn<NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>>(async input =>
      ({ turn: completedSessionTurn(input.goalTextBlocks, completedSubmission()), duplicate: false }));
    const { host } = await renderAgentic({ catalog, sequentialCatalog: emptyAgents, readChatOnlyPresetId: async () => basic.presetId,
      runControls: undefined, inspectModelOnlyRunAuthority: inspect, grantModelOnlyRunAuthority: grant, submitAgentSessionTurn: submit });
    await waitFor(() => inspect.mock.calls.length === 1);
    const expected = { presetId: basic.presetId, expectedPresetRevision: basic.revision, modelId: basic.modelId,
      agentProviderId: basic.agentProviderId, expectedAgentProviderPluginId: basic.agentProviderPluginId,
      modelProviderId: basic.modelProviderId, expectedModelProviderPluginId: basic.modelProviderPluginId,
      executionProfile: "agent.run.single_move.conversation_history.model_only.v1" };
    expect(inspect.mock.calls[0]![0].selection).toEqual(expected);
    const goal = host.querySelector("textarea")!;
    goal.value = "One text message"; goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(grant).not.toHaveBeenCalled(); expect(submit).not.toHaveBeenCalled();
    expect(host.querySelector(".agentic-run-details")?.textContent).toContain("Summaries use separate calls to this model. Providers with usage-based pricing may charge");
    queryButton(host, "Authorize this profile")!.click();
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    expect(grant.mock.calls[0]![0].selection).toEqual({ ...expected, expectedCompactionScopeDigest: scope });
    queryButton(host, "Send")!.click();
    await waitFor(() => submit.mock.calls.length === 1);
    expect(submit.mock.calls[0]![0]).toEqual({
      sessionId: expect.any(String), presetId: basic.presetId, presetRevision: basic.revision, modelId: basic.modelId,
      goalTextBlocks: ["One text message"], attachments: [], attachmentEgressConfirmed: false, signal: expect.any(AbortSignal),
    });
  });

  test.each([
    ["no explicit choice", null, basic.presetId, basic],
    ["another confirmed ID", "elsewhere", basic.presetId, basic],
    ["stale default revision", basic.presetId, null, basic],
    ["unavailable provider", basic.presetId, basic.presetId, { ...basic, availability: "unavailable" as const }],
  ] as const)("does not offer a Basic default with %s", async (_label, confirmed, selected, candidate) => {
    const { host, operations } = await renderAgentic({ catalog: { defaultPresetId: selected, presets: [candidate] },
      sequentialCatalog: emptyAgents, readChatOnlyPresetId: async () => confirmed });
    expect(host.querySelector<HTMLTextAreaElement>("textarea")?.disabled).toBe(true);
    expect(host.querySelector(".agentic-profile-trigger")?.textContent).not.toContain(basic.displayName);
    expect(operations.inspectModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("two model grants cannot authorize a compactor-bound profile", async () => {
    const { host, operations } = await renderAgentic({ catalog, sequentialCatalog: emptyAgents,
      readChatOnlyPresetId: async () => basic.presetId, inspectModelOnlyRunAuthority: vi.fn(async () => authority("inspect", "active")) });
    const goal = host.querySelector("textarea")!;
    goal.value = "Retain the draft"; goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("queues a follow-up for the reviewed Basic model without Agent run controls", async () => {
    const running = {
      ...completedSessionTurn(["Current message"], completedSubmission()),
      state: "running" as const, outputMessageId: null, outputTextBlocks: [], terminalAt: null,
    };
    const queue: PendingInputSnapshot = { revision: 0, paused: false, steeringTurnId: null, items: [] };
    const enqueue = vi.fn<PendingInputOperations["enqueue"]>(async () => queue);
    const { host, operations } = await renderAgentic({
      catalog, sequentialCatalog: emptyAgents, readChatOnlyPresetId: async () => basic.presetId,
      runControls: undefined, inspectModelOnlyRunAuthority: async () => reviewed("inspect", "active"),
      durableSession: sessionWithTurn(emptySession(), running),
      pendingInputs: { read: async () => queue, edit: async () => queue, control: async () => queue, enqueue },
    });
    const goal = host.querySelector("textarea")!;
    await waitFor(() => !goal.disabled);
    goal.value = "Next message";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Add to queue")?.disabled === false);
    queryButton(host, "Add to queue")!.click();
    await waitFor(() => enqueue.mock.calls.length === 1);
    expect(enqueue.mock.calls[0]![0].command).toEqual({
      input_id: expect.any(String), mode: "queue", family: "ordinary", submission: {
        goal: [{ type: "text", text: "Next message" }], attachments: [], attachment_egress_confirmed: false,
        preset_id: basic.presetId, preset_revision: basic.revision, model_id: basic.modelId,
      },
    });
    expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });
});
