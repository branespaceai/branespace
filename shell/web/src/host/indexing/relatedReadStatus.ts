import { createDialogController, createIconElement } from "@brane-uikit";
import type { RelatedReadStatusOutlet } from "../../contracts/relevance/recovery";
import { bindUiTooltips, setUiTooltip } from "../ui/tooltipOverlay";

type Lane = Parameters<RelatedReadStatusOutlet["update"]>[0];
type Observation = NonNullable<Parameters<RelatedReadStatusOutlet["update"]>[1]>;
const LABELS: Record<Lane, string> = {
  conversations: "Related conversations", records: "Related records", view: "Related-item view",
  indexing: "Related-item indexing", indexes: "Indexes",
};
let nextId = 0;

/** Disposable read status. It schedules presentation only, never a query. */
export class RelatedReadStatus implements RelatedReadStatusOutlet {
  readonly fallback = document.createElement("div");
  readonly button = document.createElement("button");
  readonly #observations = new Map<Lane, { value: Observation; visible: boolean; timer?: number }>();
  readonly #rows = new Map<Lane, { root: HTMLElement; message: HTMLElement; retry: HTMLButtonElement; actions: HTMLElement }>();
  readonly #dialog = createDialogController({ id: `related-read-status-${++nextId}`, title: "Related items",
    description: "Related-item checks do not prevent you from continuing the conversation.", size: "small",
    onCloseAutoFocus: () => {
      if (this.#disposed || !this.#restoreFocus || this.#dialog.open) return;
      const target = this.button.hidden ? this.fallbackFocus?.() : this.button;
      if (target?.isConnected && !target.closest("[hidden], [inert], [aria-hidden='true']")) target.focus({ preventScroll: true });
    } });
  readonly #summary = document.createElement("p");
  readonly #tooltips;
  #disposed = false;
  #restoreFocus = true;

  constructor(private readonly changed: () => void, private readonly fallbackFocus?: () => HTMLElement | undefined) {
    this.fallback.className = "related-read-status-fallback";
    this.button.type = "button";
    this.button.className = "br-button related-read-status-button";
    this.button.dataset.variant = "quiet";
    this.button.setAttribute("aria-haspopup", "dialog");
    this.button.setAttribute("aria-controls", this.#dialog.id);
    this.button.setAttribute("aria-expanded", "false");
    this.button.append(createIconElement("info"));
    this.button.addEventListener("click", () => {
      this.#restoreFocus = true;
      this.button.setAttribute("aria-expanded", "true");
      this.#dialog.show();
    });
    this.#dialog.events.addEventListener("close", () => {
      this.button.setAttribute("aria-expanded", "false");
    });
    this.fallback.append(this.button, this.#dialog.host);
    this.#dialog.body.classList.add("related-read-status-details");
    this.#summary.tabIndex = -1;
    this.#dialog.body.append(this.#summary);
    this.#tooltips = bindUiTooltips(this.button);
    this.render();
  }

  get visibleInFallback(): boolean { return !this.button.hidden && this.button.parentElement === this.fallback; }

  update(lane: Lane, observation: Observation | undefined): void {
    if (this.#disposed) return;
    const previous = this.#observations.get(lane);
    if (observation === undefined) {
      window.clearTimeout(previous?.timer);
      this.#observations.delete(lane);
    } else if (lane === "indexing" || lane === "indexes") {
      window.clearTimeout(previous?.timer);
      this.#observations.set(lane, { value: observation, visible: true });
    } else if (previous?.visible) {
      previous.value = observation;
    } else if (observation.refreshing) {
      window.clearTimeout(previous?.timer);
      this.#observations.delete(lane);
    } else if (previous) {
      previous.value = observation;
    } else {
      const current = { value: observation, visible: false, timer: undefined as number | undefined };
      current.timer = window.setTimeout(() => {
        if (this.#disposed || this.#observations.get(lane) !== current) return;
        current.timer = undefined;
        current.visible = true;
        this.render();
      }, 5_000);
      this.#observations.set(lane, current);
    }
    this.render();
  }

  place(anchor?: HTMLElement): void {
    const destination = anchor ?? this.fallback;
    if (!this.#disposed && this.button.parentElement !== destination) {
      const focused = document.activeElement === this.button;
      destination.append(this.button);
      this.render();
      if (focused) {
        const target = this.button.hidden ? this.fallbackFocus?.() : this.button;
        if (target?.isConnected && !target.closest("[hidden], [inert], [aria-hidden='true']"))
          target.focus({ preventScroll: true });
      }
    }
  }

  dismiss(): void {
    this.#restoreFocus = false;
    this.#dialog.close();
  }

  dispose(): void {
    this.#disposed = true;
    for (const observation of this.#observations.values()) window.clearTimeout(observation.timer);
    this.#tooltips.dispose();
    this.#dialog.dispose();
    this.button.remove();
    this.fallback.remove();
  }

  private render(): void {
    const visible = [...this.#observations].filter(([, value]) => value.visible);
    const indexingOnly = visible.every(([lane]) => lane === "indexing" || lane === "indexes");
    // Index maintenance belongs to the semantic toolbar and System settings.
    // It cannot create a fallback control beside the conversation composer.
    this.button.hidden = visible.length === 0 || indexingOnly && this.button.parentElement === this.fallback;
    this.fallback.hidden = !this.visibleInFallback;
    const label = visible.length === 0 ? "Related-item check details" :
      indexingOnly ? "Indexing details" :
      visible.length === 1 ? `${LABELS[visible[0]![0]]} unavailable` : "Related items incomplete";
    this.button.setAttribute("aria-label", label);
    setUiTooltip(this.button, label);
    this.#summary.textContent = visible.length === 0 ? "The latest related-item check no longer reports this problem." :
      "Some related items could not be checked. Results may be incomplete.";
    for (const [lane, row] of this.#rows) {
      row.root.hidden = !visible.some(([key]) => key === lane);
      if (row.root.hidden && row.root.contains(document.activeElement)) this.#summary.focus({ preventScroll: true });
    }
    for (const [lane, observation] of visible) {
      let row = this.#rows.get(lane);
      if (!row) {
        const root = document.createElement("section"), heading = document.createElement("strong");
        const message = document.createElement("p"), retry = document.createElement("button"), actions = document.createElement("div");
        actions.addEventListener("click", event => {
          if (event.target instanceof Element && event.target.closest("button")) this.dismiss();
        }, { capture: true });
        heading.textContent = LABELS[lane];
        retry.type = "button";
        retry.className = "br-button";
        retry.dataset.variant = "secondary";
        retry.addEventListener("click", () => {
          const current = this.#observations.get(lane);
          if (!current?.visible || current.value.refreshing || !current.value.retry) return;
          current.value.retry();
        });
        root.append(heading, message, retry, actions);
        this.#dialog.body.append(root);
        row = { root, message, retry, actions };
        this.#rows.set(lane, row);
      }
      row.root.hidden = false;
      row.message.textContent = observation.value.message;
      row.retry.textContent = observation.value.refreshing ? "Checking…" : `Refresh ${LABELS[lane].toLowerCase()}`;
      row.retry.disabled = observation.value.refreshing || observation.value.retry === undefined;
      row.retry.hidden = observation.value.retry === undefined;
      // The all-owner review already includes the narrow relevance review.
      const actions = (observation.value.actions ?? []).filter(action =>
        !(lane === "indexing" && visible.some(([key]) => key === "indexes") &&
          action.classList.contains("spatial-indexing-setup")));
      for (const child of [...row.actions.children]) if (!actions.includes(child as HTMLButtonElement)) child.remove();
      actions.forEach((action, index) => {
        if (row!.actions.children[index] !== action) row!.actions.insertBefore(action, row!.actions.children[index] ?? null);
      });
    }
    this.changed();
    if (this.button.hidden && document.activeElement === this.button) {
      const target = this.fallbackFocus?.();
      if (target) target.focus({ preventScroll: true });
      else this.button.blur();
    }
  }
}
