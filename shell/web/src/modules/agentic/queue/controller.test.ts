import { afterEach, describe, expect, it, vi } from "vitest";
import { PromptQueueController } from "./controller";
import { buildWorkspace } from "../workspace/view";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import type { PendingInputOperations, PendingInputSnapshot } from "../../../contracts/agents/pendingInputs";

let queue: PromptQueueController | undefined;
afterEach(() => { queue?.dispose(); queue = undefined; document.body.replaceChildren(); });
const item = { inputId: "input-1", revision: 1, mode: "queue" as const, state: "pending" as const,
  text: "Follow up", turnId: null, reason: null };
function setup(snapshot: PendingInputSnapshot) {
  const elements = buildWorkspace("queue-test"); document.body.append(elements.root);
  let current = snapshot;
  const ops: PendingInputOperations = {
    read: vi.fn(async () => current),
    enqueue: vi.fn(async ({ command }) => current = { ...current,
      items: [...current.items, { ...item, inputId: command.input_id, mode: command.mode,
        text: command.mode === "steer" ? String(command.submission.text) : "New prompt" }] }),
    edit: vi.fn(async () => current),
    control: vi.fn(async o => current = { ...current, paused: o.paused, revision: current.revision + 1 }),
  };
  const accepted = vi.fn();
  queue = new PromptQueueController({ operations: ops, sessionId: "session-1", elements,
    capture: async text => ({ input_id: "new-input", mode: "queue", family: "ordinary",
      submission: { goal: [{ type: "text", text }] } }), onAccepted: accepted,
    onChange: () => queue?.updateControls(false) });
  return { elements, ops, accepted, set: (value: PendingInputSnapshot) => { current = value; } };
}
const tick = () => new Promise(resolve => setTimeout(resolve, 0));

describe("Core-owned prompt queue", () => {
  it("renders editable ordered prompts and sends revision-bound actions", async () => {
    const { ops } = setup({ revision: 0, paused: false, steeringTurnId: null, items: [item] });
    await tick();
    expect(queue!.panel.textContent).toContain("Up next · 1");
    expect(queue!.steer.hidden).toBe(true);
    const earlier = [...queue!.panel.querySelectorAll("button")].find(b => b.textContent === "Move earlier")!;
    earlier.click(); await tick();
    expect(ops.edit).toHaveBeenCalledWith(expect.objectContaining({ inputId: item.inputId, revision: 1, action: "earlier" }));
  });
  it("captures a later turn without executing it and clears only after acknowledgement", async () => {
    const { elements, ops, accepted } = setup({ revision: 0, paused: false, steeringTurnId: null, items: [] });
    await tick(); elements.goal.value = "New prompt";
    await queue!.enqueue();
    expect(ops.enqueue).toHaveBeenCalledWith(expect.objectContaining({ command: expect.objectContaining({ mode: "queue", family: "ordinary" }) }));
    expect(accepted).toHaveBeenCalledWith("New prompt", false);
  });
  it("shows steering only for a Core-supported exact turn", async () => {
    const { elements, ops } = setup({ revision: 0, paused: false, steeringTurnId: "running-turn", items: [] });
    await tick(); elements.goal.value = "Use metric units"; queue!.updateControls(false);
    expect(queue!.steer.hidden).toBe(false); queue!.steer.click(); await tick();
    expect(ops.enqueue).toHaveBeenCalledWith(expect.objectContaining({ command: expect.objectContaining({
      mode: "steer", family: "steer", target_turn_id: "running-turn", submission: { text: "Use metric units" } }) }));
  });
  it("checks the same captured intent after a lost acknowledgement", async () => {
    const { elements, ops, accepted } = setup({ revision: 0, paused: false, steeringTurnId: null, items: [] });
    await tick(); elements.goal.value = "First draft";
    vi.mocked(ops.enqueue).mockRejectedValueOnce(new Error("Connection lost"));
    await queue!.enqueue();
    expect(accepted).not.toHaveBeenCalled();
    expect(queue!.uncertain).toBe(true);
    elements.goal.value = "A newer draft";
    await queue!.enqueue();
    expect(vi.mocked(ops.enqueue).mock.calls[1][0].command)
      .toEqual(vi.mocked(ops.enqueue).mock.calls[0][0].command);
    expect(accepted).toHaveBeenCalledWith("First draft", false);
    expect(elements.goal.value).toBe("A newer draft");
    expect(queue!.uncertain).toBe(false);
  });
  it("keeps held inputs reviewable and requires explicit resume", async () => {
    const { ops } = setup({ revision: 3, paused: true, steeringTurnId: null,
      items: [{ ...item, state: "held", reason: "turn_cancelled" }] });
    await tick();
    expect(queue!.panel.textContent).toContain("Needs review");
    expect(queue!.panel.textContent).toContain("Copy to composer");
    expect(ops.control).not.toHaveBeenCalled(); queue!.pause.click(); await tick();
    expect(ops.control).toHaveBeenCalledWith(expect.objectContaining({ revision: 3, paused: false }));
  });
  it("removes completed cards when Core's projection no longer includes them", async () => {
    const { set } = setup({ revision: 0, paused: false, steeringTurnId: null, items: [{ ...item, state: "running" }] });
    await tick(); expect(queue!.panel.textContent).toContain("In progress");
    set({ revision: 0, paused: false, steeringTurnId: null, items: [] }); await queue!.refresh();
    expect(queue!.panel.hidden).toBe(true); expect(queue!.list.children.length).toBe(0);
  });
  it("does not let a read started before Pause undo its confirmed result", async () => {
    const initial = { revision: 0, paused: false, steeringTurnId: null, items: [item] };
    const { ops } = setup(initial);
    await tick();
    let resolve!: (snapshot: PendingInputSnapshot) => void;
    vi.mocked(ops.read).mockImplementationOnce(() => new Promise(done => { resolve = done; }));
    const staleRead = queue!.refresh();
    queue!.pause.click(); await tick();
    expect(queue!.title.textContent).toContain("paused");
    resolve(initial); await staleRead;
    expect(queue!.title.textContent).toContain("paused");
    expect(queue!.pause.textContent).toBe("Resume queue");
  });
  it("retains the newest read when concurrent reads complete out of order", async () => {
    const initial = { revision: 0, paused: false, steeringTurnId: null, items: [item] };
    const { ops } = setup(initial);
    await tick();
    let resolve!: (snapshot: PendingInputSnapshot) => void;
    vi.mocked(ops.read).mockImplementationOnce(() => new Promise(done => { resolve = done; }));
    const older = queue!.refresh();
    vi.mocked(ops.read).mockResolvedValueOnce({ ...initial, items: [] });
    await queue!.refresh();
    resolve(initial); await older;
    expect(queue!.panel.hidden).toBe(true);
    expect(queue!.list.children).toHaveLength(0);
  });
  it("keeps a rejected command visible while readback refreshes successfully", async () => {
    const { ops, elements } = setup({ revision: 0, paused: false, steeringTurnId: null, items: [] });
    await tick(); elements.goal.value = "A draft that needs correction";
    vi.mocked(ops.enqueue).mockRejectedValueOnce(new ApiClientError("The queue is full.", "http", 409));
    await queue!.enqueue(); await tick();
    expect(queue!.status.textContent).toContain("The queue is full.");
    expect(queue!.panel.hidden).toBe(false);
    expect(elements.goal.value).toBe("A draft that needs correction");
  });
});
