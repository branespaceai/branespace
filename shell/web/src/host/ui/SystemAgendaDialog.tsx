import { createUniqueId, onCleanup, onMount, type JSX } from "solid-js";

import { UiTooltip } from "./UiPrimitives";

interface SystemAgendaDialogProps {
  readonly title: string;
  readonly description: string;
  readonly closeLabel: string;
  readonly closeDisabled?: boolean;
  readonly onClose: () => void;
  readonly children: JSX.Element;
  readonly wizard?: boolean;
}

export function SystemAgendaDialog(props: SystemAgendaDialogProps) {
  const titleId = `system-agenda-dialog-title-${createUniqueId()}`;
  const descriptionId = `system-agenda-dialog-description-${createUniqueId()}`;
  const restoreTarget =
    document.activeElement instanceof HTMLElement
      ? document.activeElement
      : undefined;
  let dialog: HTMLDialogElement | undefined;
  let closeButton: HTMLButtonElement | undefined;
  let closed = false;
  let focusRestored = false;

  const restoreFocus = () => {
    if (focusRestored) return;
    focusRestored = true;
    queueMicrotask(() => {
      if (restoreTarget?.isConnected) restoreTarget.focus();
    });
  };

  const finishClose = () => {
    if (closed) return;
    closed = true;
    props.onClose();
    restoreFocus();
  };

  const requestClose = () => {
    if (props.closeDisabled === true) return;
    if (dialog?.open && typeof dialog.close === "function") {
      dialog.close();
      return;
    }
    finishClose();
  };

  onMount(() => {
    if (dialog !== undefined && !dialog.open) {
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", "");
    }
    queueMicrotask(() => closeButton?.focus());
  });
  onCleanup(restoreFocus);

  return (
    <dialog
      class="system-agenda-dialog-layer"
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      aria-describedby={descriptionId}
      ref={(element) => {
        dialog = element;
      }}
      onCancel={(event) => {
        event.preventDefault();
        event.stopPropagation();
        requestClose();
      }}
      onClose={finishClose}
      onClick={(event) => {
        if (!props.wizard && event.target === event.currentTarget) requestClose();
      }}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          requestClose();
          return;
        }
        if (event.key === "Tab") trapDialogFocus(event, event.currentTarget);
      }}
    >
      <section
        class={`system-agenda-dialog${props.wizard ? " system-agenda-dialog--wizard" : ""}`}
        tabIndex={-1}
      >
        <header class="system-agenda-dialog__header">
          <div>
            <h4 id={titleId}>{props.title}</h4>
            <p id={descriptionId}>{props.description}</p>
          </div>
          <UiTooltip label={props.closeLabel}>
            {(tooltipId) => (
              <button
                class="system-agenda-dialog__close"
                type="button"
                aria-label={props.closeLabel}
                aria-describedby={tooltipId}
                disabled={props.closeDisabled === true}
                ref={(element) => {
                  closeButton = element;
                }}
                onClick={requestClose}
              >
                <svg viewBox="0 0 20 20" aria-hidden="true">
                  <path d="m5 5 10 10M15 5 5 15" />
                </svg>
              </button>
            )}
          </UiTooltip>
        </header>
        <div class="system-agenda-dialog__body">{props.children}</div>
      </section>
    </dialog>
  );
}

function trapDialogFocus(event: KeyboardEvent, dialog: HTMLElement): void {
  const focusable = Array.from(
    dialog.querySelectorAll<HTMLElement>(
      'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [href], [tabindex]:not([tabindex="-1"])',
    ),
  ).filter(
    (element) =>
      element.closest("[hidden]") === null && element.getAttribute("aria-hidden") !== "true",
  );
  const first = focusable[0];
  const last = focusable.at(-1);
  if (first === undefined || last === undefined) return;
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
    return;
  }
  if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}
