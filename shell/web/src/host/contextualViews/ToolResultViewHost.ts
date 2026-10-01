import type { Disposable } from "../../composition/contracts";
import type { FeedbackSubject } from "../../contracts/feedback/feedback";
import type { PluginToolResultOffer, PluginViewOperations } from "../../contracts/plugins/pluginViews";
import { samePluginViewCoordinate } from "../../bridge/plugins/pluginViewClient";
import { SandboxedPluginViewController } from "../pluginViews/sandboxedPluginView";
import { action, createContextualViewSurface } from "./contextualViewSurface";

/** The workspace supplies its existing controls and shared hidden-items policy. */
export interface ToolResultFeedback {
  controls(subject: () => FeedbackSubject | undefined, signal: AbortSignal): HTMLElement;
  suppresses(subject: FeedbackSubject | undefined): boolean;
  subjectsChanged(subjects: readonly FeedbackSubject[]): void;
}
interface Instance {
  offer: PluginToolResultOffer;
  readonly surface: ReturnType<typeof createContextualViewSurface>;
  readonly abort: AbortController;
  controls?: HTMLElement;
  controller?: SandboxedPluginViewController;
  generation: number;
  mounting: boolean;
}

/** Completed query evidence is independent of fuzzy relevance/index readiness. */
export class ToolResultViewHost implements Disposable {
  readonly #instances = new Map<string, Instance>();
  readonly #grants = new Set<string>();
  #conversation: string | undefined;
  #epoch = 0;
  #refresh: Promise<void> | undefined;
  #timer: number | undefined;
  #disposed = false;

  constructor(readonly options: {
    readonly owner: HTMLElement;
    readonly pluginViews: () => PluginViewOperations | undefined;
    readonly onChanged: () => void;
    readonly capacity?: () => number;
    readonly feedback?: ToolResultFeedback;
  }) {}

  get size(): number { return [...this.#instances.values()].filter(item => item.controller || item.mounting).length; }
  get visibleSize(): number { return [...this.#instances.values()].filter(item => !item.surface.element.hidden).length; }

  setConversation(conversationId: string | undefined): void {
    if (this.#conversation === conversationId) return;
    this.invalidate();
    this.#conversation = conversationId;
    if (conversationId) void this.refresh();
  }

  async refresh(): Promise<void> {
    if (this.#disposed || !this.#conversation || this.#refresh) return;
    const operations = this.options.pluginViews();
    if (!operations?.listPluginViewToolResults || !operations.readPluginViewToolResult) return;
    const conversationId = this.#conversation, epoch = this.#epoch;
    this.#refresh = (async () => {
      try {
        const offers = await operations.listPluginViewToolResults!({ conversationId });
        if (this.#disposed || epoch !== this.#epoch || operations !== this.options.pluginViews()) return;
        for (const instance of [...this.#instances.values()]) {
          if (!offers.some(offer => offer.resultId === instance.offer.resultId &&
              offer.sourceBindingDigest === instance.offer.sourceBindingDigest &&
              samePluginViewCoordinate(offer.view, instance.offer.view))) this.remove(instance.offer.resultId);
        }
        for (const offer of offers) {
          if (offer.conversationId !== conversationId || offer.view.bridgeVersion !== 4) continue;
          const existing = this.#instances.get(offer.resultId);
          if (existing) {
            existing.offer = offer;
            existing.controls?.dispatchEvent(new Event("feedbackrefresh"));
          } else this.offer(offer);
        }
        this.publishSubjects();
        this.refreshFeedbackVisibility();
      } catch {
        if (epoch !== this.#epoch || this.#disposed) return;
        // An unverifiable current source cannot keep releasing data to a frame.
        for (const instance of [...this.#instances.values()]) this.fail(instance);
      }
    })();
    try { await this.#refresh; }
    finally {
      this.#refresh = undefined;
      if (!this.#disposed && this.#conversation) {
        window.clearTimeout(this.#timer);
        this.#timer = window.setTimeout(() => { this.#timer = undefined; void this.refresh(); }, 5000);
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
    for (const instance of this.#instances.values()) {
      const hidden = this.options.feedback?.suppresses(this.subject(instance)) ?? false;
      if (hidden && !instance.surface.element.hidden) this.collapse(instance);
      instance.surface.element.hidden = hidden;
    }
    this.options.onChanged();
  }

  private grant(offer: PluginToolResultOffer): string {
    return JSON.stringify([offer.conversationId, offer.sourceBindingDigest, offer.view]);
  }

  private offer(offer: PluginToolResultOffer): void {
    const surface = createContextualViewSurface({ owner: this.options.owner,
      title: offer.view.title, focusOnOpen: false, onLayoutChanged: this.options.onChanged, kind: "tool-result",
      onClose: () => { this.collapse(instance); instance.surface.body.querySelector("button")?.focus(); },
      onRevoke: () => {
        this.#grants.delete(this.grant(instance.offer));
        for (const item of this.#instances.values()) {
          if (this.grant(item.offer) === this.grant(instance.offer)) this.collapse(item);
        }
      },
    });
    surface.attribution.textContent = `${offer.view.pluginName} · Query result · ${new Date(offer.capturedAt).toLocaleString()}`;
    const instance: Instance = { offer, surface, abort: new AbortController(), mounting: false, generation: 0 };
    this.#instances.set(offer.resultId, instance);
    instance.controls = this.options.feedback?.controls(() => this.subject(instance), instance.abort.signal);
    if (instance.controls) surface.footer.prepend(instance.controls);
    this.preview(instance);
    if (this.#grants.has(this.grant(offer)) && !this.options.feedback?.suppresses(this.subject(instance))) void this.mount(instance);
    this.options.onChanged();
  }

  private preview(instance: Instance): void {
    const granted = this.#grants.has(this.grant(instance.offer));
    instance.surface.setCompact(true);
    instance.surface.setRevocable(granted);
    const explanation = document.createElement("p");
    explanation.textContent = granted
      ? "Explore the captured result in the plugin’s interactive interface."
      : `${instance.offer.view.description} Open the installed interface to explore this query snapshot. It receives this result only and cannot change records. Access lasts for this conversation and interface release.`;
    instance.surface.body.replaceChildren(explanation, action(granted ? "Open interactive view" : "Allow and open interactive view", () => {
      this.#grants.add(this.grant(instance.offer));
      void this.mount(instance);
    }));
    instance.surface.status.textContent = "Interactive query result available";
  }

  private collapse(instance: Instance): void {
    instance.generation++;
    const controller = instance.controller;
    instance.controller = undefined; instance.mounting = false;
    controller?.dispose();
    this.preview(instance);
    this.options.onChanged();
  }

  private async mount(instance: Instance): Promise<void> {
    if (!this.alive(instance) || instance.controller || instance.mounting || instance.surface.element.hidden) return;
    if (this.size >= (this.options.capacity?.() ?? 3)) {
      instance.surface.status.textContent = "Close an open interface, then open this result.";
      return;
    }
    instance.mounting = true;
    const generation = ++instance.generation;
    const current = () => this.alive(instance) && generation === instance.generation;
    const operations = this.options.pluginViews();
    if (!operations?.readPluginViewToolResult) return this.fail(instance);
    instance.surface.setCompact(false);
    instance.surface.setRevocable(true);
    instance.surface.status.textContent = "Opening query snapshot…";
    try {
      const controller = new SandboxedPluginViewController({ view: instance.offer.view, pluginViews: operations,
        presentations: { presentCreate: async () => "unavailable", presentUpdate: async () => "unavailable", presentDelete: async () => "unavailable" },
        toolResult: { resultId: instance.offer.resultId, conversationId: instance.offer.conversationId,
          read: async signal => {
            if (!current() || !this.#grants.has(this.grant(instance.offer))) throw new Error();
            const value = await operations.readPluginViewToolResult!({ offer: instance.offer, signal });
            if (!current() || operations !== this.options.pluginViews() || !this.#grants.has(this.grant(instance.offer))) throw new Error();
            return value;
          } },
        onTerminated: () => { if (current()) this.fail(instance); },
      });
      instance.controller = controller;
      await controller.mount(instance.surface.body);
      if (current()) instance.surface.status.textContent = "Query snapshot · interactive filters do not change source records";
    } catch { if (current()) this.fail(instance); }
    finally { if (current()) instance.mounting = false; this.options.onChanged(); }
  }

  private alive(instance: Instance): boolean {
    return !this.#disposed && !instance.abort.signal.aborted && this.#instances.get(instance.offer.resultId) === instance &&
      this.#conversation === instance.offer.conversationId;
  }

  private fail(instance: Instance): void {
    if (!this.alive(instance)) return;
    this.#grants.delete(this.grant(instance.offer));
    this.collapse(instance);
    const explanation = document.createElement("p");
    explanation.textContent = "The query result or its installed interface could not be verified. Check the plugin and its selected data source, then retry.";
    instance.surface.body.replaceChildren(explanation, action("Retry", () => {
      this.remove(instance.offer.resultId); void this.refresh();
    }));
    instance.surface.status.textContent = "Query view unavailable";
    this.options.onChanged();
  }

  private remove(identity: string): void {
    const instance = this.#instances.get(identity);
    if (!instance) return;
    this.#instances.delete(identity); instance.abort.abort(); instance.controller?.dispose();
    instance.surface.element.remove(); this.options.onChanged();
  }

  invalidate(): void {
    this.#epoch++; this.#grants.clear(); this.#conversation = undefined;
    window.clearTimeout(this.#timer); this.#timer = undefined;
    for (const key of [...this.#instances.keys()]) this.remove(key);
    this.publishSubjects();
  }

  dispose(): void { this.#disposed = true; this.invalidate(); }
}
