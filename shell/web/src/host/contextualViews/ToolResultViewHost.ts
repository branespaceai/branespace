import type { Disposable } from "../../composition/contracts";
import type { FeedbackSubject } from "../../contracts/feedback/feedback";
import type { PluginToolResultOffer, PluginViewOperations, PluginViewTypeDescriptor } from "../../contracts/plugins/pluginViews";
import { samePluginViewCoordinate, viewKey } from "../../bridge/plugins/pluginViewClient";
import { SandboxedPluginViewController } from "../pluginViews/sandboxedPluginView";
import { action, createContextualViewSurface } from "./contextualViewSurface";
import { AutomaticViewPreference } from "./automaticViewPreference";

/** The workspace supplies its existing controls and shared hidden-items policy. */
export interface ToolResultFeedback {
  controls(subject: () => FeedbackSubject | undefined, signal: AbortSignal): HTMLElement;
  suppresses(subject: FeedbackSubject | undefined): boolean;
  allowsAutomaticOpen(subject: FeedbackSubject | undefined): boolean;
  subjectsChanged(subjects: readonly FeedbackSubject[]): void;
}
interface Instance {
  offer: PluginToolResultOffer;
  readonly operations: PluginViewOperations;
  readonly surface: ReturnType<typeof createContextualViewSurface>;
  readonly abort: AbortController;
  controls?: HTMLElement;
  controller?: SandboxedPluginViewController;
  generation: number;
  mounting: boolean;
  automatic: boolean;
  manualGrant: boolean;
  paused: boolean;
  unavailable: boolean;
  preferenceUnsaved: boolean;
}

function catalogContains(catalog: ReadonlyMap<string, PluginViewTypeDescriptor>, view: PluginViewTypeDescriptor) {
  const active = catalog.get(viewKey(view));
  return active !== undefined && samePluginViewCoordinate(active, view);
}

/** Completed query evidence is independent of fuzzy relevance/index readiness. */
export class ToolResultViewHost implements Disposable {
  readonly #instances = new Map<string, Instance>();
  readonly #preferences = new AutomaticViewPreference();
  readonly #storageChanged = (event: StorageEvent) => {
    if (!this.#preferences.affected(event)) return;
    for (const instance of this.#instances.values()) this.syncPreference(instance);
    this.openAutomaticViews();
  };
  #conversation: string | undefined;
  #catalog?: ReadonlyMap<string, PluginViewTypeDescriptor>;
  #epoch = 0;
  #refresh: Promise<void> | undefined;
  #refreshAgain = false;
  #disposed = false;

  constructor(readonly options: {
    readonly owner: HTMLElement;
    readonly pluginViews: () => PluginViewOperations | undefined;
    readonly onChanged: () => void;
    readonly capacity?: () => number;
    readonly feedback?: ToolResultFeedback;
  }) { window.addEventListener("storage", this.#storageChanged); }

  get size(): number { return [...this.#instances.values()].filter(item => item.controller || item.mounting).length; }
  get visibleSize(): number { return [...this.#instances.values()].filter(item => !item.surface.element.hidden).length; }

  /** Existing Shell surfaces only. Reading this list never fetches data or opens a view. */
  cardsForTurn(conversationId: string, turnId: string): readonly HTMLElement[] {
    if (this.#disposed || conversationId !== this.#conversation) return [];
    const operations = this.options.pluginViews();
    return [...this.#instances.values()]
      .filter(instance => instance.operations === operations && instance.offer.turnId === turnId &&
        !instance.unavailable && this.options.owner.contains(instance.surface.element) &&
        !instance.surface.element.matches("[hidden], [inert]") && !this.options.feedback?.suppresses(this.subject(instance)))
      .map(instance => instance.surface.element);
  }

  setConversation(conversationId: string | undefined): void {
    if (this.#conversation === conversationId) return;
    this.invalidate();
    this.#conversation = conversationId;
    if (conversationId) this.invalidateResults();
  }

  setCatalog(views: readonly PluginViewTypeDescriptor[]): void {
    const current = new Map(views.filter(view => view.bridgeVersion === 4).map(view => [viewKey(view), view]));
    const previous = this.#catalog;
    const same = previous !== undefined && previous.size === current.size &&
      [...current.values()].every(view => catalogContains(previous, view));
    if (same) return;
    this.#catalog = current;
    let retired = false;
    for (const instance of this.#instances.values()) {
      if (catalogContains(current, instance.offer.view)) continue;
      this.remove(instance.offer.resultId);
      retired = true;
    }
    if (current.size && (retired || previous !== undefined)) this.invalidateResults();
  }

  invalidateResults(): void {
    if (this.#refresh) this.#refreshAgain = true;
    else void this.refresh();
  }

  async refresh(): Promise<void> {
    if (this.#disposed || !this.#conversation || this.#catalog?.size === 0) return;
    if (this.#refresh) return;
    const operations = this.options.pluginViews();
    if (!operations?.listPluginViewToolResults || !operations.readPluginViewToolResult) return;
    const conversationId = this.#conversation, epoch = this.#epoch, atDispatch = this.#catalog;
    this.#refresh = (async () => {
      try {
        const listed = await operations.listPluginViewToolResults!({ conversationId });
        if (this.#disposed || epoch !== this.#epoch || operations !== this.options.pluginViews()) return;
        // A result offer cannot restore a release dropped by the installed catalog.
        const currentCatalog = this.#catalog;
        const offers = !currentCatalog ? listed :
          listed.filter(offer => catalogContains(currentCatalog, offer.view));
        if (currentCatalog?.size && currentCatalog !== atDispatch && offers.length < listed.length) this.#refreshAgain = true;
        for (const instance of [...this.#instances.values()]) {
          if (instance.operations !== operations || !offers.some(offer => offer.resultId === instance.offer.resultId &&
              offer.conversationId === conversationId && offer.turnId === instance.offer.turnId &&
              offer.capturedAt === instance.offer.capturedAt &&
              offer.sourceBindingDigest === instance.offer.sourceBindingDigest &&
              samePluginViewCoordinate(offer.view, instance.offer.view))) this.remove(instance.offer.resultId);
        }
        for (const offer of offers) {
          if (offer.conversationId !== conversationId || offer.view.bridgeVersion !== 4) continue;
          const existing = this.#instances.get(offer.resultId);
          if (existing) {
            const subjectChanged = existing.offer.focusVersionId !== offer.focusVersionId;
            existing.offer = offer;
            this.syncPreference(existing);
            if (subjectChanged) existing.controls?.dispatchEvent(new Event("feedbackrefresh"));
          } else this.offer(offer, operations);
        }
        this.publishSubjects();
        this.refreshFeedbackVisibility();
      } catch {
        if (epoch !== this.#epoch || this.#disposed || operations !== this.options.pluginViews()) return;
        // An unverifiable current source cannot keep releasing data to a frame.
        for (const instance of [...this.#instances.values()]) this.fail(instance);
      }
    })();
    try { await this.#refresh; }
    finally {
      this.#refresh = undefined;
      if (this.#refreshAgain) {
        this.#refreshAgain = false;
        void this.refresh();
      }
    }
  }

  private subject(instance: Instance): FeedbackSubject | undefined {
    const offer = instance.offer;
    return offer.focusVersionId === undefined ? undefined : {
      context: { authorityId: "ai.branespace.core.conversations/local", braneId: offer.conversationId, versionId: offer.focusVersionId },
      target: { authorityId: "kernel.plugin_view_results", braneId: offer.resultId, versionId: offer.resultId },
      kind: "context_usefulness",
    };
  }

  private publishSubjects(): void {
    this.options.feedback?.subjectsChanged([...this.#instances.values()].flatMap(item => {
      const subject = this.subject(item); return subject ? [subject] : [];
    }));
  }

  refreshFeedbackVisibility(): void {
    let changed = false;
    for (const instance of this.#instances.values()) {
      const hidden = this.options.feedback?.suppresses(this.subject(instance)) ?? false;
      if (hidden === instance.surface.element.hidden) continue;
      if (hidden && !instance.unavailable) this.collapse(instance);
      instance.surface.element.hidden = hidden;
      changed = true;
    }
    this.openAutomaticViews();
    if (changed) this.options.onChanged();
  }

  refreshAssessments(): void {
    for (const instance of this.#instances.values()) instance.controls?.dispatchEvent(new Event("feedbackrefresh"));
  }

  private openAutomaticViews(): void {
    for (const instance of this.#instances.values()) {
      if (instance.automatic && !instance.paused &&
        (this.options.feedback?.allowsAutomaticOpen(this.subject(instance)) ?? true)) void this.mount(instance);
    }
  }

  private permitted(instance: Instance): boolean {
    return instance.manualGrant || (instance.automatic && this.#preferences.enabled(instance.offer));
  }

  private syncPreference(instance: Instance): void {
    const automatic = this.#preferences.enabled(instance.offer);
    if (automatic === instance.automatic) return;
    instance.automatic = automatic;
    instance.manualGrant = false;
    if (instance.unavailable) return;
    if (!automatic) this.collapse(instance);
    else if (instance.controller || instance.mounting) instance.surface.setRevocable(false);
    else this.preview(instance);
    instance.paused = false;
  }

  private changeAutomatic(instance: Instance, enabled: boolean): void {
    if (!this.alive(instance)) return;
    instance.preferenceUnsaved = !this.#preferences.setEnabled(instance.offer, enabled);
    this.syncPreference(instance);
    // Re-enabling is an explicit action, including when feedback is unavailable.
    if (enabled) void this.mount(instance);
    if (instance.controller) this.status(instance, instance.mounting ? "Opening query snapshot…" : "");
    instance.surface.focus();
  }

  private offer(offer: PluginToolResultOffer, operations: PluginViewOperations): void {
    const surface = createContextualViewSurface({ owner: this.options.owner,
      title: offer.view.title, capturedAt: offer.capturedAt,
      orderKey: `result:${offer.resultId}`,
      focusOnOpen: false, onLayoutChanged: this.options.onChanged, kind: "tool-result",
      onClose: () => { this.collapse(instance); instance.surface.body.querySelector("button")?.focus(); },
      onRevoke: () => {
        instance.manualGrant = false;
        this.collapse(instance);
        instance.surface.focus();
      },
      automaticView: { enabled: () => this.#preferences.enabled(offer), change: enabled => this.changeAutomatic(instance, enabled) },
    });
    const instance: Instance = { offer, operations, surface, abort: new AbortController(), mounting: false, generation: 0, unavailable: false,
      automatic: this.#preferences.enabled(offer), manualGrant: false, paused: false, preferenceUnsaved: false };
    this.#instances.set(offer.resultId, instance);
    instance.controls = this.options.feedback?.controls(() => this.subject(instance), instance.abort.signal);
    if (instance.controls) surface.footer.prepend(instance.controls);
    this.preview(instance);
    this.options.onChanged();
  }

  private preview(instance: Instance): void {
    const granted = this.permitted(instance);
    instance.surface.setCompact(true);
    instance.surface.setRevocable(instance.manualGrant && !instance.automatic);
    const explanation = document.createElement("p");
    explanation.textContent = granted
      ? "Explore the captured result in the plugin’s interactive interface."
      : `${instance.offer.view.description} Open the installed interface to explore this query snapshot. It receives this result only and cannot change records. Access lasts for this particle and interface release.`;
    const open = action(granted ? "Open interactive view" : "Allow and open interactive view", () => {
      instance.manualGrant = true;
      instance.paused = false;
      void this.mount(instance, open);
    });
    instance.surface.body.replaceChildren(explanation, open);
    this.status(instance, "Interactive query result available");
  }

  private status(instance: Instance, message: string): void {
    instance.surface.status.textContent = [message, instance.preferenceUnsaved
      ? "Browser could not save the automatic-view choice; it applies to this page only." : ""].filter(Boolean).join(" · ");
    instance.surface.status.hidden = !instance.surface.status.textContent;
  }

  private collapse(instance: Instance): void {
    instance.paused = true;
    instance.generation++;
    const controller = instance.controller;
    instance.controller = undefined; instance.mounting = false;
    controller?.dispose();
    this.preview(instance);
    this.options.onChanged();
  }

  private async mount(instance: Instance, trigger?: HTMLButtonElement): Promise<void> {
    if (!this.alive(instance) || instance.unavailable || !this.permitted(instance) || instance.controller || instance.mounting || instance.surface.element.hidden) return;
    if (this.size >= (this.options.capacity?.() ?? 3)) {
      this.status(instance, "Close an open interface, then open this result.");
      return;
    }
    instance.mounting = true;
    const generation = ++instance.generation;
    const current = () => this.alive(instance) && generation === instance.generation;
    // The frame replaces this button after its assets arrive. Hand focus to
    // the persistent, labelled article now so a later Tab is always respected.
    const article = instance.surface.element;
    if (trigger && article.ownerDocument.activeElement === trigger) {
      article.tabIndex = -1;
      article.focus({ preventScroll: true });
    }
    const operations = this.options.pluginViews();
    if (operations !== instance.operations || !operations.readPluginViewToolResult) return this.fail(instance);
    instance.surface.setCompact(false);
    instance.surface.setRevocable(instance.manualGrant && !instance.automatic);
    this.status(instance, "Opening query snapshot…");
    try {
      const controller = new SandboxedPluginViewController({ view: instance.offer.view, pluginViews: operations,
        presentations: { presentCreate: async () => "unavailable", presentUpdate: async () => "unavailable", presentDelete: async () => "unavailable" },
        toolResult: { resultId: instance.offer.resultId, conversationId: instance.offer.conversationId,
          read: async (signal, includeRecordLabels) => {
            if (!current() || operations !== this.options.pluginViews() || !this.permitted(instance)) throw new Error();
            const value = await operations.readPluginViewToolResult!({ offer: instance.offer, signal,
              ...(includeRecordLabels ? { includeRecordLabels } : {}) });
            if (!current() || operations !== this.options.pluginViews() || !this.permitted(instance)) throw new Error();
            return value;
          } },
        onTerminated: () => { if (current()) this.fail(instance); },
      });
      instance.controller = controller;
      await controller.mount(instance.surface.body);
      if (current()) this.status(instance, "");
    } catch { if (current()) this.fail(instance); }
    finally { if (current()) instance.mounting = false; this.options.onChanged(); }
  }

  private alive(instance: Instance): boolean {
    return !this.#disposed && !instance.abort.signal.aborted && this.#instances.get(instance.offer.resultId) === instance &&
      this.#conversation === instance.offer.conversationId;
  }

  private fail(instance: Instance): void {
    if (!this.alive(instance)) return;
    instance.unavailable = true;
    instance.manualGrant = false;
    this.collapse(instance);
    const explanation = document.createElement("p");
    explanation.textContent = "The query result or its installed interface could not be verified. Check the plugin and its selected data source, then retry.";
    instance.surface.body.replaceChildren(explanation, action("Retry", () => {
      this.remove(instance.offer.resultId); void this.refresh();
    }));
    this.status(instance, "Query view unavailable");
    this.options.onChanged();
  }

  private remove(identity: string): void {
    const instance = this.#instances.get(identity);
    if (!instance) return;
    this.#instances.delete(identity); instance.abort.abort(); instance.controller?.dispose();
    instance.surface.dispose(); this.options.onChanged();
  }

  invalidate(): void {
    this.#epoch++; this.#conversation = undefined;
    for (const key of [...this.#instances.keys()]) this.remove(key);
    this.publishSubjects();
  }

  dispose(): void {
    this.#disposed = true;
    window.removeEventListener("storage", this.#storageChanged);
    this.invalidate();
  }
}
