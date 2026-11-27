import type { Disposable } from "../../composition/contracts";
import type { DomainRecordAuthority, DomainRecordAuthorityOperations } from "../../contracts/records/domainRecordAuthorities";
import type { DomainRecord, DomainRecordOperations, DomainRecordTypeReference } from "../../contracts/records/domainRecords";
import type { PluginViewOperations, PluginViewTypeDescriptor } from "../../contracts/plugins/pluginViews";
import { samePluginViewCoordinate } from "../../bridge/plugins/pluginViewClient";
import { SandboxedPluginViewController, type SandboxedPluginContextualSubject } from "../pluginViews/sandboxedPluginView";
import { PluginOperationHost } from "../pluginViews/pluginOperationHost";
import { reviewDomainRecordChange } from "../recordPresentations/domainRecordChangeReview";
import { action, createContextualViewSurface } from "./contextualViewSurface";
import { ContextualCardOrder } from "./contextualCardOrder";
import "./contextual-views.css";
import { ToolResultViewHost, type ToolResultFeedback } from "./ToolResultViewHost";
import { FilePreviewHost, FilePreviewSlot, type PreviewTurn } from "./FilePreviewHost";

export interface ContextualViewTarget {
  readonly reference: DomainRecordTypeReference;
  readonly recordId: string;
  readonly observedRevision: number;
  readonly versionBraneId: string;
  readonly authorityId?: string;
  readonly authorityScopeDigest?: string;
  readonly title: string;
  readonly trigger?: HTMLElement;
}

interface ContextualViewHostOptions {
  readonly filePreviewSlot?: FilePreviewSlot;
  readonly toolResultFeedback?: ToolResultFeedback;
  readonly overlayOwner: HTMLElement;
  readonly contextualOwner: HTMLElement;
  readonly onLayoutChanged?: () => void;
  readonly onInteractiveCardsChanged?: () => void;
  readonly pluginViews: () => PluginViewOperations | undefined;
  readonly domainRecords: () => DomainRecordOperations | undefined;
  readonly authorities: () => DomainRecordAuthorityOperations | undefined;
  readonly onRecordsChanged: () => void;
}

interface Instance {
  readonly key: string;
  readonly target: ContextualViewTarget;
  readonly surface: ReturnType<typeof createContextualViewSurface>;
  readonly abort: AbortController;
  readonly epoch: number;
  readonly stillRequested?: () => boolean;
  view?: PluginViewTypeDescriptor;
  authority?: DomainRecordAuthority;
  grant?: string;
  controller?: SandboxedPluginViewController;
  record?: DomainRecord;
  proposalPending: boolean;
  mounting: boolean;
  uncertain: boolean;
  /** Only trusted status and recovery controls remain after a terminal failure. */
  failed?: boolean;
}

const MAX_ACTIVE_VIEWS = 3;

/** Card order is a saved preference per logical record, independent of a renderer or record revision. */
function recordOrderKey(target: ContextualViewTarget): string {
  const { declaringPluginId, recordTypeId } = target.reference;
  return JSON.stringify(["record", declaringPluginId, target.authorityId, recordTypeId, target.recordId]);
}

function viewKey(target: ContextualViewTarget): string {
  return JSON.stringify([recordOrderKey(target), target.reference.declarationDigest, target.authorityScopeDigest,
    target.observedRevision, target.versionBraneId]);
}

/**
 * Source-bound mini-apps live independently of ranking snapshots. A renderer
 * grant admits eligible subjects in one conversation; it never grants writes.
 */
export class ContextualPluginViewHost implements Disposable {
  readonly #dock = document.createElement("aside");
  readonly #cardOrder = new ContextualCardOrder(this.#dock);
  readonly #notice = document.createElement("span");
  readonly #instances = new Map<string, Instance>();
  readonly #grants = new Set<string>();
  readonly #dismissed = new Set<string>();
  #automaticTarget: string | undefined;
  readonly #operationHost: PluginOperationHost;
  readonly #toolResults: ToolResultViewHost;
  readonly #files: FilePreviewHost;
  #fileCatalogReady = false;
  #fileCatalogRevision = 0;
  #catalog: readonly PluginViewTypeDescriptor[] = [];
  #conversation: string | undefined;
  #epoch = 0;
  #disposed = false;
  #refresh: Promise<void> | undefined;
  #refreshEpoch = -1;
  #refreshRevision = -1;
  #timer: number | undefined;
  readonly #resize: ResizeObserver | undefined;

  constructor(readonly options: ContextualViewHostOptions) {
    this.#dock.className = "contextual-view-cards";
    this.#notice.setAttribute("role", "status");
    this.#dock.append(this.#notice);
    options.contextualOwner.append(this.#dock);
    options.contextualOwner.hidden = true;
    this.#resize = typeof ResizeObserver === "undefined" ? undefined :
      new ResizeObserver(() => options.onLayoutChanged?.());
    this.#resize?.observe(this.#dock);
    const cardsChanged = () => {
      this.updateVisibility();
      options.onInteractiveCardsChanged?.();
    };
    this.#toolResults = new ToolResultViewHost({ owner: this.#dock, pluginViews: options.pluginViews,
      feedback: options.toolResultFeedback,
      onChanged: cardsChanged, capacity: () => MAX_ACTIVE_VIEWS - this.#instances.size - this.#files.size });
    this.#files = new FilePreviewHost({
      owner: this.#dock, slot: options.filePreviewSlot ?? new FilePreviewSlot(), operations: options.pluginViews,
      hasCapacity: () => this.#instances.size + this.#toolResults.size < MAX_ACTIVE_VIEWS,
      changed: cardsChanged,
    });
    this.#operationHost = new PluginOperationHost({ authority: options.pluginViews, onPendingChanged: () => this.showOutstandingActions() });
  }

  refreshToolResults(): void { this.#toolResults.invalidateResults(); }

  cardsForTurn(conversationId: string, turnId: string): readonly HTMLElement[] {
    return [...this.#toolResults.cardsForTurn(conversationId, turnId), ...this.#files.cardsForTurn(conversationId, turnId)];
  }

  fileCardsForTurn(conversationId: string, turnId: string, versionIds: ReadonlySet<string>): readonly HTMLElement[] {
    return this.#files.cardsForTurn(conversationId, turnId, versionIds);
  }

  setFileSources(active: boolean, turns: readonly PreviewTurn[], catalogRevision = 0): void {
    if (this.#fileCatalogRevision !== catalogRevision) {
      this.#fileCatalogRevision = catalogRevision;
      this.#fileCatalogReady = false;
    }
    this.#files.setSources(active ? this.#conversation : undefined, active ? turns : []);
    if (active && turns.length && !this.#fileCatalogReady) {
      this.#fileCatalogReady = true;
      void this.refreshCatalog();
    }
  }

  refreshFeedbackVisibility(): void { this.#toolResults.refreshFeedbackVisibility(); }
  refreshResultAssessments(): void { this.#toolResults.refreshAssessments(); }

  setConversation(conversationId: string | undefined): void {
    if (this.#conversation === conversationId) { this.#toolResults.setConversation(conversationId); return; }
    this.invalidate();
    this.#conversation = conversationId;
    this.#cardOrder.setConversation(conversationId);
    this.#toolResults.setConversation(conversationId);
    this.#dismissed.clear();
    this.#automaticTarget = undefined;
  }

  hasView(reference: DomainRecordTypeReference): boolean {
    return !this.#disposed && this.#conversation !== undefined &&
      this.options.pluginViews() !== undefined && this.options.domainRecords() !== undefined &&
      this.options.authorities() !== undefined && this.matchingViews(reference).length > 0;
  }

  async refreshCatalog(): Promise<void> {
    if (this.#disposed) return;
    if (this.#refresh !== undefined) {
      if (this.#refreshEpoch === this.#epoch && this.#refreshRevision === this.#fileCatalogRevision) return this.#refresh;
      await this.#refresh;
      return this.refreshCatalog();
    }
    const epoch = this.#epoch;
    const revision = this.#fileCatalogRevision;
    this.#refreshEpoch = epoch;
    this.#refreshRevision = revision;
    const run = async () => {
      const operations = this.options.pluginViews();
      try {
        const catalog = await operations?.listPluginViewTypes();
        if (this.#disposed || this.#epoch !== epoch || this.#fileCatalogRevision !== revision) return;
        if (operations !== this.options.pluginViews()) throw new Error();
        this.#toolResults.setConversation(this.#conversation);
        this.#toolResults.setCatalog(catalog?.viewTypes ?? []);
        this.#fileCatalogReady = true;
        this.#files.setCatalog(catalog?.viewTypes ?? []);
        this.#catalog = catalog?.viewTypes.filter((view) => view.bridgeVersion === 3 && view.placement === "contextual") ?? [];
        this.#operationHost.reconcile(this.#catalog);
        for (const instance of this.#instances.values()) {
          if (instance.view !== undefined && !this.#catalog.some((view) => samePluginViewCoordinate(view, instance.view!))) {
            this.fail(instance, "This interface release is no longer current. Reopen it to continue.");
          } else if (instance.authority && !await this.currentAuthority(instance)) {
            this.fail(instance, "The record source or its permission changed. Reopen this interface.");
          }
        }
      } catch {
        if (this.#epoch !== epoch || this.#disposed || this.#fileCatalogRevision !== revision) return;
        this.#catalog = [];
        this.#files.setCatalog([]);
        for (const instance of this.#instances.values()) this.fail(instance, "The installed interface could not be verified.");
      }
    };
    this.#refresh = run();
    try { await this.#refresh; }
    finally { this.#refresh = undefined; this.scheduleRefresh(); }
  }

  /** The owned article includes consent and terminal status for this exact record request. */
  cardForRecord(target: ContextualViewTarget): HTMLElement | undefined {
    const instance = this.#instances.get(viewKey(target));
    if (!instance || instance.epoch !== this.#epoch || !this.hasView(target.reference)) return;
    const record = instance.record;
    if (!instance.failed && (instance.abort.signal.aborted ||
      (instance.view && !this.#catalog.some(view => samePluginViewCoordinate(view, instance.view!))) ||
      (record && (record.revision !== target.observedRevision || record.versionBraneId !== target.versionBraneId)))) return;
    const article = instance.surface.element;
    return article.isConnected && !article.closest("[inert], [hidden]") ? article : undefined;
  }

  async open(target: ContextualViewTarget, stillRequested?: () => boolean): Promise<boolean> {
    return this.openTarget(target, false, stillRequested);
  }

  /** One discovery offer per conversation; ranking never cycles through a queue. */
  async offer(target: ContextualViewTarget, stillEligible: () => boolean): Promise<boolean> {
    return this.openTarget(target, true, stillEligible);
  }

  get hasAutomaticOffer(): boolean { return this.#automaticTarget !== undefined; }

  private async openTarget(target: ContextualViewTarget, automatic: boolean, stillEligible?: () => boolean): Promise<boolean> {
    if (this.#disposed || !this.#conversation) return false;
    const epoch = this.#epoch;
    const previousFocus = document.activeElement;
    await this.refreshCatalog();
    if (this.#epoch !== epoch || !this.hasView(target.reference) || stillEligible?.() === false) return false;
    const key = viewKey(target);
    const subject = recordOrderKey(target);
    if (automatic && this.#dismissed.has(subject)) {
      this.#automaticTarget ??= subject;
      return false;
    }
    if (automatic && this.#automaticTarget !== undefined && this.#automaticTarget !== subject) return false;
    const takeFocus = !automatic && document.activeElement === previousFocus;
    const existing = this.#instances.get(key);
    if (existing) {
      if (!this.cardForRecord(target)) return false;
      if (automatic) this.#automaticTarget = subject;
      if (takeFocus) existing.surface.focus();
      return !existing.failed;
    }
    if (this.#instances.size + this.#toolResults.size + this.#files.size >= MAX_ACTIVE_VIEWS) {
      if (!automatic) {
        this.#notice.textContent = "Close an interactive view before opening another (maximum three).";
        this.updateVisibility();
      }
      return false;
    }
    if (automatic) this.#automaticTarget = subject;
    else this.#dismissed.delete(subject);
    this.showOutstandingActions();
    this.options.contextualOwner.hidden = false;
    // A second live revision keeps the first editor's draft and its saved ordering slot.
    const usedSlots = new Set([...this.#instances.values()].map(item => item.surface.element.dataset.orderKey));
    let orderKey = subject;
    for (let slot = 2; usedSlots.has(orderKey); slot++) orderKey = `${subject}#${slot}`;
    const surface = createContextualViewSurface({
      owner: this.#dock, title: target.title,
      orderKey,
      onClose: () => this.close(key, true),
      onRevoke: () => this.revoke(key),
      focusOnOpen: takeFocus,
      onLayoutChanged: this.options.onLayoutChanged,
      kind: "record",
      record: { recordTypeId: target.reference.recordTypeId, recordId: target.recordId, revision: target.observedRevision },
    });
    const instance: Instance = { key, target, surface, abort: new AbortController(), epoch,
      stillRequested: automatic ? undefined : stillEligible, proposalPending: false, mounting: false, uncertain: false };
    this.#instances.set(key, instance);
    this.updateVisibility();
    this.options.onInteractiveCardsChanged?.();
    if (takeFocus && document.activeElement === previousFocus) {
      // The containing Related layer may become visible in the scheduled layout.
      window.requestAnimationFrame(() => {
        if (this.alive(instance) && stillEligible?.() !== false && document.activeElement === previousFocus) surface.focus();
      });
    }
    const candidates = this.matchingViews(target.reference);
    if (candidates.length === 1) await this.prepare(instance, candidates[0]!);
    else {
      surface.status.textContent = "Choose an interface";
      for (const view of candidates) surface.body.append(action(view.title, () => void this.prepare(instance, view)));
    }
    this.scheduleRefresh();
    return !instance.failed;
  }

  invalidate(): void {
    this.#epoch += 1;
    this.#grants.clear();
    this.#toolResults.invalidate();
    this.#files.clear();
    this.#files.setCatalog([]);
    this.#fileCatalogReady = false;
    for (const key of [...this.#instances.keys()]) this.close(key);
    this.showOutstandingActions();
    this.#operationHost.clear();
  }

  dispose(): void {
    this.#disposed = true;
    this.#toolResults.dispose();
    this.invalidate();
    this.#files.dispose();
    window.clearTimeout(this.#timer);
    this.#resize?.disconnect();
    this.#cardOrder.dispose();
    this.#dock.remove();
  }

  private matchingViews(reference: DomainRecordTypeReference): readonly PluginViewTypeDescriptor[] {
    return this.#catalog.filter((view) => view.declaringPluginId === reference.declaringPluginId &&
      view.subjectAccess?.some((subject) => subject.kind === "domain_record" &&
        subject.recordTypeId === reference.recordTypeId && subject.declarationDigest === reference.declarationDigest));
  }

  private async prepare(instance: Instance, view: PluginViewTypeDescriptor): Promise<void> {
    if (!this.alive(instance) || instance.view) return;
    instance.view = view;
    instance.surface.body.replaceChildren();
    instance.surface.attribution.textContent = `${view.pluginName} · ${view.title} · ${view.pluginVersion}`;
    instance.surface.status.textContent = "Checking record source…";
    try {
      const authority = await this.options.authorities()?.inspectDomainRecordAuthority({
        pluginId: view.declaringPluginId, signal: instance.abort.signal,
      });
      if (!this.alive(instance)) return;
      if (!authority?.authorityScopeDigest || authority.pluginId !== view.declaringPluginId ||
        authority.manifestDigest !== view.manifestDigest || authority.pluginVersion !== view.pluginVersion ||
        !authority.modes.some((mode) => mode.modeId === authority.selectedModeId && mode.ready) ||
        (instance.target.authorityId !== undefined && (instance.target.authorityId !== `${authority.pluginId}/${authority.selectedModeId}` ||
          instance.target.authorityScopeDigest !== authority.authorityScopeDigest))) throw new Error();
      instance.authority = authority;
      instance.grant = JSON.stringify([this.#conversation, view, authority.authorityScopeDigest]);
      if (this.#grants.has(instance.grant)) return await this.mount(instance);
      const disclosure = document.createElement("p");
      disclosure.textContent = `${view.pluginName} can display its records in this conversation using this installed interface. It receives the record you open. Conversation messages and embedding vectors are not shared. Access lasts until you leave this conversation, revoke it, or the interface or record source changes.`;
      const operations = document.createElement("p");
      operations.textContent = "Proposed record changes require a separate Branespace review before saving." +
        (view.operationAccess?.length ? " Other declared operations also use Branespace permissions and approval." : "");
      const allow = action("Allow in this conversation", () => {
        if (!this.alive(instance) || !instance.grant) return;
        this.#grants.add(instance.grant);
        void this.mount(instance);
      });
      instance.surface.body.append(disclosure, operations, allow);
      instance.surface.status.textContent = `Source: ${authority.selectedModeId}`;
    } catch { this.fail(instance, "The current record source could not be verified."); }
  }

  private async mount(instance: Instance): Promise<void> {
    const { view, authority, target } = instance;
    const pluginViews = this.options.pluginViews();
    const domainRecords = this.options.domainRecords();
    if (!view || !authority || !pluginViews || !domainRecords || instance.controller || instance.mounting) return;
    instance.mounting = true;
    instance.surface.body.replaceChildren();
    instance.surface.status.textContent = "Opening…";
    try {
      if (!await this.isCurrent(instance)) throw new Error();
      const record = await this.read(instance, instance.abort.signal);
      if (record.revision !== target.observedRevision || record.versionBraneId !== target.versionBraneId) {
        this.fail(instance, "This record changed since it was suggested. Refresh its particle and reopen it.");
        this.options.onRecordsChanged();
        return;
      }
      instance.record = record;
      const subject: SandboxedPluginContextualSubject = {
        ...target.reference, kind: "domain_record", recordId: target.recordId,
        observedRevision: record.revision, authorityId: `${authority.pluginId}/${authority.selectedModeId}`,
      };
      const controller = new SandboxedPluginViewController({
        view, pluginViews, domainRecords,
        presentations: {
          presentCreate: async () => "unavailable", presentUpdate: async () => "unavailable", presentDelete: async () => "unavailable",
        },
        operations: this.#operationHost.forView(view, () => this.isCurrent(instance)),
        contextual: {
          subject,
          read: async (signal) => {
            if (!await this.isCurrent(instance)) throw new Error("Context is no longer available.");
            const current = await this.read(instance, signal);
            this.noteRecord(instance, current);
            instance.surface.status.textContent = `Revision ${current.revision}`;
            return { subject, record: current,
              host: { theme: window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light", displayMode: instance.surface.displayMode() } };
          },
          proposeUpdate: async (proposal, signal) => {
            if (instance.proposalPending || instance.uncertain || !instance.record) return "unavailable";
            instance.proposalPending = true;
            try {
              if (!await this.isCurrent(instance)) return "unavailable";
              const result = await reviewDomainRecordChange({
                overlayOwner: this.options.overlayOwner, operations: domainRecords, reference: target.reference,
                record: instance.record, document: proposal.document, expectedRevision: proposal.expectedRevision,
                expectedAuthority: this.expectedAuthority(authority), authorityLabel: `${view.pluginName} / ${authority.selectedModeId}`,
                isCurrent: () => this.isCurrent(instance), signal,
                onRecordsChanged: this.options.onRecordsChanged,
              });
              if (result.record) this.noteRecord(instance, result.record);
              if (result.outcome === "outcome_unknown") instance.uncertain = true;
              if (this.alive(instance)) instance.surface.status.textContent = result.outcome === "completed" ? "Saved" :
                result.outcome === "conflict" ? "Record changed — draft kept" :
                  result.outcome === "outcome_unknown" ? "Save outcome unknown — no automatic retry" : "Changes not saved";
              return result.outcome;
            } finally { instance.proposalPending = false; }
          },
        },
        onTerminated: () => this.fail(instance, "This interface stopped. Close it and reopen when its source is available."),
      });
      instance.controller = controller;
      await controller.mount(instance.surface.body);
      if (!this.alive(instance)) { controller.dispose(); return; }
      instance.surface.status.textContent = `Revision ${record.revision}`;
    } catch { this.fail(instance, "The interactive view could not be opened. Reopen its current particle to try again."); }
    finally { instance.mounting = false; }
  }

  private expectedAuthority(authority: DomainRecordAuthority) {
    if (!authority.authorityScopeDigest) throw new Error("Record source is unavailable.");
    return { modeId: authority.selectedModeId, settingsRevision: authority.settingsRevision, scopeDigest: authority.authorityScopeDigest };
  }

  private noteRecord(instance: Instance, record: DomainRecord): void {
    const previous = instance.record;
    instance.record = record;
    if (previous?.revision !== record.revision || previous.versionBraneId !== record.versionBraneId)
      this.options.onInteractiveCardsChanged?.();
  }

  private async read(instance: Instance, signal: AbortSignal): Promise<DomainRecord> {
    const record = await this.options.domainRecords()?.readDomainRecord({
      ...instance.target.reference, recordId: instance.target.recordId,
      expectedAuthority: this.expectedAuthority(instance.authority!), signal,
    });
    if (!record || !this.alive(instance) || signal.aborted || record.document === null || record.lifecycleState !== "active" ||
      record.recordId !== instance.target.recordId || record.declaringPluginId !== instance.target.reference.declaringPluginId ||
      record.recordTypeId !== instance.target.reference.recordTypeId || record.declarationDigest !== instance.target.reference.declarationDigest ||
      !await this.currentAuthority(instance)) throw new Error();
    return record;
  }

  private async currentAuthority(instance: Instance): Promise<boolean> {
    if (!this.alive(instance) || !instance.authority) return false;
    try {
      const current = await this.options.authorities()?.inspectDomainRecordAuthority({
        pluginId: instance.authority.pluginId, signal: instance.abort.signal,
      });
      return this.alive(instance) && current !== undefined && current.authorityScopeDigest !== null &&
        current.pluginVersion === instance.authority.pluginVersion && current.manifestDigest === instance.authority.manifestDigest &&
        current.modes.some((mode) => mode.modeId === current.selectedModeId && mode.selected && mode.ready) &&
        current.authorityScopeDigest === instance.authority.authorityScopeDigest &&
        current.selectedModeId === instance.authority.selectedModeId;
    } catch { return false; }
  }

  private async isCurrent(instance: Instance): Promise<boolean> {
    if (!this.alive(instance) || !instance.grant || !this.#grants.has(instance.grant)) return false;
    const catalog = await this.options.pluginViews()?.listPluginViewTypes({ signal: instance.abort.signal });
    return this.alive(instance) && catalog?.viewTypes.some((view) => samePluginViewCoordinate(view, instance.view!)) === true &&
      await this.currentAuthority(instance);
  }

  private alive(instance: Instance): boolean {
    return !this.#disposed && !instance.abort.signal.aborted && this.#epoch === instance.epoch && this.#instances.get(instance.key) === instance;
  }

  private fail(instance: Instance, message: string): void {
    if (!this.alive(instance)) return;
    if (instance.grant) this.#grants.delete(instance.grant);
    instance.abort.abort();
    instance.controller?.dispose();
    instance.surface.body.replaceChildren();
    const text = document.createElement("p");
    text.textContent = message;
    instance.surface.body.append(text);
    instance.surface.status.textContent = "Unavailable";
    instance.failed = true;
    this.options.onInteractiveCardsChanged?.();
  }

  private close(key: string, rememberDismissal = false): void {
    const instance = this.#instances.get(key);
    if (!instance) return;
    const subject = recordOrderKey(instance.target);
    if (rememberDismissal) this.#dismissed.add(subject);
    const ownedFocus = instance.surface.element.contains(document.activeElement);
    this.#instances.delete(key);
    if (instance.surface.element.dataset.orderKey === subject) {
      const remaining = [...this.#instances.values()].find(item => recordOrderKey(item.target) === subject);
      if (remaining) remaining.surface.element.dataset.orderKey = subject;
    }
    instance.abort.abort();
    instance.controller?.dispose();
    this.options.onInteractiveCardsChanged?.();
    instance.surface.dispose();
    this.showOutstandingActions();
    if (ownedFocus && rememberDismissal) {
      const trigger = instance.target.trigger;
      if (trigger?.isConnected && !trigger.closest("[hidden], [inert]") && instance.stillRequested?.() !== false)
        trigger.focus({ preventScroll: true });
      else this.#dock.querySelector<HTMLElement>("button:not([hidden])")?.focus({ preventScroll: true });
    }
  }

  private revoke(key: string): void {
    const grant = this.#instances.get(key)?.grant;
    if (grant) this.#grants.delete(grant);
    for (const instance of [...this.#instances.values()]) {
      if (instance.key === key || (grant && instance.grant === grant)) this.close(instance.key, true);
    }
  }

  private scheduleRefresh(): void {
    if (this.#disposed || this.#instances.size === 0 || this.#timer !== undefined) return;
    this.#timer = window.setTimeout(() => {
      this.#timer = undefined;
      void this.refreshCatalog();
    }, 5_000);
  }

  private showOutstandingActions(): void {
    const pending = this.#operationHost.outstandingContextualActions();
    this.#notice.textContent = pending.map((item) => `${item.title}: ${item.operationId} — ${item.outcome === "in_progress"
      ? "operation pending" : "outcome unknown; not retried"}`).join(". ");
    this.updateVisibility();
  }

  private updateVisibility(): void {
    this.#notice.hidden = this.#notice.textContent === "";
    this.options.contextualOwner.hidden = this.#instances.size === 0 && this.#toolResults.visibleSize === 0 &&
      this.#files.visibleSize === 0 && this.#notice.hidden;
    this.#cardOrder.refresh();
    this.options.onLayoutChanged?.();
  }
}
