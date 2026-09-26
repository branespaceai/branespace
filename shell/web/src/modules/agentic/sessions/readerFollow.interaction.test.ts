import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { completedSessionTurn, completedSubmission, sessionWithTurn, emptySession, sessionActivity } from "../interactionFixtures/sessions.test.fixture";
import type { AgentSessionTurn, AgentSessionView, AgentSessionActivity, AgenticViewOperations } from "../../../contracts/agents/agentic";
import { waitForAbort, waitFor, flushAnimationFrames, deferred, waitForElement, queryButton, flushMicrotasks } from "../interactionFixtures/browser.test.fixture";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic } = createWorkspaceFixture();


  test("follows live conversation growth until the reader deliberately scrolls away", async () => {
    const completed = completedSessionTurn(
      ["Keep the newest work visible."],
      completedSubmission(),
    );
    const running: AgentSessionTurn = {
      ...completed,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    let emitSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
    let emitActivity: ((activity: AgentSessionActivity) => void) | undefined;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onSnapshot, onActivity, signal }) => {
      emitSnapshot = onSnapshot;
      emitActivity = onActivity;
      await waitForAbort(signal);
    });
    const frames: FrameRequestCallback[] = [];
    const requestAnimationFrame = vi
      .spyOn(window, "requestAnimationFrame")
      .mockImplementation((callback) => {
        frames.push(callback);
        return frames.length;
      });
    const cancelAnimationFrame = vi
      .spyOn(window, "cancelAnimationFrame")
      .mockImplementation(() => undefined);
    try {
      const { host } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), running),
        streamAgentSession,
      });
      await waitFor(() => streamAgentSession.mock.calls.length === 1);
      const reader = host.querySelector<HTMLElement>(".agentic-reader")!;
      let scrollHeight = 1_000;
      let clientHeight = 400;
      let scrollTop = 600;
      Object.defineProperties(reader, {
        scrollHeight: { configurable: true, get: () => scrollHeight },
        clientHeight: { configurable: true, get: () => clientHeight },
        scrollTop: {
          configurable: true,
          get: () => scrollTop,
          set: (value: number) => {
            scrollTop = value;
          },
        },
      });
      reader.dispatchEvent(new Event("scroll"));
      flushAnimationFrames(frames);

      scrollHeight = 1_200;
      emitActivity?.(sessionActivity(running.turnId, 1, "First live update."));
      await flushMicrotasks();
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(1_200);

      scrollTop = 200;
      reader.dispatchEvent(new Event("scroll"));
      scrollHeight = 1_400;
      emitActivity?.(sessionActivity(running.turnId, 2, "Second live update."));
      await flushMicrotasks();
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(200);

      scrollTop = scrollHeight - clientHeight;
      reader.dispatchEvent(new Event("scroll"));
      scrollHeight = 1_600;
      emitActivity?.(sessionActivity(running.turnId, 3, "Third live update."));
      await flushMicrotasks();
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(1_600);

      scrollHeight = 1_800;
      emitSnapshot?.(sessionWithTurn(emptySession(), completed));
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(1_800);
    } finally {
      requestAnimationFrame.mockRestore();
      cancelAnimationFrame.mockRestore();
    }
  });

  test("does not mistake a delayed programmatic scroll event for a deliberate scroll during rapid live growth", async () => {
    const completed = completedSessionTurn(
      ["Keep rapid progress visible."],
      completedSubmission(),
    );
    const running: AgentSessionTurn = {
      ...completed,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    let emitActivity: ((activity: AgentSessionActivity) => void) | undefined;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onActivity, signal }) => {
      emitActivity = onActivity;
      await waitForAbort(signal);
    });
    const frames: FrameRequestCallback[] = [];
    const requestAnimationFrame = vi
      .spyOn(window, "requestAnimationFrame")
      .mockImplementation((callback) => {
        frames.push(callback);
        return frames.length;
      });
    const cancelAnimationFrame = vi
      .spyOn(window, "cancelAnimationFrame")
      .mockImplementation(() => undefined);
    try {
      const { host } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), running),
        streamAgentSession,
      });
      await waitFor(() => streamAgentSession.mock.calls.length === 1);
      const reader = host.querySelector<HTMLElement>(".agentic-reader")!;
      let scrollHeight = 1_000;
      const clientHeight = 400;
      let scrollTop = 600;
      Object.defineProperties(reader, {
        scrollHeight: { configurable: true, get: () => scrollHeight },
        clientHeight: { configurable: true, get: () => clientHeight },
        scrollTop: {
          configurable: true,
          get: () => scrollTop,
          set: (value: number) => {
            scrollTop = Math.min(value, scrollHeight - clientHeight);
          },
        },
      });
      reader.dispatchEvent(new Event("scroll"));
      flushAnimationFrames(frames);

      scrollHeight = 1_200;
      emitActivity?.(sessionActivity(running.turnId, 1, "First rapid update."));
      await flushMicrotasks();
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(800);

      // The browser has not yet delivered the event caused by the preceding
      // programmatic scroll. More streamed content arrives first.
      scrollHeight = 1_600;
      emitActivity?.(sessionActivity(running.turnId, 2, "Second rapid update."));
      await flushMicrotasks();
      reader.dispatchEvent(new Event("scroll"));
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(1_200);

      // A genuinely different scroll position remains explicit user intent.
      scrollTop = 300;
      reader.dispatchEvent(new Event("scroll"));
      scrollHeight = 1_800;
      emitActivity?.(sessionActivity(running.turnId, 3, "Third rapid update."));
      await flushMicrotasks();
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(300);
    } finally {
      requestAnimationFrame.mockRestore();
      cancelAnimationFrame.mockRestore();
    }
  });

  test("a new send resumes following but never overrides a later deliberate scroll", async () => {
    const submission = deferred<{
      readonly turn: AgentSessionTurn;
      readonly duplicate: boolean;
    }>();
    const submitAgentSessionTurn = vi.fn<
      NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>
    >(() => submission.promise);
    const frames: FrameRequestCallback[] = [];
    const requestAnimationFrame = vi
      .spyOn(window, "requestAnimationFrame")
      .mockImplementation((callback) => {
        frames.push(callback);
        return frames.length;
      });
    const cancelAnimationFrame = vi
      .spyOn(window, "cancelAnimationFrame")
      .mockImplementation(() => undefined);
    try {
      const { host } = await renderAgentic({ submitAgentSessionTurn });
      const reader = host.querySelector<HTMLElement>(".agentic-reader")!;
      let scrollHeight = 1_000;
      const clientHeight = 400;
      let scrollTop = 100;
      Object.defineProperties(reader, {
        scrollHeight: { configurable: true, get: () => scrollHeight },
        clientHeight: { configurable: true, get: () => clientHeight },
        scrollTop: {
          configurable: true,
          get: () => scrollTop,
          set: (value: number) => {
            scrollTop = value;
          },
        },
      });
      reader.dispatchEvent(new Event("scroll"));
      flushAnimationFrames(frames);
      const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
      goal.value = "Start a new turn.";
      goal.dispatchEvent(new Event("input", { bubbles: true }));
      await waitFor(() => queryButton(host, "Send")?.disabled === false);
      queryButton(host, "Send")?.click();
      await flushMicrotasks();
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(1_000);

      scrollTop = 100;
      reader.dispatchEvent(new Event("scroll"));
      scrollHeight = 1_200;
      const turn = completedSessionTurn(
        ["Start a new turn."],
        completedSubmission(),
      );
      submission.resolve({ turn, duplicate: false });
      await flushMicrotasks();
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(100);
    } finally {
      requestAnimationFrame.mockRestore();
      cancelAnimationFrame.mockRestore();
    }
  });
});
