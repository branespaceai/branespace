import { Button, DialogWindow } from "@brane-uikit";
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
    finishArchiveDialogClose();
  }

  function openArchiveDialog(): void {
    restoreArchiveTriggerOnClose = true;
    setArchiveDialogOpen(true);
    void options.refreshArchivedSessionInventory();
  }

  function requestPermanentDeletion(summary: AgentSessionSummary): void {
    if (options.sessionChanging() || options.archivedInventoryLoading()) return;
    setPermanentDeletionCandidate(summary);
  }

  function ArchivedSessionDialog() {
    const archivedCount = () => options.archivedSessionSummaries().length;

    return (
      <DialogWindow id="workspace-archive-dialog" class="workspace-archive-dialog" size="large"
        open={archiveDialogOpen()} title="Archived conversations"
        description="Restore a conversation to make it active again, or permanently delete it from this Branespace home."
        closeLabel="Close archived conversations" onClose={() => closeArchiveDialog()} restoreFocus={false}
        footer={<>Closing this window leaves every remaining archived conversation unchanged.</>}>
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
                            <Button variant="primary"
                              class="ui-action ui-action--primary"
                              type="button"
                              aria-label={`Restore and open archived session ${summary.title}, ID ${identity()}`}
                              disabled={options.sessionChanging()}
                              onClick={() =>
                                void options.restoreArchivedSession(summary)
                              }
                            >
                              Restore and open
                            </Button>
                            <Button variant="danger"
                              class="ui-action ui-action--danger workspace-archive-dialog__delete"
                              type="button"
                              aria-label={`Delete archived session permanently ${summary.title}, ID ${identity()}`}
                              disabled={options.sessionChanging()}
                              onClick={() => requestPermanentDeletion(summary)}
                            >
                              Delete permanently
                            </Button>
                          </div>
                          <Show
                            when={
                              permanentDeletionCandidate()?.sessionId ===
                              summary.sessionId
                            }
                          >
                            <DialogWindow class="workspace-archive-dialog__confirmation" role="alertdialog" size="small"
                              title={`Delete “${summary.title}” permanently?`} closeLabel="Cancel deletion"
                              closeDisabled={options.sessionChanging()} dismissOnOutside={false}
                              onClose={() => setPermanentDeletionCandidate(undefined)}>
                              <p id={`delete-archived-description-${summary.sessionId}`}>
                                This removes the conversation, its turn and message
                                graph, and unshared local message text from this
                                Branespace home. It cannot be undone. Durable
                                lifecycle records, independent run facts, shared
                                objects, attachments, backups, and external-provider
                                copies are not erased.
                              </p>
                              <div class="workspace-archive-dialog__confirmation-actions">
                                <Button variant="secondary"
                                  class="ui-action"
                                  type="button"
                                  disabled={options.sessionChanging()}
                                  onClick={() =>
                                    setPermanentDeletionCandidate(undefined)
                                  }
                                >
                                  Cancel
                                </Button>
                                <Button variant="danger"
                                  class="ui-action ui-action--danger workspace-archive-dialog__delete-confirm"
                                  type="button"
                                  disabled={options.sessionChanging()}
                                  onClick={() =>
                                    void options.deleteArchivedSessionPermanently(summary)
                                  }
                                >
                                  Delete permanently
                                </Button>
                              </div>
                            </DialogWindow>
                          </Show>
                        </article>
                      );
                    }}
                  </For>
                </div>
              </Show>
            </Show>
          </div>
      </DialogWindow>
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
