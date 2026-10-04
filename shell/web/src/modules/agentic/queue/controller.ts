import type { PendingInput, PendingInputCommand, PendingInputOperations, PendingInputSnapshot } from "../../../contracts/agents/pendingInputs";
import type { WorkspaceElements } from "../workspace/view";
import { mutationOutcomeMayBeUnknown, mutationAcceptanceWasConfirmed } from "../workspace/feedback";
import "./queue.css";

const labels = { pending: "Waiting", dispatching: "Starting…", running: "In progress", applied: "Added to model context", held: "Needs review" };

/** Displays Core-owned intent; this controller never executes a queued turn. */
export class PromptQueueController {
  #snapshot: PendingInputSnapshot | undefined;
  #busy = false;
  #disposed = false;
  #timer: ReturnType<typeof setTimeout> | undefined;
  #abort = new AbortController();
  #pending: { command: PendingInputCommand; draft: string } | undefined;
  #editing: string | undefined;
  #fingerprint = "";
  #readSequence = 0;
  #feedback: string | undefined;
  readonly panel = document.createElement("section");
  readonly list = document.createElement("ol");
  readonly status = document.createElement("p");
  readonly pause = this.button("Pause queue", () => void this.togglePause());
  readonly steer = this.button("Steer current job", () => void this.enqueue(true));
  readonly title = document.createElement("strong");

  constructor(private readonly options: {
    operations: PendingInputOperations; sessionId: string; elements: WorkspaceElements;
    capture: (text: string, signal: AbortSignal) => Promise<PendingInputCommand>;
    onAccepted: (text: string, steering: boolean) => void; onChange: () => void;
    onProgress?: () => void;
  }) {
    this.panel.className = "agentic-queue";
    this.panel.setAttribute("aria-label", "Pending prompts");
    const header = document.createElement("div"); header.className = "agentic-queue__header";
    this.title.textContent = "Up next";
    header.append(this.title, this.pause);
    this.status.className = "agentic-queue__status";
    this.status.setAttribute("role", "status");
    this.panel.append(header, this.list, this.status);
    options.elements.composer.before(this.panel);
    this.steer.classList.add("agentic-queue__steer");
    this.steer.title = "Add a user update at the next model call. Running tools and approvals continue unchanged.";
    options.elements.cancelTurn.before(this.steer);
    this.steer.hidden = true;
    this.panel.hidden = true;
    void this.refresh();
  }
  get available(): boolean { return this.#snapshot !== undefined; }
  get busy(): boolean { return this.#busy; }
  get hasWork(): boolean { return !!this.#snapshot?.items.length || this.#snapshot?.paused === true; }
  get uncertain(): boolean { return this.#pending !== undefined; }

  async refresh(): Promise<void> {
    clearTimeout(this.#timer);
    if (this.#disposed || this.#busy) return;
    const sequence = ++this.#readSequence;
    try {
      const snapshot = await this.options.operations.read({ sessionId: this.options.sessionId,
        signal: AbortSignal.any([this.#abort.signal, AbortSignal.timeout(8_000)]) });
      if (this.#disposed || sequence !== this.#readSequence) return;
      this.apply(snapshot);
    } catch {
      if (!this.#disposed && sequence === this.#readSequence && this.hasWork)
        this.status.textContent = "Reconnecting to the queue…";
    } finally {
      if (!this.#disposed && sequence === this.#readSequence)
        this.#timer = setTimeout(() => void this.refresh(), 2_000);
    }
  }
  updateControls(disabled: boolean, unsentFiles = false): void {
    this.steer.hidden = this.#snapshot?.steeringTurnId == null;
    this.steer.disabled = disabled || unsentFiles || this.#busy || !this.options.elements.goal.value.trim();
    this.steer.title = unsentFiles ? "Queue this prompt to include the selected files. Steering accepts text updates."
      : "Add a user update at the next model call. Running tools and approvals continue unchanged.";
    this.pause.disabled = this.#busy;
  }
  async enqueue(steering = false): Promise<void> {
    if (this.#busy || this.#disposed || !this.#snapshot) return;
    const draft = this.options.elements.goal.value;
    if (!draft.trim() && !this.#pending) return;
    this.beginMutation();
    try {
      if (!this.#pending) {
        const signal = AbortSignal.any([this.#abort.signal, AbortSignal.timeout(360_000)]);
        const command: PendingInputCommand = steering ? {
          input_id: crypto.randomUUID(), mode: "steer", family: "steer", submission: { text: draft },
          target_turn_id: this.#snapshot.steeringTurnId ?? undefined,
        } : await this.options.capture(draft, signal);
        if (signal.aborted) throw new Error("Queue preparation stopped. Your draft is preserved.");
        this.#pending = { command, draft };
      }
      const pending = this.#pending;
      const snapshot = await this.options.operations.enqueue({ sessionId: this.options.sessionId,
        command: pending.command, signal: AbortSignal.any([this.#abort.signal, AbortSignal.timeout(15_000)]) });
      if (this.#disposed) return;
      this.#pending = undefined;
      this.options.onAccepted(pending.draft, pending.command.mode === "steer");
      this.status.textContent = "";
      this.apply(snapshot, true);
    } catch (error) {
      if (!this.#disposed) {
        if (!mutationOutcomeMayBeUnknown(error) && !mutationAcceptanceWasConfirmed(error)) this.#pending = undefined;
        this.panel.hidden = false;
        this.#feedback = this.#pending
          ? "Queue acknowledgement was not received. Check the stack; Send checks the same request without duplicating it."
          : error instanceof Error ? error.message : "This prompt could not be queued. Your draft is preserved.";
        this.status.textContent = this.#feedback;
      }
    } finally {
      this.#busy = false;
      if (!this.#disposed) { this.options.onChange(); void this.refresh(); }
    }
  }
  private apply(snapshot: PendingInputSnapshot, accepted = false): void {
    const progressed = this.#snapshot !== undefined && JSON.stringify(this.#snapshot) !== JSON.stringify(snapshot);
    this.#snapshot = snapshot;
    if (this.#pending && snapshot.items.some(item => item.inputId === this.#pending!.command.input_id)) {
      const pending = this.#pending; this.#pending = undefined;
      this.#feedback = undefined;
      this.options.onAccepted(pending.draft, pending.command.mode === "steer");
      accepted = true;
    }
    this.panel.hidden = !snapshot.items.length && !snapshot.paused && !this.#pending && !this.#feedback;
    this.title.textContent = snapshot.paused ? "Up next · paused" : `Up next${snapshot.items.length ? ` · ${snapshot.items.length}` : ""}`;
    this.pause.textContent = snapshot.paused ? "Resume queue" : "Pause queue";
    this.pause.hidden = !snapshot.items.some(i => i.mode === "queue") && !snapshot.paused;
    this.status.textContent = this.#feedback ?? (snapshot.paused
      ? "Review the last outcome before resuming. Held prompts need a new submission." : "");
    const fingerprint = JSON.stringify(snapshot.items);
    if (!this.#editing && this.#fingerprint !== fingerprint) {
      this.#fingerprint = fingerprint;
      this.list.replaceChildren(...snapshot.items.map((item, i) => this.card(item, i)));
    }
    this.options.onChange();
    // A turn-scoped stream can end before Core hands off the next prompt.
    // Queue transitions invalidate the transcript; unchanged polls do not.
    // Acceptance still invalidates when a very fast turn has already left
    // the stack and the returned queue is identical to its previous state.
    if (progressed || accepted) this.options.onProgress?.();
  }
  private card(item: PendingInput, index: number): HTMLElement {
    const card = document.createElement("li"); card.className = "agentic-queue__card";
    card.dataset.inputId = item.inputId; card.dataset.state = item.state;
    const top = document.createElement("div"); top.className = "agentic-queue__card-header";
    const label = document.createElement("span");
    label.textContent = `${item.mode === "steer" ? "↳ Update" : `${index + 1}. Next turn`} · ${labels[item.state]}`;
    top.append(label);
    const preview = document.createElement("p"); preview.className = "agentic-queue__preview"; preview.textContent = item.text;
    const actions = document.createElement("div"); actions.className = "agentic-queue__actions";
    if (item.state === "pending") {
      actions.append(this.button("Edit", () => {
        this.#editing = item.inputId;
        const input = document.createElement("textarea"); input.value = item.text; input.setAttribute("aria-label", "Edit queued prompt");
        const finish = () => { this.#editing = undefined; this.#fingerprint = ""; if (this.#snapshot) this.apply(this.#snapshot); };
        preview.replaceWith(input); actions.replaceChildren(
          this.button("Save", () => void this.mutate(() => this.options.operations.edit({ sessionId: this.options.sessionId,
            inputId: item.inputId, revision: item.revision, action: "edit", text: input.value }), finish)),
          this.button("Cancel", finish)); input.focus();
      }));
      if (item.mode === "queue") for (const [label, action] of [["Move earlier", "earlier"], ["Move later", "later"]] as const)
        actions.append(this.button(label, () => void this.edit(item, action)));
    }
    if (item.state === "held") actions.append(this.button("Copy to composer", () => {
      const goal = this.options.elements.goal;
      goal.value = goal.value ? `${goal.value}\n\n${item.text}` : item.text;
      goal.dispatchEvent(new Event("input", { bubbles: true })); goal.focus();
    }));
    if (item.state === "pending" || item.state === "held") actions.append(this.button("Remove", () => void this.edit(item, "remove")));
    card.append(top, preview, actions); return card;
  }
  private edit(item: PendingInput, action: "earlier" | "later" | "remove") {
    return this.mutate(() => this.options.operations.edit({ sessionId: this.options.sessionId,
      inputId: item.inputId, revision: item.revision, action }));
  }
  private togglePause() {
    const snapshot = this.#snapshot;
    if (snapshot) return this.mutate(() => this.options.operations.control({ sessionId: this.options.sessionId,
      revision: snapshot.revision, paused: !snapshot.paused }));
  }
  private async mutate(action: () => Promise<PendingInputSnapshot>, finish?: () => void) {
    if (this.#busy || this.#disposed) return;
    this.beginMutation();
    try { const snapshot = await action(); if (!this.#disposed) { finish?.(); this.apply(snapshot); } }
    catch { if (!this.#disposed) {
      this.#feedback = "The queue changed or could not be updated. Review the current stack before retrying.";
      this.status.textContent = this.#feedback;
    } }
    finally { this.#busy = false; if (!this.#disposed) { this.options.onChange(); void this.refresh(); } }
  }
  private beginMutation(): void {
    // A read begun before this command cannot undo its acknowledged projection.
    // Pause polling while preparation/admission is in flight; refresh afterward.
    this.#readSequence++; clearTimeout(this.#timer);
    this.#feedback = undefined;
    this.#busy = true; this.options.onChange();
  }
  private button(label: string, action: () => void) {
    const button = document.createElement("button"); button.type = "button";
    button.className = "agentic-queue__action"; button.textContent = label;
    button.addEventListener("click", action); return button;
  }
  dispose(): void {
    this.#disposed = true; this.#abort.abort(); clearTimeout(this.#timer);
    this.panel.remove(); this.steer.remove();
  }
}
