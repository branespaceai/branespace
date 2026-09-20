import type { PluginViewOperation, PluginViewTypeDescriptor } from "../../contracts/plugins/pluginViews";

/** Trusted host DOM; no plugin markup, action id, bearer or callback crosses the frame. */
export function confirmPluginOperation(options: {
  view: PluginViewTypeDescriptor;
  operation: PluginViewOperation;
  detail: string;
  explanation?: string;
  signal: AbortSignal;
}): Promise<boolean> {
  if (options.signal.aborted) return Promise.resolve(false);
  return new Promise((resolve) => {
    const origin = document.activeElement instanceof HTMLElement ? document.activeElement : undefined;
    const dialog = document.createElement("dialog");
    dialog.className = "system-module-confirmation-dialog";
    dialog.setAttribute("aria-label", `Confirm ${options.operation.capabilityName}`);
    const surface = document.createElement("section");
    surface.className = "system-module-confirmation-dialog__surface";
    const title = document.createElement("h2");
    title.textContent = `${options.view.pluginName}: ${options.operation.capabilityName}`;
    const detail = document.createElement("pre");
    detail.textContent = options.detail;
    detail.style.whiteSpace = "pre-wrap";
    detail.style.maxHeight = "45vh";
    detail.style.overflow = "auto";
    const copy = document.createElement("p");
    copy.textContent = options.explanation ?? "Review the requested operation and its data. Existing capability permissions still apply. An uncertain result will not be retried automatically.";
    const cancel = document.createElement("button");
    cancel.className = "ui-action";
    cancel.textContent = "Cancel";
    cancel.autofocus = true;
    const confirm = document.createElement("button");
    confirm.className = "ui-action ui-action--danger";
    confirm.textContent = "Confirm operation";
    let finished = false;
    const finish = (accepted: boolean) => {
      if (finished) return;
      finished = true;
      options.signal.removeEventListener("abort", abort);
      dialog.remove();
      origin?.focus();
      resolve(accepted);
    };
    const abort = () => finish(false);
    options.signal.addEventListener("abort", abort, { once: true });
    cancel.onclick = () => finish(false);
    confirm.onclick = () => finish(true);
    dialog.oncancel = (event) => { event.preventDefault(); finish(false); };
    surface.append(title, detail, copy, cancel, confirm);
    dialog.append(surface);
    document.body.append(dialog);
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
    cancel.focus();
  });
}
