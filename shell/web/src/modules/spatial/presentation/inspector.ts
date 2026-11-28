import { createIconElement } from "@brane-uikit";
import { setUiTooltip } from "../../../host/ui/tooltipOverlay";
import type {
  SpatialSemanticArtifactPreviewQuery,
  SpatialAcquiredFilePreviewQuery,
  SpatialSemanticFilePreview,
  SpatialSemanticItem,
  SpatialSemanticNeighborhoodNode,
  SpatialTurnFact,
} from "../../../contracts/relevance/spatial";
import type { SpatialMediaPreview } from "../media/types";
import type { SpatialRendererInstrument, SpatialRendererInteraction } from "../scene/renderer/host/contracts";
import { plainSpatialText, spatialHeadline } from "../text/spatialText";
import {
  button,
  chips,
  compactSemanticIdentity,
  element,
  formatSpatialTime,
  renderSpatialMediaStrip,
  semanticProviderLabel,
} from "./dom";
import type { DomainRecordSpatialTarget, SpatialViewProjection } from "./projection";
import { InspectorResults } from "../instruments/inspectorResults";

interface Preview {
  readonly key: string;
  readonly state: "preview" | "selected";
  readonly glyph: "message" | "spark" | "info" | "layers";
  readonly label: string;
  readonly title: string;
  readonly summary: string;
  readonly media: readonly SpatialMediaPreview[];
  /** Files beyond the thumbnails, previewable through the same dialog. */
  readonly files: readonly SpatialSemanticFilePreview[];
  readonly chips: readonly (readonly [string, string])[];
  readonly note: string;
  readonly feedbackId?: string;
  /** The explicit jump out of the scene; never taken by a hover or a click. */
  readonly action?: { readonly label: string; readonly run: (trigger: HTMLElement) => void };
  readonly acquisition?: { readonly label: string; readonly query: SpatialAcquiredFilePreviewQuery };
  readonly interactiveCards?: readonly HTMLElement[];
  readonly instrument?: SpatialRendererInstrument;
  /** Builds the exact preview query for one of this message's artifacts. */
  readonly artifactQuery?: (versionId: string, trigger: HTMLElement) => SpatialSemanticArtifactPreviewQuery;
}

export interface SpatialInspectorMedia {
  readonly forItem?: (item: SpatialSemanticItem) => readonly SpatialMediaPreview[];
  readonly forSatellite?: (
    projection: SpatialViewProjection,
    node: SpatialSemanticNeighborhoodNode,
  ) => readonly SpatialMediaPreview[];
  readonly filesForItem?: (item: SpatialSemanticItem) => readonly SpatialSemanticFilePreview[];
  readonly filesForSatellite?: (
    projection: SpatialViewProjection,
    node: SpatialSemanticNeighborhoodNode,
  ) => readonly SpatialSemanticFilePreview[];
}

export interface SpatialInspectorActions {
  readonly openPrimary?: (item: SpatialSemanticItem) => void;
  readonly openSatellite?: (node: SpatialSemanticNeighborhoodNode) => void;
  readonly recordViewFor?: (record: DomainRecordSpatialTarget) => { article?: HTMLElement } | undefined;
  readonly openInteractiveRecord?: (id: string, trigger: HTMLElement, stillSelected: () => boolean) => void;
  /** Closing the panel also leaves the focused state it belongs to. */
  readonly onDismiss?: () => void;
  readonly restoreSourceFocus?: () => boolean;
  /** Opens the conversation's own file preview for one exact artifact. */
  readonly previewArtifact?: (query: SpatialSemanticArtifactPreviewQuery) => void;
  readonly previewAcquiredFile?: (query: SpatialAcquiredFilePreviewQuery) => void;
  readonly interactiveCardsFor?: (item: SpatialSemanticItem, files: readonly SpatialSemanticFilePreview[]) => readonly HTMLElement[];
  readonly onInstrumentChange?: (instrument: SpatialRendererInstrument | undefined) => void;
}

/**
 * Interactive presentation of the current particle, with a bounded hover
 * handoff. Reading happens here: who and when in the eyebrow, the picture
 * first when the message is one, one headline (never repeated by the body),
 * Core's facts as chips, why it is here, and one action bar.
 */
export class SpatialInspector {
  readonly #glyph = element("span", "spatial-inspector__glyph");
  readonly #label = element("p", "spatial-inspector__eyebrow");
  readonly #title = element("h4");
  readonly #media = element("div", "spatial-inspector__media");
  readonly #files = element("ul", "spatial-inspector__files");
  readonly #summary = element("p", "spatial-inspector__summary");
  readonly #header = element("div", "spatial-inspector__header");
  readonly #chips = element("div");
  readonly #note = element("p", "spatial-inspector__note");
  readonly #actions = element("div", "spatial-inspector__actions");
  readonly #results: InspectorResults;
  readonly #action = button("", "spatial-inspector__open");
  #acquired: HTMLButtonElement | undefined;
  #actionRun: ((trigger: HTMLElement) => void) | undefined;
  #artifactQuery: Preview["artifactQuery"];
  readonly #signal: AbortSignal;
  #chipsKey = "";
  #mediaKey = "";
  #filesKey = "";
  #glyphName: Preview["glyph"] | undefined;
  #feedback: HTMLElement | undefined;
  #current: Preview | undefined;
  #shownInteraction: SpatialRendererInteraction = {};
  #latest: { projection: SpatialViewProjection; interaction: SpatialRendererInteraction; enabled: boolean } | undefined;
  #pointerInside = false;
  #dismissedKey: string | undefined;
  #hideTimer: number | undefined;

  constructor(
    private readonly root: HTMLElement,
    private readonly returnFocus: HTMLElement,
    private readonly createFeedback: (id: string) => HTMLElement,
    signal: AbortSignal,
    private readonly media: SpatialInspectorMedia = {},
    private readonly actions: SpatialInspectorActions = {},
  ) {
    this.#signal = signal;
    this.#results = new InspectorResults(root, () => this.dismiss());
    const close = button("", "br-icon-button spatial-inspector__close");
    close.dataset.size = "small";
    close.dataset.variant = "quiet";
    close.setAttribute("aria-label", "Close semantic preview");
    setUiTooltip(close, "Close semantic preview");
    close.append(createIconElement("close"));
    this.#glyph.setAttribute("aria-hidden", "true");
    this.#label.prepend(this.#glyph);
    this.#header.append(this.#label, close);
    this.#action.dataset.size = "small";
    this.#action.addEventListener("click", () => this.#actionRun?.(this.#action), { signal });
    this.#actions.append(this.#action);
    close.addEventListener("click", () => this.dismiss(), { signal });
    root.addEventListener("pointerenter", () => {
      this.#pointerInside = true;
      this.cancelHide();
    }, { signal });
    root.addEventListener("pointerleave", () => {
      this.#pointerInside = false;
      this.reconcile();
    }, { signal });
    root.addEventListener("focusin", () => this.cancelHide(), { signal });
    root.addEventListener("focusout", event => {
      if (!(event.relatedTarget instanceof Node) || !root.contains(event.relatedTarget))
        queueMicrotask(() => { if (!signal.aborted) this.reconcile(); });
    }, { signal });
    root.addEventListener("keydown", event => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      this.dismiss();
    }, { signal });
    signal.addEventListener("abort", () => this.dispose(), { once: true });
  }

  render(projection: SpatialViewProjection, interaction: SpatialRendererInteraction, enabled: boolean): void {
    this.#latest = { projection, interaction, enabled };
    if (!enabled) {
      this.#dismissedKey = undefined;
      this.hide();
      return;
    }
    const desired = this.describe(projection, interaction);
    if (desired !== undefined) {
      this.cancelHide();
      if (this.#dismissedKey === desired.key) { this.hide(); return; }
      this.#dismissedKey = undefined;
      this.#shownInteraction = { ...interaction };
      this.update(desired);
      return;
    }
    this.#dismissedKey = undefined;
    if (this.#current?.state === "selected") { this.hide(); return; }
    const retained = this.#current && this.describe(projection, this.#shownInteraction);
    if (!retained) { this.hide(); return; }
    // Hovering/focusing the panel is an active interaction with this particle.
    // Never hold a removed or ineligible target merely because the panel is open.
    if (this.#pointerInside || this.root.contains(document.activeElement)) {
      this.cancelHide();
      this.update(retained);
    } else if (this.#hideTimer === undefined) {
      this.#hideTimer = window.setTimeout(() => this.hide(), 200);
    }
  }

  dispose(): void { this.hide(); }

  private reconcile(): void {
    if (this.#latest) this.render(this.#latest.projection, this.#latest.interaction, this.#latest.enabled);
  }

  private cancelHide(): void {
    window.clearTimeout(this.#hideTimer);
    this.#hideTimer = undefined;
  }

  private dismiss(): void {
    this.#dismissedKey = this.#current?.key;
    const focused = this.root.contains(document.activeElement) || this.#results.containsFocus();
    this.hide();
    this.actions.onDismiss?.();
    if (focused && !this.actions.restoreSourceFocus?.()) this.returnFocus.focus({ preventScroll: true });
  }

  private hide(): void {
    this.cancelHide();
    this.#results.set([]);
    this.root.hidden = true;
    this.root.replaceChildren();
    this.setCurrent(undefined);
    this.#feedback?.remove();
    this.#feedback = undefined;
    this.#pointerInside = false;
  }

  private update(preview: Preview): void {
    if (this.root.childElementCount === 0) {
      this.root.append(
        this.#header,
        this.#media,
        this.#title,
        this.#summary,
        this.#files,
        this.#chips,
        this.#note,
        this.#actions,
        this.#results.chooser,
      );
    }
    this.root.dataset.spatialInspectorState = preview.state;
    if (this.#glyphName !== preview.glyph) {
      this.#glyphName = preview.glyph;
      this.#glyph.replaceChildren(createIconElement(preview.glyph));
    }
    const label = this.#label.lastChild;
    if (label instanceof Text) label.data = preview.label;
    else this.#label.append(document.createTextNode(preview.label));
    if (this.#title.textContent !== preview.title) this.#title.textContent = preview.title;
    if (this.#summary.textContent !== preview.summary) this.#summary.textContent = preview.summary;
    this.#summary.hidden = preview.summary.length === 0;
    this.#artifactQuery = preview.artifactQuery;
    const previewable = preview.artifactQuery !== undefined;
    const mediaKey = JSON.stringify([preview.key, previewable, preview.media.map(item => [item.versionId, item.url])]);
    if (mediaKey !== this.#mediaKey) {
      if (previewable) this.renderMedia(preview.media);
      else renderSpatialMediaStrip(this.#media, preview.media, "spatial-inspector__thumbnail");
      this.#mediaKey = mediaKey;
    }
    this.#media.hidden = preview.media.length === 0;
    const shownVersionIds = new Set(preview.media.map((item) => item.versionId));
    const files = previewable
      ? preview.files.filter((file) => !shownVersionIds.has(file.versionId))
      : [];
    const filesKey = JSON.stringify([preview.key, files]);
    if (filesKey !== this.#filesKey) {
      this.renderFiles(files);
      this.#filesKey = filesKey;
    }
    this.#files.hidden = files.length === 0;
    const chipsKey = JSON.stringify(preview.chips);
    if (chipsKey !== this.#chipsKey) {
      this.#chips.replaceChildren(chips(preview.chips));
      this.#chipsKey = chipsKey;
    }
    this.#chips.hidden = preview.chips.length === 0;
    if (this.#note.textContent !== preview.note) this.#note.textContent = preview.note;
    this.#note.hidden = preview.note.length === 0;
    this.#actionRun = preview.action?.run;
    this.#action.textContent = preview.action?.label ?? "";
    this.#action.hidden = preview.action === undefined;
    if (this.#current?.key !== preview.key || !preview.acquisition) {
      this.#acquired?.remove();
      this.#acquired = undefined;
    }
    if (preview.acquisition) {
      if (!this.#acquired) {
        const control = button("", "spatial-inspector__acquired");
        control.dataset.size = "small";
        control.setAttribute("aria-haspopup", "dialog");
        control.addEventListener("click", () => {
          const query = this.#current?.acquisition?.query;
          if (!query || this.#acquired !== control) return;
          const key = this.#current!.key;
          this.actions.previewAcquiredFile?.({ ...query, trigger: control,
            fallbackFocus: () => this.#current?.key === key ? this.#acquired : undefined });
        }, { signal: this.#signal });
        this.#acquired = control;
        this.#action.before(control);
      }
      this.#acquired.textContent = preview.acquisition.label;
    }
    if (this.#current?.key !== preview.key) {
      this.#feedback?.remove();
      this.#feedback = preview.feedbackId ? this.createFeedback(preview.feedbackId) : undefined;
      if (this.#feedback) this.#actions.prepend(this.#feedback);
    } else this.#feedback?.dispatchEvent(new Event("feedbackrefresh"));
    this.#actions.hidden = preview.action === undefined && !preview.acquisition && this.#feedback === undefined;
    this.root.hidden = false;
    this.#results.set(preview.interactiveCards ?? []);
    this.setCurrent(preview);
  }

  private setCurrent(preview: Preview | undefined): void {
    const previous = this.#current?.instrument;
    const next = preview?.instrument;
    this.#current = preview;
    if (previous?.satelliteId !== next?.satelliteId || previous?.element !== next?.element) {
      this.actions.onInstrumentChange?.(next);
    }
  }

  /** Thumbnails are the preview triggers: one click opens the exact file. */
  private renderMedia(media: readonly SpatialMediaPreview[]): void {
    this.#media.replaceChildren();
    for (const item of media) {
      const open = button("", "spatial-inspector__thumbnail-button");
      open.dataset.versionId = item.versionId;
      open.setAttribute("aria-label", `Preview ${item.displayName}`);
      const image = document.createElement("img");
      image.className = "spatial-inspector__thumbnail";
      image.src = item.url;
      image.alt = "";
      image.draggable = false;
      open.append(image);
      open.addEventListener("click", () => this.openArtifact(item.versionId, open), { signal: this.#signal });
      this.#media.append(open);
    }
  }

  private renderFiles(files: readonly SpatialSemanticFilePreview[]): void {
    this.#files.replaceChildren();
    for (const file of files) {
      const row = element("li", "spatial-inspector__file");
      const open = button("Preview", "spatial-inspector__file-open");
      open.dataset.versionId = file.versionId;
      open.dataset.size = "small";
      open.dataset.variant = "quiet";
      open.setAttribute("aria-label", `Preview ${file.displayName}`);
      open.addEventListener("click", () => this.openArtifact(file.versionId, open), { signal: this.#signal });
      row.append(
        element("span", "spatial-inspector__file-name", file.displayName),
        element("span", "spatial-inspector__file-meta", file.mediaType),
        open,
      );
      this.#files.append(row);
    }
  }

  private openArtifact(versionId: string, trigger: HTMLElement): void {
    const query = this.#artifactQuery?.(versionId, trigger);
    if (!query) return;
    const key = this.#current?.key;
    this.actions.previewArtifact?.({ ...query, fallbackFocus: () => this.#current?.key === key
      ? Array.from(this.root.querySelectorAll<HTMLButtonElement>("button[data-version-id]")).find(button => button.dataset.versionId === versionId)
      : undefined });
  }

  private describe(projection: SpatialViewProjection, interaction: SpatialRendererInteraction): Preview | undefined {
    const pinned = interaction.selectedPrimaryId !== undefined || interaction.selectedSatelliteId !== undefined;
    const primaryId = pinned ? interaction.selectedPrimaryId : interaction.hoveredPrimaryId;
    const satelliteId = pinned ? interaction.selectedSatelliteId : interaction.hoveredSatelliteId;
    const item = projection.itemById.get(primaryId ?? "");
    if (item) {
      const headline = spatialHeadline(item.title, item.summary);
      const open = this.actions.openPrimary;
      const turn = projection.turnFacts?.find(fact => (!item.target || fact.turnId === item.target.turnId)
        && (fact.submittedMessageBraneId === item.braneId || fact.outputMessageBraneId === item.braneId));
      const files = this.media.filesForItem?.(item) ?? [];
      return {
        key: `primary:${item.id}`,
        state: interaction.selectedPrimaryId === item.id ? "selected" : "preview",
        glyph: roleGlyph(item.role),
        label: `${plainSpatialText(item.title)} · ${formatSpatialTime(item.createdAt)}`,
        title: headline.lead,
        summary: headline.rest,
        interactiveCards: interaction.selectedPrimaryId === item.id &&
          (item.role === "assistant" || (item.role === "user" && files.length > 0))
          ? this.actions.interactiveCardsFor?.(item, files) : undefined,
        media: this.media.forItem?.(item) ?? [],
        files,
        chips: [["Type", humanizeType(item.type)], ...turnFactChips(turn)],
        note: "",
        ...(open === undefined || item.target === undefined
          ? {}
          : { action: { label: "Show in conversation", run: () => open(item) } }),
        ...(this.actions.previewAcquiredFile && item.role === "assistant" && item.target && item.sourceRevision && turn &&
          turn.acquiredArtifactCount > 0 && turn.outputMessageBraneId === item.braneId && { acquisition: {
            label: turn.acquiredArtifactCount === 1 ? "Preview acquired file" : "Preview acquired files",
            query: { target: item.target, sourceRevision: item.sourceRevision },
          } }),
        ...(item.target === undefined || this.actions.previewArtifact === undefined
          ? {}
          : {
            artifactQuery: (versionId, trigger) => ({
              target: item.target!,
              ...(item.sourceRevision === undefined ? {} : { sourceRevision: item.sourceRevision }),
              versionId,
              trigger,
            }),
          }),
      };
    }
    const satellite = projection.neighborhoodFreshness === "current" && projection.satelliteById.get(satelliteId ?? "");
    if (satellite) {
      const headline = spatialHeadline(satellite.title, satellite.summary);
      const open = this.actions.openSatellite;
      return {
        key: `message:${satellite.braneId}`,
        state: interaction.selectedSatelliteId === satellite.braneId ? "selected" : "preview",
        glyph: roleGlyph(satellite.role),
        label: `Related · ${roleLabel(satellite.role)} · ${formatSpatialTime(satellite.createdAt)}`,
        title: headline.lead,
        summary: headline.rest,
        media: this.media.forSatellite?.(projection, satellite) ?? [],
        files: this.media.filesForSatellite?.(projection, satellite) ?? [],
        chips: [],
        note: `Related by ${semanticProviderLabel(projection.neighborhood?.providerPluginId ?? "Core")} · conversation ${compactSemanticIdentity(satellite.sessionId)}`,
        feedbackId: satellite.braneId,
        ...(open === undefined ? {} : { action: { label: "Open conversation", run: () => open(satellite) } }),
        ...(projection.neighborhood === null || this.actions.previewArtifact === undefined
          ? {}
          : {
            artifactQuery: (versionId, trigger) => ({
              target: {
                sessionId: satellite.sessionId,
                turnId: satellite.turnId,
                messageBraneId: satellite.braneId,
              },
              sourceWatermark: projection.neighborhood!.sourceWatermark,
              versionId,
              trigger,
            }),
          }),
      };
    }
    const record = projection.domainRecordFreshness === "current" && projection.domainRecordTargetById.get(satelliteId ?? "");
    if (record) {
      const selected = interaction.selectedSatelliteId === record.id;
      const view = selected ? this.actions.recordViewFor?.(record) : undefined;
      const key = `record:${record.id}`;
      return {
        key, state: selected ? "selected" : "preview",
        glyph: "layers",
        label: `Record · ${record.typeLabel}`,
        title: plainSpatialText(record.node.label),
        summary: plainSpatialText(record.node.summary),
        media: [], files: [],
        chips: [["Revision", String(record.node.revision)]],
        note: `Related by ${semanticProviderLabel(projection.domainRecordNeighborhood?.providerPluginId ?? "Core")}`,
        feedbackId: record.id,
        ...(view?.article && {
          interactiveCards: [view.article],
          instrument: { satelliteId: record.id, element: view.article },
        }),
        ...(view && !view.article && this.actions.openInteractiveRecord && { action: {
          label: "Open interactive view",
          run: (trigger: HTMLElement) => this.actions.openInteractiveRecord!(record.id, trigger,
            () => this.#current?.key === key && this.#current.state === "selected"),
        } }),
      };
    }
    return undefined;
  }
}

function humanizeType(type: string): string {
  if (type === "conversation.message") return "Message";
  const leaf = type.split(".").at(-1) ?? type;
  return leaf.length === 0 ? "Item" : `${leaf.charAt(0).toUpperCase()}${leaf.slice(1)}`;
}

function roleGlyph(role: SpatialSemanticNeighborhoodNode["role"]): "message" | "spark" | "info" {
  return role === "user" ? "message" : role === "assistant" ? "spark" : "info";
}

function roleLabel(role: SpatialSemanticNeighborhoodNode["role"]): string {
  return role === "user" ? "You" : role === "assistant" ? "Assistant" : "Message";
}

/** Core's facts about the turn that produced or consumed this message. */
function turnFactChips(turn: SpatialTurnFact | undefined): readonly (readonly [string, string])[] {
  if (turn === undefined) return [];
  const rows: (readonly [string, string])[] = [
    ["State", turn.state.replace(/_/g, " ")],
    ["Model", turn.modelId],
  ];
  const tools = turn.toolActivity.filter((activity) => activity.kind === "started").length;
  if (tools > 0) rows.push(["Tools", `${tools} tool${tools === 1 ? "" : "s"}`]);
  if (turn.outputArtifactCount > 0) rows.push(["Created", `${turn.outputArtifactCount} created`]);
  if (turn.acquiredArtifactCount > 0) rows.push(["Acquired", `${turn.acquiredArtifactCount} acquired`]);
  if (turn.attachmentCount > 0) rows.push(["Attached", `${turn.attachmentCount} attached`]);
  if (turn.providerFailureCode !== null) rows.push(["Failure", turn.providerFailureCode]);
  return rows;
}
