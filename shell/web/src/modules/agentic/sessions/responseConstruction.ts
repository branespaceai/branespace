import type { AgentSessionView } from "../../../contracts/agents/agentic";
import type { ResponseConstructionOperations, ResponseConstructionReview } from "../../../contracts/agents/responseConstruction";
import type { BoundedRequest } from "../lifecycle/requests";
import type { WorkspaceElements } from "../workspace/view";

/** Reattaches to the active turn; only an explicit decision can authorize filters. */
export class ResponseConstructionController {
  readonly root = document.createElement("section");
  readonly #copy = document.createElement("p");
  readonly #rendering = document.createElement("pre");
  readonly #facts = document.createElement("p");
  readonly #providers = document.createElement("ol");
  readonly #details = document.createElement("details");
  readonly #approve = document.createElement("button");
  readonly #deny = document.createElement("button");
  readonly #refresh = document.createElement("button");
  #turnId: string | undefined;
  #review: ResponseConstructionReview | null = null;
  #timer: ReturnType<typeof setTimeout> | undefined;
  #request: BoundedRequest | undefined;
  #deciding = false;
  #settled = false;
  #disposed = false;
  constructor(
    private readonly operations: ResponseConstructionOperations,
    private readonly sessionId: string,
    private readonly elements: WorkspaceElements,
    private readonly request: (milliseconds: number) => BoundedRequest,
    private readonly isActive: () => boolean,
    private readonly attention: (pending: boolean) => void,
  ) {
    this.root.className = "agentic-card agentic-tool-consent";
    this.root.hidden = true;
    this.root.tabIndex = -1;
    this.root.setAttribute("role", "dialog");
    this.root.setAttribute("aria-label", "Review response filters");
    const title = document.createElement("h3");
    title.textContent = "Review response filters";
    this.#copy.setAttribute("role", "status");
    this.#rendering.setAttribute("aria-label", "Complete response-filter plan from Core");
    const technical = document.createElement("summary"); technical.textContent = "Technical details";
    this.#details.append(technical, this.#rendering);
    const actions = document.createElement("div");
    actions.className = "agentic-tool-consent__actions";
    for (const [button, decision] of [[this.#approve, "approve"], [this.#deny, "deny"]] as const) {
      button.type = "button"; button.className = "br-button agentic-secondary-action";
      button.textContent = decision === "approve" ? "Approve filters" : "Deny filters";
      button.addEventListener("click", () => void this.decide(decision)); actions.append(button);
    }
    this.#refresh.type = "button";
    this.#refresh.className = "br-button agentic-secondary-action";
    this.#refresh.textContent = "Check review";
    this.#refresh.hidden = true;
    this.#refresh.addEventListener("click", () => {
      if (!this.#disposed && !this.#deciding && !this.#request) this.schedule(0);
    });
    actions.append(this.#refresh);
    this.root.append(title, this.#copy, this.#providers, this.#facts, this.#details, actions);
    elements.operationApprovalDock.append(this.root);
  }
  get pending(): boolean { return this.#review !== null && !this.#deciding; }
  sync(view: AgentSessionView): void {
    const active = view.summary.activeTurnId;
    const turn = view.turns.find((item) => item.turnId === active);
    const supported = turn?.executionProfile === "agent.run.sequential.conversation_tools_trusted_host.v4" ||
      turn?.executionProfile === "agent.run.sequential.conversation_contextual_tools_trusted_host.v5";
    const turnId = supported ? active ?? undefined : undefined;
    if (turnId !== this.#turnId) {
      clearTimeout(this.#timer); this.#request?.abort(); this.#request = undefined;
      this.#turnId = turnId; this.#settled = this.#deciding = false; this.hide();
    }
    if (turnId && !this.#request && !this.#deciding && !this.#settled) this.schedule(0);
  }
  dispose(): void {
    this.#disposed = true; clearTimeout(this.#timer); this.#request?.abort(); this.#request = undefined;
    this.operations.clear(); this.hide(); this.root.remove();
  }
  private schedule(delay: number): void {
    clearTimeout(this.#timer);
    this.#timer = setTimeout(() => { this.#timer = undefined; void this.refresh(); }, delay);
  }
  private async refresh(): Promise<void> {
    const turnId = this.#turnId;
    if (!turnId || this.#disposed || this.#settled || this.#deciding || this.#request) return;
    const request = this.request(8_000); this.#request = request;
    try {
      const observed = await this.operations.observe({ sessionId: this.sessionId, turnId, signal: request.signal });
      if (this.#disposed || turnId !== this.#turnId || request.signal.aborted) return;
      if (observed.state === "finished") { this.#settled = true; this.hide(); }
      else if (observed.review) this.show(observed.review);
      else this.hide();
    } catch {
      if (!this.#disposed && turnId === this.#turnId && !request.signal.aborted && !this.root.hidden) {
        // Background discovery does not prove a review exists. A previously
        // displayed review or uncertain decision still retains visible recovery.
        this.issue("Response-filter review could not be confirmed. Branespace is checking again; no decision will be repeated automatically.");
      }
    } finally {
      request.finish();
      if (this.#request === request) this.#request = undefined;
      if (!this.#disposed && turnId === this.#turnId && !this.#settled && !this.#deciding) this.schedule(500);
    }
  }
  private show(review: ResponseConstructionReview): void {
    const changed = this.#review?.reviewId !== review.reviewId || this.root.hidden;
    this.#review = review;
    this.#copy.textContent = review.providers.length
      ? "These filters receive the final response locally, in the order shown, before publication. Review their providers. Approval applies once to this turn."
      : "No optional filters are selected. Branespace will still check the response before publishing it. Approval applies once to this turn.";
    this.#providers.replaceChildren(...review.providers.map((provider) => {
      const item = document.createElement("li"); item.textContent = provider; return item;
    }));
    this.#providers.hidden = review.providers.length === 0; this.#details.hidden = false;
    this.#rendering.textContent = review.rendering; this.#rendering.hidden = false;
    this.#facts.textContent = `Fingerprint ${review.fingerprint} · Expires ${review.expiresAt}`;
    this.#facts.hidden = false;
    this.#approve.hidden = this.#deny.hidden = false;
    this.#refresh.hidden = true;
    this.#approve.disabled = this.#deny.disabled = Date.parse(review.expiresAt) <= Date.now();
    this.root.hidden = false; this.attention(true);
    if (changed && this.isActive()) this.root.focus({ preventScroll: true });
  }
  private async decide(decision: "approve" | "deny"): Promise<void> {
    const turnId = this.#turnId, review = this.#review;
    if (!turnId || !review || !this.isActive() || this.#disposed || this.#deciding || Date.parse(review.expiresAt) <= Date.now()) return;
    this.#deciding = true; clearTimeout(this.#timer); this.#request?.abort();
    this.attention(false);
    const request = this.request(15_000); this.#request = request;
    this.#approve.disabled = this.#deny.disabled = true;
    this.#copy.textContent = "Submitting your decision…";
    try {
      await this.operations.decide({ sessionId: this.sessionId, turnId, reviewId: review.reviewId, decision, signal: request.signal });
      if (!this.#disposed && turnId === this.#turnId) { this.#settled = true; this.hide(); }
    } catch {
      if (!this.#disposed && turnId === this.#turnId) this.issue("The decision outcome is uncertain. Branespace is checking the turn and will not send the decision again automatically.");
    } finally {
      request.finish();
      if (this.#request === request) this.#request = undefined;
      if (!this.#disposed && turnId === this.#turnId) { this.#deciding = false; if (!this.#settled) this.schedule(500); }
    }
  }
  private issue(message: string): void {
    this.#review = null; this.#copy.textContent = message;
    this.#facts.hidden = this.#details.hidden = this.#providers.hidden = this.#approve.hidden = this.#deny.hidden = true;
    this.#refresh.hidden = false;
    this.root.hidden = false; this.attention(false);
  }
  private hide(): void {
    const focused = this.root.contains(document.activeElement);
    this.#review = null; this.root.hidden = true; this.attention(false);
    if (focused && this.isActive()) this.elements.history.focus({ preventScroll: true });
  }
}
