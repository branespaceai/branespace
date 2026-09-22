import { createUniqueId } from "solid-js";
import { createDialogController } from "@brane-uikit";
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
    const dialog = createDialogController({
      id: `plugin-operation-confirmation-${createUniqueId()}`,
      class: "system-module-confirmation-dialog", role: "alertdialog", size: "medium",
      title: `${options.view.pluginName}: ${options.operation.capabilityName}`,
      closeLabel: "Cancel operation", initialFocus: () => cancel,
    });
    const detail = document.createElement("pre");
    detail.textContent = options.detail;
    detail.style.whiteSpace = "pre-wrap";
    detail.style.maxHeight = "45vh";
    detail.style.overflow = "auto";
    const copy = document.createElement("p");
    copy.textContent = options.explanation ?? "Review the requested operation and its data. Existing capability permissions still apply. An uncertain result will not be retried automatically.";
    const cancel = document.createElement("button");
    cancel.className = "br-button ui-action";
    cancel.textContent = "Cancel";
    cancel.autofocus = true;
    const confirm = document.createElement("button");
    confirm.className = "br-button ui-action ui-action--danger";
    confirm.dataset.variant = "danger";
    confirm.textContent = "Confirm operation";
    let finished = false;
    const finish = (accepted: boolean) => {
      if (finished) return;
      finished = true;
      options.signal.removeEventListener("abort", abort);
      dialog.close();
      queueMicrotask(() => dialog.dispose());
      resolve(accepted);
    };
    const abort = () => finish(false);
    options.signal.addEventListener("abort", abort, { once: true });
    cancel.onclick = () => finish(false);
    confirm.onclick = () => finish(true);
    dialog.events.addEventListener("close", () => finish(false), { once: true });
    const actions = document.createElement("div");
    actions.className = "br-dialog__actions";
    actions.append(cancel, confirm);
    dialog.body.append(detail, copy, actions);
    document.body.append(dialog.host);
    dialog.show();
  });
}
