import { createIconElement } from "@brane-uikit";
import { setUiTooltip } from "../ui/tooltipOverlay";

const CARD = ".contextual-view[data-order-key]";
const GRIP = ".contextual-view__move";
const UNAVAILABLE = "[hidden], [inert], .spatial-enhancement--full, .contextual-view--expanded";

export function createCardMoveGrip(title: string): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "br-button br-icon-button contextual-view__move";
  button.dataset.variant = "quiet";
  button.setAttribute("aria-label", `Move card: ${title}`);
  button.setAttribute("aria-pressed", "false");
  button.setAttribute("aria-description", "Drag to another card, use the arrow keys, or select two move grips.");
  setUiTooltip(button, "Drag to move, or select this grip and then another.");
  button.append(createIconElement("grip"));
  return button;
}

function scrollContainer(card: HTMLElement): HTMLElement | undefined {
  for (let node = card.parentElement; node; node = node.parentElement) {
    if (node.scrollHeight > node.clientHeight && /^(auto|scroll)$/.test(getComputedStyle(node).overflowY)) return node;
  }
}

/** Layout belongs to the conversation's Shell view. Moving an iframe in the DOM can reload it. */
export class ContextualCardOrder {
  readonly #listeners = new AbortController();
  readonly #status = document.createElement("span");
  #key?: string;
  readonly #positions = new Map<string, number>();
  #source?: HTMLElement;
  #target?: HTMLElement;
  #gesture?: AbortController;
  #pointer?: { id: number; grip: HTMLElement; card: HTMLElement; x: number; y: number; dragging: boolean; scroll?: HTMLElement };
  #ignoreClick = false;
  #scrollFrame?: number;

  constructor(private readonly dock: HTMLElement) {
    this.#status.className = "br-sr-only";
    this.#status.setAttribute("aria-live", "polite");
    this.#status.setAttribute("aria-atomic", "true");
    dock.append(this.#status);
    const events = { capture: true, signal: this.#listeners.signal };
    dock.addEventListener("pointerdown", event => {
      const card = this.grippedCard(event.target);
      if (!card || this.#pointer || !event.isPrimary || event.button !== 0 || event.ctrlKey || this.visibleCards().length < 2) return;
      const grip = card.querySelector<HTMLElement>(GRIP)!;
      this.#ignoreClick = false;
      this.#pointer = { id: event.pointerId, grip, card, x: event.clientX, y: event.clientY, dragging: false };
      this.watchGesture();
      // Capture before the first movement can cross into an opaque plugin frame.
      grip.setPointerCapture(event.pointerId);
      dock.dataset.movingCard = "";
    }, events);
    dock.addEventListener("pointermove", event => {
      const drag = this.#pointer;
      if (!drag || event.pointerId !== drag.id) return;
      if (!drag.dragging) {
        if (Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 4) return;
        drag.dragging = true;
        drag.scroll = scrollContainer(dock);
        this.markSource(drag.card);
      }
      event.preventDefault();
      this.trackDrop(event.clientX, event.clientY);
    }, events);
    dock.addEventListener("pointerup", event => {
      const drag = this.#pointer;
      if (!drag || event.pointerId !== drag.id) return;
      if (drag.dragging) this.place(drag.card, this.card(document.elementFromPoint(event.clientX, event.clientY)));
      else {
        this.releasePointer(false);
        if (!this.#source) this.clear();
      }
    }, events);
    for (const type of ["pointercancel", "lostpointercapture"] as const) dock.addEventListener(type, event => {
      if (this.#pointer?.id === event.pointerId) this.clear();
    }, events);
    dock.addEventListener("click", event => {
      const card = this.grippedCard(event.target);
      if (!card || event.ctrlKey || event.metaKey || this.visibleCards().length < 2) return;
      event.stopPropagation();
      if (this.#ignoreClick && event.detail > 0) return;
      if (this.#source) this.place(this.#source, card);
      else {
        this.watchGesture();
        this.markSource(card);
        this.#status.textContent = "Select another card’s move grip to place this card. Escape cancels.";
      }
    }, events);
    dock.addEventListener("keydown", event => {
      const card = this.grippedCard(event.target);
      if (!card || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      const backwards = event.key === "ArrowLeft" || event.key === "ArrowUp";
      if (!backwards && event.key !== "ArrowRight" && event.key !== "ArrowDown") return;
      event.preventDefault();
      event.stopPropagation();
      const cards = this.visibleCards();
      this.place(card, cards[cards.indexOf(card) + (backwards ? -1 : 1)]);
    }, events);
  }

  setConversation(id: string | undefined): void {
    this.clear();
    this.#key = id ? `branespace.contextual-card-order.v1:${id}` : undefined;
    this.#positions.clear();
    if (this.#key) {
      try {
        const saved: unknown = JSON.parse(localStorage.getItem(this.#key) ?? "null");
        if (Array.isArray(saved) && saved.every(key => typeof key === "string")) this.setOrder(saved);
      } catch { /* Storage is optional for a local layout preference. */ }
    }
    this.refresh(true);
  }

  refresh(reset = false): void {
    const active = this.#pointer?.card ?? this.#source;
    if (active && (!this.card(active) || this.visibleCards().length < 2)) this.clear();
    if (!reset && this.#positions.size === 0) return;
    for (const card of this.dock.querySelectorAll<HTMLElement>(`:scope > ${CARD}`)) {
      // New cards follow the saved ones in their natural order.
      const value = this.#positions.size ? String(this.position(card)) : "";
      if (card.style.getPropertyValue("--contextual-card-order") !== value)
        card.style.setProperty("--contextual-card-order", value);
    }
  }

  dispose(): void {
    this.clear();
    this.#listeners.abort();
    this.#status.remove();
  }

  private card(target: EventTarget | null): HTMLElement | undefined {
    const card = target instanceof Element ? target.closest<HTMLElement>(CARD) : null;
    return this.#key && card?.parentElement === this.dock && card.isConnected &&
      !card.closest(UNAVAILABLE) && !this.dock.querySelector(".contextual-view--expanded") ? card : undefined;
  }

  private grippedCard(target: EventTarget | null): HTMLElement | undefined {
    return target instanceof Element && target.closest(GRIP) ? this.card(target) : undefined;
  }

  private visibleCards(): HTMLElement[] {
    return [...this.dock.querySelectorAll<HTMLElement>(`:scope > ${CARD}:not([hidden]):not([inert])`)]
      .sort((a, b) => this.position(a) - this.position(b));
  }

  private position(card: HTMLElement): number {
    return this.#positions.get(card.dataset.orderKey!) ?? this.#positions.size;
  }

  private setOrder(keys: readonly string[]): void {
    this.#positions.clear();
    for (const key of keys) if (!this.#positions.has(key)) this.#positions.set(key, this.#positions.size);
  }

  private watchGesture(): void {
    if (this.#gesture) return;
    this.#gesture = new AbortController();
    const events = { capture: true, signal: this.#gesture.signal };
    window.addEventListener("blur", () => this.clear(), { signal: this.#gesture.signal });
    document.addEventListener("keydown", event => {
      if (event.key !== "Escape") return;
      this.clear();
      event.preventDefault();
      event.stopPropagation();
    }, events);
    document.addEventListener("pointerdown", event => {
      if (!this.grippedCard(event.target)) this.clear();
    }, events);
    document.addEventListener("focusin", event => {
      if (event.target instanceof Node && !this.dock.contains(event.target)) this.clear();
    }, events);
  }

  private markSource(card?: HTMLElement): void {
    if (this.#source) {
      delete this.#source.dataset.moveSource;
      this.#source.querySelector(GRIP)?.setAttribute("aria-pressed", "false");
    }
    this.#source = card;
    if (card) {
      card.dataset.moveSource = "";
      card.querySelector(GRIP)?.setAttribute("aria-pressed", "true");
    }
  }

  private trackDrop(x: number, y: number): void {
    if (this.#scrollFrame !== undefined) cancelAnimationFrame(this.#scrollFrame);
    const target = this.card(document.elementFromPoint(x, y));
    this.highlight(target === this.#source ? undefined : target);
    const scroll = this.#pointer?.scroll;
    if (!scroll) return;
    const rect = scroll.getBoundingClientRect();
    if (x < rect.left || x > rect.right || y < rect.top || y > rect.bottom) return;
    const edge = 40;
    const step = Math.min(0, y - rect.top - edge) + Math.max(0, y - rect.bottom + edge);
    if (!step) return;
    this.#scrollFrame = requestAnimationFrame(() => {
      const previous = scroll.scrollTop;
      scroll.scrollTop += Math.sign(step) * Math.ceil(Math.abs(step) / 3);
      if (scroll.scrollTop !== previous) this.trackDrop(x, y);
    });
  }

  private releasePointer(suppressClick = true): void {
    const drag = this.#pointer;
    this.#pointer = undefined;
    if (drag && suppressClick) this.#ignoreClick = true;
    if (drag?.grip.hasPointerCapture(drag.id)) drag.grip.releasePointerCapture(drag.id);
    if (this.#scrollFrame !== undefined) cancelAnimationFrame(this.#scrollFrame);
    this.#scrollFrame = undefined;
    delete this.dock.dataset.movingCard;
  }

  private highlight(target: HTMLElement | undefined): void {
    if (this.#target === target) return;
    if (this.#target) delete this.#target.dataset.moveTarget;
    this.#target = target;
    if (target) target.dataset.moveTarget = "";
  }

  private clear(): void {
    this.#gesture?.abort();
    this.#gesture = undefined;
    this.highlight(undefined);
    this.markSource();
    this.releasePointer();
    this.#status.textContent = "";
  }

  private place(source: HTMLElement | undefined, target: HTMLElement | undefined): void {
    this.clear();
    if (!source || !target || source === target || !this.card(source) || !this.card(target)) return;
    const cards = this.visibleCards();
    const destination = cards.indexOf(target);
    const keys = cards.map(card => card.dataset.orderKey!);
    const visible = new Set(keys);
    const all = [...new Set([...this.#positions.keys(), ...keys])];
    keys.splice(cards.indexOf(source), 1);
    keys.splice(destination, 0, source.dataset.orderKey!);
    // A filtered or still-loading card keeps its place when its siblings move.
    let index = 0;
    const order = all.map(key => visible.has(key) ? keys[index++]! : key);
    this.setOrder(order);
    try { localStorage.setItem(this.#key!, JSON.stringify(order)); } catch { /* Keep the order in this view. */ }
    this.refresh();
    this.#status.textContent = `Card moved to position ${destination + 1} of ${cards.length}.`;
    source.querySelector<HTMLButtonElement>(GRIP)?.focus({ preventScroll: true });
    source.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }
}
