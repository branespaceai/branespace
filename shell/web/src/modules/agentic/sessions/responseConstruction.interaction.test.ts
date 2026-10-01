import { describe, expect, test, vi } from "vitest";
import type { ResponseConstructionOperations, ResponseConstructionObservation } from "../../../contracts/agents/responseConstruction";
import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { completedSessionTurn, completedSubmission, emptySession, sessionWithTurn } from "../interactionFixtures/sessions.test.fixture";
import { queryButton } from "../interactionFixtures/browser.test.fixture";
const waitFor = (predicate: () => boolean | undefined) => vi.waitFor(() => expect(predicate()).toBe(true), { timeout: 2_000, interval: 10 });

const review = { providers: ["fixture.filter"], reviewId: "4aaaaaaa-0000-4000-8000-000000000040", fingerprint: "a".repeat(16),
  expiresAt: "2099-01-01T00:00:00Z", rendering: '{"operator_provider_ids":["fixture.filter"],"scope":"this turn only"}' };
function fixture() {
  const turn = { ...completedSessionTurn(["Filter this ordinary response"], completedSubmission()),
    state: "running" as const, outputMessageId: null, outputTextBlocks: [], terminalAt: null,
    executionProfile: "agent.run.sequential.conversation_tools_trusted_host.v4" };
  const session = sessionWithTurn(emptySession(), turn);
  const observe = vi.fn<ResponseConstructionOperations["observe"]>().mockResolvedValue({ state: "prepared", review });
  const decide = vi.fn<ResponseConstructionOperations["decide"]>().mockResolvedValue();
  const clear = vi.fn();
  const ops = { observe, decide, clear };
  return { session, turn, ops };
}

describe("ordinary response-filter review in the conversation", () => {
  const { renderAgentic } = createWorkspaceFixture();
  test.each(["Approve filters", "Deny filters"])("reconnected active ordinary turn waits for explicit %s", async (label) => {
    const f = fixture();
    const { host } = await renderAgentic({ durableSession: f.session, responseConstruction: f.ops });
    await waitFor(() => host.querySelector<HTMLElement>('[aria-label="Review response filters"]')?.hidden === false);
    const dialog = host.querySelector<HTMLElement>('[aria-label="Review response filters"]')!;
    expect(dialog.textContent).toContain("fixture.filter");
    expect(f.ops.decide).not.toHaveBeenCalled();
    queryButton(host, label)!.click();
    await waitFor(() => f.ops.decide.mock.calls.length === 1);
    expect(f.ops.decide).toHaveBeenCalledWith(expect.objectContaining({ sessionId: f.session.summary.sessionId,
      turnId: f.turn.turnId, reviewId: review.reviewId, decision: label === "Approve filters" ? "approve" : "deny" }));
    await waitFor(() => dialog.hidden === true); expect(f.ops.decide).toHaveBeenCalledOnce();
  });
  test("preparation waiting survives repeated snapshots and eventually offers review", async () => {
    const f = fixture(); f.ops.observe.mockResolvedValueOnce({ state: "waiting", review: null });
    const { host } = await renderAgentic({ durableSession: f.session, responseConstruction: f.ops });
    await waitFor(() => host.querySelector<HTMLElement>('[aria-label="Review response filters"]')?.hidden === false && queryButton(host, "Approve filters")?.hidden === false && host.textContent?.includes("fixture.filter"));
    expect(f.ops.observe.mock.calls.length).toBeGreaterThan(1); expect(f.ops.decide).not.toHaveBeenCalled();
  });
  test("a background query failure does not manufacture approval before a fresh exact review arrives", async () => {
    const f = fixture();
    let recover!: (value: ResponseConstructionObservation) => void;
    f.ops.observe.mockRejectedValueOnce(new Error("private fixture detail"))
      .mockImplementationOnce(() => new Promise(resolve => { recover = resolve; }));
    const { host } = await renderAgentic({ durableSession: f.session, responseConstruction: f.ops });
    await waitFor(() => f.ops.observe.mock.calls.length === 2);
    expect(host.querySelector<HTMLElement>('[aria-label="Review response filters"]')?.hidden).toBe(true);
    expect(host.textContent).not.toContain("private fixture detail");
    recover({ state: "prepared", review });
    await waitFor(() => host.querySelector<HTMLElement>('[aria-label="Review response filters"]')?.hidden === false && queryButton(host, "Approve filters")?.hidden === false);
    expect(f.ops.decide).not.toHaveBeenCalled();
  });
  test("uncertain decision only reconciles reads; it never clicks or retries again", async () => {
    const f = fixture(); f.ops.decide.mockRejectedValue(new Error("lost receipt"));
    const { host } = await renderAgentic({ durableSession: f.session, responseConstruction: f.ops });
    await waitFor(() => host.querySelector<HTMLElement>('[aria-label="Review response filters"]')?.hidden === false && queryButton(host, "Approve filters")?.hidden === false);
    f.ops.observe.mockRejectedValue(new Error("review consumed"));
    queryButton(host, "Approve filters")!.click();
    await waitFor(() => host.textContent?.includes("decision outcome is uncertain"));
    await waitFor(() => f.ops.observe.mock.calls.length > 1);
    expect(f.ops.decide).toHaveBeenCalledOnce();
    expect(queryButton(host, "Approve filters")?.hidden).toBe(true);
    expect(queryButton(host, "Check review")?.hidden).toBe(false);
  });
  test("a known review losing currentness exposes read-only recovery without claiming consent is waiting", async () => {
    const f = fixture();
    f.ops.observe.mockResolvedValueOnce({ state: "prepared", review }).mockRejectedValue(new Error("lost read"));
    const { host } = await renderAgentic({ durableSession: f.session, responseConstruction: f.ops });
    await waitFor(() => host.textContent?.includes("review could not be confirmed"));
    expect(queryButton(host, "Check review")?.hidden).toBe(false);
    expect(queryButton(host, "Approve filters")?.hidden).toBe(true);
    expect(host.querySelector(".agentic-session-status")?.textContent ?? "").not.toContain("Waiting for approval");
    expect(f.ops.decide).not.toHaveBeenCalled();
  });
  test("empty selected stack still presents the mandatory publication check", async () => {
    const f = fixture(); f.ops.observe.mockResolvedValue({ state: "prepared", review: { ...review, providers: [], rendering: "{}" } });
    const { host } = await renderAgentic({ durableSession: f.session, responseConstruction: f.ops });
    await waitFor(() => host.textContent?.includes("No optional filters are selected"));
    expect(host.textContent).toContain("check the response before publishing");
    expect(f.ops.decide).not.toHaveBeenCalled();
    expect(host.querySelector<HTMLDetailsElement>('[aria-label="Review response filters"] details')?.open).toBe(false);
  });
  test.each(["agent.run.single_move.conversation_history.model_only.v1", "agent.run.sequential.conversation_contextual_tools_trusted_host.v4"])("does not poll unsupported profile %s", async (executionProfile) => {
    const f = fixture();
    const { host } = await renderAgentic({ durableSession: { ...f.session, turns: [{ ...f.turn, executionProfile }] }, responseConstruction: f.ops });
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(f.ops.observe).not.toHaveBeenCalled();
    expect(host.querySelector<HTMLElement>('[aria-label="Review response filters"]')?.hidden).toBe(true);
  });
  test("late review after view disposal cannot reopen approval", async () => {
    const f = fixture(); let finish!: (value: ResponseConstructionObservation) => void;
    f.ops.observe.mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
    const { host, controller } = await renderAgentic({ durableSession: f.session, responseConstruction: f.ops });
    await waitFor(() => f.ops.observe.mock.calls.length === 1);
    controller.dispose(); finish({ state: "prepared", review }); await Promise.resolve(); await Promise.resolve();
    expect(f.ops.clear).toHaveBeenCalledOnce(); expect(f.ops.decide).not.toHaveBeenCalled(); expect(host.textContent).toBe("");
  });
});
