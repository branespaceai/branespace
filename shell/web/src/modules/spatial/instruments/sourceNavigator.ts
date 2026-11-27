import { button, element } from "../presentation/dom";
import { createIconElement } from "@brane-uikit";
import { setUiTooltip } from "../../../host/ui/tooltipOverlay";
import type { SpatialRendererProjection, SpatialSourcePage } from "../scene/renderer/host/contracts";
import { SOURCE_PAGE_SIZE, sourceMembers, type SourceMember } from "../scene/renderer/topology/sourceMembership";
import type { SpatialSourceKind } from "../scene/geometry/spatialClusterLayout";

export type SourceContinuation = (kind: SpatialSourceKind) => (() => Promise<boolean>) | undefined;

/** Current, actionable members only. Surviving identities keep their slots across refreshes. */
export class SourceNavigator {
  readonly root = element("nav", "spatial-source-navigation");
  readonly #title = element("strong", "spatial-source-navigation__title");
  readonly #range = element("span", "spatial-source-navigation__range");
  readonly #previous = pagerButton("Previous page", "left");
  readonly #next = pagerButton("Next page", "right");
  readonly #back = button("Back", "spatial-control spatial-source-navigation__back");
  readonly #more = button("Load more related items", "spatial-control");
  readonly #list = element("ol", "spatial-source-navigation__items");
  readonly #buttons = new Map<string, HTMLButtonElement>();
  #members: SourceMember[] = [];
  #sourceId?: string;
  #sourceKind?: SpatialSourceKind;
  #refreshing = false;
  #pageIndex = 0;
  #activeKey?: string;
  #loadRequest?: symbol;

  constructor(
    private readonly pageChanged: () => void,
    private readonly preview: (member: SourceMember) => void,
    private readonly select: (member: SourceMember) => void,
    back: () => void,
    private readonly continuation?: SourceContinuation,
  ) {
    this.root.setAttribute("aria-label", "Source items");
    this.root.hidden = true;
    this.#range.setAttribute("role", "status");
    const controls = element("div", "spatial-source-navigation__controls");
    const header = element("div", "spatial-source-navigation__header");
    this.#back.prepend(createIconElement("left"));
    this.setPinned(false);
    this.#back.addEventListener("click", back);
    header.append(this.#back, this.#title);
    controls.append(this.#range, this.#previous, this.#next, this.#more);
    this.root.append(header, this.#list, controls);
    this.#more.addEventListener("click", () => void this.loadMore());
    this.#previous.addEventListener("click", () => this.movePage(-1));
    this.#next.addEventListener("click", () => this.movePage(1));
    this.#list.addEventListener("click", (event) => {
      const target = event.target instanceof Element ? event.target.closest("button") : null;
      const member = this.#members.find(item => item.key === target?.dataset.memberKey);
      if (member && this.#buttons.get(member.key) === target) this.open(member);
    });
  }

  get sourceId() { return this.#sourceId; }

  setPinned(pinned: boolean) {
    const label = pinned ? "Back to source" : "Back to overview";
    if (this.#back.getAttribute("aria-label") === label) return;
    this.#back.setAttribute("aria-label", label);
    setUiTooltip(this.#back, label);
  }

  get page(): SpatialSourcePage | undefined {
    if (!this.#sourceId) return undefined;
    return {
      sourceId: this.#sourceId, total: this.#members.length, pageIndex: this.#pageIndex,
      memberKeys: this.#refreshing ? [] : this.visible().map(item => item.key),
      ...(this.#refreshing ? { refreshing: true } : {}),
    };
  }

  update(projection: SpatialRendererProjection, sourceId = this.#sourceId) {
    if (!sourceId) { this.clear(); return; }
    if (sourceId !== this.#sourceId) this.clear();
    const next = sourceMembers(projection, sourceId);
    const latest = new Map(next.members.map(item => [item.key, item]));
    this.#sourceId = sourceId;
    this.#refreshing = this.#sourceKind !== undefined &&
      projection.refreshingSourceKinds?.includes(this.#sourceKind) === true &&
      this.#members.some(member => member.kind === "satellite" && !latest.has(member.key));
    if (!this.#refreshing) {
      if (!next.members.length) { this.clear(); return; }
      const previousPage = this.visible();
      const survivors = this.#members.flatMap(item => {
        const current = latest.get(item.key);
        if (current) latest.delete(item.key);
        return current ? [current] : [];
      });
      this.#members = [...survivors, ...latest.values()];
      const keys = new Set(this.#members.map(item => item.key));
      if (this.#activeKey && !keys.has(this.#activeKey)) this.#activeKey = undefined;
      const anchor = this.#activeKey ?? previousPage.find(item => keys.has(item.key))?.key;
      const index = this.#members.findIndex(item => item.key === anchor);
      this.#pageIndex = index < 0 ? Math.min(this.#pageIndex, this.lastPage()) : Math.floor(index / SOURCE_PAGE_SIZE);
      this.#sourceKind = next.kind;
      this.#title.textContent = next.title;
    }
    this.render();
  }

  clear() {
    if (!this.#sourceId) return;
    this.#members = [];
    this.#sourceId = this.#sourceKind = this.#activeKey = undefined;
    this.#refreshing = false;
    this.#pageIndex = 0;
    this.#loadRequest = undefined;
    this.#buttons.clear();
    this.#list.replaceChildren();
    this.root.hidden = true;
  }

  buttonFor(id: string) {
    return this.#buttons.get(`satellite:${id}`) ?? this.#buttons.get(`primary:${id}`);
  }

  focusMemberControl(): boolean {
    const control = (this.#activeKey ? this.#buttons.get(this.#activeKey) : undefined)
      ?? this.#buttons.values().next().value;
    if (control) this.focusRow(control);
    return control !== undefined;
  }

  remember(key: string) {
    if (!this.#buttons.has(key) || key === this.#activeKey) return;
    this.#activeKey = key;
    this.render();
  }

  keydown(event: KeyboardEvent, currentKey: string | undefined): boolean {
    if (!this.#sourceId || this.#refreshing) return false;
    if (event.key === "PageDown" || event.key === "PageUp") {
      event.preventDefault();
      this.movePage(event.key === "PageDown" ? 1 : -1);
      return true;
    }
    if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      const step = event.key === "ArrowRight" ? 1 : -1;
      const focusedButton = event.target instanceof Element ? event.target.closest<HTMLButtonElement>("button[data-member-key]") : null;
      const focusedKey = focusedButton && this.root.contains(focusedButton) ? focusedButton.dataset.memberKey : undefined;
      const index = this.#members.findIndex(item => item.key === (focusedKey ?? currentKey ?? this.#activeKey));
      const first = this.#pageIndex * SOURCE_PAGE_SIZE;
      const ordinal = index < 0 ? (step > 0 ? first : first + this.visible().length - 1)
        : Math.max(0, Math.min(this.#members.length - 1, index + step));
      const member = this.#members[ordinal]!;
      if (Math.floor(ordinal / SOURCE_PAGE_SIZE) !== this.#pageIndex) {
        this.#pageIndex = Math.floor(ordinal / SOURCE_PAGE_SIZE);
        this.#activeKey = member.key;
        this.pageChanged();
      }
      this.#activeKey = member.key;
      this.render();
      this.focusRow(this.#buttons.get(member.key)!);
      this.preview(member);
      event.preventDefault();
      return true;
    }
    if (event.key === "Enter" && !(event.target instanceof Element && event.target.closest("button, a, summary"))) {
      const member = this.visible().find(item => item.key === (currentKey ?? this.#activeKey));
      if (member) { event.preventDefault(); this.open(member); return true; }
    }
    return false;
  }

  private movePage(step: number) {
    if (this.#refreshing) return;
    const next = Math.max(0, Math.min(this.lastPage(), this.#pageIndex + step));
    if (next === this.#pageIndex) return;
    const focused = document.activeElement;
    const hadRowFocus = this.#list.contains(focused);
    this.#pageIndex = next;
    this.#activeKey = undefined;
    this.#list.scrollTop = 0;
    this.render();
    this.pageChanged();
    if (hadRowFocus || (focused === this.#next && this.#next.disabled) ||
      (focused === this.#previous && this.#previous.disabled)) this.focusMemberControl();
  }

  private async loadMore() {
    if (!this.#sourceKind || this.#refreshing || this.#loadRequest) return;
    const load = this.continuation?.(this.#sourceKind);
    if (!load) return;
    const request = Symbol();
    this.#loadRequest = request;
    const hadFocus = document.activeElement === this.#more;
    const startPage = this.#pageIndex;
    const wasFull = this.visible().length === SOURCE_PAGE_SIZE;
    this.render();
    let loaded = false;
    try { loaded = await load(); }
    catch { /* The projection owner retains its read status. */ }
    if (this.#loadRequest !== request) return;
    this.#loadRequest = undefined;
    this.render();
    if (loaded && wasFull && this.#pageIndex === startPage && startPage < this.lastPage()) this.movePage(1);
    if (!loaded) this.#range.textContent = "More items could not be loaded.";
    if (hadFocus && (document.activeElement === document.body || document.activeElement === this.#more)) {
      if (this.#more.hidden) this.focusMemberControl();
      else this.#more.focus({ preventScroll: true });
    }
  }

  private open(member: SourceMember) {
    this.#activeKey = member.key;
    this.render();
    this.select(member);
  }

  private lastPage() { return Math.max(0, Math.ceil(this.#members.length / SOURCE_PAGE_SIZE) - 1); }
  private visible() { return this.#members.slice(this.#pageIndex * SOURCE_PAGE_SIZE, (this.#pageIndex + 1) * SOURCE_PAGE_SIZE); }

  private focusRow(control: HTMLButtonElement) {
    control.focus({ preventScroll: true });
    const row = control.getBoundingClientRect();
    const list = this.#list.getBoundingClientRect();
    if (row.top < list.top || row.height > list.height) this.#list.scrollTop += row.top - list.top;
    else if (row.bottom > list.bottom) this.#list.scrollTop += row.bottom - list.bottom;
  }

  private render() {
    const visible = this.#refreshing ? [] : this.visible();
    const moreAvailable = this.#sourceKind && this.continuation?.(this.#sourceKind) !== undefined &&
      this.#members.some(member => member.kind === "satellite");
    this.#more.hidden = this.#refreshing || this.#pageIndex < this.lastPage() || (!this.#loadRequest && !moreAvailable);
    this.#more.disabled = this.#loadRequest !== undefined;
    this.#more.textContent = this.#loadRequest ? "Loading…" : "Load more related items";
    this.root.hidden = false;
    this.#previous.disabled = this.#refreshing || this.#pageIndex === 0;
    this.#next.disabled = this.#refreshing || this.#pageIndex >= this.lastPage();
    this.#previous.hidden = this.#next.hidden = this.lastPage() === 0;
    const start = this.#pageIndex * SOURCE_PAGE_SIZE + 1;
    const total = this.#members.length;
    const noun = this.#members.every(member => member.speaker) ? "message" : "item";
    const range = this.lastPage() === 0 ? `${total} ${noun}${total === 1 ? "" : "s"}` : `${start}–${start + visible.length - 1} of ${total}`;
    this.#range.textContent = this.#refreshing ? "Refreshing items…" :
      range + (moreAvailable || this.#loadRequest ? " loaded" : "");
    this.#range.title = `Page ${this.#pageIndex + 1} of ${this.lastPage() + 1}`;
    this.#list.start = start;
    const keys = new Set(visible.map(item => item.key));
    for (const [key, control] of this.#buttons) {
      if (keys.has(key)) continue;
      control.parentElement?.remove();
      this.#buttons.delete(key);
    }
    visible.forEach((member, index) => {
      let control = this.#buttons.get(member.key);
      if (!control) {
        control = button("", "spatial-source-navigation__item");
        control.append(element("span", "spatial-source-navigation__speaker"),
          element("span", "spatial-source-navigation__name"), element("span", "spatial-source-navigation__excerpt"));
        control.dataset.memberKey = member.key;
        const row = element("li");
        row.append(control);
        this.#buttons.set(member.key, control);
      }
      const content = [member.speaker ?? "", member.title, member.summary];
      for (const [part, text] of content.entries()) {
        const label = control.children[part]!;
        if (label.textContent !== text) label.textContent = text;
      }
      control.setAttribute("aria-label", member.title);
      control.setAttribute("aria-description", [member.speaker, member.summary].filter(Boolean).join(". "));
      control.setAttribute("aria-current", String(member.key === this.#activeKey));
      const row = control.parentElement!;
      if (this.#list.children[index] !== row) this.#list.insertBefore(row, this.#list.children[index] ?? null);
    });
  }
}

function pagerButton(label: string, icon: "left" | "right") {
  const control = button("", "spatial-control spatial-source-navigation__page");
  control.setAttribute("aria-label", label);
  setUiTooltip(control, label);
  control.append(createIconElement(icon));
  return control;
}
