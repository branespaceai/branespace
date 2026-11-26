import { afterEach, describe, expect, test, vi } from "vitest";
import type { AgentSessionTurn, AgentSessionView } from "../../../contracts/agents/agentic";
import type { PendingInput, PendingInputOperations, PendingInputSnapshot } from "../../../contracts/agents/pendingInputs";
import { runControlsFixture } from "../../../modules/agentic/interactionFixtures/profiles.test.fixture";
import { profile, routing } from "../../../modules/agentic/interactionFixtures/routing.test.fixture";
import { testSessionOperations } from "../../../modules/agentic/interactionFixtures/workspace.test.fixture";
import { COMPOSER_PROFILE_STORAGE_KEY } from "../../../modules/agentic/profiles/preference";
import { routingSelectionValue } from "../../../modules/agentic/routing/profiles";
import { AgentSessionSummaryBroker } from "../sessions/agentSessionSummaryBroker";
import {
  agenticHost, agenticViewOperationsForSessions, bindAgenticView, deferred, numberedAgentSession,
  renderWorkspace, sessionWorkspace, setupWorkspaceFixtures, waitFor, waitForElement,
} from "./workspaceFixtures";

const spinner = ".workspace-tab__activity";
const emptyQueue: PendingInputSnapshot = { revision: 0, paused: false, steeringTurnId: null, items: [] };

function controls() {
  return runControlsFixture({ computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null });
}

async function sendPrompt(tab: HTMLButtonElement, text: string) {
  tab.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  await waitFor(() => tab.getAttribute("aria-selected") === "true");
  const panel = document.getElementById(tab.getAttribute("aria-controls")!)!;
  const goal = await waitForElement<HTMLTextAreaElement>(panel, "textarea.agentic-control:not(:disabled)");
  goal.value = text;
  goal.dispatchEvent(new Event("input", { bubbles: true }));
  const send = await waitForElement<HTMLButtonElement>(panel, "button[type=submit]:not(:disabled)");
  expect(tab.querySelector(spinner)).toBeNull();
  send.click();
  expect(tab.querySelector(spinner)).not.toBeNull();
  expect(tab.getAttribute("aria-label")).toContain("Sending prompt");
}

describe("conversation tab progress", () => {
  setupWorkspaceFixtures();
  afterEach(() => localStorage.removeItem(COMPOSER_PROFILE_STORAGE_KEY));

  test("a restored tab receives the latest catalog summary for its own conversation", () => {
    const catalog = new AgentSessionSummaryBroker();
    const first = numberedAgentSession(1).summary;
    const second = numberedAgentSession(2).summary;
    const notify = vi.fn();
    catalog.publish([first, second]);
    const subscription = catalog.subscribe(second.sessionId, notify);
    expect(notify).toHaveBeenCalledExactlyOnceWith(second);
    catalog.publish([{ ...first, revision: first.revision + 1 }, second]);
    expect(notify).toHaveBeenCalledOnce();
    subscription.dispose();
  });

  test("three routed prompts show progress immediately and settle independently across tab switches", async () => {
    const chats = [1, 2, 3, 4].map(index => ({
      session: numberedAgentSession(index), admission: deferred<PendingInput["state"]>(), queue: emptyQueue,
    }));
    const chatFor = (id: string) => chats.find(chat => chat.session.summary.sessionId === id)!;
    const sessions = chats.map(chat => chat.session);
    sessionWorkspace.listAgentSessions = async () => ({ sessions: sessions.map(view => view.summary) });
    const enqueue = vi.fn<PendingInputOperations["enqueue"]>(async ({ sessionId, command }) => {
      const chat = chatFor(sessionId);
      const state = await chat.admission.promise;
      return chat.queue = {
        revision: 1, paused: state === "held", steeringTurnId: null,
        items: [{ inputId: command.input_id, mode: "queue", revision: 1, state,
          text: "Queued message", turnId: null, reason: state === "held" ? "routing_failed" : null }],
      };
    });
    bindAgenticView.mockReturnValue({
      ...agenticViewOperationsForSessions(sessions),
      listSequentialCompositionPresets: async () => ({ defaultPresetId: null, presets: [] }),
      routing: routing(),
      pendingInputs: { read: async ({ sessionId }) => chatFor(sessionId).queue, enqueue, edit: vi.fn(), control: vi.fn() },
    });
    localStorage.setItem(COMPOSER_PROFILE_STORAGE_KEY, routingSelectionValue(profile.profileId));
    const { host } = renderWorkspace(agenticHost(), { runControls: controls().source });
    await waitFor(() => host.querySelectorAll("[role=tab]").length === 4);
    const tabs = chats.map(({ session }) => host.querySelector<HTMLButtonElement>(
      `[role=tab][aria-label="${session.summary.title}"]`,
    )!);

    for (const [index, tab] of tabs.slice(0, 3).entries()) {
      await sendPrompt(tab, `Message for chat ${index + 1}`);
      expect(tabs.map(tab => Boolean(tab.querySelector(spinner)))).toEqual(tabs.map((_, i) => i <= index));
    }
    chats[0]!.admission.resolve("pending");
    chats[1]!.admission.resolve("dispatching");
    chats[2]!.admission.resolve("held");
    await waitFor(() => tabs[0]!.getAttribute("aria-label")?.includes("Prompt queued") &&
      tabs[1]!.getAttribute("aria-label")?.includes("Starting prompt") && !tabs[2]!.querySelector(spinner));
    expect(tabs[2]!.getAttribute("aria-selected")).toBe("true");
    expect(tabs[3]!.querySelector(spinner)).toBeNull();

    // Both transitions arrive while the held conversation is still selected.
    chats[0]!.queue = { ...chats[0]!.queue, revision: 2, paused: true };
    const second = sessions[1]!;
    const turn = { ...second.turns[0]!, turnId: crypto.randomUUID(), state: "running" as const,
      acceptedEventSequence: 13, latestEventSequence: 14, outputMessageId: null, outputTextBlocks: [], terminalAt: null };
    const working = { ...second, turns: [...second.turns, turn], summary: { ...second.summary, turnCount: 2,
      revision: second.summary.revision + 1, activeTurnId: turn.turnId, activeTurnState: turn.state,
      latestTurnId: turn.turnId, latestTurnState: turn.state } };
    sessions[1] = working;
    chats[1]!.queue = { ...chats[1]!.queue, revision: 2,
      items: chats[1]!.queue.items.map(item => ({ ...item, revision: 2, state: "running", turnId: turn.turnId })) };
    window.dispatchEvent(new Event("focus"));
    await waitFor(() => !tabs[0]!.querySelector(spinner) && tabs[1]!.getAttribute("aria-label")?.includes("Working in Core"));
    expect(tabs[1]!.querySelectorAll(spinner)).toHaveLength(1);
    sessions[1] = { ...working, summary: { ...working.summary, revision: working.summary.revision + 1,
      activeTurnId: null, activeTurnState: null, latestTurnState: "completed" },
      turns: [...second.turns, { ...turn, state: "completed", revision: turn.revision + 1, latestEventSequence: 15 }] };
    chats[1]!.queue = { ...emptyQueue, revision: 3 };
    window.dispatchEvent(new Event("focus"));
    await waitFor(() => host.querySelector(spinner) === null);
    expect(enqueue).toHaveBeenCalledTimes(3);
  });

  test.each(["receipt first", "completion first"])("direct sends settle after failed checks and out-of-order updates (%s)", async order => {
    const session = numberedAgentSession(1);
    sessionWorkspace.listAgentSessions = async () => ({ sessions: [session.summary] });
    const accepted = deferred<AgentSessionTurn>();
    const submit = vi.fn(async () => ({ turn: await accepted.promise, duplicate: false }));
    let publishSnapshot: ((view: AgentSessionView) => void) | undefined;
    bindAgenticView.mockReturnValue(testSessionOperations(session, {
      submitAgentSessionTurn: submit,
      streamAgentSession: async ({ onSnapshot, signal }) => {
        publishSnapshot = onSnapshot;
        await new Promise<void>(resolve => signal?.addEventListener("abort", () => resolve(), { once: true }));
      },
    }));
    const runControls = controls();
    const { host } = renderWorkspace(agenticHost(), { runControls: runControls.source });
    const tab = await waitForElement<HTMLButtonElement>(host, "[role=tab]");
    runControls.refresh.mockRejectedValueOnce(new Error("Controls unavailable"));
    await sendPrompt(tab, "First try");
    await waitFor(() => !tab.querySelector(spinner));
    expect(submit).not.toHaveBeenCalled();

    await sendPrompt(tab, "Second try");
    await waitFor(() => submit.mock.calls.length === 1);
    const turn = { ...session.turns[0]!, turnId: crypto.randomUUID(), state: "queued" as const,
      acceptedEventSequence: 13, latestEventSequence: 13, outputMessageId: null, outputTextBlocks: [],
      terminalAt: null, startedAt: null };
    const completed: AgentSessionView = { ...session,
      summary: { ...session.summary, revision: 2, turnCount: 2, latestTurnId: turn.turnId },
      turns: [...session.turns, { ...turn, state: "completed", revision: turn.revision + 1, latestEventSequence: 15 }] };
    if (order === "receipt first") {
      accepted.resolve(turn);
      await waitFor(() => tab.getAttribute("aria-label")?.includes("Queued in Core"));
      expect(tab.querySelectorAll(spinner)).toHaveLength(1);
      publishSnapshot!(completed);
    } else {
      publishSnapshot!(completed);
      accepted.resolve(turn);
    }
    await waitFor(() => !tab.querySelector(spinner));
  });
});
