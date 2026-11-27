/** A message inspector joins the authorized card in its existing host.
 * Only Shell text and controls move. Reparenting the card would reload its iframe. */
export class InspectorResults {
  readonly chooser = document.createElement("select");
  #articles: readonly HTMLElement[] = [];
  #article?: HTMLElement;
  #home?: { parent: HTMLElement; next: ChildNode | null };

  constructor(private readonly inspector: HTMLElement, private readonly dismiss: () => void,
    private readonly beforeInspect?: () => void) {
    this.chooser.className = "spatial-inspector__results";
    this.chooser.setAttribute("aria-label", "Preview from this turn");
    this.chooser.hidden = true;
    this.chooser.addEventListener("change", () => {
      const next = this.#articles[Number(this.chooser.value)];
      if (!next || next.hidden || !next.isConnected || next.closest("[inert]")) return;
      this.show(next);
      this.chooser.focus({ preventScroll: true });
    });
  }

  containsFocus(): boolean {
    return this.#article?.contains(this.inspector.ownerDocument.activeElement) ?? false;
  }

  private readonly onKey = (event: KeyboardEvent): void => {
    if (event.key !== "Escape" || event.defaultPrevented || !(event.target instanceof Element)
      || event.target.closest("iframe, .particle-menu, .particle-size, [role='dialog']")) return;
    event.preventDefault();
    event.stopPropagation();
    this.dismiss();
  };

  set(articles: readonly HTMLElement[]): void {
    if (articles.length === this.#articles.length && articles.every((article, i) => article === this.#articles[i])) return;
    this.#articles = articles;
    this.chooser.replaceChildren();
    this.chooser.hidden = articles.length < 2;
    const article = this.#article && articles.includes(this.#article) ? this.#article : articles[0];
    if (articles.length > 1 && article) {
      const groups = new Map<string, HTMLOptGroupElement>();
      const titles = articles.map(candidate =>
        candidate.querySelector(":scope > header > strong")?.textContent || "Preview");
      const totals = new Map<string, number>();
      const positions = new Map<string, number>();
      for (const title of titles) totals.set(title, (totals.get(title) ?? 0) + 1);
      articles.forEach((candidate, i) => {
        const label = candidate.dataset.viewKind === "file-version" ? "Files from this turn" : "Tool results";
        let group = groups.get(label);
        if (!group) {
          group = document.createElement("optgroup");
          group.label = label;
          groups.set(label, group);
          this.chooser.append(group);
        }
        const option = document.createElement("option");
        option.value = String(i);
        const title = titles[i];
        const total = totals.get(title) ?? 1;
        if (total > 1) {
          const position = (positions.get(title) ?? 0) + 1;
          positions.set(title, position);
          const captured = candidate.querySelector(":scope > header > time")?.textContent;
          option.textContent = `${title} (${position} of ${total})${captured ? ` · ${captured}` : ""}`;
        } else option.textContent = title;
        group.append(option);
      });
      this.chooser.value = String(articles.indexOf(article));
    }
    this.show(article);
  }

  private show(article: HTMLElement | undefined): void {
    if (article === this.#article) return;
    if (!this.#home && article && this.inspector.parentElement) {
      this.#home = { parent: this.inspector.parentElement, next: this.inspector.nextSibling };
    }
    const previous = this.#article;
    previous?.removeEventListener("keydown", this.onKey);
    if (previous?.dataset.spatialInstrument === "inspected") {
      // Exit through the host control, keeping its menu and ARIA state in sync.
      if (previous.classList.contains("contextual-view--expanded")) {
        previous.querySelector<HTMLButtonElement>(
          ":scope > .contextual-view__header > .contextual-view__legacy-action[aria-expanded='true']",
        )?.click();
      }
      if (previous.closest(".spatial-enhancement--full")) previous.dataset.spatialInstrument = "tile";
      else delete previous.dataset.spatialInstrument;
    }
    this.#article = article;
    if (article) {
      this.beforeInspect?.();
      article.dataset.spatialInstrument = "inspected";
      article.prepend(this.inspector);
      article.addEventListener("keydown", this.onKey);
    } else if (this.#home) {
      const { parent, next } = this.#home;
      parent.insertBefore(this.inspector, next?.parentNode === parent ? next : null);
      this.#home = undefined;
    }
  }
}
