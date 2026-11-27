import { createParticleMenu, createParticleSizeMenu } from "../ui/particleMenu";
import { fileFaceControl, type FileFace } from "./filePreviewFace";
import { createCardMoveGrip } from "./contextualCardOrder";

let surfaceSequence = 0;
/** Trusted rich-card chrome. Expanding changes layout, never the frame's parent. */
export function createContextualViewSurface(options: {
  owner: HTMLElement;
  title: string;
  orderKey?: string;
  capturedAt?: string;
  onClose: () => void;
  onRevoke: () => void;
  automaticView?: { enabled: () => boolean; change: (enabled: boolean) => void };
  onLayoutChanged?: () => void;
  focusOnOpen?: boolean;
  /** What the view is, stamped on the article so a surrounding scene can place it. */
  kind?: "record" | "tool-result" | "file-version";
  onFileFace?: (face: FileFace) => void;
  /** The record a view shows, stamped as plain facts; the scene composes identity itself. */
  record?: { readonly recordTypeId: string; readonly recordId: string; readonly revision: number };
}) {
  const element = document.createElement("article");
  element.className = "contextual-view";
  if (options.orderKey) element.dataset.orderKey = options.orderKey;
  element.setAttribute("aria-label", `Interactive context: ${options.title}`);
  if (options.kind !== undefined) element.dataset.viewKind = options.kind;
  if (options.record !== undefined) {
    element.dataset.recordTypeId = options.record.recordTypeId;
    element.dataset.recordId = options.record.recordId;
    element.dataset.recordRevision = String(options.record.revision);
  }
  const header = document.createElement("header");
  header.className = "contextual-view__header";
  const title = document.createElement("strong");
  title.textContent = options.title;
  const setExpanded = (expanded: boolean) => {
    element.classList.toggle("contextual-view--expanded", expanded);
    expand.textContent = expanded ? "Collapse" : "Expand";
    expand.setAttribute("aria-label", `${expanded ? "Collapse" : "Expand"} ${options.title}`);
    expand.setAttribute("aria-expanded", String(expanded));
    size.update();
    menu.update();
    options.onLayoutChanged?.();
  };
  const expand = action("Expand", () => setExpanded(!element.classList.contains("contextual-view--expanded")));
  expand.setAttribute("aria-label", `Expand ${options.title}`);
  expand.setAttribute("aria-expanded", "false");
  const close = action("Close", options.onClose);
  close.setAttribute("aria-label", `Close ${options.title}`);
  const size = createParticleSizeMenu({ owner: element, title: () => options.title,
    onLayoutChanged: options.onLayoutChanged,
    // Without a chosen size, the reader's density switch decides.
    defaultSize: () => element.closest('[data-reader-layout="grid"][data-reader-density="compact"]') ? "compact" : "regular" });
  expand.classList.add("contextual-view__legacy-action");
  close.classList.add("contextual-view__legacy-action");
  const automaticLabel = (enabled = options.automaticView?.enabled()) => enabled ? "Revoke automatic view" : "Enable automatic view";
  const automaticActions = () => {
    if (!options.automaticView) return [];
    const enabled = options.automaticView.enabled();
    return [{ id: enabled ? "revoke-automatic" : "enable-automatic", label: automaticLabel(enabled), icon: "eye" as const,
      run: () => options.automaticView!.change(!enabled) }];
  };
  const faces = options.onFileFace ? fileFaceControl(options.title, options.onFileFace) : undefined;
  const menu = createParticleMenu({ owner: element, label: () => `Particle options: ${options.title}`, size,
    actions: () => [
      ...(faces ? [{ id: "file-face", label: faces.face() === "3d" ? "Show text" : "Show 3D preview", icon: "eye" as const,
        run: () => options.onFileFace!(faces.face() === "3d" ? "text" : "3d") }] : []),
      { id: "expand", label: element.classList.contains("contextual-view--expanded") ? "Collapse" : "Expand", icon: "grid",
        run: () => setExpanded(!element.classList.contains("contextual-view--expanded")) },
      { id: "close", label: "Close view", icon: "close", disabled: Boolean(close.hidden), run: options.onClose },
      ...automaticActions(),
      ...(!revoke.hidden ? [{ id: "revoke", label: "Revoke access", icon: "lock" as const, run: options.onRevoke }] : []),
    ],
  });
  header.append(title);
  if (options.capturedAt) {
    const captured = document.createElement("time");
    captured.dateTime = options.capturedAt;
    captured.textContent = new Date(options.capturedAt).toLocaleString();
    captured.title = captured.textContent;
    captured.setAttribute("aria-label", `Captured ${captured.textContent}`);
    header.append(captured);
  }
  if (faces) header.append(faces.element);
  header.append(expand, close);
  if (options.orderKey) header.append(createCardMoveGrip(options.title));
  header.append(size.element, menu.element);
  const attribution = document.createElement("div");
  attribution.className = "contextual-view__attribution";
  const body = document.createElement("div");
  body.className = "contextual-view__body";
  body.id = `contextual-view-body-${++surfaceSequence}`;
  expand.setAttribute("aria-controls", body.id);
  const footer = document.createElement("footer");
  footer.className = "contextual-view__footer";
  const status = document.createElement("span");
  status.setAttribute("role", "status");
  const revoke = action("Revoke access", options.onRevoke);
  revoke.classList.add("contextual-view__legacy-action");
  const automatic = options.automaticView ? action(automaticLabel(), () =>
    options.automaticView!.change(!options.automaticView!.enabled())) : undefined;
  automatic?.classList.add("contextual-view__legacy-action");
  footer.append(status);
  if (automatic) footer.append(automatic);
  footer.append(revoke);
  element.append(header);
  if (!options.capturedAt) element.append(attribution);
  element.append(body, footer);
  // Host controls must not select or drag the underlying spatial card.
  for (const event of ["click", "pointerdown", "wheel", "keydown"]) {
    element.addEventListener(event, (value) => {
      // Kobalte uses Solid's document delegation; do not swallow its trigger events.
      if (value.target instanceof Element && value.target.closest(".particle-menu, .particle-size, .contextual-view__faces")) return;
      value.stopPropagation();
    });
  }
  element.addEventListener("keydown", (event) => {
    if (event.target instanceof Element && event.target.closest(".particle-menu, .particle-size")) return;
    if (event.key !== "Escape" || event.target instanceof HTMLIFrameElement ||
      !element.classList.contains("contextual-view--expanded")) return;
    event.preventDefault();
    setExpanded(false);
    (readerMode() ? menu.trigger : expand).focus();
  });
  const readerMode = () => Boolean(element.closest(".spatial-enhancement:not(.spatial-enhancement--full)"));
  options.owner.append(element);
  if (options.focusOnOpen !== false) (readerMode() ? menu.trigger : close).focus();
  return {
    element, body, attribution, status, footer,
    close: options.onClose,
    setExpanded,
    setFileFace: (face: FileFace) => { faces?.setFace(face); menu.update(); },
    setCompact: (compact: boolean) => {
      if (compact) setExpanded(false);
      element.classList.toggle("contextual-view--compact", compact);
      expand.hidden = close.hidden = compact;
    },
    setRevocable: (revocable: boolean) => {
      revoke.hidden = !revocable;
      if (automatic) automatic.textContent = automaticLabel();
      menu.update();
    },
    focus: () => (readerMode() ? menu.trigger : close).focus({ preventScroll: true }),
    dispose: () => { faces?.dispose(); size.dispose(); menu.dispose(); element.remove(); },
    displayMode: () => element.classList.contains("contextual-view--expanded")
      ? "expanded" as const : "inline" as const,
  };
}

export function action(label: string, handler: () => void): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "br-button ui-action";
  button.dataset.variant = "quiet";
  button.textContent = label;
  button.addEventListener("click", handler);
  return button;
}
