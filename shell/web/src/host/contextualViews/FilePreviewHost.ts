import { samePluginViewCoordinate } from "../../bridge/plugins/pluginViewClient";
import type { PluginFilePreviewOffer, PluginViewOperations, PluginViewTypeDescriptor } from "../../contracts/plugins/pluginViews";
import { SandboxedPluginViewController } from "../pluginViews/sandboxedPluginView";
import { createContextualViewSurface } from "./contextualViewSurface";
import type { FileFace } from "./filePreviewFace";

/** All conversation views in a Shell share the same live preview slot. */
export class FilePreviewSlot {
  #release?: (switched: boolean) => void;
  claim(release: (switched: boolean) => void, automatic: boolean): boolean {
    if (this.#release && automatic) return false;
    this.#release?.(true);
    this.#release = release;
    return true;
  }
  free(release: (switched: boolean) => void): void {
    if (this.#release === release) this.#release = undefined;
  }
}

export interface PreviewTurn {
  id: string;
  attachments: number;
  acquired: number;
  text: string;
}
interface Card {
  offer: PluginFilePreviewOffer;
  operations: PluginViewOperations;
  surface: ReturnType<typeof createContextualViewSurface>;
  release: (switched: boolean) => void;
  controller?: SandboxedPluginViewController;
  unavailable: boolean;
}
const preferencePrefix = "branespace.filePreview.face.v1:";
function preferenceKey(offer: PluginFilePreviewOffer) {
  return preferencePrefix + JSON.stringify([offer.conversationId, offer.versionId]);
}

export class FilePreviewHost {
  readonly #cards = new Map<string, Card>();
  readonly #closed = new Set<string>();
  readonly #unsaved = new Map<string, FileFace>();
  #id?: string;
  #turns: readonly PreviewTurn[] = [];
  #views: readonly PluginViewTypeDescriptor[] = [];
  #query = "";
  #operations?: PluginViewOperations;
  #discoveryFailed = false;
  #request?: AbortController;
  #attempted = false;
  #active?: Card;
  readonly #storageChanged = (event: StorageEvent) => {
    const card = this.#active;
    if (!card || (event.key !== null && event.key !== preferenceKey(card.offer))) return;
    if (this.preference(card.offer) === "text") this.closeFrame(card);
  };

  constructor(readonly options: {
    owner: HTMLElement;
    slot: FilePreviewSlot;
    hasCapacity: () => boolean;
    operations: () => PluginViewOperations | undefined;
    changed: () => void;
  }) {
    window.addEventListener("storage", this.#storageChanged);
  }

  get size() { return this.#active ? 1 : 0; }
  get visibleSize() { return this.#cards.size; }

  /** Returns the owner's existing Text or 3D article for each offered file on this turn. */
  cardsForTurn(conversationId: string, turnId: string, versionIds?: ReadonlySet<string>): readonly HTMLElement[] {
    if (conversationId !== this.#id) return [];
    const operations = this.options.operations();
    return [...this.#cards.values()]
      .filter(card => card.operations === operations && card.offer.conversationId === conversationId &&
        card.offer.turnId === turnId && (versionIds === undefined || versionIds.has(card.offer.versionId)) &&
        !card.unavailable && this.options.owner.contains(card.surface.element) &&
        !card.surface.element.closest("[hidden], [inert]"))
      .map(card => card.surface.element);
  }

  setSources(id: string | undefined, turns: readonly PreviewTurn[]) {
    if (id !== this.#id) {
      this.clear();
      this.#id = id;
    }
    this.#turns = turns;
    for (const [key, card] of this.#cards) {
      const turn = turns.find(item => item.id === card.offer.turnId);
      if (!turn) this.remove(key);
      else if (!card.controller) this.renderText(card);
    }
    this.sync();
  }

  setCatalog(views: readonly PluginViewTypeDescriptor[]) {
    this.#views = views.filter(view => view.bridgeVersion === 7);
    if (this.#discoveryFailed) this.#query = "";
    for (const [key, card] of this.#cards) {
      if (!this.#views.some(view => samePluginViewCoordinate(view, card.offer.view))) this.remove(key);
    }
    this.sync();
  }

  private sync() {
    const id = this.#id;
    const ops = this.options.operations();
    const query = JSON.stringify([
      id,
      this.#turns.map(turn => [turn.id, turn.attachments, turn.acquired]),
      this.#views.map(view => [view.declaringPluginId, view.declarationDigest, view.manifestDigest,
        view.runtimeArtifactRevision, view.activationLifecycleRevision]),
    ]);
    if (query === this.#query && ops === this.#operations) return;
    this.#query = query;
    this.#discoveryFailed = false;
    this.#request?.abort();
    if (ops !== this.#operations) {
      this.#operations = ops;
      for (const key of this.#cards.keys()) this.remove(key);
    }
    if (!id || !this.#views.length || !this.#turns.length || !ops?.listFilePreviews || !ops.readFilePreview) return;
    const request = new AbortController();
    this.#request = request;
    void this.discover(id, this.#turns.map(t => t.id), ops, request);
  }

  private async discover(id: string, turns: string[], ops: PluginViewOperations, request: AbortController) {
    try {
      const offers = new Map<string, PluginFilePreviewOffer>();
      for (let i = 0; i < turns.length; i += 8) {
        const turnIds = turns.slice(i, i + 8);
        const batch = await ops.listFilePreviews!({
          conversationId: id, turnIds, signal: request.signal,
        });
        if (request.signal.aborted || ops !== this.options.operations()) return;
        for (const offer of batch) {
          if (offer.conversationId === id && turnIds.includes(offer.turnId) && !offers.has(offer.versionId) &&
              this.#views.some(view => samePluginViewCoordinate(view, offer.view))) {
            offers.set(offer.versionId, offer);
          }
        }
      }
      for (const [key, card] of this.#cards) {
        const next = offers.get(key);
        if (!next || next.turnId !== card.offer.turnId || next.sha256 !== card.offer.sha256 ||
            next.name !== card.offer.name || next.sizeBytes !== card.offer.sizeBytes ||
            next.mediaType !== card.offer.mediaType || next.capturedAt !== card.offer.capturedAt ||
            !samePluginViewCoordinate(next.view, card.offer.view)) {
          this.remove(key);
        }
      }
      for (const offer of offers.values()) {
        if (!this.#cards.has(offer.versionId) && !this.#closed.has(offer.versionId)) this.add(offer, ops);
      }
      if (!this.#attempted && this.#cards.size) {
        this.#attempted = true;
        const cards = [...this.#cards.values()];
        const card = cards.find(c => this.preference(c.offer) === "3d") ?? cards[0];
        if (this.preference(card.offer) !== "text") void this.open(card, true);
      }
      this.options.changed();
    } catch {
      if (request.signal.aborted || ops !== this.options.operations()) return;
      for (const key of this.#cards.keys()) this.remove(key);
      this.#discoveryFailed = true;
    }
  }

  private preference(offer: PluginFilePreviewOffer): string | null {
    const key = preferenceKey(offer);
    const unsaved = this.#unsaved.get(key);
    if (unsaved !== undefined) return unsaved;
    try { return localStorage.getItem(key); } catch { return "text"; }
  }
  private remember(offer: PluginFilePreviewOffer, face: FileFace) {
    const key = preferenceKey(offer);
    try {
      localStorage.setItem(key, face);
      this.#unsaved.delete(key);
    } catch {
      this.#unsaved.set(key, face);
    }
  }

  private add(offer: PluginFilePreviewOffer, operations: PluginViewOperations) {
    const surface = createContextualViewSurface({
      owner: this.options.owner, kind: "file-version", title: offer.name, capturedAt: offer.capturedAt,
      orderKey: `file:${offer.versionId}`,
      focusOnOpen: false, onLayoutChanged: this.options.changed, onRevoke: () => this.closeFrame(card),
      onClose: () => {
        if (this.#cards.get(offer.versionId) !== card) return;
        this.#closed.add(offer.versionId);
        this.remove(offer.versionId);
      },
      onFileFace: face => {
        if (this.#cards.get(offer.versionId) !== card || card.operations !== this.options.operations()) return;
        if (face === "text") {
          this.remember(offer, face);
          card.unavailable = false;
          this.closeFrame(card);
        } else {
          void this.open(card, false);
        }
      },
    });
    const card: Card = {
      offer, operations, surface, unavailable: false,
      release: switched => {
        if (switched) this.remember(offer, "text");
        this.closeFrame(card);
      },
    };
    this.#cards.set(offer.versionId, card);
    surface.setRevocable(false);
    this.renderText(card);
  }

  private renderText(card: Card) {
    const summary = this.#turns.find(t => t.id === card.offer.turnId)?.text;
    const text = summary || `${card.offer.name} · ${card.offer.sizeBytes.toLocaleString()} bytes`;
    if (card.surface.body.textContent !== text) card.surface.body.textContent = text;
  }
  private closeFrame(card: Card) {
    if (this.#active === card) this.#active = undefined;
    this.options.slot.free(card.release);
    const controller = card.controller;
    card.controller = undefined;
    controller?.dispose();
    card.surface.setFileFace("text");
    card.surface.status.textContent = "";
    this.renderText(card);
    this.options.changed();
  }

  private async open(card: Card, automatic: boolean) {
    if (card.controller || this.#cards.get(card.offer.versionId) !== card) return;
    const ops = this.options.operations();
    if (ops !== card.operations || !ops.readFilePreview) return;
    if (!this.#active && !this.options.hasCapacity()) {
      card.surface.status.textContent = "Close an interactive card to open this preview.";
      return;
    }
    if (!this.options.slot.claim(card.release, automatic)) return;
    this.#active = card;
    if (!automatic) this.remember(card.offer, "3d");
    card.surface.setFileFace("3d");
    card.surface.body.replaceChildren();
    card.surface.status.textContent = "Opening 3D preview…";
    const current = (signal: AbortSignal) =>
      card.controller === controller && !signal.aborted && ops === this.options.operations();
    const controller: SandboxedPluginViewController = new SandboxedPluginViewController({
      view: card.offer.view,
      pluginViews: ops,
      presentations: {
        presentCreate: async () => "unavailable",
        presentUpdate: async () => "unavailable",
        presentDelete: async () => "unavailable",
      },
      filePreview: {
        read: async signal => {
          if (!current(signal)) throw new Error("File preview closed.");
          const result = await ops.readFilePreview!({ offer: card.offer, signal });
          if (!current(signal)) throw new Error("File preview closed.");
          return result;
        },
      },
      onTerminated: () => { if (card.controller === controller) this.unavailable(card); },
    });
    card.controller = controller;
    try {
      await controller.mount(card.surface.body);
      if (card.controller === controller) {
        card.surface.status.textContent = "";
        if (card.unavailable) {
          card.unavailable = false;
          this.options.changed();
        }
      }
    } catch {
      if (card.controller === controller) this.unavailable(card);
    }
  }
  private unavailable(card: Card) {
    card.unavailable = true;
    this.closeFrame(card);
    card.surface.status.textContent = "3D preview unavailable. Select 3D to try again.";
  }
  private remove(key: string) {
    const card = this.#cards.get(key);
    if (!card) return;
    this.#cards.delete(key);
    this.closeFrame(card);
    card.surface.dispose();
    this.options.changed();
  }
  clear() {
    this.#request?.abort();
    this.#id = undefined;
    this.#turns = [];
    this.#query = "";
    this.#operations = undefined;
    this.#attempted = false;
    this.#discoveryFailed = false;
    this.#closed.clear();
    for (const key of this.#cards.keys()) this.remove(key);
  }
  dispose() {
    this.clear();
    window.removeEventListener("storage", this.#storageChanged);
  }
}
