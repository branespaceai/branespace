import { describe, expect, test, vi } from "vitest";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import type { RoutingSubmission } from "../../../contracts/routing/routingRuns";
import { profile, receipt, routing } from "../interactionFixtures/routing.test.fixture";
import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { queryArtifactContextButton, queryButton, selectComposerProfile, waitFor, deferred, mockObjectUrls } from "../interactionFixtures/browser.test.fixture";
import { completedArtifactImport, completedSessionTurn, completedSubmission, emptySession, functionToolSessionTurn, sessionWithTurn, SESSION_ID } from "../interactionFixtures/sessions.test.fixture";
import { functionToolOperations, toolReview } from "../../../../test-support/functionToolConversation";
import { routingSelectionValue } from "./profiles";
import { COMPOSER_PROFILE_STORAGE_KEY } from "../profiles/preference";
import { runControlsFixture } from "../interactionFixtures/profiles.test.fixture";
import type { PendingInputOperations, PendingInputSnapshot } from "../../../contracts/agents/pendingInputs";

function writeGoal(host: HTMLElement) {
  const goal = host.querySelector<HTMLTextAreaElement>("textarea")!;
  goal.value = "Please help"; goal.dispatchEvent(new Event("input", { bubbles: true })); return goal;
}
async function selectRouter(host: HTMLElement) {
  selectComposerProfile(host, routingSelectionValue(profile.profileId));
  await waitFor(() => host.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden === true);
}

describe("routing in the existing Composer", () => {
  const { renderAgentic, disposeRenderedAgenticViews, disposers } = createWorkspaceFixture();

  test("an idle router captures hi durably and frees the composer before classification", async () => {
    const operations = routing();
    operations.submit.mockResolvedValue(receipt("classifying"));
    let snapshot: PendingInputSnapshot = { revision: 0, paused: false, steeringTurnId: null, items: [] };
    const accepted = deferred<PendingInputSnapshot>();
    const enqueue = vi.fn<PendingInputOperations["enqueue"]>(async ({ command }) => {
      snapshot = { ...snapshot, items: [...snapshot.items, { inputId: command.input_id,
        revision: 1, mode: "queue", state: "pending", text: String((command.submission.goal as { text: string }[])[0]!.text),
        turnId: null, reason: null }] };
      return snapshot.items.length === 1 ? accepted.promise : snapshot;
    });
    const { host, operations: all } = await renderAgentic({ routing: operations, pendingInputs: {
      read: async () => snapshot, enqueue, edit: async () => snapshot, control: async () => snapshot,
    } });
    await selectRouter(host);
    const goal = writeGoal(host); goal.value = "hi";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await waitFor(() => enqueue.mock.calls.length === 1 || operations.submit.mock.calls.length === 1);
    expect(enqueue).toHaveBeenCalledOnce();
    expect(goal.value).toBe("hi"); // No clearing before durable acknowledgement.
    accepted.resolve(snapshot);
    await waitFor(() => goal.value === "" && !goal.disabled);
    expect(host.querySelector(".agentic-queue__preview")?.textContent).toBe("hi");
    goal.value = "how are you"; goal.dispatchEvent(new Event("input", { bubbles: true }));
    goal.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await waitFor(() => enqueue.mock.calls.length === 2 && goal.value === "");
    expect(enqueue.mock.calls.map(([{ command }]) => command)).toMatchObject([
      { family: "routing", submission: { router_profile_id: profile.profileId, expected_revision: profile.revision, goal: [{ text: "hi" }] } },
      { family: "routing", submission: { router_profile_id: profile.profileId, expected_revision: profile.revision, goal: [{ text: "how are you" }] } },
    ]);
    expect(operations.submit).not.toHaveBeenCalled();
    expect(all.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("late routing acceptance preserves the next draft and its pasted file", async () => {
    const operations = routing();
    operations.submit.mockResolvedValue(receipt("classifying"));
    const recovered = deferred<RoutingSubmission | null>();
    operations.recover.mockReturnValue(recovered.promise);
    const snapshot: PendingInputSnapshot = { revision: 0, paused: false, steeringTurnId: null, items: [] };
    const queueReady = deferred<PendingInputSnapshot>();
    const { host, controller, operations: all } = await renderAgentic({ routing: operations, pendingInputs: {
      read: async () => queueReady.promise, enqueue: vi.fn(async () => snapshot),
      edit: async () => snapshot, control: async () => snapshot,
    } });
    await selectRouter(host); const goal = writeGoal(host); queryButton(host, "Send")!.click();
    await waitFor(() => operations.submit.mock.calls.length === 1);
    // A legacy direct receipt can still be in flight when queue support appears.
    queueReady.resolve(snapshot);
    await waitFor(() => !goal.disabled);
    goal.value = "My next draft"; goal.dispatchEvent(new Event("input", { bubbles: true }));
    const file = new File(["next prompt file"], "followup.txt", { type: "text/plain" });
    const paste = new Event("paste", { bubbles: true, cancelable: true });
    Object.defineProperty(paste, "clipboardData", { value: { files: [file] } }); goal.dispatchEvent(paste);
    await waitFor(() => vi.mocked(all.importLocalArtifact).mock.calls.length === 1);
    await waitFor(() => host.querySelector(".agentic-attachment-item") !== null);
    await controller.deactivate?.(); await controller.activate?.();
    await waitFor(() => operations.recover.mock.calls.length > 0);
    recovered.resolve(receipt("submitted"));
    await waitFor(() => !host.textContent?.includes("Choosing a destination Profile…"));
    expect(goal.value).toBe("My next draft");
    expect(host.querySelector(".agentic-attachment-item")?.textContent).toContain("followup.txt");
  });

  test.each(["before", "after"])("discovers a routed turn and approval without revisiting a view left %s its receipt", async timing => {
    const operations = routing();
    const pending = deferred<RoutingSubmission>();
    operations.submit.mockReturnValue(pending.promise);
    const tools = functionToolOperations();
    tools.observeInitial.mockResolvedValueOnce({ state: "prepared", revision: 1, review: toolReview(),
      jobId: null, runId: null, toolPresenterReady: false });
    const turn = functionToolSessionTurn("queued");
    const submitted = { ...receipt("submitted"), selectedTarget: { alias: "tools", family: "agent.run.composition_preset.sequential_function_tools_trusted_host.v1" as const,
      presetId: turn.selection.presetId, presetRevision: turn.selection.presetRevision }, submission: { turn, duplicate: false } };
    const attention = vi.fn();
    let canonical = emptySession();
    const getSession = vi.fn(async () => canonical);
    const { host, controller, context } = await renderAgentic({ routing: operations, functionTools: tools,
      getAgentSession: getSession, onComputerOperationApprovalAttentionChange: attention });
    const title = vi.spyOn(context, "setTitle");
    await selectRouter(host); writeGoal(host); queryButton(host, "Send")!.click();
    await waitFor(() => operations.submit.mock.calls.length === 1);
    vi.useFakeTimers();
    try {
      if (timing === "before") await controller.deactivate?.();
      pending.resolve(receipt("classifying"));
      await vi.advanceTimersByTimeAsync(0);
      if (timing === "after") await controller.deactivate?.();
      canonical = sessionWithTurn(emptySession(), turn);
      operations.recover.mockResolvedValue(submitted);
      await vi.advanceTimersByTimeAsync(10_001);
      expect(operations.recover).toHaveBeenCalled();
      expect(attention.mock.calls.some(([, waiting]) => waiting)).toBe(true);
      expect(tools.observeInitial.mock.calls[0]?.[0].waitMilliseconds).toBe(0);
      expect(getSession.mock.calls.length).toBeGreaterThan(1);
      expect(title).toHaveBeenCalledWith(canonical.summary.title);
      expect(operations.submit).toHaveBeenCalledOnce();
      expect(tools.submit).not.toHaveBeenCalled();
      expect(tools.decideInitial).not.toHaveBeenCalled();
      await controller.dispose();
      const reads = operations.recover.mock.calls.length;
      await vi.advanceTimersByTimeAsync(10_000);
      expect(operations.recover).toHaveBeenCalledTimes(reads);
    } finally { vi.useRealTimers(); }
  });

  test("restores the chosen router in new conversations and checks readiness without replacing an open review", async () => {
    const first = await renderAgentic({ routing: routing() });
    await selectRouter(first.host);
    const value = routingSelectionValue(profile.profileId);
    expect(localStorage.getItem(COMPOSER_PROFILE_STORAGE_KEY)).toBe(value);

    const nextRouting = routing();
    const next = await renderAgentic({ routing: nextRouting });
    expect(next.host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.value).toBe(value);
    expect(nextRouting.profiles.inspectReadiness).toHaveBeenCalledOnce();
    expect(nextRouting.profiles.review).not.toHaveBeenCalled();
    expect(nextRouting.profiles.authorize).not.toHaveBeenCalled();
    expect(nextRouting.submit).not.toHaveBeenCalled();
    await disposeRenderedAgenticViews();

    const restartedRouting = routing();
    restartedRouting.profiles.inspectReadiness.mockResolvedValue({ state: "needs_permission", affectedDestinations: [] });
    const restarted = await renderAgentic({ routing: restartedRouting });
    expect(restarted.host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.value).toBe(value);
    writeGoal(restarted.host);
    expect(queryButton(restarted.host, "Send")?.disabled).toBe(true);
    expect(restarted.host.textContent).toContain("Review routing access");
    expect(restartedRouting.profiles.authorize).not.toHaveBeenCalled();
    expect(restartedRouting.submit).not.toHaveBeenCalled();
    expect(restarted.operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("a failed router catalog read preserves its remembered selection for retry without selecting a destination", async () => {
    const value = routingSelectionValue(profile.profileId);
    localStorage.setItem(COMPOSER_PROFILE_STORAGE_KEY, value);
    const operations = routing();
    operations.profiles.listProfiles.mockRejectedValueOnce(new Error("offline"));
    const { host } = await renderAgentic({ routing: operations });
    expect(host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.value).toBe("");
    expect(localStorage.getItem(COMPOSER_PROFILE_STORAGE_KEY)).toBe(value);
    queryButton(host.querySelector(".agentic-profile-load-notice")!, "Retry")!.click();
    await waitFor(() => host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.value === value);
    expect(operations.submit).not.toHaveBeenCalled();
    expect(operations.profiles.authorize).not.toHaveBeenCalled();
  });

  test("uses the same picker, preserves router selection and displays actual Basic destination", async () => {
    const operations = routing();
    const { host, operations: all } = await renderAgentic({ routing: operations, onOpenRoutingProfileDetails: vi.fn() });
    await selectRouter(host); const goal = writeGoal(host);
    expect(queryButton(host, "Send")?.disabled).toBe(false);
    expect(host.querySelector<HTMLElement>(".agentic-provider-message")?.hidden).toBe(true);
    expect(host.querySelector(".agentic-provider-message")?.textContent).toBe("");
    queryButton(host, "Send")!.click();
    await waitFor(() => operations.submit.mock.calls.length === 1 && goal.value === "");
    expect(operations.submit).toHaveBeenCalledWith(expect.objectContaining({ routerProfileId: "router-one", expectedRevision: "router-revision", goalTextBlocks: ["Please help"], computerAllowance: 16 }));
    expect(all.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(host.querySelector(".agentic-profile-trigger")?.textContent).toBe(profile.displayName);
    expect(host.querySelector(".agentic-session-message__model")?.textContent).toContain(receipt("submitted").submission!.turn.selection.modelId);
    expect(operations.inspectTurn).not.toHaveBeenCalled();
    queryButton(host, "Routing details")!.click();
    await waitFor(() => document.body.textContent?.includes("Routed to “general”"));
    expect(operations.inspectTurn).toHaveBeenCalledOnce();
    expect(localStorage.getItem(COMPOSER_PROFILE_STORAGE_KEY)).toBe(routingSelectionValue(profile.profileId));
  });

  test("an in-flight routing request shows progress rather than an unconfirmed-outcome warning", async () => {
    const operations = routing(); const pending = deferred<RoutingSubmission>();
    operations.submit.mockReturnValue(pending.promise);
    const { host } = await renderAgentic({ routing: operations });
    await selectRouter(host); const goal = writeGoal(host); queryButton(host, "Send")!.click();
    await waitFor(() => operations.submit.mock.calls.length === 1);
    expect(host.textContent).toContain("Choosing a destination Profile…");
    expect(host.textContent).not.toContain("Routing outcome is not confirmed");
    expect(host.querySelector(".agentic-result-card .agentic-notice--warning")).toBeNull();
    expect(goal.disabled).toBe(true); expect(goal.value).toBe("Please help");
    host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    expect(operations.submit).toHaveBeenCalledOnce();
    pending.resolve(receipt("classifying"));
    await waitFor(() => queryButton(host, "Stop routing")?.hidden === false);
    expect(host.textContent).toContain("Choosing a destination Profile…");
    expect(host.textContent).not.toContain("Routing outcome is not confirmed");
    expect(goal.disabled).toBe(true); expect(goal.value).toBe("Please help");
  });

  test("a failed routed follow-up preserves the draft without exposing the prior turn’s technical IDs", async () => {
    const operations = routing();
    const pending = deferred<RoutingSubmission>();
    operations.submit.mockResolvedValueOnce(receipt("submitted")).mockReturnValueOnce(pending.promise);
    const { host, operations: all } = await renderAgentic({ routing: operations });
    await selectRouter(host); const goal = writeGoal(host);
    queryButton(host, "Send")!.click();
    await waitFor(() => goal.value === "" && queryButton(host, "Send")?.disabled === true);
    expect(host.querySelector<HTMLElement>(".agentic-result-card")?.hidden).toBe(true);
    expect(host.querySelector(".agentic-facts")?.textContent).toContain("job-1");

    goal.value = "Find tomorrow’s weather, then generate an image of it.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await waitFor(() => operations.submit.mock.calls.length === 2);
    expect(host.querySelector(".agentic-facts")?.childElementCount).toBe(0);
    pending.resolve({ ...receipt("failed"), reasonCode: "routing_classifier_max_output_tokens" });
    await waitFor(() => !goal.disabled);

    const notice = host.querySelector<HTMLElement>(".agentic-result-card")!;
    expect(notice.hidden).toBe(false);
    expect(notice.querySelector(".agentic-facts")?.childElementCount).toBe(0);
    expect(notice.textContent).toContain("The routing model reached its output limit before choosing a destination. Your draft is preserved.");
    expect(host.querySelector(".agentic-history-card")?.textContent).toContain("real model output");
    expect(goal.value).toBe("Find tomorrow’s weather, then generate an image of it.");
    expect(host.querySelector(".agentic-profile-trigger")?.textContent).toContain("Choose for me");
    expect(operations.submit).toHaveBeenCalledTimes(2);
    expect(operations.recover).not.toHaveBeenCalled();
    expect(all.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("uses adopted function-tool controls without submitting a destination a second time", async () => {
    const operations = routing(); const tools = functionToolOperations();
    const turn = functionToolSessionTurn("queued");
    operations.submit.mockResolvedValue({ ...receipt("submitted"), selectedTarget: { alias: "tools", family: "agent.run.composition_preset.sequential_function_tools_trusted_host.v1", presetId: turn.selection.presetId, presetRevision: turn.selection.presetRevision }, submission: { turn, duplicate: false } });
    const { host } = await renderAgentic({ routing: operations, functionTools: tools });
    await selectRouter(host); writeGoal(host); queryButton(host, "Send")!.click();
    await waitFor(() => tools.observeInitial.mock.calls.length > 0);
    expect(tools.submit).not.toHaveBeenCalled(); expect(operations.submit).toHaveBeenCalledOnce();
    expect(host.querySelector(".agentic-profile-trigger")?.textContent).toContain("Choose for me");
  });

  test.each([1, 2])("sends a routed table request without a file announcement (file count %i)", async count => {
    const operations = routing();
    const artifact = completedArtifactImport(new File(["fixture image"], "forecast.png", { type: "image/png" })).artifact!;
    const files = [artifact, { ...artifact, displayName: "weekly-forecast.png", artifactId: `brane_${"b".repeat(32)}`,
      versionId: `brane_${"c".repeat(32)}`, contentObjectId: "d".repeat(64) }].slice(0, count);
    const completed = completedSessionTurn(["Generate a forecast"], completedSubmission());
    const turn = { ...completed, outputArtifacts: files.map((file, i) => ({ ...file, position: i + 1, sessionId: SESSION_ID, turnId: completed.turnId })) };
    const { host } = await renderAgentic({ routing: operations, durableSession: sessionWithTurn(emptySession(), turn) });
    await selectRouter(host);
    const goal = writeGoal(host);
    goal.value = "Put the data points in a table";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => files.every(file => !!queryArtifactContextButton(host, "Don’t use in next prompt", file.displayName)));
    expect(goal.form!.textContent).not.toMatch(/Your next prompt includes|files included from this conversation|forecast\.png/i);
    expect(goal.form!.querySelector(".agentic-routed-context")).toBeNull();
    expect(queryButton(host, "Use text only")).toBeUndefined();
    expect(goal.value).toBe("Put the data points in a table");
    expect(operations.submit).not.toHaveBeenCalled();
    queryButton(host, "Send")!.click();
    await waitFor(() => operations.submit.mock.calls.length === 1);
    expect(operations.submit.mock.calls[0][0]).toMatchObject({ attachments: files, attachmentEgressConfirmed: true,
      goalTextBlocks: ["Put the data points in a table"] });
  });

  test.each([
    ["routing_target_files_unsupported", "uploaded", "the selected profile accepts text only"],
    ["routing_target_files_unsupported", "inherited", "the selected profile accepts text only"],
    ["routing_target_file_required", "none", "The selected profile requires a file"],
  ] as const)("keeps a draft and offers recovery for %s (%s)", async (reasonCode, fileSource, message) => {
    const operations = routing();
    operations.submit.mockResolvedValue({ ...receipt("failed"), reasonCode });
    const file = new File(["table"], "forecast.txt", { type: "text/plain" });
    const stored = completedArtifactImport(file);
    const priorTurn = completedSessionTurn(["Show the forecast."], completedSubmission());
    const durableSession = fileSource === "inherited"
      ? sessionWithTurn(emptySession(), { ...priorTurn, attachments: [{ ...stored.artifact!, position: 1 }] }) : emptySession();
    const { host } = await renderAgentic({ routing: operations, durableSession, importLocalArtifact: async () => stored });
    await selectRouter(host);
    if (fileSource === "uploaded") {
      const input = host.querySelector<HTMLInputElement>('input[type="file"]')!;
      Object.defineProperty(input, "files", { configurable: true, value: [file] });
      input.dispatchEvent(new Event("change", { bubbles: true }));
      await waitFor(() => host.textContent?.includes("1 file was stored locally"));
    }
    const goal = writeGoal(host);
    queryButton(host, "Send")!.click();
    await waitFor(() => host.textContent?.includes(message));
    const result = host.querySelector<HTMLElement>(".agentic-result")!;
    expect(queryButton(result, "Review routing Profile")).toBeDefined();
    if (reasonCode === "routing_target_files_unsupported") {
      queryButton(result, "Exclude files from next prompt")!.click();
      expect(host.querySelector(".agentic-attachment-item")).toBeNull();
      expect(queryButton(result, "Exclude files from next prompt")).toBeUndefined();
      if (fileSource === "inherited") expect(queryArtifactContextButton(host, "Use in next prompt", file.name)).toBeDefined();
    }
    expect(goal.value).toBe("Please help");
    expect(operations.submit).toHaveBeenCalledOnce();
    expect(operations.recover).not.toHaveBeenCalled();
  });

  test("keeps the ordinary nonempty conversation message requirement with attached files", async () => {
    const operations = routing(); const file = new File(["image fixture"], "drawing.png", { type: "image/png" });
    const objectUrls = mockObjectUrls(); disposers.push(objectUrls.disposable);
    const imported = completedArtifactImport(file);
    const { host } = await renderAgentic({ routing: operations, importLocalArtifact: async () => imported });
    await selectRouter(host);
    const input = host.querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(input, "files", { configurable: true, value: [file] });
    input.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => host.textContent?.includes("1 file was stored locally"));
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await Promise.resolve();
    expect(operations.submit).not.toHaveBeenCalled();
    writeGoal(host); queryButton(host, "Send")!.click();
    await waitFor(() => operations.submit.mock.calls.length === 1);
    expect(operations.submit).toHaveBeenCalledWith(expect.objectContaining({ goalTextBlocks: ["Please help"],
      attachments: [imported.artifact], attachmentEgressConfirmed: true }));
  });

  test("lost acknowledgement locks the original draft, ignores another turn and recovers without resending", async () => {
    const operations = routing();
    operations.submit.mockRejectedValue(new ApiClientError("lost", "network"));
    let visible = emptySession();
    vi.useFakeTimers();
    const mounted = renderAgentic({ routing: operations, getAgentSession: async () => visible,
      streamAgentSession: async ({ onSnapshot }) => onSnapshot(visible) });
    await vi.advanceTimersByTimeAsync(250); const { host } = await mounted;
    selectComposerProfile(host, routingSelectionValue(profile.profileId)); await vi.advanceTimersByTimeAsync(0);
    const goal = writeGoal(host); queryButton(host, "Send")!.click(); await vi.advanceTimersByTimeAsync(0);
    expect(goal.disabled).toBe(true); expect(goal.value).toBe("Please help");
    expect(host.textContent).toContain("Routing outcome is not confirmed. Checking the original request");
    visible = sessionWithTurn(visible, { ...receipt("submitted").submission!.turn, turnId: "another-turn" });
    await vi.advanceTimersByTimeAsync(3_000);
    expect(goal.value).toBe("Please help"); expect(goal.disabled).toBe(true);
    expect(host.textContent).toContain("Routing outcome is not confirmed. Checking the original request");
    expect(operations.submit).toHaveBeenCalledOnce();
    operations.recover.mockResolvedValue(receipt("classifying"));
    await vi.advanceTimersByTimeAsync(3_000);
    expect(host.textContent).toContain("Choosing a destination Profile…");
    expect(host.textContent).not.toContain("Routing outcome is not confirmed");
    expect(goal.value).toBe("Please help"); expect(goal.disabled).toBe(true);
    operations.recover.mockResolvedValue(receipt("submitted"));
    await vi.advanceTimersByTimeAsync(3_000);
    expect(goal.value).toBe(""); expect(operations.submit).toHaveBeenCalledOnce();
    expect(host.querySelector(".agentic-profile-trigger")?.textContent).toContain("Choose for me");
  });

  test("a missing receipt pauses automatic checks and lets the user recheck the original message", async () => {
    vi.useFakeTimers();
    const operations = routing();
    operations.submit.mockRejectedValue(new ApiClientError("Unavailable", "http", 503));
    operations.recover.mockRejectedValue(new ApiClientError("Missing", "http", 404));
    const mounted = renderAgentic({ routing: operations });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await mounted;
    selectComposerProfile(host, routingSelectionValue(profile.profileId));
    await vi.advanceTimersByTimeAsync(0);
    const goal = writeGoal(host);
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(30_000);
    const recheck = queryButton(host, "Check again");
    expect(recheck).toBeDefined();
    expect(operations.recover).toHaveBeenCalledTimes(3);
    expect(goal.value).toBe("Please help");
    expect(goal.disabled).toBe(true);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(operations.recover).toHaveBeenCalledTimes(3);

    recheck!.click();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(operations.recover).toHaveBeenCalledTimes(4);
    operations.recover.mockResolvedValue(receipt("classifying"));
    queryButton(host, "Check again")!.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(host.textContent).toContain("Choosing a destination Profile");
    operations.recover.mockResolvedValue(receipt("submitted"));
    await vi.advanceTimersByTimeAsync(3_000);
    expect(goal.value).toBe("");
    expect(operations.submit).toHaveBeenCalledOnce();
    expect(operations.cancel).not.toHaveBeenCalled();
  });

  test("cancels a classified attempt once and keeps its draft", async () => {
    const operations = routing(); operations.submit.mockResolvedValue(receipt("classifying"));
    const { host } = await renderAgentic({ routing: operations });
    await selectRouter(host); const goal = writeGoal(host); queryButton(host, "Send")!.click();
    await waitFor(() => queryButton(host, "Stop routing")?.hidden === false);
    queryButton(host, "Stop routing")!.click();
    await waitFor(() => operations.cancel.mock.calls.length === 1 && !goal.disabled);
    expect(operations.cancel).toHaveBeenCalledWith(expect.objectContaining({ attemptId: "attempt", sessionId: SESSION_ID }));
    expect(goal.value).toBe("Please help"); expect(operations.submit).toHaveBeenCalledOnce();
  });

  test("requires routing access review and never authorizes from the picker", async () => {
    const operations = routing();
    operations.profiles.inspectReadiness.mockResolvedValue({ state: "needs_permission", affectedDestinations: [] });
    const open = vi.fn(async () => "closed" as const);
    const { host } = await renderAgentic({ routing: operations, onOpenRoutingProfileDetails: open });
    await selectRouter(host); writeGoal(host);
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(host.querySelector<HTMLElement>(".agentic-provider-message")?.hidden).toBe(false);
    expect(host.textContent).toContain("Review routing access and destination Profiles before sending.");
    operations.profiles.inspectReadiness.mockResolvedValue({ state: "available", affectedDestinations: [] });
    queryButton(host, "Review routing Profile")!.click();
    await waitFor(() => open.mock.calls.length === 1 && queryButton(host, "Send")?.disabled === false);
    expect(host.querySelector<HTMLElement>(".agentic-provider-message")?.hidden).toBe(true);
    expect(host.querySelector(".agentic-provider-message")?.textContent).toBe("");
    expect(operations.profiles.authorize).not.toHaveBeenCalled(); expect(operations.submit).not.toHaveBeenCalled();
  });

  test("points to the destination selection when routing access is allowed but a saved destination changed", async () => {
    const operations = routing();
    operations.profiles.inspectReadiness.mockResolvedValue({ state: "configuration_changed", affectedDestinations: [] });
    const open = vi.fn(async () => "closed" as const);
    const { host } = await renderAgentic({ routing: operations, onOpenRoutingProfileDetails: open });
    await selectRouter(host); const goal = writeGoal(host);
    await waitFor(() => host.textContent?.includes("Update this router’s destination selection before sending."));
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    queryButton(host, "Review routing Profile")!.click();
    await waitFor(() => open.mock.calls.length === 1);
    expect(goal.value).toBe("Please help");
    expect(operations.profiles.authorize).not.toHaveBeenCalled(); expect(operations.submit).not.toHaveBeenCalled();
  });

  test("a changed tool names its destination and keeps the prompt until the repaired router is current", async () => {
    const operations = routing();
    operations.profiles.inspectReadiness.mockResolvedValue({ state: "destination_tools_changed", affectedDestinations: ["Research agent"], repairPluginIds: ["example.crm"] });
    const open = vi.fn(async () => "closed" as const);
    const { host } = await renderAgentic({ routing: operations, onOpenRoutingProfileDetails: open });
    await selectRouter(host); const draft = writeGoal(host);
    await waitFor(() => host.textContent?.includes("Review the tools used by Research agent before sending."));
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    operations.profiles.inspectReadiness.mockResolvedValue({ state: "available", affectedDestinations: [] });
    queryButton(host, "Review update changes")!.click();
    await waitFor(() => open.mock.calls.length === 1 && queryButton(host, "Send")?.disabled === false);
    expect(draft.value).toBe("Please help");
    expect(open).toHaveBeenCalledWith({ profileId: profile.profileId, expectedRevision: profile.revision, repairPluginIds: ["example.crm"] });
    expect(operations.profiles.inspectReadiness).toHaveBeenCalledWith(expect.objectContaining({ profileId: profile.profileId, expectedRevision: profile.revision }));
    expect(operations.profiles.review).not.toHaveBeenCalled();
    expect(operations.submit).not.toHaveBeenCalled();
  });

  test("a failed catalog refresh retains the router as unavailable instead of choosing an executable", async () => {
    const operations = routing(); let invalidate!: () => void;
    const { host } = await renderAgentic({ routing: operations,
      subscribeCoreConfigurationInvalidation(listener) { invalidate = listener; return { dispose() {} }; } });
    await selectRouter(host); writeGoal(host);
    operations.profiles.listProfiles.mockRejectedValue(new Error("catalog unavailable"));
    invalidate();
    await waitFor(() => host.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden === true);
    expect(host.querySelector(".agentic-profile-trigger")?.textContent).toContain("Choose for me");
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(operations.submit).not.toHaveBeenCalled();
  });

  test("cancelling the controls read prevents routing even when its late result arrives", async () => {
    const operations = routing();
    const controls = runControlsFixture({ computerAllowance: 4, delegationLifetimeSeconds: 600, responseOperators: null });
    const read = deferred<NonNullable<ReturnType<typeof controls.source.getSnapshot>>>();
    controls.refresh.mockReturnValue(read.promise);
    const { host } = await renderAgentic({ routing: operations, runControls: controls.source });
    await selectRouter(host); const goal = writeGoal(host); queryButton(host, "Send")!.click();
    await waitFor(() => queryButton(host, "Cancel controls check")?.hidden === false);
    queryButton(host, "Cancel controls check")!.click();
    read.resolve(controls.source.getSnapshot()!);
    await waitFor(() => !goal.disabled);
    expect(goal.value).toBe("Please help"); expect(operations.submit).not.toHaveBeenCalled();
  });

  test("missing run controls offer recovery and never submit using guessed limits", async () => {
    const operations = routing(); const open = vi.fn();
    const { host } = await renderAgentic({ routing: operations, runControls: undefined, onOpenRunControls: open });
    await selectRouter(host); writeGoal(host); queryButton(host, "Send")!.click();
    expect(host.textContent).toContain("Run controls are unavailable");
    queryButton(host, "Open Run controls")!.click();
    expect(open).toHaveBeenCalledOnce(); expect(operations.submit).not.toHaveBeenCalled();
  });

  test("unknown cancellation is not repeated and remains fenced during receipt recovery", async () => {
    const operations = routing(); operations.submit.mockResolvedValue(receipt("classifying"));
    operations.cancel.mockRejectedValue(new ApiClientError("lost cancel", "network"));
    const { host } = await renderAgentic({ routing: operations });
    await selectRouter(host); const goal = writeGoal(host); queryButton(host, "Send")!.click();
    await waitFor(() => queryButton(host, "Stop routing")?.hidden === false);
    queryButton(host, "Stop routing")!.click();
    await waitFor(() => operations.cancel.mock.calls.length === 1);
    expect(goal.disabled).toBe(true); expect(goal.value).toBe("Please help");
    host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await Promise.resolve();
    expect(operations.submit).toHaveBeenCalledOnce(); expect(operations.cancel).toHaveBeenCalledOnce();
  });

  test.each([null, "routing_execution_unavailable", "routing_catalog_outcome_unknown"])("terminal uncertainty %s stops polling and requires explicit acknowledgement", async reasonCode => {
    const operations = routing(); operations.submit.mockResolvedValue({ ...receipt("outcome_unknown"), reasonCode });
    const catalogOnly = reasonCode === "routing_catalog_outcome_unknown";
    const expectedMessage = catalogOnly ? "The tool refresh could not be confirmed. Your message has not been sent to the selected profile." : "A turn may have started";
    let visible = emptySession();
    vi.useFakeTimers(); const mounted = renderAgentic({ routing: operations, getAgentSession: async () => visible,
      streamAgentSession: async ({ onSnapshot }) => onSnapshot(visible) });
    await vi.advanceTimersByTimeAsync(250); const { host, controller } = await mounted;
    selectComposerProfile(host, routingSelectionValue(profile.profileId)); await vi.advanceTimersByTimeAsync(0);
    const goal = writeGoal(host); queryButton(host, "Send")!.click(); await vi.advanceTimersByTimeAsync(0);
    expect(goal.disabled).toBe(true); expect(goal.value).toBe("Please help");
    expect(host.textContent).toContain(expectedMessage);
    if (catalogOnly) {
      expect(host.textContent).not.toContain("A turn may have started");
      expect(host.textContent).toContain("Review the connection’s Tools setup");
    } else expect(host.textContent).not.toContain("Your message has not been sent");
    await vi.advanceTimersByTimeAsync(10_000);
    expect(operations.recover).not.toHaveBeenCalled(); expect(operations.submit).toHaveBeenCalledOnce();
    visible = sessionWithTurn(visible, { ...receipt("submitted").submission!.turn, turnId: "unrelated-refreshed-turn" });
    await controller.deactivate?.(); await controller.activate?.(); await vi.advanceTimersByTimeAsync(0);
    expect(host.textContent).toContain(expectedMessage);
    expect(host.querySelector<HTMLElement>(".agentic-result-card")?.hidden).toBe(false);
    expect(queryButton(host, "Keep draft and stop checking")).toBeDefined();
    queryButton(host, "Keep draft and stop checking")!.click(); await vi.advanceTimersByTimeAsync(0);
    expect(operations.acknowledgeUnknown).toHaveBeenCalledExactlyOnceWith({ sessionId: SESSION_ID, attemptId: "attempt" });
    expect(goal.disabled).toBe(false); expect(goal.value).toBe("Please help");
    expect(operations.submit).toHaveBeenCalledOnce();
    operations.submit.mockResolvedValue(receipt("submitted"));
    queryButton(host, "Send")!.click(); await vi.advanceTimersByTimeAsync(0);
    expect(operations.submit).toHaveBeenCalledTimes(2); expect(goal.value).toBe("");
  });

  test.each([
    ["failed", "routing_target_authorization_required", "The selected profile needs permission for this message’s model, conversation context or tools."],
    ["failed", "routing_target_authorization_unavailable", "The selected profile’s permissions could not be checked."],
    ["failed", "routing_catalog_authorization_required", "The selected profile needs permission to refresh its tools."],
    ["failed", "routing_catalog_tools_changed", "The selected profile’s tools changed."],
    ["failed", "routing_catalog_unavailable", "The selected profile’s tools could not be prepared."],
    ["failed", "routing_catalog_preparation_expired", "The tool check did not finish within its time limit."],
    ["cancelled", "routing_catalog_cancelled", "Tool preparation stopped."],
  ] as const)("shows known destination preparation %s/%s with review instead of automatic retry", async (state, reasonCode, message) => {
    const operations = routing(), open = vi.fn(async () => "closed" as const);
    operations.submit.mockResolvedValue({ ...receipt(state), reasonCode });
    const { host, operations: all } = await renderAgentic({ routing: operations, onOpenRoutingProfileDetails: open });
    await selectRouter(host); const goal = writeGoal(host); queryButton(host, "Send")!.click();
    await waitFor(() => host.textContent?.includes(message));
    expect(host.textContent).toContain("Your message has not been sent to the selected profile.");
    expect(host.textContent).not.toContain("A turn may have started");
    expect(queryButton(host, "Keep draft and stop checking")).toBeUndefined();
    expect(goal.disabled).toBe(false); expect(goal.value).toBe("Please help");
    queryButton(host, "Review routing Profile")!.click(); await waitFor(() => open.mock.calls.length === 1);
    expect(operations.submit).toHaveBeenCalledOnce(); expect(operations.recover).not.toHaveBeenCalled();
    expect(operations.profiles.authorize).not.toHaveBeenCalled(); expect(all.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test.each([
    ["routing_target_storage_busy", "It did not start a turn"],
    ["routing_storage_busy", "waiting for database access"],
    ["routing_unavailable", "before choosing a destination"],
    ["routing_classifier_unavailable", "could not get a decision"],
  ])("explains %s while keeping the routed draft available to send", async (reasonCode, message) => {
    const operations = routing();
    operations.submit.mockResolvedValue({ ...receipt("failed"), reasonCode });
    const { host } = await renderAgentic({ routing: operations });
    await selectRouter(host);
    const goal = writeGoal(host);
    queryButton(host, "Send")!.click();
    await waitFor(() => host.textContent?.includes(message));
    expect(goal.disabled).toBe(false);
    expect(goal.value).toBe("Please help");
    expect(operations.submit).toHaveBeenCalledOnce();
    expect(operations.recover).not.toHaveBeenCalled();
  });

  test("unknown catalog-shaped reasons retain the generic outcome warning", async () => {
    const operations = routing();
    operations.submit.mockResolvedValue({ ...receipt("outcome_unknown"), reasonCode: "routing_catalog_unavailable" });
    const { host } = await renderAgentic({ routing: operations });
    await selectRouter(host); const goal = writeGoal(host); queryButton(host, "Send")!.click();
    await waitFor(() => host.textContent?.includes("A turn may have started"));
    expect(host.textContent).not.toContain("Your message has not been sent to the selected profile.");
    expect(goal.disabled).toBe(true); expect(goal.value).toBe("Please help");
    expect(operations.submit).toHaveBeenCalledOnce(); expect(operations.acknowledgeUnknown).not.toHaveBeenCalled();
  });

  test("a disposed view never accepts a late routing receipt or starts tool controls", async () => {
    const operations = routing(); const pending = deferred<RoutingSubmission>(); operations.submit.mockReturnValue(pending.promise);
    const tools = functionToolOperations(); const { host } = await renderAgentic({ routing: operations, functionTools: tools });
    await selectRouter(host); const goal = writeGoal(host); queryButton(host, "Send")!.click();
    await waitFor(() => operations.submit.mock.calls.length === 1);
    await disposeRenderedAgenticViews(); pending.resolve(receipt("submitted")); await Promise.resolve();
    expect(goal.value).toBe("Please help"); expect(tools.observeInitial).not.toHaveBeenCalled();
  });
});
