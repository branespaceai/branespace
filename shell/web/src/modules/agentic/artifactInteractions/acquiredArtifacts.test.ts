import { describe, expect, test, vi } from "vitest";
import { parseTurn } from "../../../bridge/agents/agentSessionProjections";
import { sessionTurnResponse, outputArtifactResponse } from "../../../bridge/agents/agenticClient.test.fixture";
import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { completedSessionTurn, completedSubmission, emptySession, sessionWithTurn } from "../interactionFixtures/sessions.test.fixture";
import { queryButton, waitFor, mockObjectUrls } from "../interactionFixtures/browser.test.fixture";
import { functionToolOperations, CONVERSATION_TOOL_PROFILE } from "../../../../test-support/functionToolConversation";
import { ACTIVE_GRANT_REVIEW } from "../../../../test-support/functionToolGrants";
import { OPTIONAL_CONTEXT_FUNCTION_TOOLS } from "../../../contracts/functionTools/functionTools";
import type { AgentSessionAcquiredArtifact, AgentSessionTurn } from "../../../contracts/agents/agentic";

const bytes = 16 * 1024 * 1024;
const response = () => ({ ...sessionTurnResponse(), acquired_artifacts: [outputArtifactResponse(2, "source.txt", 9)], acquired_artifacts_error: null });

describe("acquired-file canonical projection", () => {
  test.each(["completed", "failed", "outcome_unknown"])("parses separate exact acquisition provenance on %s turns", state => {
    const wire = { ...response(), state };
    const turn = parseTurn(wire, wire.session_id);
    expect(turn.acquiredArtifacts).toEqual([expect.objectContaining({
      position: 2, sessionId: wire.session_id, turnId: wire.turn_id,
      versionId: wire.acquired_artifacts[0]!.artifact_version_id, displayName: "source.txt",
    })]);
    expect(turn.outputArtifacts).toEqual([]);
    expect(turn.attachments).toHaveLength(1);
  });
  test("older Core absence is empty provenance, while the current record remains closed", () => {
    const wire = sessionTurnResponse();
    expect(parseTurn(wire, wire.session_id).acquiredArtifacts).toEqual([]);
    expect(() => parseTurn({ ...wire, acquired_artifacts_error: null }, wire.session_id)).toThrow();
    expect(() => parseTurn({ ...response(), acquired_artifacts_error: undefined }, wire.session_id)).toThrow();
  });
  test("accepts the acquisition's 16 MiB limit separately from generated output's 8 MiB limit", () => {
    const wire = { ...response(), acquired_artifacts: [outputArtifactResponse(2, "source.txt", bytes)] };
    expect(parseTurn(wire, wire.session_id).acquiredArtifacts?.[0]?.contentSizeBytes).toBe(bytes);
  });
  test.each([
    [outputArtifactResponse(0, "zero.txt", 1)],
    [outputArtifactResponse(9, "outside.txt", 1)],
    [outputArtifactResponse(2, "source.txt", 1), outputArtifactResponse(2, "duplicate.txt", 1)],
    [outputArtifactResponse(2, "source.txt", bytes), outputArtifactResponse(3, "overflow.txt", 1)],
    [{ ...outputArtifactResponse(2, "source.txt", 1), unexpected: true }],
  ])("rejects malformed or unbounded acquisition metadata", (...items) => {
    const wire = { ...response(), acquired_artifacts: items };
    expect(() => parseTurn(wire, wire.session_id)).toThrow();
  });
});

describe("explicit acquired-file reuse", () => {
  const { renderAgentic, disposers } = createWorkspaceFixture();
  test.each(["completed", "failed", "outcome_unknown"] as const)("%s acquisition is never queued until its exact Use action", async state => {
    const { turn, artifact } = acquisition(state);
    const tools = functionToolOperations();
    const profile = { ...CONVERSATION_TOOL_PROFILE, executionProfile: OPTIONAL_CONTEXT_FUNCTION_TOOLS } as const;
    tools.listFunctionToolProfiles.mockResolvedValue({ presets: [profile], limit: 50, returnedCount: 1, nextAfterPresetId: null });
    tools.inspectFunctionToolGrants.mockResolvedValue({ ...ACTIVE_GRANT_REVIEW,
      requirements: ACTIVE_GRANT_REVIEW.requirements.map(item => item.role === "model_tools"
        ? { ...item, grant: { ...item.grant, authorityScopeSchemaId: "model.infer.contextual_tools.authority_scope.v2" } } : item),
    });
    tools.submit.mockRejectedValue(new Error("Synthetic stop after exact selection inspection"));
    const importLocalArtifact = vi.fn();
    const { host } = await renderAgentic({ functionTools: tools, durableSession: sessionWithTurn(emptySession(), turn), importLocalArtifact,
      sequentialCatalog: { defaultPresetId: profile.presetId, presets: [] } });
    const goal = host.querySelector<HTMLTextAreaElement>("textarea")!;
    goal.value = "Reuse this exact source.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(host.textContent).toContain("Files acquired during this run");
    expect(host.querySelector(".agentic-acquired-artifacts")?.getAttribute("aria-label")).toBe("Files acquired during this run");
    expect(host.querySelectorAll(".agentic-attachment-list > *")).toHaveLength(0);
    expect(queryArtifactContextButton(host, "exclude", artifact.versionId)).toBeUndefined();
    const include = queryArtifactContextButton(host, "include", artifact.versionId)!;
    expect(include.getAttribute("aria-label")).toBe("Use in next prompt: source.txt");
    include.click();
    await waitFor(() => queryArtifactContextButton(host, "exclude", artifact.versionId) !== undefined);
    expect(goal.value).toBe("Reuse this exact source.");
    expect(host.querySelector(".agentic-attachment-list")?.textContent).toContain("source.txt");
    expect(importLocalArtifact).not.toHaveBeenCalled();
    expect(tools.submit).not.toHaveBeenCalled();
    queryButton(host, "Send")!.click();
    await waitFor(() => tools.submit.mock.calls.length === 1);
    expect(tools.submit).toHaveBeenCalledWith(expect.objectContaining({ attachments: [expect.objectContaining({
      artifactId: artifact.artifactId, versionId: artifact.versionId, contentObjectId: artifact.contentObjectId,
    })] }));
    expect(tools.decideInitial).not.toHaveBeenCalled();
  });

  test("failed acquisition has exact preview/download controls without importing, sending, or executing file contents", async () => {
    const { turn, artifact } = acquisition("failed");
    const source = "<script>window.executed = true</script>";
    const html = { ...artifact, displayName: "source.html", mediaType: "text/html", contentSizeBytes: source.length };
    const getContent = vi.fn(async () => new Blob([source], { type: "text/html" }));
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);
    const { host, operations } = await renderAgentic({ durableSession: sessionWithTurn(emptySession(), { ...turn, acquiredArtifacts: [html] }),
      getAgentSessionArtifactContent: getContent });
    expect(getContent).not.toHaveBeenCalled();
    const card = host.querySelector<HTMLElement>(".agentic-acquired-artifacts")!;
    expect(queryButton(card, "Download")).toBeDefined();
    queryButton(card, "Preview")!.click();
    await waitFor(() => document.querySelector(".agentic-artifact-dialog__text")?.textContent === source);
    expect(getContent).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      sessionId: turn.sessionId, turnId: turn.turnId, artifact: html,
    }));
    expect(document.querySelector(".agentic-artifact-dialog script")).toBeNull();
    expect(operations.importLocalArtifact).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(host.querySelectorAll(".agentic-attachment-list > *")).toHaveLength(0);
  });

  test("an incompatible selected text profile has a visible recovery and never silently changes", async () => {
    const { turn, artifact } = acquisition("completed");
    const tools = functionToolOperations();
    const { host } = await renderAgentic({ functionTools: tools, durableSession: sessionWithTurn(emptySession(), turn),
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    const goal = host.querySelector<HTMLTextAreaElement>("textarea")!;
    goal.value = "Keep the draft.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryArtifactContextButton(host, "include", artifact.versionId)!.click();
    await waitFor(() => !host.querySelector<HTMLElement>(".agentic-attachment-compatibility")!.hidden);
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(goal.disabled).toBe(false);
    expect(host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.value).toBe(CONVERSATION_TOOL_PROFILE.presetId);
    queryButton(host, "Exclude files from next prompt")!.click();
    expect(goal.value).toBe("Keep the draft.");
    expect(queryButton(host, "Send")?.disabled).toBe(false);
    expect(host.querySelector(".agentic-acquired-artifacts")?.textContent).toContain("source.txt");
    expect(queryArtifactContextButton(host, "include", artifact.versionId)).toBeDefined();
    expect(tools.submit).not.toHaveBeenCalled();
  });
});

function acquisition(state: "completed" | "failed" | "outcome_unknown") {
  const completed = completedSessionTurn(["Read the source."], completedSubmission());
  const artifact: AgentSessionAcquiredArtifact = {
    position: 2, sessionId: completed.sessionId, turnId: completed.turnId,
    artifactId: `brane_${"c".repeat(32)}`, versionId: `brane_${"d".repeat(32)}`,
    contentObjectId: "a".repeat(64), contentSizeBytes: 9, displayName: "source.txt", mediaType: "text/plain",
  };
  const turn: AgentSessionTurn = { ...completed, state, outputArtifacts: [], acquiredArtifacts: [artifact], acquiredArtifactsError: null };
  return { turn, artifact };
}

function queryArtifactContextButton(host: ParentNode, action: string, version: string) {
  return Array.from(host.querySelectorAll<HTMLButtonElement>("button[data-artifact-context-action]")).find(
    button => button.dataset.artifactContextAction === action && button.dataset.artifactVersionId === version,
  );
}
