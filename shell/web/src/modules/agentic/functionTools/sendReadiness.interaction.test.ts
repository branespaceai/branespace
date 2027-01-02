import { FunctionToolPreparationStorageBusyError } from "../../../contracts/functionTools/functionToolRuns";
import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { functionToolOperations, CONVERSATION_TOOL_PROFILE, toolReview } from "../../../../test-support/functionToolConversation";
import { FunctionToolProfileToolsChangedError, FunctionToolCatalogReadinessError } from "../../../contracts/functionTools/functionToolGrants";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import type { AgenticViewOperations, AgentSessionTurn, AgentSessionView } from "../../../contracts/agents/agentic";
import { emptySession, completedArtifactImport, completedSessionTurn, completedSubmission, sessionWithTurn, SESSION_ID } from "../interactionFixtures/sessions.test.fixture";
import { profileMenuItems, selectComposerProfile, queryButton, queryArtifactContextButton, deferred, waitFor, waitForToolPermissionRead, waitForAbort } from "../interactionFixtures/browser.test.fixture";
import { ACTIVE_GRANT_REVIEW, GRANT_REVIEW } from "../../../../test-support/functionToolGrants";
import { CONTEXTUAL_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS } from "../../../contracts/functionTools/functionTools";
import { SEQUENTIAL_PRESET_ID, runControlsFixture } from "../interactionFixtures/profiles.test.fixture";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic } = createWorkspaceFixture();

  test("a declined shell keeps a function-tool Agent selected and unsent while its own permissions remain reviewable", async () => {
    const tools = functionToolOperations();
    const read = vi.fn<NonNullable<AgenticViewOperations["readComputerShellReview"]>>().mockResolvedValue("disabled");
    const open = vi.fn();
    const { host, operations } = await renderAgentic({ functionTools: tools, readComputerShellReview: read,
      onReviewWindowsShell: open, sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await waitForToolPermissionRead(tools);
    const draft = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    draft.value = "Keep this draft."; draft.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => !!queryButton(host, "Review Windows PowerShell"));
    expect(host.textContent).toContain("PowerShell commands are off");
    expect(queryButton(host, "Chat without commands")).toBeUndefined();
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    queryButton(host, "Review Windows PowerShell")!.click();
    expect(open).toHaveBeenCalledExactlyOnceWith({ presetId: CONVERSATION_TOOL_PROFILE.presetId, presetRevision: CONVERSATION_TOOL_PROFILE.revision });
    expect(tools.inspectFunctionToolGrants).toHaveBeenCalled();
    expect(tools.submit).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(draft.value).toBe("Keep this draft.");
  });

  test("catalog expiry stays quiet without discovery on load or while idle", async () => {
    const tools = functionToolOperations();
    tools.inspectFunctionToolGrants.mockRejectedValueOnce(new FunctionToolCatalogReadinessError("expired"))
      .mockResolvedValue(ACTIVE_GRANT_REVIEW);
    const { host, operations } = await renderAgentic({ functionTools: tools,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await waitForToolPermissionRead(tools);
    const details = host.querySelector<HTMLDetailsElement>(".agentic-run-details")!;
    expect(details.hidden).toBe(true);
    expect(host.textContent).not.toContain("Tool information has expired");
    expect(queryButton(host, "Refresh tools")).toBeUndefined();
    expect(tools.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    const draft = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    draft.value = "Keep this unsent message.";
    draft.dispatchEvent(new Event("input", { bubbles: true }));
    vi.useFakeTimers();
    await vi.advanceTimersByTimeAsync(600_000);
    expect(details.hidden).toBe(true);
    expect(queryButton(host, "Send")?.disabled).toBe(false);
    expect(tools.inspectFunctionToolGrants).toHaveBeenCalledOnce();
    expect(tools.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(draft.value).toBe("Keep this unsent message.");
    expect(tools.submit).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });


  test.each([
    ["submit", new FunctionToolPreparationStorageBusyError(), "Your draft is ready to send again."],
    ["receipt", new FunctionToolPreparationStorageBusyError(), "Your draft is ready to send again."],
    ["submit", new ApiClientError("Rejected", "http", 422, "skill_reference_invalid"), "Check the skill name"],
    ["receipt", new ApiClientError("Rejected", "http", 422, "skill_reference_invalid"), "Check the skill name"],
  ] as const)("a proven refusal at %s preserves the draft (%s)", async (phase, error, notice) => {
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(phase === "submit" ? error : new ApiClientError("Lost response", "network"));
    tools.recoverSubmission.mockRejectedValue(error);
    vi.useFakeTimers();
    const rendering = renderAgentic({ functionTools: tools,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await rendering;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Preserve this unsent draft.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(host.textContent).toContain(notice);
    expect(queryButton(host, "Send")?.disabled).toBe(false);
    expect(goal.value).toBe("Preserve this unsent draft.");
    expect(goal.disabled).toBe(false);
    expect(queryButton(host, "Review profile tools")).toBeUndefined();
    const reads = tools.recoverSubmission.mock.calls.length;
    await vi.advanceTimersByTimeAsync(5_000);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(reads);
    expect(tools.submit).toHaveBeenCalledOnce();
  });

  test.each(["submit", "receipt"] as const)("known tool change from %s preserves the draft, opens exact tools edit and stops reconciliation polling", async phase => {
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(phase === "submit" ? new FunctionToolProfileToolsChangedError()
      : new ApiClientError("Acceptance response lost", "network"));
    tools.recoverSubmission.mockRejectedValue(new FunctionToolProfileToolsChangedError());
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>(async () => emptySession());
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot }) => { onSnapshot(emptySession()); });
    const open = vi.fn(async () => "cancelled" as const);
    vi.useFakeTimers();
    const rendering = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      onOpenFunctionToolProfileDetails: open,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host, operations } = await rendering;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Preserve this unsent draft.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(host.textContent).toContain("Tools or their model provider changed. Review and save this profile’s tools before continuing.");
    if (phase === "submit") expect(host.textContent).toContain("Your message has not been sent.");
    expect(goal.value).toBe("Preserve this unsent draft.");
    expect(goal.disabled).toBe(false);
    expect(queryButton(host, "Checking delivery")).toBeUndefined();
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    const reads = getAgentSession.mock.calls.length;
    const receipts = tools.recoverSubmission.mock.calls.length;
    await vi.advanceTimersByTimeAsync(3_000);
    expect(getAgentSession).toHaveBeenCalledTimes(reads);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(receipts);
    queryButton(host, "Review profile tools")!.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(open).toHaveBeenCalledExactlyOnceWith({ presetId: CONVERSATION_TOOL_PROFILE.presetId,
      expectedRevision: CONVERSATION_TOOL_PROFILE.revision, computerAllowance: 16,
      delegationLifetimeSeconds: 1800, mode: "tools" });
    expect(goal.value).toBe("Preserve this unsent draft.");
    expect(tools.submit).toHaveBeenCalledOnce();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(tools.decideInitial).not.toHaveBeenCalled();
  });

  test("returning from repaired-profile permissions refreshes readiness after the save already replaced its selection", async () => {
    const tools = functionToolOperations();
    tools.inspectFunctionToolGrants.mockRejectedValue(new FunctionToolProfileToolsChangedError());
    const navigation = deferred<"closed" | "cancelled">();
    const open = vi.fn(() => navigation.promise);
    let invalidate!: (preferred?: string) => void;
    const { host, operations } = await renderAgentic({ functionTools: tools, onOpenFunctionToolProfileDetails: open,
      subscribeCoreConfigurationInvalidation(listener) { invalidate = listener; return { dispose() {} }; },
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await waitFor(() => !!queryButton(host, "Review profile tools"));
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Keep this draft through repair and permissions."; goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Review profile tools")!.click();
    expect(open).toHaveBeenCalledOnce();
    const saved = { ...CONVERSATION_TOOL_PROFILE, revision: `rev_${"f".repeat(32)}` };
    tools.listFunctionToolProfiles.mockResolvedValue({ presets: [saved], limit: 50, returnedCount: 1, nextAfterPresetId: null });
    tools.inspectFunctionToolGrants.mockResolvedValue({ ...GRANT_REVIEW, presetRevision: saved.revision });
    invalidate(saved.presetId);
    await waitFor(() => host.textContent?.includes("4 permissions need review"));
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    tools.inspectFunctionToolGrants.mockResolvedValue({ ...ACTIVE_GRANT_REVIEW, presetRevision: saved.revision });
    // The host publishes a separate read-only invalidation when the explicit
    // permission flow returns; saving alone happened before permission Allow.
    invalidate(); navigation.resolve("closed");
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    expect(host.textContent).not.toContain("4 permissions need review");
    expect(goal.value).toBe("Keep this draft through repair and permissions.");
    expect(tools.inspectFunctionToolGrants).toHaveBeenLastCalledWith(expect.objectContaining({ expectedRevision: saved.revision }));
    expect(tools.submit).not.toHaveBeenCalled(); expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(tools.decideInitial).not.toHaveBeenCalled();
  });

  test.each(["submit", "receipt"] as const)("known tool change from an old %s cannot invalidate a repaired profile selected during the request", async phase => {
    const tools = functionToolOperations();
    const reply = deferred<never>();
    if (phase === "submit") tools.submit.mockReturnValue(reply.promise);
    else {
      tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
      tools.recoverSubmission.mockReturnValue(reply.promise);
    }
    let invalidate!: (preferred?: string) => void;
    vi.useFakeTimers();
    const rendering = renderAgentic({ functionTools: tools,
      subscribeCoreConfigurationInvalidation(listener) { invalidate = listener; return { dispose() {} }; },
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await rendering;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Keep my draft after repair.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    const repaired = { ...CONVERSATION_TOOL_PROFILE, revision: "rev_" + "b".repeat(32), displayName: "Repaired tool profile" };
    tools.listFunctionToolProfiles.mockResolvedValue({ presets: [repaired], limit: 50, returnedCount: 1, nextAfterPresetId: null });
    tools.inspectFunctionToolGrants.mockResolvedValue({ ...ACTIVE_GRANT_REVIEW, presetRevision: repaired.revision });
    invalidate(repaired.presetId);
    await vi.advanceTimersByTimeAsync(0);
    expect(host.textContent).toContain("Repaired tool profile");
    reply.reject(new FunctionToolProfileToolsChangedError());
    await vi.advanceTimersByTimeAsync(0);
    expect(goal.value).toBe("Keep my draft after repair.");
    expect(goal.disabled).toBe(false);
    expect(host.querySelector<HTMLDetailsElement>(".agentic-run-details")!.hidden).toBe(true);
    expect(host.textContent).not.toContain("Tools or their model provider changed. Review and save this profile’s tools before continuing.");
    expect(queryButton(host, "Send")?.disabled).toBe(false);
    expect(tools.submit).toHaveBeenCalledOnce();
    expect(tools.decideInitial).not.toHaveBeenCalled();
  });

  test("uses the shared Agent default when that profile has selected tools", async () => {
    const tools = functionToolOperations();
    const profile = CONVERSATION_TOOL_PROFILE;
    const { host } = await renderAgentic({ functionTools: tools,
      sequentialCatalog: { defaultPresetId: profile.presetId, presets: [] } });
    const select = host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")!;
    expect(select.value).toBe(profile.presetId);
    await waitFor(() => tools.inspectFunctionToolGrants.mock.calls.length > 0);
    expect(tools.inspectFunctionToolGrants).toHaveBeenCalledWith(expect.objectContaining({
      presetId: profile.presetId, expectedRevision: profile.revision,
    }));
  });

  test("typing remains available and Send shares the profile permission check already in progress", async () => {
    const tools = functionToolOperations();
    const passive = deferred<typeof ACTIVE_GRANT_REVIEW>();
    tools.inspectFunctionToolGrants.mockReturnValueOnce(passive.promise);
    tools.submit.mockRejectedValue(new Error("Fixture stops after inspecting the submitted request"));
    const { host } = await renderAgentic({ functionTools: tools,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    await waitFor(() => tools.inspectFunctionToolGrants.mock.calls.length === 1);
    expect(goal.disabled).toBe(false);
    const details = host.querySelector<HTMLDetailsElement>(".agentic-run-details")!;
    expect(details.hidden).toBe(true);
    goal.value = "Write while permissions are being checked.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    expect(send.disabled).toBe(false);
    send.click();
    await waitFor(() => goal.disabled);
    expect(tools.inspectFunctionToolGrants).toHaveBeenCalledOnce();
    expect(tools.submit).not.toHaveBeenCalled();
    expect(goal.disabled).toBe(true);
    expect(details.hidden).toBe(true);
    passive.resolve(ACTIVE_GRANT_REVIEW);
    await waitFor(() => tools.submit.mock.calls.length === 1);
    expect(tools.inspectFunctionToolGrants).toHaveBeenCalledOnce();
    expect(tools.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
    expect(details.hidden).toBe(true);
    expect(tools.submit).toHaveBeenCalledWith(expect.objectContaining({
      presetId: CONVERSATION_TOOL_PROFILE.presetId,
      goalTextBlocks: ["Write while permissions are being checked."],
    }));
  });

  test.each([
    [CONTEXTUAL_FUNCTION_TOOLS, true],
    [OPTIONAL_CONTEXT_FUNCTION_TOOLS, true],
    [OPTIONAL_CONTEXT_FUNCTION_TOOLS, false],
  ] as const)("sends with exact file Profile %s and attached=%s", async (executionProfile, attached) => {
    const tools = functionToolOperations();
    const profile = { ...CONVERSATION_TOOL_PROFILE, executionProfile } as const;
    tools.listFunctionToolProfiles.mockResolvedValue({ presets: [profile], limit: 50, returnedCount: 1, nextAfterPresetId: null });
    tools.inspectFunctionToolGrants.mockResolvedValue({
      ...ACTIVE_GRANT_REVIEW,
      requirements: ACTIVE_GRANT_REVIEW.requirements.map((item, index) => index !== 0 ? item : {
        ...item, grant: { ...item.grant, authorityScopeSchemaId: executionProfile === OPTIONAL_CONTEXT_FUNCTION_TOOLS
          ? "model.infer.contextual_tools.authority_scope.v2" : "model.infer.contextual_tools.authority_scope.v1" },
      }),
    });
    tools.submit.mockRejectedValue(new Error("Synthetic stop after inspecting the submitted request"));
    const file = new File(["Synthetic context"], "context.txt", { type: "text/plain" });
    const imported = completedArtifactImport(file);
    const importLocalArtifact = vi.fn(async () => imported);
    const { host } = await renderAgentic({ functionTools: tools, importLocalArtifact });
    selectComposerProfile(host, profile.presetId);
    await waitForToolPermissionRead(tools);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Read the attached context.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    expect(send.disabled).toBe(executionProfile === CONTEXTUAL_FUNCTION_TOOLS);
    expect(host.querySelector(".agentic-attachment-status")?.textContent).not.toContain("does not support attachments");
    const input = host.querySelector<HTMLInputElement>('input[type="file"]')!;
    expect(input.disabled).toBe(false);
    if (attached) {
      Object.defineProperty(input, "files", { configurable: true, value: [file] });
      input.dispatchEvent(new Event("change", { bubbles: true }));
      await waitFor(() => importLocalArtifact.mock.calls.length === 1 && !send.disabled);
    }
    send.click();
    await waitFor(() => tools.submit.mock.calls.length === 1);
    expect(tools.submit).toHaveBeenCalledWith(expect.objectContaining({
      presetId: profile.presetId, presetRevision: profile.revision,
      goalTextBlocks: ["Read the attached context."],
      attachments: attached ? [imported.artifact] : [], attachmentEgressConfirmed: attached,
    }));
  });

  test("automatically sends a table follow-up on a saved text-only profile with a previous image", async () => {
    const tools = functionToolOperations();
    tools.inspectFunctionToolGrants.mockResolvedValue(ACTIVE_GRANT_REVIEW);
    const artifact = completedArtifactImport(new File(["fixture"], "forecast.png", { type: "image/png" })).artifact!;
    const completed = completedSessionTurn(["Generate a forecast."], completedSubmission());
    const priorTurn = { ...completed, outputArtifacts: [
      { ...artifact, position: 1, sessionId: SESSION_ID, turnId: completed.turnId },
    ] };
    const { host } = await renderAgentic({ functionTools: tools, durableSession: sessionWithTurn(emptySession(), priorTurn),
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await waitForToolPermissionRead(tools);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Put the data points in a table.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(goal.form!.textContent).not.toContain("Images stay in this conversation.");
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    expect(send.disabled).toBe(false);
    send.click();
    await waitFor(() => tools.submit.mock.calls.length === 1);
    expect(tools.submit).toHaveBeenCalledWith(expect.objectContaining({
      goalTextBlocks: ["Put the data points in a table."], attachments: [], attachmentEgressConfirmed: false,
    }));
  });

  test.each(["exclude", "context", "profile"] as const)("text-only profile explains inherited output files and recovers after explicit %s choice", async recovery => {
    const tools = functionToolOperations();
    const textProfile = CONVERSATION_TOOL_PROFILE;
    const fileProfile = { ...textProfile, presetId: `preset_${"c".repeat(32)}`,
      displayName: "Text and files profile", executionProfile: OPTIONAL_CONTEXT_FUNCTION_TOOLS } as const;
    tools.listFunctionToolProfiles.mockResolvedValue({ presets: [textProfile, fileProfile], limit: 50, returnedCount: 2, nextAfterPresetId: null });
    tools.inspectFunctionToolGrants.mockImplementation(async ({ presetId }) => ({
      ...ACTIVE_GRANT_REVIEW, presetId,
      requirements: ACTIVE_GRANT_REVIEW.requirements.map(item => presetId === fileProfile.presetId && item.role === "model_tools"
        ? { ...item, grant: { ...item.grant, authorityScopeSchemaId: "model.infer.contextual_tools.authority_scope.v2" } } : item),
    }));
    const file = new File(["Synthetic generated report"], "report.txt", { type: "text/plain" });
    const artifact = completedArtifactImport(file).artifact!;
    const completed = completedSessionTurn(["Generate a report."], completedSubmission());
    const priorTurn: AgentSessionTurn = { ...completed, outputArtifacts: [
      { ...artifact, position: 1, sessionId: SESSION_ID, turnId: completed.turnId },
    ] };
    const { host, operations } = await renderAgentic({ functionTools: tools,
      durableSession: sessionWithTurn(emptySession(), priorTurn),
      sequentialCatalog: { defaultPresetId: textProfile.presetId, presets: [] } });
    await waitForToolPermissionRead(tools);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    goal.value = "Thank you for that report.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(goal.disabled).toBe(false);
    expect(send.disabled).toBe(true);
    expect(host.querySelector(".agentic-attachment-item")).toBeNull();
    expect(queryArtifactContextButton(host, "Don’t use in next prompt", "report.txt")).toBeDefined();
    const warning = host.querySelector<HTMLElement>(".agentic-attachment-compatibility");
    expect(warning).not.toBeNull();
    expect(warning!.hidden).toBe(false);
    expect(warning!.textContent).toContain("text only");
    expect(warning!.textContent).toContain("Text and files");
    expect(send.getAttribute("data-ui-tooltip")).toContain("files");
    send.click();
    expect(tools.submit).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();

    if (recovery !== "profile") {
      if (recovery === "exclude") queryButton(warning!, "Exclude files from next prompt")!.click();
      else queryArtifactContextButton(host, "Don’t use in next prompt", "report.txt")!.click();
      expect(queryArtifactContextButton(host, "Use in next prompt", "report.txt")).toBeDefined();
    } else {
      selectComposerProfile(host, fileProfile.presetId);
      await waitForToolPermissionRead(tools);
      expect(queryArtifactContextButton(host, "Don’t use in next prompt", "report.txt")).toBeDefined();
    }
    await waitFor(() => !send.disabled);
    expect(warning!.hidden).toBe(true);
    expect(goal.value).toBe("Thank you for that report.");
    expect(host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")!.value)
      .toBe(recovery === "profile" ? fileProfile.presetId : textProfile.presetId);
    expect(tools.submit).not.toHaveBeenCalled();
    expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(tools.decideInitial).not.toHaveBeenCalled();
  });

  test("switching to a text-only profile explains pending imported files without discarding the draft", async () => {
    const tools = functionToolOperations();
    const file = new File(["Synthetic unsent file"], "draft.txt", { type: "text/plain" });
    const imported = completedArtifactImport(file);
    const importLocalArtifact = vi.fn(async () => imported);
    const { host } = await renderAgentic({ functionTools: tools, importLocalArtifact });
    const input = host.querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(input, "files", { configurable: true, value: [file] });
    input.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => host.querySelector(".agentic-attachment-item") !== null &&
      host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.disabled === false);
    selectComposerProfile(host, CONVERSATION_TOOL_PROFILE.presetId);
    await waitForToolPermissionRead(tools);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Keep this draft and its file.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    const warning = host.querySelector<HTMLElement>(".agentic-attachment-compatibility");
    expect(warning).not.toBeNull();
    expect(warning!.hidden).toBe(false);
    expect(warning!.textContent).toContain("text only");
    expect(goal.disabled).toBe(false);
    expect(queryButton(host, "Send")!.disabled).toBe(true);
    expect(input.disabled).toBe(true);
    expect(host.querySelector(".agentic-attachment-item")?.textContent).toContain("draft.txt");
    expect(goal.value).toBe("Keep this draft and its file.");
    expect(importLocalArtifact).toHaveBeenCalledOnce();
    expect(tools.submit).not.toHaveBeenCalled();
    queryButton(warning!, "Exclude files from next prompt")!.click();
    expect(warning!.hidden).toBe(true);
    expect(queryButton(host, "Send")!.disabled).toBe(false);
    expect(host.querySelector(".agentic-attachment-item")).toBeNull();
    expect(goal.value).toBe("Keep this draft and its file.");
    expect(host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")!.value).toBe(CONVERSATION_TOOL_PROFILE.presetId);
    expect(tools.submit).not.toHaveBeenCalled();
  });

  test("selects an opt-in tool Profile and submits its fixed model through canonical turn approval", async () => {
    const tools = functionToolOperations();
    const profile = CONVERSATION_TOOL_PROFILE;
    const completed = completedSessionTurn(["Use the selected tool."], completedSubmission());
    const turn: AgentSessionTurn = {
      ...completed, state: "running", revision: 1, outputMessageId: null,
      outputTextBlocks: [], terminalAt: null,
      selection: { ...completed.selection, presetId: profile.presetId, presetRevision: profile.revision, modelId: profile.modelId },
    };
    let durable = emptySession();
    tools.submit.mockImplementation(async () => {
      durable = sessionWithTurn(durable, turn);
      return { turn, duplicate: false };
    });
    const review = toolReview();
    tools.observeInitial.mockResolvedValueOnce({
      revision: 1, state: "prepared", jobId: null, runId: null,
      toolPresenterReady: false, review,
    });
    let publish: ((view: AgentSessionView) => void) | undefined;
    const { host, operations } = await renderAgentic({
      functionTools: tools,
      getAgentSession: vi.fn(async () => durable),
      streamAgentSession: vi.fn(async ({onSnapshot, signal}) => {
        publish = onSnapshot;
        await waitForAbort(signal);
      }),
    });
    const select = host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")!;
    expect(select.value).toBe(SEQUENTIAL_PRESET_ID);
    expect(profileMenuItems(host).find(item => item.dataset.profileId === profile.presetId)?.textContent).not.toContain("Check permissions");
    const legacyQueries = vi.mocked(operations.inspectModelOnlyRunAuthority).mock.calls.length;
    const accountQueries = vi.mocked(operations.listProviderAccountModels!).mock.calls.length;
    selectComposerProfile(host, profile.presetId);
    await waitForToolPermissionRead(tools);
    expect(host.querySelector<HTMLInputElement>('input[type="file"]')!.disabled).toBe(true);
    expect(tools.inspectFunctionToolGrants).toHaveBeenCalledWith(expect.objectContaining({
      presetId: profile.presetId, expectedRevision: profile.revision,
      computerAllowance: 16, delegationLifetimeSeconds: 1800,
    }));
    expect(host.querySelector(".agentic-field--model")).toBeNull();
    expect(operations.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(legacyQueries);
    expect(operations.listProviderAccountModels).toHaveBeenCalledTimes(accountQueries);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Use the selected tool.";
    goal.dispatchEvent(new Event("input", {bubbles: true}));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    await waitFor(() => !send.disabled);
    send.click();
    await waitFor(() => tools.observeInitial.mock.calls.length > 0);
    expect(tools.submit).toHaveBeenCalledTimes(1);
    expect(tools.submit).toHaveBeenCalledWith(expect.objectContaining({
      sessionId: SESSION_ID, presetId: profile.presetId, presetRevision: profile.revision,
      computerAllowance: 16, delegationLifetimeSeconds: 1800, goalTextBlocks: [goal.value || "Use the selected tool."],
    }));
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    const panel = host.querySelector<HTMLElement>(".agentic-tool-consent")!;
    await waitFor(() => !panel.hidden);
    expect(panel.querySelector("pre")?.textContent).toBe(review.rendering);
    expect(panel.querySelector("script")).toBeNull();
    expect(tools.decideInitial).not.toHaveBeenCalled();
    [...panel.querySelectorAll("button")].find(button => button.textContent === "Approve")!.click();
    await waitFor(() => panel.hidden === true);
    expect(tools.decideInitial).toHaveBeenCalledWith(expect.objectContaining({
      sessionId: SESSION_ID, turnId: turn.turnId, reviewId: review.reviewId, decision: "approve",
    }));
    await waitFor(() => publish !== undefined);
    durable = sessionWithTurn(durable, {...turn, state: "completed", revision: 3, outputMessageId: completed.outputMessageId, outputTextBlocks: ["The tool completed."], terminalAt: completed.terminalAt});
    publish!(durable);
    await waitFor(() => host.textContent?.includes("The tool completed."));
    expect(tools.forgetTurn).toHaveBeenCalledWith({sessionId: SESSION_ID, turnId: turn.turnId});
  });

  test("typed-read Profile readiness expires on changed saved defaults and rejects incomplete permission reviews", async () => {
    const tools = functionToolOperations();
    tools.listFunctionToolProfiles.mockResolvedValue({ presets: [{ ...CONVERSATION_TOOL_PROFILE,
      functionToolBindings: CONVERSATION_TOOL_PROFILE.functionToolBindings.map((tool) => ({ ...tool, sourceClass: "typed_capability", effectClass: "read_only" })),
    }], limit: 50, returnedCount: 1, nextAfterPresetId: null });
    tools.inspectFunctionToolGrants.mockResolvedValue(GRANT_REVIEW);
    const defaults = runControlsFixture({ computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null });
    const { host, operations } = await renderAgentic({ functionTools: tools, runControls: defaults.source,
      onOpenFunctionToolProfileDetails: vi.fn(async () => "closed" as const) });
    selectComposerProfile(host, CONVERSATION_TOOL_PROFILE.presetId);
    await waitFor(() => host.textContent?.includes("4 permissions need review"));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Run with these tools.";
    goal.dispatchEvent(new Event("input", {bubbles: true}));
    expect(send.disabled).toBe(true);
    expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    tools.inspectFunctionToolGrants.mockResolvedValue(ACTIVE_GRANT_REVIEW);
    queryButton(host, "Review permissions")!.click();
    await waitFor(() => !send.disabled);
    defaults.publish({ computerAllowance: 8, delegationLifetimeSeconds: 1800, responseOperators: null });
    expect(send.disabled).toBe(false);
    expect(host.querySelector<HTMLDetailsElement>(".agentic-run-details")!.hidden).toBe(true);
    await waitForToolPermissionRead(tools);
    expect(send.disabled).toBe(false);
    tools.inspectFunctionToolGrants.mockResolvedValue({...ACTIVE_GRANT_REVIEW, computerAllowance: 8, requirements: []});
    expect(send.disabled).toBe(false);
    send.click();
    await waitFor(() => host.textContent?.includes("Your message has not been sent"));
    expect(tools.submit).not.toHaveBeenCalled();
  });

  test("tool Profile Send preflight has a separate budget, preserves the goal and fences duplicate sends", async () => {
    const tools = functionToolOperations();
    tools.inspectFunctionToolGrants.mockRejectedValueOnce(new FunctionToolCatalogReadinessError("expired"));
    const { host, operations } = await renderAgentic({ functionTools: tools });
    selectComposerProfile(host, CONVERSATION_TOOL_PROFILE.presetId);
    await waitForToolPermissionRead(tools);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Keep this message until accepted.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    expect(send.disabled).toBe(false);
    expect(host.textContent).not.toContain("No permission action needed");
    expect(tools.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    let ready!: () => void;
    tools.refreshFunctionToolCatalogs.mockReturnValueOnce(new Promise<void>((resolve) => { ready = resolve; }));
    let finishSubmit!: () => void;
    tools.submit.mockReturnValueOnce(new Promise((_resolve, reject) => { finishSubmit = () => reject(new Error("Fixture ends after request inspection")); }));
    vi.useFakeTimers();
    send.click();
    expect(goal.disabled).toBe(true);
    expect(host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.disabled).toBe(true);
    host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await vi.advanceTimersByTimeAsync(0);
    expect(host.querySelector<HTMLDetailsElement>(".agentic-run-details")!.hidden).toBe(true);
    expect(host.textContent).toContain("Checking tools for");
    expect(tools.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
    await vi.advanceTimersByTimeAsync(50_000);
    expect(tools.submit).not.toHaveBeenCalled();
    expect(tools.refreshFunctionToolCatalogs.mock.calls[0]![0].signal?.aborted).toBe(false);
    ready();
    await vi.advanceTimersByTimeAsync(0);
    expect(tools.submit).toHaveBeenCalledOnce();
    expect(tools.inspectFunctionToolGrants).toHaveBeenCalledOnce();
    expect(tools.submit).toHaveBeenCalledWith(expect.objectContaining({
      presetId: CONVERSATION_TOOL_PROFILE.presetId, presetRevision: CONVERSATION_TOOL_PROFILE.revision,
      computerAllowance: 16, delegationLifetimeSeconds: 1800, goalTextBlocks: ["Keep this message until accepted."],
    }));
    await vi.advanceTimersByTimeAsync(44_000);
    expect(tools.submit.mock.calls[0]![0].signal?.aborted).toBe(false);
    finishSubmit();
    await vi.advanceTimersByTimeAsync(0);
    expect(goal.value).toBe("Keep this message until accepted.");
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("a tool permission block exposes only the exact profile review action", async () => {
    const tools = functionToolOperations();
    const defaults = runControlsFixture({ computerAllowance: 8, delegationLifetimeSeconds: 600, responseOperators: ["fixture.filter"] });
    tools.inspectFunctionToolGrants.mockResolvedValue({ ...GRANT_REVIEW, computerAllowance: 8, delegationLifetimeSeconds: 600 });
    const openProfile = vi.fn(), openSettings = vi.fn();
    const { host } = await renderAgentic({ functionTools: tools, runControls: defaults.source,
      onOpenFunctionToolProfileDetails: openProfile, onOpenRunControls: openSettings });
    selectComposerProfile(host, CONVERSATION_TOOL_PROFILE.presetId);
    await waitFor(() => host.textContent?.includes("4 permissions need review"));
    const permissionArea = host.querySelector(".agentic-function-profile")!;
    expect(permissionArea.querySelectorAll("input, textarea")).toHaveLength(0);
    expect(permissionArea.textContent).not.toContain("Response filters");
    expect(permissionArea.textContent).not.toContain("Settings →");
    queryButton(host, "Review permissions")!.click();
    expect(openProfile).toHaveBeenCalledExactlyOnceWith({ presetId: CONVERSATION_TOOL_PROFILE.presetId,
      expectedRevision: CONVERSATION_TOOL_PROFILE.revision, computerAllowance: 8, delegationLifetimeSeconds: 600 });
    expect(queryButton(host, "Run controls")!.hidden).toBe(true);
    expect(openSettings).not.toHaveBeenCalled();
    expect(defaults.refresh).not.toHaveBeenCalled();
    expect(tools.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(tools.submit).not.toHaveBeenCalled();
  });

  test.each(["catalog", "permissions", "cancel", "profile"])("tool Profile %s preflight failure never submits or locks the message as uncertain", async (failure) => {
    const tools = functionToolOperations();
    if (failure === "permissions") tools.listFunctionToolProfiles.mockResolvedValue({ presets: [{ ...CONVERSATION_TOOL_PROFILE,
      functionToolBindings: CONVERSATION_TOOL_PROFILE.functionToolBindings.map((tool) => ({ ...tool, sourceClass: "typed_capability", effectClass: "read_only" })),
    }], limit: 50, returnedCount: 1, nextAfterPresetId: null });
    tools.inspectFunctionToolGrants.mockRejectedValueOnce(new FunctionToolCatalogReadinessError("expired"));
    let invalidate!: (preferred?: string) => void;
    const { host, operations } = await renderAgentic({ functionTools: tools,
      subscribeCoreConfigurationInvalidation(listener) { invalidate = listener; return { dispose() {} }; },
    });
    selectComposerProfile(host, CONVERSATION_TOOL_PROFILE.presetId);
    await waitForToolPermissionRead(tools);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Preserve this goal.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    let finish!: () => void;
    if (failure === "catalog") tools.refreshFunctionToolCatalogs.mockRejectedValueOnce(new FunctionToolCatalogReadinessError("outcome_unknown", "fixture-key"));
    else if (failure === "permissions") tools.inspectFunctionToolGrants.mockResolvedValueOnce(GRANT_REVIEW);
    else tools.refreshFunctionToolCatalogs.mockReturnValueOnce(new Promise<void>((resolve) => { finish = resolve; }));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    send.click();
    await waitFor(() => tools.refreshFunctionToolCatalogs.mock.calls.length === 1);
    if (failure === "cancel") {
      const cancel = queryButton(host, "Cancel tool check")!;
      expect(cancel.closest(".agentic-composer-footer__end")).not.toBeNull();
      expect(cancel.querySelector(".br-icon")).not.toBeNull();
      expect(host.querySelector<HTMLButtonElement>(".agentic-run-action")?.hidden).toBe(true);
      cancel.click();
    }
    if (failure === "profile") {
      invalidate(SEQUENTIAL_PRESET_ID);
    }
    await waitFor(() => host.textContent?.includes("Your message has not been sent"));
    if (finish) { finish(); await Promise.resolve(); await Promise.resolve(); }
    expect(host.querySelector(".agentic-result-card .agentic-notice__message")?.textContent)
      .not.toBe("Your message has not been sent.");
    expect(goal.value).toBe("Preserve this goal.");
    expect(goal.disabled).toBe(false);
    expect(host.textContent).not.toContain("Checking delivery");
    expect(host.textContent).not.toContain("Checking whether your message was received");
    expect(tools.submit).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(tools.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
    if (failure === "catalog") expect(host.textContent).toContain("The tool refresh result is unknown");
  });

  test("contextual tool Profile preflight failure preserves imported attachments", async () => {
    const tools = functionToolOperations();
    const profile = { ...CONVERSATION_TOOL_PROFILE, executionProfile: CONTEXTUAL_FUNCTION_TOOLS } as const;
    tools.listFunctionToolProfiles.mockResolvedValue({ presets: [profile], limit: 50, returnedCount: 1, nextAfterPresetId: null });
    tools.inspectFunctionToolGrants.mockRejectedValue(new Error("Expired catalog"));
    tools.refreshFunctionToolCatalogs.mockRejectedValueOnce(new FunctionToolCatalogReadinessError("authorization_required"));
    const file = new File(["Synthetic context"], "context.txt", { type: "text/plain" });
    const imported = completedArtifactImport(file);
    const importLocalArtifact = vi.fn(async () => imported);
    const { host } = await renderAgentic({ functionTools: tools, importLocalArtifact });
    selectComposerProfile(host, profile.presetId);
    await waitForToolPermissionRead(tools);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Read the attached context.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    const fileInput = host.querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(fileInput, "files", { configurable: true, value: [file] });
    fileInput.dispatchEvent(new Event("change", { bubbles: true }));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    await waitFor(() => importLocalArtifact.mock.calls.length === 1 && !send.disabled);
    send.click();
    await waitFor(() => host.textContent?.includes("Your message has not been sent"));
    expect(goal.value).toBe("Read the attached context.");
    expect(host.textContent).toContain("context.txt");
    expect(importLocalArtifact).toHaveBeenCalledOnce();
    expect(tools.submit).not.toHaveBeenCalled();
  });
});
