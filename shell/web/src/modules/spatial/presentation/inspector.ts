import { createIconElement } from "@brane-uikit";
import { setUiTooltip } from "../../../host/ui/tooltipOverlay";
import type {
  SpatialSemanticItem,
  SpatialSemanticNeighborhoodNode,
  SpatialTurnFact,
} from "../../../contracts/relevance/spatial";
import type { SpatialMediaPreview } from "../media/types";
import type { SpatialRendererInteraction } from "../scene/renderer/contracts";
import { plainSpatialText, spatialHeadline } from "../text";
import {
  button,
  chips,
  compactSemanticIdentity,
  element,
  formatSpatialTime,
  renderSpatialMediaStrip,
  semanticProviderLabel,
} from "./dom";
import type { SpatialViewProjection } from "./projection";

interface Preview {
  readonly key: string;
  readonly state: "preview" | "selected";
  readonly glyph: "message" | "spark" | "info" | "layers";
  readonly label: string;
  readonly title: string;
  readonly summary: string;
  readonly media: readonly SpatialMediaPreview[];
  readonly chips: readonly (readonly [string, string])[];
  readonly note: string;
  readonly feedbackId?: string;
  /** The explicit jump out of the scene; never taken by a hover or a click. */
  readonly action?: { readonly label: string; readonly run: () => void };
}

export interface SpatialInspectorMedia {
  readonly forItem?: (item: SpatialSemanticItem) => readonly SpatialMediaPreview[];
  readonly forSatellite?: (
    projection: SpatialViewProjection,
    node: SpatialSemanticNeighborhoodNode,
  ) => readonly SpatialMediaPreview[];
}

export interface SpatialInspectorActions {
  readonly openPrimary?: (item: SpatialSemanticItem) => void;
  readonly openSatellite?: (node: SpatialSemanticNeighborhoodNode) => void;
  /** Closing the panel also leaves the focused state it belongs to. */
  readonly onDismiss?: () => void;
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
  readonly #summary = element("p", "spatial-inspector__summary");
  readonly #header = element("div", "spatial-inspector__header");
  readonly #chips = element("div");
  readonly #note = element("p", "spatial-inspector__note");
  readonly #actions = element("div", "spatial-inspector__actions");
  readonly #action = button("", "spatial-inspector__open");
  #actionRun: (() => void) | undefined;
  #chipsKey = "";
  #mediaKey = "";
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
    this.#action.addEventListener("click", () => this.#actionRun?.(), { signal });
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
    const focused = this.root.contains(document.activeElement);
    this.hide();
    if (focused) this.returnFocus.focus({ preventScroll: true });
    this.actions.onDismiss?.();
  }

  private hide(): void {
    this.cancelHide();
    this.root.hidden = true;
    this.root.replaceChildren();
    this.#current = undefined;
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
        this.#chips,
        this.#note,
        this.#actions,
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
    const mediaKey = preview.media.map((item) => item.versionId).join("\0");
    if (mediaKey !== this.#mediaKey) {
      renderSpatialMediaStrip(this.#media, preview.media, "spatial-inspector__thumbnail");
      this.#mediaKey = mediaKey;
    }
    this.#media.hidden = preview.media.length === 0;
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
    if (this.#current?.key !== preview.key) {
      this.#feedback?.remove();
      this.#feedback = preview.feedbackId ? this.createFeedback(preview.feedbackId) : undefined;
      if (this.#feedback) this.#actions.prepend(this.#feedback);
    } else this.#feedback?.dispatchEvent(new Event("feedbackrefresh"));
    this.#actions.hidden = preview.action === undefined && this.#feedback === undefined;
    this.#current = preview;
    this.root.hidden = false;
  }

  private describe(projection: SpatialViewProjection, interaction: SpatialRendererInteraction): Preview | undefined {
    const hovered = interaction.hoveredPrimaryId !== undefined || interaction.hoveredSatelliteId !== undefined;
    const primaryId = interaction.hoveredPrimaryId ?? (hovered ? undefined : interaction.selectedPrimaryId);
    const satelliteId = interaction.hoveredSatelliteId ?? (hovered ? undefined : interaction.selectedSatelliteId);
    const item = projection.itemById.get(primaryId ?? "");
    if (item) {
      const headline = spatialHeadline(item.title, item.summary);
      const open = this.actions.openPrimary;
      return {
        key: `primary:${item.id}`,
        state: interaction.selectedPrimaryId === item.id ? "selected" : "preview",
        glyph: roleGlyph(item.role),
        label: `${plainSpatialText(item.title)} · ${formatSpatialTime(item.createdAt)}`,
        title: headline.lead,
        summary: headline.rest,
        media: this.media.forItem?.(item) ?? [],
        chips: [["Type", humanizeType(item.type)], ...turnFactChips(projection.turnFacts, item.braneId)],
        note: "",
        ...(open === undefined || item.target === undefined
          ? {}
          : { action: { label: "Show in conversation", run: () => open(item) } }),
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
        chips: [],
        note: `Related by ${semanticProviderLabel(projection.neighborhood?.providerPluginId ?? "Core")} · conversation ${compactSemanticIdentity(satellite.sessionId)}`,
        feedbackId: satellite.braneId,
        ...(open === undefined ? {} : { action: { label: "Open conversation", run: () => open(satellite) } }),
      };
    }
    const record = projection.domainRecordFreshness === "current" && projection.domainRecordTargetById.get(satelliteId ?? "");
    if (record) return {
      key: `record:${record.id}`,
      state: interaction.selectedSatelliteId === record.id ? "selected" : "preview",
      glyph: "layers",
      label: `Record · ${record.typeLabel}`,
      title: plainSpatialText(record.node.label),
      summary: plainSpatialText(record.node.summary),
      media: [],
      chips: [["Revision", String(record.node.revision)]],
      note: `Related by ${semanticProviderLabel(projection.domainRecordNeighborhood?.providerPluginId ?? "Core")}`,
      feedbackId: record.id,
    };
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
function turnFactChips(
  turns: readonly SpatialTurnFact[] | undefined,
  braneId: string | undefined,
): readonly (readonly [string, string])[] {
  if (turns === undefined || braneId === undefined) return [];
  const turn = turns.find((candidate) =>
    candidate.submittedMessageBraneId === braneId || candidate.outputMessageBraneId === braneId
  );
  if (turn === undefined) return [];
  const rows: (readonly [string, string])[] = [
    ["State", turn.state.replace(/_/g, " ")],
    ["Model", turn.modelId],
  ];
  const tools = turn.toolActivity.filter((activity) => activity.kind === "started").length;
  if (tools > 0) rows.push(["Tools", `${tools} tool${tools === 1 ? "" : "s"}`]);
  const artifacts = turn.outputArtifactCount + turn.acquiredArtifactCount;
  if (artifacts > 0) rows.push(["Artifacts", `${artifacts} artifact${artifacts === 1 ? "" : "s"}`]);
  if (turn.attachmentCount > 0) rows.push(["Attached", `${turn.attachmentCount} attached`]);
  if (turn.providerFailureCode !== null) rows.push(["Failure", turn.providerFailureCode]);
  return rows;
}
