import { For, Show, createSignal, type Accessor } from "solid-js";
import type { AgentSessionSummary } from "../../../contracts/agents/agentic";
import { UiLoadingIndicator } from "../../ui/UiPrimitives";

interface ArchivedSessionDialogOptions {
  readonly archivedSessionSummaries: Accessor<readonly AgentSessionSummary[]>;
  readonly archivedInventoryLoading: Accessor<boolean>;
  readonly sessionChanging: Accessor<boolean>;
  readonly refreshArchivedSessionInventory: () => Promise<void>;
  readonly restoreArchivedSession: (summary: AgentSessionSummary) => Promise<void>;
  readonly deleteArchivedSessionPermanently: (summary: AgentSessionSummary) => Promise<void>;
  readonly onClose?: () => void;
}

/** Owns modal focus and the separate, exact-session permanent-deletion confirmation. */
export function createArchivedSessionDialog(options: ArchivedSessionDialogOptions) {
  const [archiveDialogOpen, setArchiveDialogOpen] = createSignal(false);
  const [permanentDeletionCandidate, setPermanentDeletionCandidate] = createSignal<AgentSessionSummary>();
  let archiveDialog: HTMLDialogElement | undefined;
  let archiveDialogCloseButton: HTMLButtonElement | undefined;
  let permanentDeletionConfirmButton: HTMLButtonElement | undefined;
  let restoreArchiveTriggerOnClose = true;

  function finishArchiveDialogClose(): void {
    setArchiveDialogOpen(false);
    setPermanentDeletionCandidate(undefined);
    const restoreFocus = restoreArchiveTriggerOnClose;
    restoreArchiveTriggerOnClose = true;
    if (restoreFocus) {
      queueMicrotask(() => {
        options.onClose?.();
      });
    }
  }

  function closeArchiveDialog(restoreFocus = true): void {
    restoreArchiveTriggerOnClose = restoreFocus;
    const dialog = archiveDialog;
    if (dialog?.open && typeof dialog.close === "function") {
      dialog.close();
      return;
    }
    dialog?.removeAttribute("open");
    finishArchiveDialogClose();
  }

  function openArchiveDialog(): void {
    restoreArchiveTriggerOnClose = true;
    setArchiveDialogOpen(true);
    const dialog = archiveDialog;
    if (dialog !== undefined && !dialog.open) {
      if (typeof dialog.showModal === "function") {
        dialog.showModal();
      } else {
        dialog.setAttribute("open", "");
      }
    }
    queueMicrotask(() => archiveDialogCloseButton?.focus());
    void options.refreshArchivedSessionInventory();
  }

  function requestPermanentDeletion(summary: AgentSessionSummary): void {
    if (options.sessionChanging() || options.archivedInventoryLoading()) return;
    setPermanentDeletionCandidate(summary);
    queueMicrotask(() => permanentDeletionConfirmButton?.focus());
  }

  function ArchivedSessionDialog() {
    const archivedCount = () => options.archivedSessionSummaries().length;

    return (
      <dialog
        id="workspace-archive-dialog"
        class="workspace-archive-dialog"
        aria-modal="true"
        aria-labelledby="workspace-archive-title"
        aria-describedby="workspace-archive-description"
        ref={(element) => {
          archiveDialog = element;
        }}
        onCancel={(event) => {
          event.preventDefault();
          closeArchiveDialog();
        }}
        onClose={() => finishArchiveDialogClose()}
        onClick={(event) => {
          if (event.target === event.currentTarget) closeArchiveDialog();
        }}
        onKeyDown={(event) => {
          if (event.key !== "Escape") return;
          event.preventDefault();
          closeArchiveDialog();
        }}
      >
        <section class="workspace-archive-dialog__surface">
          <header class="workspace-archive-dialog__header">
            <div>
              <p class="workspace-eyebrow">Session archive</p>
              <h2 id="workspace-archive-title">Archived conversations</h2>
              <p id="workspace-archive-description">
                Restore a conversation to make it active again, or permanently
                delete it from this Branespace home.
              </p>
            </div>
            <button
              ref={(element) => {
                archiveDialogCloseButton = element;
              }}
              class="workspace-archive-dialog__close"
              type="button"
              aria-label="Close archived conversations"
              onClick={() => closeArchiveDialog()}
            >
              <span aria-hidden="true">×</span>
              <span>Close</span>
            </button>
          </header>
          <div
            class="workspace-archive-dialog__body"
            aria-busy={options.archivedInventoryLoading()}
          >
            <Show
              when={!options.archivedInventoryLoading()}
              fallback={
                <UiLoadingIndicator
                  class="workspace-archive-dialog__status"
                  label="Refreshing archived conversations…"
                  variant="linear"
                />
              }
            >
              <Show
                when={archivedCount() > 0}
                fallback={
                  <p class="workspace-archive-dialog__status">
                    No archived conversations.
                  </p>
                }
              >
                <div class="workspace-archive-dialog__list">
                  <For each={options.archivedSessionSummaries()}>
                    {(summary) => {
                      const identity = () =>
                        archivedSessionIdentity(
                          summary.sessionId,
                          options.archivedSessionSummaries(),
                        );
                      return (
                        <article class="workspace-archive-dialog__item">
                          <div class="workspace-archive-dialog__item-copy">
                            <h3>{summary.title}</h3>
                            <p>
                              {summary.turnCount} durable turn
                              {summary.turnCount === 1 ? "" : "s"} · ID{" "}
                              {identity()}
                            </p>
                          </div>
                          <div class="workspace-archive-dialog__item-actions">
                            <button
                              class="ui-action ui-action--primary"
                              type="button"
                              aria-label={`Restore and open archived session ${summary.title}, ID ${identity()}`}
                              disabled={options.sessionChanging()}
                              onClick={() =>
                                void options.restoreArchivedSession(summary)
                              }
                            >
                              Restore and open
                            </button>
                            <button
                              class="ui-action ui-action--danger workspace-archive-dialog__delete"
                              type="button"
                              aria-label={`Delete archived session permanently ${summary.title}, ID ${identity()}`}
                              disabled={options.sessionChanging()}
                              onClick={() => requestPermanentDeletion(summary)}
                            >
                              Delete permanently
                            </button>
                          </div>
                          <Show
                            when={
                              permanentDeletionCandidate()?.sessionId ===
                              summary.sessionId
                            }
                          >
                            <section
                              class="workspace-archive-dialog__confirmation"
                              role="alertdialog"
                              aria-labelledby={`delete-archived-title-${summary.sessionId}`}
                              aria-describedby={`delete-archived-description-${summary.sessionId}`}
                            >
                              <h4 id={`delete-archived-title-${summary.sessionId}`}>
                                Delete “{summary.title}” permanently?
                              </h4>
                              <p id={`delete-archived-description-${summary.sessionId}`}>
                                This removes the conversation, its turn and message
                                graph, and unshared local message text from this
                                Branespace home. It cannot be undone. Durable
                                lifecycle records, independent run facts, shared
                                objects, attachments, backups, and external-provider
                                copies are not erased.
                              </p>
                              <div class="workspace-archive-dialog__confirmation-actions">
                                <button
                                  class="ui-action"
                                  type="button"
                                  disabled={options.sessionChanging()}
                                  onClick={() =>
                                    setPermanentDeletionCandidate(undefined)
                                  }
                                >
                                  Cancel
                                </button>
                                <button
                                  ref={(element) => {
                                    permanentDeletionConfirmButton = element;
                                  }}
                                  class="ui-action ui-action--danger workspace-archive-dialog__delete-confirm"
                                  type="button"
                                  disabled={options.sessionChanging()}
                                  onClick={() =>
                                    void options.deleteArchivedSessionPermanently(summary)
                                  }
                                >
                                  Delete permanently
                                </button>
                              </div>
                            </section>
                          </Show>
                        </article>
                      );
                    }}
                  </For>
                </div>
              </Show>
            </Show>
          </div>
          <footer class="workspace-archive-dialog__footer">
            Closing this window leaves every remaining archived conversation
            unchanged.
          </footer>
        </section>
      </dialog>
    );
  }

  return {
    View: ArchivedSessionDialog,
    opened: archiveDialogOpen,
    open: openArchiveDialog,
    close: closeArchiveDialog,
    clearDeletion: () => setPermanentDeletionCandidate(undefined),
  };
}

function archivedSessionIdentity(
  sessionId: string,
  sessions: readonly AgentSessionSummary[],
): string {
  const compact = sessionId.replaceAll("-", "");
  let suffixLength = Math.min(8, compact.length);
  while (
    suffixLength < compact.length &&
    sessions.some(
      (candidate) =>
        candidate.sessionId !== sessionId &&
        candidate.sessionId
          .replaceAll("-", "")
          .endsWith(compact.slice(-suffixLength)),
    )
  ) {
    suffixLength = Math.min(compact.length, suffixLength + 4);
  }
  const suffix = compact.slice(-suffixLength);
  return suffixLength === compact.length ? suffix : `…${suffix}`;
}
