/** Trusted particle chrome. Expanding changes layout, never the frame's parent. */
export function createContextualViewSurface(options: {
  owner: HTMLElement;
  title: string;
  onClose: () => void;
  onRevoke: () => void;
}) {
  const element = document.createElement("section");
  element.className = "contextual-view";
  element.setAttribute("aria-label", `Interactive context: ${options.title}`);
  const header = document.createElement("header");
  header.className = "contextual-view__header";
  const title = document.createElement("strong");
  title.textContent = options.title;
  const expand = action("Expand", () => {
    const expanded = element.classList.toggle("contextual-view--expanded");
    expand.textContent = expanded ? "Collapse" : "Expand";
    expand.setAttribute("aria-expanded", String(expanded));
  });
  expand.setAttribute("aria-expanded", "false");
  const close = action("Close", options.onClose);
  header.append(title, expand, close);
  const attribution = document.createElement("div");
  attribution.className = "contextual-view__attribution";
  const body = document.createElement("div");
  body.className = "contextual-view__body";
  const footer = document.createElement("footer");
  footer.className = "contextual-view__footer";
  const status = document.createElement("span");
  status.setAttribute("role", "status");
  const revoke = action("Revoke access", options.onRevoke);
  footer.append(status, revoke);
  element.append(header, attribution, body, footer);
  // Host controls must not select or drag the underlying spatial card.
  for (const event of ["click", "pointerdown", "wheel", "keydown"]) {
    element.addEventListener(event, (value) => value.stopPropagation());
  }
  options.owner.append(element);
  close.focus();
  return {
    element, body, attribution, status,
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
