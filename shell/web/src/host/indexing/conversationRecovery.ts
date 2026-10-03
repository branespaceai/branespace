import type { Disposable } from "../../composition/contracts";
import type { ConversationRecoveryOutlet, IndexingNoticeSource } from "../../contracts/relevance/recovery";
import { feedbackNotice } from "../ui/feedbackNotice";
import { RelatedReadStatus } from "./relatedReadStatus";
import "./conversationRecovery.css";

/** One conversation alert combines independent index and retrieval observations. */
export class ConversationRecoveryNotice implements ConversationRecoveryOutlet {
  readonly element = document.createElement("div");
  readonly relatedReads: RelatedReadStatus;
  readonly #notice = feedbackNotice("", "warning");
  readonly #heading = document.createElement("strong");
  readonly #message = this.#notice.querySelector<HTMLElement>(".agentic-notice__message")!;
  readonly #actions = document.createElement("div");
  readonly #review = document.createElement("button");
  readonly #subscription: Disposable | undefined;
  #relatedActions: readonly HTMLButtonElement[] = [];
  #error = false;

  constructor(private readonly source?: IndexingNoticeSource) {
    this.relatedReads = new RelatedReadStatus(() => { if (this.relatedReads) this.render(); },
      () => this.element.nextElementSibling?.querySelector<HTMLElement>("textarea, button, [tabindex='0']") ?? undefined);
    this.element.className = "conversation-recovery spatial-status";
    const content = document.createElement("div");
    content.className = "spatial-status__content";
    this.#actions.className = "spatial-status__actions";
    this.#review.type = "button";
    this.#review.className = "br-button conversation-indexing-review";
    this.#review.dataset.variant = "primary";
    this.#review.textContent = "Review affected indexes";
    this.#review.addEventListener("click", () => source?.review(this.#message.textContent !== ""));
    content.append(this.#heading, this.#message, this.#actions);
    this.#notice.append(content);
    this.element.append(this.#notice, this.relatedReads.fallback);
    this.#subscription = source?.subscribe(() => this.render());
    this.render();
  }

  updateRelatedContext(message: string, error: boolean, actions: readonly HTMLButtonElement[]): void {
    if (this.#message.textContent !== message) this.#message.textContent = message;
    this.#relatedActions = actions;
    this.#error = error;
    this.render();
  }

  dispose(): void {
    this.#subscription?.dispose();
    this.relatedReads.dispose();
    this.element.remove();
  }

  private render(): void {
    const count = this.source?.neededCount() ?? 0;
    const title = count > 0 ? `Reindexing needed (${count})` : "";
    if (this.#heading.textContent !== title) this.#heading.textContent = title;
    this.#heading.hidden = count === 0;
    this.#message.hidden = this.#message.textContent === "";
    const tone = this.#error ? "error" : "warning";
    if (this.#notice.dataset.tone !== tone) {
      this.#notice.classList.toggle("agentic-notice--error", this.#error);
      this.#notice.classList.toggle("agentic-notice--warning", !this.#error);
      this.#notice.dataset.tone = tone;
      this.#notice.setAttribute("role", this.#error ? "alert" : "status");
      this.#notice.setAttribute("aria-live", this.#error ? "assertive" : "polite");
    }
    // Reuse controls during polling so focus and live announcements stay stable.
    // The all-owner review includes the narrower relevance review when needed.
    const actions = count > 0
      ? [this.#review, ...this.#relatedActions.filter(action => !action.classList.contains("spatial-indexing-setup"))]
      : this.#relatedActions;
    for (const child of [...this.#actions.children]) if (!actions.includes(child as HTMLButtonElement)) child.remove();
    actions.forEach((action, index) => {
      if (this.#actions.children[index] !== action) this.#actions.insertBefore(action, this.#actions.children[index] ?? null);
    });
    const warningHidden = count === 0 && this.#message.hidden;
    this.element.hidden = warningHidden && !this.relatedReads.visibleInFallback;
    if (warningHidden) this.#notice.remove();
    else if (!this.#notice.parentElement) this.element.append(this.#notice);
  }
}
