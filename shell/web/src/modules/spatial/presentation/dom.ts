import { createIconElement } from "@brane-uikit";
import type { SpatialSemanticFilePreview } from "../../../contracts/relevance/spatial";
import type { SpatialMediaPreview } from "../media/types";

/** Bounded file tiles; preserve their buttons so a dialog can return focus. */
export function renderSpatialArtifactStrip(
  container: HTMLElement,
  files: readonly SpatialSemanticFilePreview[],
  media: readonly SpatialMediaPreview[],
): void {
  const retained = new Set(files.map(file => file.versionId));
  const buttons = new Map([...container.querySelectorAll<HTMLButtonElement>("button")]
    .map(open => [open.dataset.versionId, open]));
  for (const [versionId, open] of buttons) {
    if (!retained.has(versionId!)) open.remove();
  }
  files.forEach((file, index) => {
    let open = buttons.get(file.versionId);
    if (!open) {
      open = button("", "spatial-reader-semantic-card__artifact");
      open.dataset.versionId = file.versionId;
      open.dataset.variant = "quiet";
      open.setAttribute("aria-haspopup", "dialog");
    }
    open.setAttribute("aria-label", `Preview ${file.displayName}`);
    const preview = media.find(item => item.versionId === file.versionId);
    if (preview) {
      let image = open.querySelector("img");
      if (!image) {
        image = element("img", "spatial-reader-semantic-card__thumbnail");
        image.alt = "";
        image.draggable = false;
        open.replaceChildren(image);
      }
      if (image.getAttribute("src") !== preview.url) image.src = preview.url;
    } else if (open.dataset.displayName !== file.displayName || open.querySelector("img")) {
      open.replaceChildren(createIconElement("file"),
        element("span", "spatial-reader-semantic-card__file-name", file.displayName));
    }
    open.dataset.displayName = file.displayName;
    // Avoid reparenting unchanged controls during projection/hover updates.
    if (container.children[index] !== open) container.insertBefore(open, container.children[index] ?? null);
  });
}

export function renderSpatialMediaStrip(
  container: HTMLElement,
  media: readonly SpatialMediaPreview[],
  imageClassName: string,
): void {
  while (container.children.length > media.length) container.lastElementChild!.remove();
  media.forEach((item, index) => {
    let image = container.children[index] as HTMLImageElement | undefined;
    if (!image) {
      image = document.createElement("img");
      image.className = imageClassName;
      image.alt = "";
      image.draggable = false;
      image.setAttribute("aria-hidden", "true");
      container.append(image);
    }
    if (image.getAttribute("src") !== item.url) image.src = item.url;
  });
}

export {
  plainSpatialText,
  spatialAgeLabel,
  spatialHeadline,
  splitSpatialLead,
  type SpatialLeadSplit,
} from "../text/spatialText";
import { plainSpatialText as plainText } from "../text/spatialText";

const STRIP_MAX_CHARS = 96;

export type SpatialCardShape = "strip" | "pane" | "visual";

/**
 * A message that is essentially an image leads with the image; a short
 * message reads as one query strip; everything else is a pane.
 */
export function spatialCardShape(
  summary: string,
  mediaCount: number,
): SpatialCardShape {
  if (mediaCount > 0) return "visual";
  return summary.replace(/\s+/gu, " ").trim().length <= STRIP_MAX_CHARS
    ? "strip"
    : "pane";
}

export function spatialCardAccessibleLabel(
  title: string,
  summary: string,
  media: readonly SpatialMediaPreview[],
): string {
  const mediaLabel = media.length === 0
    ? ""
    : ` Includes ${media.length === 1 ? "image" : `${media.length} images`}: ${
      media.map((item) => item.displayName).join(", ")
    }.`;
  return `${title}: ${plainText(summary)}.${mediaLabel}`;
}

export function formatSpatialTime(value: string | undefined): string {
  if (value === undefined) {
    return "Projected now";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "Projected";
  }
  return new Intl.DateTimeFormat(undefined, {
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

/** Compact fact chips: the value reads, the label stays for assistive tech. */
export function chips(entries: readonly (readonly [string, string])[]): HTMLUListElement {
  const list = document.createElement("ul");
  list.className = "spatial-inspector__chips";
  for (const [label, value] of entries) {
    const chip = element("li", "", value);
    chip.setAttribute("aria-label", `${label}: ${value}`);
    list.append(chip);
  }
  return list;
}

export function facts(entries: readonly (readonly [string, string])[]): HTMLDListElement {
  const list = document.createElement("dl");
  list.className = "spatial-inspector__facts";
  for (const [label, value] of entries) {
    const row = element("div", "");
    row.append(element("dt", "", label), element("dd", "", value));
    list.append(row);
  }
  return list;
}

export function semanticCardDetails(): HTMLSpanElement {
  const details = element("span", "spatial-reader-semantic-card__details");
  details.setAttribute("aria-hidden", "true");
  for (const [key, label] of [
    ["role", "Role"],
    ["session", "Session"],
    ["provider", "Provider"],
  ] as const) {
    const fact = element("span", "spatial-reader-semantic-card__fact");
    fact.dataset.semanticFact = key;
    fact.append(
      element("span", "spatial-reader-semantic-card__fact-label", label),
      element("span", "spatial-reader-semantic-card__fact-value"),
    );
    details.append(fact);
  }
  return details;
}

export function setSemanticCardDetail(
  card: HTMLElement,
  key: "role" | "session" | "provider",
  value: string,
  accessibleValue = value,
): void {
  const fact = requireElementPart(
    card,
    `[data-semantic-fact="${key}"]`,
  );
  requireElementPart(
    fact,
    ".spatial-reader-semantic-card__fact-value",
  ).textContent = value;
  fact.setAttribute("aria-label", `${key}: ${accessibleValue}`);
}

export function compactSemanticIdentity(value: string): string {
  return value.length <= 10 ? value : `${value.slice(0, 8)}\u2026`;
}

export function semanticProviderLabel(value: string): string {
  const leaf = value.split(".").at(-1) ?? value;
  return leaf
    .split(/[_-]+/u)
    .filter((part) => part.length > 0)
    .map((part) => `${part.charAt(0).toUpperCase()}${part.slice(1)}`)
    .join(" ") || "Core";
}

export function requireCardPart(card: HTMLButtonElement, selector: string): HTMLElement {
  const part = card.querySelector<HTMLElement>(selector);
  if (part === null) {
    throw new TypeError("Spatial card structure is invalid.");
  }
  return part;
}

export function requireElementPart(root: HTMLElement, selector: string): HTMLElement {
  const part = root.querySelector<HTMLElement>(selector);
  if (part === null) {
    throw new TypeError("Spatial semantic card structure is invalid.");
  }
  return part;
}

export function restoreAttribute(
  target: HTMLElement,
  name: string,
  value: string | null,
): void {
  if (value === null) {
    target.removeAttribute(name);
  } else {
    target.setAttribute(name, value);
  }
}

export function requestFrame(callback: FrameRequestCallback): number {
  return typeof window.requestAnimationFrame === "function"
    ? window.requestAnimationFrame(callback)
    : window.setTimeout(() => callback(performance.now()), 16);
}

export function cancelFrame(frame: number): void {
  if (typeof window.cancelAnimationFrame === "function") {
    window.cancelAnimationFrame(frame);
  } else {
    window.clearTimeout(frame);
  }
}

export function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value));
}

export function button(label: string, className: string): HTMLButtonElement {
  const value = document.createElement("button");
  value.type = "button";
  value.className = `br-button ${className}`;
  value.textContent = label;
  return value;
}

export function loadingIndicator(
  label: string,
  className: string,
  variant: "circular" | "linear" = "circular",
): HTMLDivElement {
  const value = element(
    "div",
    `ui-loading-indicator ui-loading-indicator--${variant} ${className}`,
  );
  value.setAttribute("role", "status");
  value.setAttribute("aria-live", "polite");
  value.setAttribute("aria-atomic", "true");
  const graphic = element("span", "ui-loading-indicator__graphic");
  graphic.setAttribute("aria-hidden", "true");
  graphic.append(element("span", "ui-loading-indicator__bar"));
  value.append(
    graphic,
    element("span", "ui-loading-indicator__label", label),
  );
  return value;
}

export function element<K extends keyof HTMLElementTagNameMap>(
  name: K,
  className = "",
  text?: string,
): HTMLElementTagNameMap[K] {
  const value = document.createElement(name);
  value.className = className;
  if (text !== undefined) {
    value.textContent = text;
  }
  return value;
}

export function particleSkeletons(): HTMLDivElement {
  const loading = element("div", "spatial-semantic-loading");
  loading.setAttribute("role", "status");
  loading.setAttribute("aria-live", "polite");
  loading.append(element("span", "spatial-semantic-loading__label", "Loading related items…"));
  for (let index = 0; index < 4; index += 1) {
    const card = element("div", "spatial-particle-skeleton");
    card.setAttribute("aria-hidden", "true");
    card.append(
      element("span", "spatial-particle-skeleton__source"),
      element("span", "spatial-particle-skeleton__title"),
      element("span", "spatial-particle-skeleton__line"),
      element("span", "spatial-particle-skeleton__line spatial-particle-skeleton__line--short"),
      element("span", "spatial-particle-skeleton__footer"),
    );
    loading.append(card);
  }
  return loading;
}
