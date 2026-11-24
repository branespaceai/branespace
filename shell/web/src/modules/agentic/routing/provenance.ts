import { createDialogController, createIconElement, type DialogController } from "@brane-uikit";
import type { RoutingConversationOperations } from "../../../contracts/routing/routingRuns";
import type { OpenRoutingProfileDetails } from "../../../contracts/routing/profileNavigation";
import { setUiTooltip } from "../../../host/ui/tooltipOverlay";
import type { BoundedRequest } from "../lifecycle/requests";

/** Provenance is inspected on demand; transcript rendering never fans out reads. */
export class RoutingProvenance {
  #disposed = false;
  #dialog: DialogController | undefined;
  #request: BoundedRequest | undefined;
  #sequence = 0;
  constructor(private readonly options: {
    operations: RoutingConversationOperations | undefined;
    sessionId: string;
    viewId: string;
    request: (milliseconds: number) => BoundedRequest;
    openDetails: OpenRoutingProfileDetails | undefined;
  }) {}
  dispose(): void { this.#disposed = true; this.#request?.abort(); this.#dialog?.dispose(); }
  decorate(history: HTMLElement): void {
    if (!this.options.operations || this.#disposed) return;
    for (const card of history.querySelectorAll<HTMLElement>('[data-role="assistant"][data-turn-id]')) {
      if (card.querySelector('[data-routing-details]')) continue;
      const actions = card.querySelector(".agentic-session-message__actions");
      if (!actions) continue;
      const button = document.createElement("button");
      button.type = "button"; button.className = "br-chat-action agentic-message-action";
      button.dataset.routingDetails = ""; button.setAttribute("aria-label", "Routing details");
      button.setAttribute("aria-haspopup", "dialog"); setUiTooltip(button, "Routing details");
      button.append(createIconElement("info")); actions.append(button);
      button.addEventListener("click", () => { void this.inspect(card.dataset.turnId!); });
    }
  }
  private async inspect(turnId: string): Promise<void> {
    if (!this.options.operations || this.#disposed) return;
    const dialog = this.#dialog ??= createDialogController({ id: `agentic-routing-details-${this.options.viewId}`,
      title: "Routing details", closeLabel: "Close routing details", size: "small" });
    this.#request?.abort();
    const sequence = ++this.#sequence;
    const request = this.#request = this.options.request(8_000);
    const close = () => request.abort();
    dialog.events.addEventListener("close", close, { once: true });
    dialog.body.textContent = "Reading routing details…"; dialog.show();
    try {
      const receipt = await this.options.operations.inspectTurn({ sessionId: this.options.sessionId, turnId, signal: request.signal });
      if (this.#disposed || sequence !== this.#sequence || !dialog.open) return;
      if (request.signal.aborted) throw new Error("Routing details read expired.");
      dialog.body.textContent = receipt?.selectedTarget
        ? `Routed to “${receipt.selectedTarget.alias}”. The response shows the Profile and model that executed this turn.`
        : "This turn was submitted directly.";
      if (receipt?.reasonCode === "routing_images_omitted") {
        dialog.body.append(" The profile received your text. Images stayed in this conversation.");
      }
      if (receipt && this.options.openDetails) {
        const review = document.createElement("button"); review.type = "button";
        review.className = "br-button br-button--small"; review.textContent = "Open routing Profile";
        review.addEventListener("click", async () => {
          dialog.close();
          try { await this.options.openDetails!({ profileId: receipt.routerProfileId, expectedRevision: receipt.routerProfileRevision }); }
          catch { /* Profile navigation cannot alter historical routing evidence. */ }
        });
        dialog.body.append(review);
      }
    } catch {
      if (!this.#disposed && sequence === this.#sequence && dialog.open)
        dialog.body.textContent = "Routing details are unavailable. Close and open these details to check again.";
    } finally {
      request.finish(); dialog.events.removeEventListener("close", close);
      if (this.#request === request) this.#request = undefined;
    }
  }
}
