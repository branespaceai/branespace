let surfaceSequence = 0;
/** Trusted rich-card chrome. Expanding changes layout, never the frame's parent. */
export function createContextualViewSurface(options: {
  owner: HTMLElement;
  title: string;
  onClose: () => void;
  onRevoke: () => void;
  onLayoutChanged?: () => void;
  focusOnOpen?: boolean;
  /** What the view is, stamped on the article so a surrounding scene can place it. */
  kind?: "record" | "tool-result";
  /** The record a view shows, stamped as plain facts; the scene composes identity itself. */
  record?: { readonly recordTypeId: string; readonly recordId: string; readonly revision: number };
}) {
  const element = document.createElement("article");
  element.className = "contextual-view";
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
    options.onLayoutChanged?.();
  };
  const expand = action("Expand", () => setExpanded(!element.classList.contains("contextual-view--expanded")));
  expand.setAttribute("aria-label", `Expand ${options.title}`);
  expand.setAttribute("aria-expanded", "false");
  const close = action("Close", options.onClose);
  close.setAttribute("aria-label", `Close ${options.title}`);
  header.append(title, expand, close);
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
  footer.append(status);
  footer.append(revoke);
  element.append(header, attribution, body, footer);
  // Host controls must not select or drag the underlying spatial card.
  for (const event of ["click", "pointerdown", "wheel", "keydown"]) {
    element.addEventListener(event, (value) => value.stopPropagation());
  }
  element.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || event.target instanceof HTMLIFrameElement ||
      !element.classList.contains("contextual-view--expanded")) return;
    event.preventDefault();
    setExpanded(false);
    expand.focus();
  });
  options.owner.append(element);
  if (options.focusOnOpen !== false) close.focus();
  return {
    element, body, attribution, status, footer,
    close: options.onClose,
    setExpanded,
    setCompact: (compact: boolean) => {
      if (compact) setExpanded(false);
      element.classList.toggle("contextual-view--compact", compact);
      expand.hidden = close.hidden = compact;
    },
    setRevocable: (revocable: boolean) => { revoke.hidden = !revocable; },
    focus: () => close.focus({ preventScroll: true }),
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
