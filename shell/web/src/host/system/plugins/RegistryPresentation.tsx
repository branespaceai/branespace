import type { JSX } from "solid-js";
import { createUniqueId, onCleanup, onMount } from "solid-js";

interface RegistrySubdialogProps {
  readonly title: string;
  readonly description: string;
  readonly danger?: boolean;
  readonly wide?: boolean;
  readonly onClose: () => void;
  readonly children: JSX.Element;
}

function RegistryIcon() {
  return (
    <span class="registry-source-icon" aria-hidden="true">
      <svg viewBox="0 0 24 24">
        <ellipse cx="12" cy="6" rx="7" ry="3" />
        <path d="M5 6v6c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12v6c0 1.7 3.1 3 7 3s7-1.3 7-3v-6" />
      </svg>
    </span>
  );
}

function RegistrySubdialog(props: RegistrySubdialogProps) {
  const titleId = `registry-subdialog-title-${createUniqueId()}`;
  const descriptionId = `registry-subdialog-description-${createUniqueId()}`;
  const restoreTarget =
    document.activeElement instanceof HTMLElement
      ? document.activeElement
      : undefined;
  let dialog: HTMLDialogElement | undefined;
  let closeButton: HTMLButtonElement | undefined;
  let closed = false;

  const restoreFocus = () => {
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
      class="registry-subdialog-layer"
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
        if (event.target === event.currentTarget) requestClose();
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
        class="registry-subdialog"
        classList={{
          "registry-subdialog--danger": props.danger === true,
          "registry-subdialog--wide": props.wide === true,
        }}
        tabIndex={-1}
      >
        <header class="registry-subdialog__header">
          <div>
            <h4 id={titleId}>{props.title}</h4>
            <p id={descriptionId}>{props.description}</p>
          </div>
          <button
            class="registry-subdialog__close"
            type="button"
            aria-label={`Close ${props.title}`}
            ref={(element) => {
              closeButton = element;
            }}
            onClick={requestClose}
          >
            ×
          </button>
        </header>
        <div class="registry-subdialog__content">{props.children}</div>
      </section>
    </dialog>
  );
}

function trapDialogFocus(
  event: KeyboardEvent,
  dialog: HTMLElement,
): void {
  const focusable = Array.from(
    dialog.querySelectorAll<HTMLElement>(
      'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [href], [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((element) => !element.hidden && element.getAttribute("aria-hidden") !== "true");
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

function InfoIcon() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <circle cx="10" cy="10" r="7" />
      <path d="M10 9v4M10 6.5h.01" />
    </svg>
  );
}

function RefreshIcon() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <path d="M15.1 7.3A5.8 5.8 0 1 0 15.5 12M15.1 3.8v3.7h-3.7" />
    </svg>
  );
}

export {
  InfoIcon,
  RefreshIcon,
  RegistryIcon,
  RegistrySubdialog,
};
