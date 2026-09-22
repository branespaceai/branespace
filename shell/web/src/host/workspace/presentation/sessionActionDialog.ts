import { createUniqueId } from "solid-js";
import { createDialogController } from "@brane-uikit";

/** Presentation only: the workspace owns the exact session mutation after acceptance. */
export function requestSessionAction(options: {
  action: "rename" | "archive";
  title: string;
  signal: AbortSignal;
}): Promise<string | undefined> {
  if (options.signal.aborted) return Promise.resolve(undefined);
  return new Promise(resolve => {
    const rename = options.action === "rename";
    const input = document.createElement("input");
    input.className = "br-input";
    input.id = `session-name-${createUniqueId()}`;
    input.value = options.title;
    input.required = true;
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "br-button";
    cancel.textContent = "Cancel";
    const dialog = createDialogController({
      id: `session-action-${createUniqueId()}`, class: "workspace-session-action-dialog", size: "small",
      role: rename ? "dialog" : "alertdialog",
      title: rename ? "Rename conversation" : `Archive “${options.title}”?`,
      description: rename ? "Choose a name for this conversation." :
        "Its conversation history is preserved and can be restored from Archived conversations.",
      closeLabel: rename ? "Cancel rename" : "Cancel archive",
      dismissOnOutside: false, initialFocus: () => rename ? input : cancel,
    });
    const form = document.createElement("form");
    form.className = "br-dialog__form";
    if (rename) {
      const label = document.createElement("label");
      label.className = "br-field";
      label.htmlFor = input.id;
      label.append("Conversation name *", input);
      form.append(label);
    }
    const accept = document.createElement("button");
    accept.type = "submit";
    accept.className = "br-button";
    accept.dataset.variant = "primary";
    accept.textContent = rename ? "Save name" : "Archive conversation";
    const actions = document.createElement("div");
    actions.className = "br-dialog__actions";
    actions.append(cancel, accept);
    form.append(actions);
    dialog.body.append(form);
    let finished = false;
    const finish = (value?: string) => {
      if (finished) return;
      finished = true;
      options.signal.removeEventListener("abort", abort);
      dialog.close();
      queueMicrotask(() => dialog.dispose());
      resolve(value);
    };
    const abort = () => finish();
    cancel.onclick = () => finish();
    input.oninput = () => input.setCustomValidity("");
    form.onsubmit = event => {
      event.preventDefault();
      const title = input.value.trim();
      if (rename && title.length === 0) {
        input.setCustomValidity("Enter a conversation name.");
        input.reportValidity();
        return;
      }
      finish(rename ? title : options.title);
    };
    options.signal.addEventListener("abort", abort, { once: true });
    dialog.events.addEventListener("close", () => finish(), { once: true });
    document.body.append(dialog.host);
    dialog.show();
  });
}
