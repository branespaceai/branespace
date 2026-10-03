import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { DialogWindow, type DialogWindowProps } from "./dialog-window";

export interface DialogController {
  readonly host: HTMLDivElement;
  readonly body: HTMLDivElement;
  readonly title: HTMLSpanElement;
  readonly description: string;
  setDescription(value: string): void;
  readonly events: EventTarget;
  readonly element: HTMLDivElement | undefined;
  readonly id: string;
  readonly open: boolean;
  show(): void;
  close(): void;
  dispose(): void;
}

/** The same UIKit window for DOM-based views; the caller owns its lifetime. */
export function createDialogController(options: {
  id: string;
  title: string;
  description?: string;
  class?: string;
  closeLabel?: string;
  size?: DialogWindowProps["size"];
  role?: DialogWindowProps["role"];
  dismissOnOutside?: boolean;
  restoreFocus?: boolean;
  onCloseAutoFocus?: DialogWindowProps["onCloseAutoFocus"];
  initialFocus?: () => HTMLElement | undefined;
  headerActions?: DialogWindowProps["headerActions"];
}): DialogController {
  const host = document.createElement("div");
  const body = document.createElement("div");
  const title = document.createElement("span");
  const events = new EventTarget();
  title.textContent = options.title;
  const [description, setDescription] = createSignal(options.description ?? "");
  const [open, setOpen] = createSignal(false);
  let element: HTMLDivElement | undefined;
  let disposed = false;
  let disposedWhileOpen = false;
  const close = () => {
    if (!open()) return;
    setOpen(false);
    events.dispatchEvent(new Event("close"));
  };
  const dispose = render(() => <DialogWindow {...options} open={open()}
    title={title} description={description() || undefined} onClose={close}
    restoreFocus={!disposedWhileOpen && options.restoreFocus !== false}
    ref={value => { element = value; }}>{body}</DialogWindow>, host);
  return {
    host, body, title, events, id: options.id,
    get description() { return description(); },
    setDescription,
    get element() { return element; },
    get open() { return open(); },
    show() { if (!disposed) setOpen(true); },
    close,
    dispose() {
      if (disposed) return;
      disposed = true;
      disposedWhileOpen = open();
      close();
      dispose();
      host.remove();
    },
  };
}
