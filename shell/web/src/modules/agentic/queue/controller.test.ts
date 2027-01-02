import { afterEach, describe, expect, it, vi } from "vitest";
import { PromptQueueController } from "./controller";
import { buildWorkspace } from "../workspace/view";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import type { PendingInputOperations, PendingInputSnapshot } from "../../../contracts/agents/pendingInputs";

let queue: PromptQueueController | undefined;
afterEach(() => { queue?.dispose(); queue = undefined; document.body.replaceChildren(); vi.useRealTimers(); vi.restoreAllMocks(); });
const item = { inputId: "input-1", revision: 1, mode: "queue" as const, state: "pending" as const,
  text: "Follow up", turnId: null, reason: null };
function setup(snapshot: PendingInputSnapshot, appDocument?: AbortSignal) {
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
  const accepted = vi.fn(), prepareTextOnlyDraft = vi.fn(() => true);
  queue = new PromptQueueController({ operations: ops, sessionId: "session-1", elements,
    appDocument,
    prepareTextOnlyDraft,
    capture: async text => ({ input_id: "new-input", mode: "queue", family: "ordinary",
      submission: { goal: [{ type: "text", text }] } }), onAccepted: accepted,
    onChange: () => queue?.updateControls(false) });
  return { elements, ops, accepted, prepareTextOnlyDraft, set: (value: PendingInputSnapshot) => { current = value; } };
}
const tick = () => new Promise(resolve => setTimeout(resolve, 0));
const button = (root: ParentNode, label: string) => [...root.querySelectorAll<HTMLButtonElement>("button")]
  .find(button => (button.getAttribute("aria-label") ?? button.textContent) === label)!;
async function details() {
  (button(queue!.panel, "Queued prompt details") ?? button(queue!.panel, "Review held prompt")).click(); await tick();
  return document.querySelector<HTMLElement>('[role="dialog"]')!;
}

describe("Core-owned prompt queue", () => {
  it("keeps live app prompts on the reviewed document path and restores queuing after close", async () => {
    const document = new AbortController();
    const { elements, ops } = setup({ revision: 0, paused: false, steeringTurnId: null, items: [] }, document.signal);
    await tick();
    elements.goal.value = "Make the chairs wooden";
    await queue!.enqueue();
    expect(queue!.available).toBe(false);
    expect(ops.read).not.toHaveBeenCalled();
    expect(ops.enqueue).not.toHaveBeenCalled();
    document.abort();
    await queue!.refresh();
    expect(queue!.available).toBe(true);
  });
  it("renders editable ordered prompts and sends revision-bound actions", async () => {
    const { ops } = setup({ revision: 0, paused: false, steeringTurnId: null, items: [item] });
    await tick();
    expect(queue!.panel.textContent).not.toContain("Up next");
    expect(queue!.list.children).toHaveLength(1);
    expect([...queue!.list.querySelectorAll("button")].map(button => button.getAttribute("aria-label")))
      .toEqual(["Edit queued prompt", "Queued prompt details"]);
    expect(queue!.steer.hidden).toBe(true);
    const earlier = button(await details(), "Move earlier");
    earlier.focus(); earlier.click(); await tick();
    expect(ops.edit).toHaveBeenCalledWith(expect.objectContaining({ inputId: item.inputId, revision: 1, action: "earlier" }));
    expect(document.activeElement).toBe(button(document, "Close queued prompt details"));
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
    expect(queue!.panel.textContent).toContain("Run cancelled");
    expect((await details()).textContent).toContain("Copy to composer");
    expect(ops.control).not.toHaveBeenCalled(); queue!.pause.click(); await tick();
    expect(ops.control).toHaveBeenCalledWith(expect.objectContaining({ revision: 3, paused: false }));
  });
  it("guides review of a held routed request without assuming which startup check failed", async () => {
    const { ops } = setup({ revision: 3, paused: true, steeringTurnId: null,
      items: [{ ...item, state: "held", reason: "routing_failed" }] });
    await tick();
    const recovery = button(queue!.panel, "Review held prompt");
    expect(recovery).toBeDefined();
    expect(recovery.textContent).toContain("Could not start");
    expect(recovery.textContent).toContain("Review");
    const dialog = await details();
    expect(dialog.textContent).toContain("The routed request stopped before a chat response could start");
    expect(dialog.textContent).toContain("router configuration and the destination profiles’ availability and permissions in Settings → Profiles");
    expect(dialog.textContent).not.toContain("This is a routing failure");
    expect(dialog.textContent).toContain("This saved prompt will not run again automatically");
    expect(button(dialog, "Copy to composer")).toBeDefined();
    expect(ops.enqueue).not.toHaveBeenCalled();
    expect(ops.control).not.toHaveBeenCalled();
  });
  it("keeps uncertain handoffs distinct from a safe-to-repeat failure and hides unknown internal reasons", async () => {
    const { set, ops } = setup({ revision: 3, paused: true, steeringTurnId: null,
      items: [{ ...item, state: "held", reason: "routing_outcome_unknown" }] });
    await tick();
    const dialog = await details();
    expect(dialog.textContent).toContain("Check the conversation before submitting again");
    set({ revision: 4, paused: true, steeringTurnId: null,
      items: [{ ...item, state: "held", reason: "private/internal/detail" }] });
    await queue!.refresh();
    expect(dialog.textContent).not.toContain("private/internal/detail");
    expect(dialog.textContent).toContain("Check the conversation before submitting again");
    expect(ops.enqueue).not.toHaveBeenCalled();
  });
  it.each([
    ["routing_unavailable", "Router unavailable", "before choosing a destination"],
    ["routing_classifier_unavailable", "Routing stopped", "could not get a decision"],
    ["skill_reference_invalid", "Check skills", "Copy it to the composer"],
    ["profile_preparation_storage_busy", "Storage busy", "before starting this turn"],
    ["function_tool_initial_storage_busy", "Storage busy", "before the Agent could start"],
    ["function_tool_initial_catalog_expired", "Check tool list", "before the Agent could start"],
    ["function_tool_initial_authority_unconfirmed", "Access check failed", "could no longer verify"],
    ["routing_target_storage_busy", "Storage busy", "It did not start a turn"],
    ["routing_storage_busy", "Storage busy", "waiting for database access"],
  ])("shows the routing hold %s with a way to reuse the prompt", async (reason, label, explanation) => {
    const { elements, ops } = setup({ revision: 3, paused: true, steeringTurnId: null,
      items: [{ ...item, state: "held", reason }] });
    await tick();
    expect(queue!.panel.textContent).toContain(label);
    const dialog = await details();
    expect(dialog.textContent).toContain(explanation);
    button(dialog, "Copy to composer").click();
    expect(elements.goal.value).toBe(item.text);
    expect(queue!.paused).toBe(true);
    expect(ops.enqueue).not.toHaveBeenCalled();
    expect(ops.control).not.toHaveBeenCalled();
  });
  it.each([
    ["computer_operation_approval_expired", "Approval expired", "before this computer action started"],
    ["function_tool_initial_approval_expired", "Approval expired", "before the request started"],
    ["computer_operation_approval_denied", "Approval declined", "You declined this computer action"],
    ["computer_resource_unavailable", "Computer unavailable", "That action did not start"],
  ])("explains why the queue is held for %s", async (reason, label, explanation) => {
    const { ops } = setup({ revision: 3, paused: true, steeringTurnId: null,
      items: [{ ...item, state: "held", reason }] });
    await tick();
    expect(queue!.paused).toBe(true);
    expect(queue!.panel.textContent).toContain(label);
    const dialog = await details();
    expect(dialog.textContent).toContain(explanation);
    expect(button(dialog, "Copy to composer")).toBeDefined();
    expect(ops.enqueue).not.toHaveBeenCalled();
    expect(ops.control).not.toHaveBeenCalled();
  });
  it("explains a tool refresh that stopped a prompt before the profile received it", async () => {
    const { ops } = setup({ revision: 3, paused: true, steeringTurnId: null,
      items: [{ ...item, state: "held", reason: "routing_catalog_outcome_unknown" }] });
    await tick();
    expect(queue!.panel.textContent).toContain("Tool refresh unconfirmed");
    const dialog = await details();
    expect(dialog.textContent).toContain("Your message stopped before reaching the selected profile");
    expect(dialog.textContent).toContain("Sign-in and tools");
    expect(ops.enqueue).not.toHaveBeenCalled();
    expect(ops.control).not.toHaveBeenCalled();
  });
  it.each([
    ["routing_catalog_tools_changed", "Tool review needed", "review and save the updated tools"],
    ["routing_catalog_unavailable", "Tool list unavailable", "could not be prepared or verified"],
    ["routing_catalog_preparation_expired", "Tool check timed out", "exceeded its time limit"],
    ["routing_catalog_authorization_required", "Tool permission needed", "permission to refresh"],
    ["routing_target_authorization_required", "Profile permission needed", "needs permission for this message"],
    ["routing_target_authorization_unavailable", "Permission check unavailable", "permissions could not be checked"],
  ])("explains %s without replaying the held prompt", async (reason, label, explanation) => {
    const { ops } = setup({ revision: 3, paused: true, steeringTurnId: null,
      items: [{ ...item, state: "held", reason }] });
    await tick();
    expect(queue!.panel.textContent).toContain(label);
    const dialog = await details();
    expect(dialog.textContent).toContain(explanation);
    expect(dialog.textContent).toContain("No chat request was sent to that profile");
    expect(dialog.textContent).toContain("This saved prompt will not run again automatically");
    expect(ops.enqueue).not.toHaveBeenCalled();
    expect(ops.control).not.toHaveBeenCalled();
  });
  it("copies a held file mismatch as text only after the user chooses it", async () => {
    const { ops, elements, prepareTextOnlyDraft } = setup({ revision: 3, paused: true, steeringTurnId: null,
      items: [{ ...item, state: "held", reason: "routing_target_files_unsupported" }] });
    await tick();
    const dialog = await details();
    expect(dialog.textContent).toContain("The selected profile accepts text only");
    expect(prepareTextOnlyDraft).not.toHaveBeenCalled();
    elements.goal.value = "Draft in progress";
    button(dialog, "Copy as text only").click();
    expect(elements.goal.value).toBe("Draft in progress");
    expect(prepareTextOnlyDraft).not.toHaveBeenCalled();
    elements.goal.value = "";
    prepareTextOnlyDraft.mockReturnValueOnce(false);
    button(dialog, "Copy as text only").click();
    expect(dialog.textContent).toContain("no draft attachments");
    expect(elements.goal.value).toBe("");
    button(dialog, "Copy as text only").click(); await tick();
    expect(prepareTextOnlyDraft).toHaveBeenCalledTimes(2);
    expect(elements.goal.value).toBe(item.text);
    expect(ops.enqueue).not.toHaveBeenCalled();
    expect(ops.control).not.toHaveBeenCalled();
  });
  it("removes completed cards when Core's projection no longer includes them", async () => {
    const { set } = setup({ revision: 0, paused: false, steeringTurnId: null, items: [{ ...item, state: "running" }] });
    await tick(); expect(queue!.panel.textContent).toContain("In progress");
    expect(queue!.activityLabel).toBe("Prompt in progress");
    set({ revision: 0, paused: false, steeringTurnId: null, items: [] }); await queue!.refresh();
    expect(queue!.activityLabel).toBeUndefined();
    expect(queue!.panel.hidden).toBe(true); expect(queue!.list.children.length).toBe(0);
  });
  it("does not let a read started before Pause undo its confirmed result", async () => {
    const initial = { revision: 0, paused: false, steeringTurnId: null, items: [item] };
    const { ops } = setup(initial);
    await tick();
    let resolve!: (snapshot: PendingInputSnapshot) => void;
    vi.mocked(ops.read).mockImplementationOnce(() => new Promise(done => { resolve = done; }));
    const staleRead = queue!.refresh();
    button(await details(), "Pause queue").click(); await tick();
    expect(queue!.panel.dataset.paused).toBe("true");
    resolve(initial); await staleRead;
    expect(queue!.panel.dataset.paused).toBe("true");
    expect(queue!.pause.textContent).toBe("Resume queue");
  });
  it("shares an in-flight queue read between simultaneous callers", async () => {
    const initial = { revision: 0, paused: false, steeringTurnId: null, items: [item] };
    const { ops } = setup(initial);
    await tick();
    const pending = deferred<PendingInputSnapshot>();
    vi.mocked(ops.read).mockReturnValueOnce(pending.promise);
    const one = queue!.refresh();
    const two = queue!.refresh();
    expect(ops.read).toHaveBeenCalledTimes(2); // initial and one shared refresh
    pending.resolve({ ...initial, items: [] });
    await Promise.all([one, two]);
    expect(queue!.panel.hidden).toBe(true);
    expect(queue!.list.children).toHaveLength(0);
  });

  it.each([
    { paused: false, items: [] },
    { paused: true, items: [] },
    { paused: true, items: [item] },
    { paused: false, items: [{ ...item, state: "held" as const }] },
  ])("keeps an idle inactive queue quiet and refreshes on activation: %j", async quiet => {
    vi.useFakeTimers();
    const { ops } = setup({ revision: 0, steeringTurnId: null, ...quiet });
    await queue!.refresh();
    queue!.setActive(false);
    await vi.advanceTimersByTimeAsync(30_000);
    await queue!.refresh();
    expect(ops.read).toHaveBeenCalledOnce();
    queue!.setActive(true); await queue!.refresh();
    expect(ops.read).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(ops.read).toHaveBeenCalledTimes(2);
  });

  it.each([
    { state: "pending" as const, paused: false },
    { state: "dispatching" as const, paused: true },
    { state: "running" as const, paused: true },
    { state: "applied" as const, paused: true },
  ])("observes existing work in an inactive queue until it settles: %j", async ({ state, paused }) => {
    vi.useFakeTimers();
    const initial: PendingInputSnapshot = { revision: 1, paused, steeringTurnId: null,
      items: [{ ...item, state, mode: state === "applied" ? "steer" : "queue",
        turnId: state === "running" || state === "applied" ? "active-turn" : null }] };
    const { ops, set } = setup(initial);
    await queue!.refresh();
    queue!.setActive(false); await queue!.refresh();
    expect(ops.read).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(ops.read).toHaveBeenCalledTimes(2);
    set({ ...initial, revision: 2, items: [] });
    queue!.invalidate(); await queue!.refresh();
    expect(ops.read).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(ops.read).toHaveBeenCalledTimes(3);
  });

  it("observes a lost acknowledgement while inactive without resubmitting", async () => {
    vi.useFakeTimers();
    const empty = { revision: 0, paused: false, steeringTurnId: null, items: [] };
    const { elements, ops, set, accepted } = setup(empty);
    await queue!.refresh(); elements.goal.value = "Follow up";
    vi.mocked(ops.enqueue).mockRejectedValueOnce(new Error("Connection lost"));
    await queue!.enqueue();
    queue!.setActive(false); await queue!.refresh();
    expect(queue!.uncertain).toBe(true);
    set({ ...empty, revision: 1, items: [{ ...item, inputId: "new-input", state: "held" }] });
    const reads = vi.mocked(ops.read).mock.calls.length;
    await vi.advanceTimersByTimeAsync(30_000);
    expect(ops.read).toHaveBeenCalledTimes(reads);
    queue!.invalidate(); await queue!.refresh();
    expect(ops.read).toHaveBeenCalledTimes(reads + 1);
    expect(queue!.uncertain).toBe(false);
    expect(accepted).toHaveBeenCalledWith("Follow up", false);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(ops.read).toHaveBeenCalledTimes(reads + 1);
    expect(ops.enqueue).toHaveBeenCalledOnce();
  });

  it("suspends an inactive live queue while hidden and resumes when visible", async () => {
    vi.useFakeTimers();
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
    const { ops } = setup({ revision: 1, paused: false, steeringTurnId: null, items: [item] });
    await queue!.refresh();
    queue!.setActive(false); await queue!.refresh();
    hidden.mockReturnValue(true); document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(30_000);
    expect(ops.read).toHaveBeenCalledTimes(2);
    hidden.mockReturnValue(false); document.dispatchEvent(new Event("visibilitychange"));
    window.dispatchEvent(new Event("focus")); await queue!.refresh();
    expect(ops.read).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(ops.read).toHaveBeenCalledTimes(3);
  });

  it("keeps an empty queue quiet and resumes promptly when the browser becomes visible", async () => {
    vi.useFakeTimers();
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
    const { ops } = setup({ revision: 0, paused: false, steeringTurnId: null, items: [] });
    await queue!.refresh();
    await vi.advanceTimersByTimeAsync(4_000);
    expect(ops.read).toHaveBeenCalledOnce();
    hidden.mockReturnValue(true); document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(30_000);
    expect(ops.read).toHaveBeenCalledOnce();
    hidden.mockReturnValue(false); document.dispatchEvent(new Event("visibilitychange"));
    window.dispatchEvent(new Event("focus"));
    await queue!.refresh(); expect(ops.read).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(ops.read).toHaveBeenCalledTimes(2);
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

  it("keeps an inline edit through change observations, then saves the captured revision", async () => {
    const initial = { revision: 1, paused: false, steeringTurnId: null, items: [item] };
    const { ops, set } = setup(initial); await tick();
    button(queue!.panel, "Edit queued prompt").click();
    const input = queue!.panel.querySelector("textarea")!;
    input.value = "Changed\nprompt"; input.focus();
    set({ ...initial, revision: 2, items: [item, { ...item, inputId: "input-2", text: "Another prompt" }] });
    await queue!.refresh();
    expect(queue!.panel.querySelector("textarea")).toBe(input);
    expect(input.value).toBe("Changed\nprompt"); expect(document.activeElement).toBe(input);
    vi.mocked(ops.edit).mockImplementationOnce(async () => {
      const updated = { ...initial, revision: 3, items: [{ ...item, revision: 2, text: input.value }] };
      set(updated); return updated;
    });
    button(queue!.panel, "Save").click(); await tick();
    expect(ops.edit).toHaveBeenCalledWith(expect.objectContaining({ inputId: item.inputId,
      revision: 1, action: "edit", text: "Changed\nprompt" }));
    expect(queue!.panel.querySelector("textarea")).toBeNull();
    expect(queue!.panel.querySelector(".agentic-queue__preview")?.textContent).toBe("Changed\nprompt");
  });

  it("keeps full multiline text inert in Info and returns focus after row updates", async () => {
    const initial = { revision: 1, paused: false, steeringTurnId: null,
      items: [{ ...item, text: "First line\n<img src=x onerror=alert(1)>" }] };
    const { set } = setup(initial); await tick();
    const dialog = await details();
    expect(dialog.querySelector(".agentic-queue-details__prompt")?.textContent).toBe(initial.items[0].text);
    expect(dialog.querySelector("img")).toBeNull();
    const close = button(dialog, "Close queued prompt details"); close.focus();
    set({ ...initial, revision: 2, items: [{ ...initial.items[0], state: "running", revision: 2 }] });
    await queue!.refresh();
    expect(dialog.textContent).toContain("In progress");
    expect(dialog.textContent).not.toContain("Move earlier");
    expect(queue!.list.querySelector('[data-queue-action="edit"]')).toBeNull();
    expect(document.activeElement).toBe(close);
    close.click(); await tick();
    expect(document.activeElement).toBe(button(queue!.panel, "Queued prompt details"));
  });

  it("closes Info and returns to the composer when the inspected prompt finishes", async () => {
    const initial = { revision: 1, paused: false, steeringTurnId: null,
      items: [{ ...item, state: "running" as const }] };
    const { set, elements } = setup(initial); await tick();
    await details();
    set({ ...initial, revision: 2, items: [] }); await queue!.refresh(); await tick();
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(queue!.panel.hidden).toBe(true);
    expect(document.activeElement).toBe(elements.goal);
  });

  it("copies a held prompt into the existing draft without submitting or resuming", async () => {
    const { elements, ops } = setup({ revision: 1, paused: true, steeringTurnId: null,
      items: [{ ...item, state: "held", reason: "turn_cancelled" }] });
    await tick(); elements.goal.value = "Existing draft";
    button(await details(), "Copy to composer").click(); await tick();
    expect(elements.goal.value).toBe("Existing draft\n\nFollow up");
    expect(document.activeElement).toBe(elements.goal);
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(ops.enqueue).not.toHaveBeenCalled(); expect(ops.control).not.toHaveBeenCalled();
    expect(queue!.pause.hidden).toBe(false);
  });

  it("keeps failed changes visible in Info as well as above the composer", async () => {
    const { ops } = setup({ revision: 1, paused: false, steeringTurnId: null, items: [item] });
    await tick(); const dialog = await details();
    vi.mocked(ops.edit).mockRejectedValueOnce(new Error("Revision conflict"));
    button(dialog, "Remove").click(); await tick();
    expect(dialog.querySelector('[role="status"]')?.textContent).toContain("could not be updated");
    expect(queue!.status.textContent).toContain("could not be updated");
    expect(queue!.list.children).toHaveLength(1);
  });

  it("offers visible recovery with an empty paused queue", async () => {
    const { ops } = setup({ revision: 4, paused: true, steeringTurnId: null, items: [] }); await tick();
    expect(queue!.panel.hidden).toBe(false); expect(queue!.pause.hidden).toBe(false);
    expect(queue!.status.textContent).toContain("Queue paused");
    queue!.pause.click();
    expect(queue!.activityLabel).toBeUndefined();
    await tick();
    expect(ops.control).toHaveBeenCalledWith(expect.objectContaining({ revision: 4, paused: false }));
    expect(queue!.panel.hidden).toBe(true);
  });

  it("keeps newly opened Info actions disabled while another queue command is pending", async () => {
    const { ops, elements } = setup({ revision: 1, paused: false, steeringTurnId: null, items: [item] });
    await tick(); elements.goal.value = "Another prompt";
    let reject!: (reason: Error) => void;
    vi.mocked(ops.enqueue).mockImplementationOnce(() => new Promise((_, failed) => { reject = failed; }));
    const pending = queue!.enqueue(); await tick();
    const dialog = await details();
    expect(button(dialog, "Remove").disabled).toBe(true);
    expect(button(dialog, "Pause queue").disabled).toBe(true);
    reject(new ApiClientError("The queue is full.", "http", 409)); await pending; await tick();
    expect(button(dialog, "Remove").disabled).toBe(false);
    expect(dialog.querySelector('[role="status"]')?.textContent).toContain("The queue is full.");
  });

  it("disposes an open Info dialog with its queue owner", async () => {
    setup({ revision: 1, paused: false, steeringTurnId: null, items: [item] }); await tick();
    await details(); queue!.dispose(); await tick();
    expect(document.querySelector('[role="dialog"]')).toBeNull();
  });

  it("updates queue actions when other prompts change around an inspected steering update", async () => {
    const initial = { revision: 1, paused: false, steeringTurnId: "turn-1",
      items: [{ ...item, mode: "steer" as const }] };
    const { set } = setup(initial); await tick(); const dialog = await details();
    expect(button(dialog, "Pause queue")).toBeUndefined();
    set({ ...initial, items: [...initial.items, { ...item, inputId: "input-2" }] }); await queue!.refresh();
    expect(button(dialog, "Pause queue")).toBeDefined();
    set(initial); await queue!.refresh();
    expect(button(dialog, "Pause queue")).toBeUndefined();
  });
});

function deferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((done, failed) => { resolve = done; reject = failed; });
  return { promise, resolve, reject };
}
