function usesCommandKey(): boolean {
  return navigator.platform.toLowerCase().startsWith("mac");
}

export function archiveShortcutLabel(): string {
  return usesCommandKey() ? "⇧⌘A" : "Ctrl+Shift+A";
}

export function archiveShortcutAriaKeys(): string {
  return usesCommandKey() ? "Meta+Shift+A" : "Control+Shift+A";
}

/** A deliberate keypress targets one visible conversation through its existing owner. */
export function bindArchiveShortcut(options: {
  readonly activeConversationView: () => string | undefined;
  readonly enabled: () => boolean;
  readonly archive: (viewId: string) => Promise<void>;
}): () => void {
  const keydown = (event: KeyboardEvent) => {
    const modifier = usesCommandKey()
      ? event.metaKey && !event.ctrlKey
      : event.ctrlKey && !event.metaKey;
    if (event.defaultPrevented || event.isComposing || !modifier || !event.shiftKey ||
        event.altKey || event.key.toLowerCase() !== "a") return;
    if (!options.enabled() || hasOpenOverlay()) return;
    const viewId = options.activeConversationView();
    if (viewId === undefined) return;
    event.preventDefault();
    if (!event.repeat) void options.archive(viewId);
  };
  window.addEventListener("keydown", keydown);
  return () => window.removeEventListener("keydown", keydown);
}

function hasOpenOverlay(): boolean {
  return [...document.querySelectorAll<HTMLElement>(
    '[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"]',
  )].some(element => {
    if (element.closest('[hidden], [inert], [aria-hidden="true"], [data-closed]')) return false;
    const style = window.getComputedStyle(element);
    return style.display !== "none" && style.visibility !== "hidden";
  });
}
