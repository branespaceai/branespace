import { createIconElement } from "@brane-uikit";
import { setUiTooltip } from "../../../host/ui/tooltipOverlay";
import type { SpatialRendererInteraction } from "../scene/renderer/contracts";
import { button, element, facts } from "./dom";
import type { SpatialViewProjection } from "./projection";

interface Preview {
  readonly key: string;
  readonly label: string;
  readonly title: string;
  readonly summary: string;
  readonly facts: readonly (readonly [string, string])[];
  readonly feedbackId?: string;
}

/** Interactive presentation of the current particle, with a bounded hover handoff. */
export class SpatialInspector {
  readonly #label = element("p", "spatial-inspector__eyebrow");
  readonly #title = element("h4");
  readonly #summary = element("p", "spatial-inspector__summary");
  readonly #header = element("div", "spatial-inspector__header");
  readonly #facts = element("div");
  #factsKey = "";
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
  ) {
    const close = button("", "br-icon-button spatial-inspector__close");
    close.dataset.size = "small";
    close.dataset.variant = "quiet";
    close.setAttribute("aria-label", "Close semantic preview");
    setUiTooltip(close, "Close semantic preview");
    close.append(createIconElement("close"));
    this.#header.append(this.#label, close);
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
    const desired = describePreview(projection, interaction);
    if (desired !== undefined) {
      this.cancelHide();
      if (this.#dismissedKey === desired.key) { this.hide(); return; }
      this.#dismissedKey = undefined;
      this.#shownInteraction = { ...interaction };
      this.update(desired);
      return;
    }
    this.#dismissedKey = undefined;
    const retained = this.#current && describePreview(projection, this.#shownInteraction);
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
  }

  private hide(): void {
    this.cancelHide();
    this.root.hidden = true;
    this.root.replaceChildren();
    this.#current = undefined;
    this.#feedback = undefined;
    this.#pointerInside = false;
  }

  private update(preview: Preview): void {
    if (this.root.childElementCount === 0)
      this.root.append(this.#header, this.#title, this.#summary, this.#facts);
    if (this.#label.textContent !== preview.label) this.#label.textContent = preview.label;
    if (this.#title.textContent !== preview.title) this.#title.textContent = preview.title;
    if (this.#summary.textContent !== preview.summary) this.#summary.textContent = preview.summary;
    const factsKey = JSON.stringify(preview.facts);
    if (factsKey !== this.#factsKey) {
      this.#facts.replaceChildren(facts(preview.facts));
      this.#factsKey = factsKey;
    }
    if (this.#current?.key !== preview.key) {
      this.#feedback?.remove();
      this.#feedback = preview.feedbackId ? this.createFeedback(preview.feedbackId) : undefined;
      if (this.#feedback) this.root.append(this.#feedback);
    } else this.#feedback?.dispatchEvent(new Event("feedbackrefresh"));
    this.#current = preview;
    this.root.hidden = false;
  }
}

function describePreview(projection: SpatialViewProjection, interaction: SpatialRendererInteraction): Preview | undefined {
  const hovered = interaction.hoveredPrimaryId !== undefined || interaction.hoveredSatelliteId !== undefined;
  const primaryId = interaction.hoveredPrimaryId ?? (hovered ? undefined : interaction.selectedPrimaryId);
  const satelliteId = interaction.hoveredSatelliteId ?? (hovered ? undefined : interaction.selectedSatelliteId);
  const item = projection.itemById.get(primaryId ?? "");
  if (item) return {
    key: `primary:${item.id}`, label: interaction.selectedPrimaryId === item.id ? "Locked selection" : "Preview",
    title: item.title, summary: item.summary, facts: [["Type", item.type], ["Role", item.role]],
  };
  const satellite = projection.neighborhoodFreshness === "current" && projection.satelliteById.get(satelliteId ?? "");
  if (satellite) return {
    key: `message:${satellite.braneId}`,
    label: interaction.selectedSatelliteId === satellite.braneId ? "Related session" : "Semantic preview",
    title: satellite.title, summary: satellite.summary, feedbackId: satellite.braneId,
    facts: [["Role", satellite.role], ["Session", satellite.sessionId], ["Provider", projection.neighborhood?.providerPluginId ?? "Core"]],
  };
  const record = projection.domainRecordFreshness === "current" && projection.domainRecordTargetById.get(satelliteId ?? "");
  if (record) return {
    key: `record:${record.id}`, label: interaction.selectedSatelliteId === record.id ? "Record selected" : "Record preview",
    title: record.node.label, summary: record.node.summary, feedbackId: record.id,
    facts: [["Type", record.typeLabel], ["Revision", String(record.node.revision)], ["Provider", projection.domainRecordNeighborhood?.providerPluginId ?? "Core"]],
  };
  return undefined;
}
