import { describe, expect, test, vi } from "vitest";
import type { AgenticViewOperations, ModelOnlyRunAuthority } from "../../../contracts/agents/agentic";
import type { PendingInputOperations, PendingInputSnapshot } from "../../../contracts/agents/pendingInputs";
import { queryButton, waitFor } from "../interactionFixtures/browser.test.fixture";
import { authority, preset } from "../interactionFixtures/profiles.test.fixture";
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
