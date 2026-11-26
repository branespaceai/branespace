import { createDialogController, createIconElement, type DialogController } from "@brane-uikit";
import type { PendingInput, PendingInputCommand, PendingInputOperations, PendingInputSnapshot } from "../../../contracts/agents/pendingInputs";
import { setUiTooltip } from "../../../host/ui/tooltipOverlay";
import type { WorkspaceElements } from "../workspace/view";
import { mutationOutcomeMayBeUnknown, mutationAcceptanceWasConfirmed } from "../workspace/feedback";
import { heldFeedback } from "./heldFeedback";
import "./queue.css";

const labels = { pending: "Waiting", dispatching: "Starting…", running: "In progress", applied: "Added to model context", held: "Held" };

/** Displays Core-owned intent; this controller never executes a queued turn. */
export class PromptQueueController {
  #snapshot: PendingInputSnapshot | undefined;
  #mutation: "enqueue" | "update" | undefined;
  #disposed = false;
  #active = true;
  #reading: Promise<void> | undefined;
  #readAbort: AbortController | undefined;
  #refreshAgain = false;
  #fallbackTimer: ReturnType<typeof setTimeout> | undefined;
  #abort = new AbortController();
  #pending: { command: PendingInputCommand; draft: string } | undefined;
  #editing: string | undefined;
  #fingerprint = "";
  #readSequence = 0;
  #feedback: string | undefined;
  #details: DialogController | undefined;
  #inspecting: string | undefined;
  #detailsFingerprint = "";
  #focusComposerOnClose = false;
  readonly #detailsFeedback = document.createElement("p");
  readonly panel = document.createElement("section");
  readonly list = document.createElement("ol");
  readonly status = document.createElement("p");
  readonly pause = this.button("Pause queue", () => void this.togglePause());
  readonly steer = this.button("Steer current job", () => void this.enqueue(true));

  constructor(private readonly options: {
    operations: PendingInputOperations; sessionId: string; elements: WorkspaceElements;
    appDocument?: AbortSignal;
    active?: boolean; monitorAvailable?: boolean;
    capture: (text: string, signal: AbortSignal) => Promise<PendingInputCommand>;
    prepareTextOnlyDraft: () => boolean;
    onAccepted: (text: string, steering: boolean) => void; onChange: () => void;
    onProgress?: () => void;
  }) {
    this.#active = options.active ?? true;
    this.panel.className = "agentic-queue";
    this.panel.setAttribute("aria-label", "Pending prompts");
    const notice = document.createElement("div"); notice.className = "agentic-queue__notice";
    notice.append(this.status, this.pause);
    this.status.className = "agentic-queue__status";
    this.status.setAttribute("role", "status");
    this.#detailsFeedback.className = "agentic-queue__status";
    this.#detailsFeedback.setAttribute("role", "status");
    this.panel.append(this.list, notice);
    options.elements.composer.before(this.panel);
    this.steer.classList.add("agentic-queue__steer");
    this.steer.title = "Add a user update at the next model call. Running tools and approvals continue unchanged.";
    options.elements.cancelTurn.before(this.steer);
    this.steer.hidden = true;
    this.panel.hidden = true;
    const returned = () => {
      void this.refresh();
    };
    document.addEventListener("visibilitychange", returned, { signal: this.#abort.signal });
    window.addEventListener("focus", returned, { signal: this.#abort.signal });
    void this.refresh();
  }
  get available(): boolean {
    // Queued dispatch cannot carry the open document's live tool grant.
    return this.#snapshot !== undefined && this.options.appDocument?.aborted !== false;
  }
  get paused(): boolean { return this.#snapshot?.paused === true; }
  get busy(): boolean { return this.#mutation !== undefined; }
  get hasWork(): boolean { return !!this.#snapshot?.items.length || this.#snapshot?.paused === true; }
  get uncertain(): boolean { return this.#pending !== undefined; }
  private get nextActiveInput(): PendingInput | undefined {
    const queue = this.#snapshot;
    return queue?.items.find(item => item.state !== "held" && (item.state !== "pending" || !queue.paused));
  }
  get activityLabel(): string | undefined {
    if (this.#mutation === "enqueue") return "Sending prompt";
    switch (this.nextActiveInput?.state) {
      case "pending": return "Prompt queued";
      case "dispatching": return "Starting prompt";
      case "running":
      case "applied": return "Prompt in progress";
    }
  }
  private get hasLiveWork(): boolean {
    return this.uncertain || this.nextActiveInput !== undefined;
  }
  private get observing(): boolean {
    // Queued work can acquire a turn (and an approval) after this tab loses focus.
    // Idle, held and paused pending queues need no background observations.
    return this.options.appDocument?.aborted !== false && !document.hidden && (this.#active || this.hasLiveWork);
  }

  setActive(active: boolean): void {
    if (this.#active === active || this.#disposed) return;
    this.#active = active;
    void this.refresh();
  }
  invalidate(): void {
    if (this.#reading) this.#refreshAgain = true;
    else void this.refresh();
  }
  refresh(): Promise<void> {
    clearTimeout(this.#fallbackTimer);
    if (this.#disposed || this.busy || !this.observing) return Promise.resolve();
    if (this.#reading) return this.#reading;
    const sequence = ++this.#readSequence;
    const controller = new AbortController();
    this.#readAbort = controller;
    const pending = this.read(sequence, controller).finally(() => {
      if (this.#reading !== pending) return;
      this.#reading = undefined; this.#readAbort = undefined;
      if (this.#refreshAgain) {
        this.#refreshAgain = false;
        void this.refresh();
      } else if (this.options.monitorAvailable === false && !this.#disposed && this.observing && this.hasLiveWork) {
        this.#fallbackTimer = setTimeout(() => void this.refresh(), 2_000);
      }
    });
    this.#reading = pending;
    return pending;
  }
  private async read(sequence: number, controller: AbortController): Promise<void> {
    try {
      const snapshot = await this.options.operations.read({ sessionId: this.options.sessionId,
        signal: AbortSignal.any([controller.signal, this.#abort.signal, AbortSignal.timeout(8_000)]) });
      if (this.#disposed || sequence !== this.#readSequence) return;
      this.apply(snapshot);
    } catch {
      if (!this.#disposed && sequence === this.#readSequence && this.hasWork)
        this.status.textContent = "Reconnecting to the queue…";
    }
  }
  updateControls(disabled: boolean, unsentFiles = false): void {
    this.steer.hidden = this.#snapshot?.steeringTurnId == null;
    this.steer.disabled = disabled || unsentFiles || this.busy || !this.options.elements.goal.value.trim();
    this.steer.title = unsentFiles ? "Queue this prompt to include the selected files. Steering accepts text updates."
      : "Add a user update at the next model call. Running tools and approvals continue unchanged.";
    this.pause.disabled = this.busy;
    for (const button of this.panel.querySelectorAll<HTMLButtonElement>('[data-queue-action="edit"]'))
      button.disabled = this.busy || this.#editing !== undefined;
    // Disabling a focused dialog action can drop keyboard focus onto the page.
    if (this.busy && this.#details?.body.contains(document.activeElement))
      this.#details.element?.querySelector<HTMLButtonElement>(".br-dialog-window__close")?.focus();
    for (const button of this.#details?.body.querySelectorAll<HTMLButtonElement>("button") ?? [])
      button.disabled = this.busy;
    this.#detailsFeedback.textContent = this.#feedback ?? "";
  }
  async enqueue(steering = false): Promise<void> {
    if (this.busy || this.#disposed || !this.#snapshot || !this.available) return;
    const draft = this.options.elements.goal.value;
    if (!draft.trim() && !this.#pending) return;
    this.beginMutation("enqueue");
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
          ? "Queue acknowledgement was not received. Check the queue; Send checks the same request without duplicating it."
          : error instanceof Error ? error.message : "This prompt could not be queued. Your draft is preserved.";
        this.status.textContent = this.#feedback;
      }
    } finally {
      this.#mutation = undefined;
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
    this.panel.dataset.paused = String(snapshot.paused);
    this.pause.textContent = snapshot.paused ? "Resume queue" : "Pause queue";
    this.pause.hidden = !snapshot.paused;
    this.status.textContent = this.#feedback ?? (snapshot.paused
      ? "Queue paused. Review the last outcome before resuming. Held prompts need a new submission." : "");
    const fingerprint = JSON.stringify(snapshot.items);
    if (!this.#editing && this.#fingerprint !== fingerprint) {
      this.#fingerprint = fingerprint;
      const focused = document.activeElement instanceof HTMLElement && this.list.contains(document.activeElement)
        ? document.activeElement : undefined;
      const inputId = focused?.closest<HTMLElement>("[data-input-id]")?.dataset.inputId;
      const action = focused?.dataset.queueAction;
      this.list.replaceChildren(...snapshot.items.map((item, i) => this.card(item, i)));
      if (inputId && action) this.focusRow(inputId, action);
    }
    this.renderDetails();
    this.options.onChange();
    // A turn-scoped stream can end before Core hands off the next prompt.
    // Queue transitions invalidate the transcript; unchanged observations do not.
    // Acceptance still invalidates when a very fast turn has already left
    // the queue and the returned projection is identical to its previous state.
    if (progressed || accepted) this.options.onProgress?.();
  }
  private card(item: PendingInput, index: number): HTMLElement {
    const card = document.createElement("li"); card.className = "agentic-queue__card";
    card.dataset.inputId = item.inputId; card.dataset.state = item.state;
    const position = document.createElement("span"); position.className = "agentic-queue__position";
    position.textContent = String(index + 1);
    const state = item.state === "held"
      ? this.button(`${heldFeedback(item).label} · Review`, () => this.inspect(item.inputId))
      : document.createElement("span");
    state.classList.add("agentic-queue__state");
    if (item.state === "held") {
      state.classList.add("agentic-queue__review");
      state.dataset.queueAction = "info";
      state.setAttribute("aria-label", "Review held prompt");
      state.setAttribute("aria-haspopup", "dialog");
    } else state.textContent = `${item.mode === "steer" ? "Update · " : ""}${labels[item.state]}`;
    const preview = document.createElement("p"); preview.className = "agentic-queue__preview"; preview.textContent = item.text;
    const actions = document.createElement("div"); actions.className = "agentic-queue__actions";
    if (item.state === "pending") {
      actions.append(this.iconButton("Edit queued prompt", "edit", () => {
        if (this.busy || this.#editing) return;
        this.#editing = item.inputId;
        card.dataset.editing = "true";
        const input = document.createElement("textarea"); input.value = item.text; input.setAttribute("aria-label", "Edit queued prompt");
        const finish = () => { this.#editing = undefined; this.#fingerprint = "";
          if (this.#snapshot) this.apply(this.#snapshot); this.focusRow(item.inputId, "edit"); };
        preview.replaceWith(input); actions.replaceChildren(
          this.button("Save", () => void this.mutate(() => this.options.operations.edit({ sessionId: this.options.sessionId,
            inputId: item.inputId, revision: item.revision, action: "edit", text: input.value }), finish)),
          this.button("Cancel", finish)); this.options.onChange(); input.focus();
      }));
    }
    if (item.state !== "held") {
      const info = this.iconButton("Queued prompt details", "info", () => this.inspect(item.inputId));
      info.setAttribute("aria-haspopup", "dialog");
      actions.append(info);
    }
    card.append(position, preview, state, actions); return card;
  }
  private focusRow(inputId: string, action: string): void {
    if (!this.options.elements.root.isConnected || this.options.elements.root.closest("[hidden], [inert]")) return;
    const row = [...this.list.children].find(element => (element as HTMLElement).dataset.inputId === inputId);
    const controls = [...row?.querySelectorAll<HTMLButtonElement>("button") ?? []];
    (controls.find(button => button.dataset.queueAction === action && !button.disabled) ??
      controls.find(button => button.dataset.queueAction === "info") ?? this.options.elements.goal).focus({ preventScroll: true });
  }
  private inspect(inputId: string): void {
    if (this.#disposed || !this.#snapshot?.items.some(item => item.inputId === inputId)) return;
    this.#inspecting = inputId;
    this.#focusComposerOnClose = false;
    this.#detailsFingerprint = "";
    this.#details ??= createDialogController({ id: `queue-details-${crypto.randomUUID()}`,
      title: "Queued prompt", closeLabel: "Close queued prompt details", size: "small",
      onCloseAutoFocus: () => {
        if (this.#disposed) return;
        if (this.#focusComposerOnClose) this.options.elements.goal.focus({ preventScroll: true });
        else if (this.#inspecting) this.focusRow(this.#inspecting, "info");
      } });
    this.renderDetails();
    this.#details.show();
  }
  private renderDetails(): void {
    const dialog = this.#details;
    const snapshot = this.#snapshot;
    if (!dialog || !snapshot || !this.#inspecting) return;
    const index = snapshot.items.findIndex(item => item.inputId === this.#inspecting);
    const item = snapshot.items[index];
    if (!item) { dialog.close(); return; }
    const canControlQueue = snapshot.paused || snapshot.items.some(input => input.mode === "queue");
    const fingerprint = JSON.stringify([item, index, snapshot.paused, canControlQueue]);
    if (fingerprint === this.#detailsFingerprint) return;
    this.#detailsFingerprint = fingerprint;
    dialog.title.textContent = item.mode === "steer" ? "Current-job update" : "Queued prompt";
    dialog.setDescription(`${index + 1}. ${item.state === "held" ? heldFeedback(item).label : labels[item.state]}${snapshot.paused ? " · Queue paused" : ""}`);
    const prompt = document.createElement("p"); prompt.className = "agentic-queue-details__prompt"; prompt.textContent = item.text;
    const explanation = document.createElement("p"); explanation.className = "agentic-queue-details__explanation";
    explanation.textContent = item.state === "held"
      ? `${heldFeedback(item).explanation} This saved prompt will not run again automatically. To send a new request, copy it to the composer${snapshot.paused ? ", resume the queue," : ""} and press Send.`
      : item.mode === "steer" ? "A user update for the next model call in the current job."
        : item.state === "pending" ? "This prompt will start after the current job and earlier queued prompts finish."
          : "This prompt has already been handed off. It can no longer be edited or reordered.";
    const actions = document.createElement("div"); actions.className = "agentic-queue-details__actions";
    if (item.state === "pending" && item.mode === "queue")
      for (const [label, action] of [["Move earlier", "earlier"], ["Move later", "later"]] as const)
        actions.append(this.button(label, () => void this.edit(item, action)));
    if (item.state === "held") {
      const copyDraft = (textOnly: boolean) => {
        const goal = this.options.elements.goal;
        if (textOnly && (goal.value || !this.options.prepareTextOnlyDraft())) {
          this.#detailsFeedback.textContent = goal.value
            ? "Finish your current draft before copying this prompt as text only."
            : "Copy as text only needs an idle composer with no draft attachments.";
          return;
        }
        goal.value = goal.value ? `${goal.value}\n\n${item.text}` : item.text;
        this.#focusComposerOnClose = true;
        goal.dispatchEvent(new Event("input", { bubbles: true })); dialog.close();
      };
      if (item.reason === "routing_target_files_unsupported")
        actions.append(this.button("Copy as text only", () => copyDraft(true)));
      actions.append(this.button("Copy to composer", () => copyDraft(false)));
    }
    if (item.state === "pending" || item.state === "held") {
      const remove = this.button("Remove", () => void this.edit(item, "remove"));
      remove.dataset.variant = "danger-quiet"; actions.append(remove);
    }
    if (canControlQueue)
      actions.append(this.button(snapshot.paused ? "Resume queue" : "Pause queue", () => void this.togglePause()));
    for (const button of actions.querySelectorAll<HTMLButtonElement>("button")) button.disabled = this.busy;
    const focused = document.activeElement instanceof HTMLButtonElement && dialog.body.contains(document.activeElement)
      ? document.activeElement.textContent : undefined;
    dialog.body.replaceChildren(prompt, explanation, actions, this.#detailsFeedback);
    if (focused !== undefined) ([...actions.querySelectorAll<HTMLButtonElement>("button")]
      .find(button => button.textContent === focused) ?? dialog.element?.querySelector<HTMLButtonElement>(".br-dialog-window__close"))?.focus();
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
    if (this.busy || this.#disposed) return;
    this.beginMutation("update");
    try { const snapshot = await action(); if (!this.#disposed) { finish?.(); this.apply(snapshot); } }
    catch { if (!this.#disposed) {
      this.#feedback = "The queue changed or could not be updated. Review the current queue before retrying.";
      this.status.textContent = this.#feedback;
    } }
    finally { this.#mutation = undefined; if (!this.#disposed) { this.options.onChange(); void this.refresh(); } }
  }
  private beginMutation(kind: "enqueue" | "update"): void {
    // A read begun before this command cannot undo its acknowledged projection.
    // Pause polling while preparation/admission is in flight; refresh afterward.
    this.#readSequence++; clearTimeout(this.#fallbackTimer);
    this.#readAbort?.abort(); this.#readAbort = undefined; this.#reading = undefined;
    this.#feedback = undefined;
    this.#mutation = kind; this.options.onChange();
  }
  private button(label: string, action: () => void) {
    const button = document.createElement("button"); button.type = "button";
    button.className = "br-button agentic-queue__action"; button.dataset.variant = "quiet"; button.textContent = label;
    button.addEventListener("click", action); return button;
  }
  private iconButton(label: string, icon: "edit" | "info", action: () => void) {
    const button = this.button(label, action);
    button.classList.add("br-icon-button"); button.dataset.queueAction = icon;
    button.setAttribute("aria-label", label); setUiTooltip(button, label);
    button.replaceChildren(createIconElement(icon)); return button;
  }
  dispose(): void {
    this.#disposed = true; this.#abort.abort(); clearTimeout(this.#fallbackTimer);
    this.#details?.dispose();
    this.panel.remove(); this.steer.remove();
  }
}
