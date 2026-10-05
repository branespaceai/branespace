import { describe, expect, test, vi } from "vitest";
import type { PendingInputOperations, PendingInputSnapshot } from "../../../contracts/agents/pendingInputs";
import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { deferred, waitFor, queryButton } from "../interactionFixtures/browser.test.fixture";
import type { AgenticViewOperations } from "../../../contracts/agents/agentic";
import { completedArtifactImport, completedSessionTurn, completedSubmission, emptySession, sessionWithTurn } from "../interactionFixtures/sessions.test.fixture";

const { renderAgentic } = createWorkspaceFixture();
describe("queue integrated into active composer", () => {
  test("a fast accepted turn is read even when its queue receipt is already empty", async () => {
    const first = { ...completedSessionTurn(["hi"], completedSubmission()), state: "running" as const,
      outputMessageId: null, outputTextBlocks: [], terminalAt: null };
    let canonical = sessionWithTurn(emptySession(), first);
    const empty: PendingInputSnapshot = { revision: 0, paused: false, steeringTurnId: null, items: [] };
    const { host } = await renderAgentic({ durableSession: canonical, getAgentSession: async () => canonical,
      pendingInputs: {
        read: async () => empty, edit: async () => empty, control: async () => empty,
        enqueue: async () => {
          canonical = sessionWithTurn(canonical, { ...first, state: "completed", revision: 3 });
          canonical = sessionWithTurn(canonical, { ...completedSessionTurn(["how are you"], completedSubmission()),
            turnId: "4bbbbbbb-0000-4000-8000-000000000004", acceptedEventSequence: 50, latestEventSequence: 52,
            outputTextBlocks: ["Already finished!"] });
          return empty;
        },
      } });
    const goal = host.querySelector<HTMLTextAreaElement>("textarea.agentic-control")!;
    goal.value = "how are you"; goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Add to queue")?.disabled === false);
    queryButton(host, "Add to queue")!.click();
    await waitFor(() => goal.value === "" && host.textContent?.includes("Already finished!"));
    expect(host.querySelectorAll(".agentic-session-message--user")).toHaveLength(2);
  });

  test.each([
    { alreadyFinished: false, inactive: false, failedRead: false },
    { alreadyFinished: true, inactive: false, failedRead: false },
    { alreadyFinished: true, inactive: true, failedRead: true },
  ])("discovers the next queued turn after the previous stream ends: %j", async ({ alreadyFinished, inactive, failedRead }) => {
    const first = { ...completedSessionTurn(["hi"], completedSubmission()), outputTextBlocks: ["Hello!"] };
    const running = { ...first, state: "running" as const, revision: 2,
      outputMessageId: null, outputTextBlocks: [], terminalAt: null };
    let canonical = sessionWithTurn(emptySession(), running);
    let snapshot: PendingInputSnapshot = { revision: 0, paused: false, steeringTurnId: null, items: [] };
    const read = vi.fn(async () => canonical);
    let emit!: Parameters<NonNullable<AgenticViewOperations["streamAgentSession"]>>[0]["onSnapshot"];
    const endStream = deferred<void>();
    const stream = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot, signal }) => {
      emit = onSnapshot;
      await Promise.race([endStream.promise, new Promise<void>(resolve => signal?.addEventListener("abort", () => resolve(), { once: true }))]);
    });
    const { host, controller } = await renderAgentic({ durableSession: canonical, getAgentSession: read,
      streamAgentSession: stream, pendingInputs: {
        read: async () => snapshot,
        enqueue: async ({ command }) => snapshot = { ...snapshot, items: [{ inputId: command.input_id,
          revision: 1, mode: "queue", state: "pending", text: "how are you", turnId: null, reason: null }] },
        edit: async () => snapshot, control: async () => snapshot,
      } });
    const goal = host.querySelector<HTMLTextAreaElement>("textarea.agentic-control")!;
    goal.value = "how are you"; goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Add to queue")?.disabled === false);
    vi.useFakeTimers();
    try {
      queryButton(host, "Add to queue")!.click();
      await vi.advanceTimersByTimeAsync(0);
      expect(goal.value).toBe("");
      expect(stream.mock.calls.length).toBeGreaterThanOrEqual(1);
      canonical = sessionWithTurn(canonical, first);
      emit(canonical); endStream.resolve();
      await vi.advanceTimersByTimeAsync(0);
      expect(host.textContent).toContain("Hello!");
      if (inactive) await controller.deactivate?.();
      const second = { ...first, turnId: "4bbbbbbb-0000-4000-8000-000000000004", submittedTextBlocks: ["how are you"],
        submittedMessageId: "5bbbbbbb-0000-4000-8000-000000000005", outputMessageId: "6bbbbbbb-0000-4000-8000-000000000006",
        acceptedEventSequence: 50, latestEventSequence: 52, outputTextBlocks: ["Doing well!"] };
      canonical = sessionWithTurn(canonical, alreadyFinished ? second : { ...second, state: "running", revision: 2,
        outputTextBlocks: [], outputMessageId: null, terminalAt: null });
      snapshot = { ...snapshot, items: alreadyFinished ? [] : snapshot.items.map(item => ({ ...item,
        state: "running", revision: 2, turnId: second.turnId })) };
      if (failedRead) read.mockRejectedValueOnce(new Error("Temporary read outage"));
      await vi.advanceTimersByTimeAsync(failedRead ? 7_001 : 2_001);
      expect(host.querySelectorAll(".agentic-session-message--user")).toHaveLength(2);
      expect(host.querySelectorAll(".agentic-session-message--user")[1]?.textContent).toContain("how are you");
      if (!alreadyFinished) {
        canonical = sessionWithTurn(canonical, second); snapshot = { ...snapshot, items: [] };
        await vi.advanceTimersByTimeAsync(2_001);
      }
      expect(host.textContent).toContain("Doing well!");
      expect(host.querySelector<HTMLElement>(".agentic-queue")?.hidden).toBe(true);
      const reads = read.mock.calls.length;
      await vi.advanceTimersByTimeAsync(6_000);
      expect(read).toHaveBeenCalledTimes(reads); // Unchanged queue polls do not reread an idle transcript.
      await controller.dispose();
    } finally { vi.useRealTimers(); }
  });

  test("pasted files can enter the next prompt while an ordinary turn is active", async () => {
    const running = { ...completedSessionTurn(["Current job"], completedSubmission()), state: "running" as const,
      outputMessageId: null, outputTextBlocks: [], terminalAt: null };
    let snapshot: PendingInputSnapshot = { revision: 0, paused: false, steeringTurnId: null, items: [] };
    const enqueue = vi.fn<PendingInputOperations["enqueue"]>(async ({ command }) => snapshot = { ...snapshot,
      items: [{ inputId: command.input_id, revision: 1, mode: "queue", state: "pending", text: "Use this file", turnId: null, reason: null }] });
    const { host, operations } = await renderAgentic({ durableSession: sessionWithTurn(emptySession(), running), pendingInputs: {
      read: async () => snapshot, enqueue, edit: async () => snapshot, control: async () => snapshot,
    } });
    const goal = host.querySelector<HTMLTextAreaElement>("textarea.agentic-control")!;
    await waitFor(() => !goal.disabled); goal.value = "Use this file"; goal.dispatchEvent(new Event("input", { bubbles: true }));
    const file = new File(["file bytes"], "queue.txt", { type: "text/plain" });
    const paste = new Event("paste", { bubbles: true, cancelable: true });
    Object.defineProperty(paste, "clipboardData", { value: { files: [file] } }); goal.dispatchEvent(paste);
    await waitFor(() => queryButton(host, "Add to queue")?.disabled === false);
    queryButton(host, "Add to queue")!.click();
    await waitFor(() => enqueue.mock.calls.length === 1);
    const artifact = completedArtifactImport(file).artifact!;
    expect(enqueue.mock.calls[0]![0].command.submission.attachments).toEqual([
      { position: 1, artifact_id: artifact.artifactId, artifact_version_id: artifact.versionId,
        content_object_id: artifact.contentObjectId, display_name: artifact.displayName,
        media_type: artifact.mediaType, size_bytes: artifact.contentSizeBytes },
    ]);
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });
  test("Enter queues captured profile and controls while the active turn keeps running", async () => {
    const running = { ...completedSessionTurn(["Current job"], completedSubmission()), state: "running" as const,
      outputMessageId: null, outputTextBlocks: [], terminalAt: null };
    let snapshot: PendingInputSnapshot = { revision: 0, paused: false, steeringTurnId: null, items: [] };
    const enqueue = vi.fn<PendingInputOperations["enqueue"]>(async o => snapshot = { ...snapshot,
      items: [{ inputId: o.command.input_id, revision: 1, mode: "queue", state: "pending",
        text: "Next task", turnId: null, reason: null }] });
    const pendingInputs: PendingInputOperations = { read: async () => snapshot, enqueue,
      edit: async () => snapshot, control: async () => snapshot };
    const { host, operations } = await renderAgentic({ durableSession: sessionWithTurn(emptySession(), running), pendingInputs });
    const goal = host.querySelector<HTMLTextAreaElement>("textarea.agentic-control")!;
    await waitFor(() => !goal.disabled); goal.value = "Next task"; goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Add to queue")?.disabled === false);
    goal.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await waitFor(() => enqueue.mock.calls.length === 1);
    expect(enqueue.mock.calls[0]![0].command.submission).toMatchObject({ goal: [{ type: "text", text: "Next task" }],
      run_defaults: { response_operators: null } });
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(queryButton(host, "Stop")).toBeTruthy();
    expect(queryButton(host, "Steer current job")?.hidden).toBe(true);
    await waitFor(() => goal.value === "");
    expect(host.querySelector(".agentic-queue__preview")?.textContent).toBe("Next task");
    expect(host.querySelector(".agentic-queue__state")?.textContent).toBe("Waiting");
  });
});
