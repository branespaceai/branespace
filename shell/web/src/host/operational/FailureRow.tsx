import { Button } from "@brane-uikit";
import { For, Show, createSignal, createUniqueId } from "solid-js";
import type { OperationalAction, OperationalFailure, OperationalFailureOperations } from "../../bridge/operational/types";
import { FailureHistory, formatObservationTime } from "./FailureHistory";
import { SystemAgendaDialog } from "../ui/SystemAgendaDialog";

export function FailureRow(props: {
  failure: OperationalFailure;
  operations: OperationalFailureOperations | undefined;
  unavailable: boolean;
  busy: boolean;
  requesting: boolean;
  message: string | undefined;
  onAction(action: OperationalAction): void;
  onCheckRecovery(): void;
}) {
  const [historyOpen, setHistoryOpen] = createSignal(false);
  const [confirmRebuild, setConfirmRebuild] = createSignal<OperationalAction>();
  const historyId = `operational-history-${createUniqueId()}`;
  return (
    <article class="operational-failure" data-operational-failure={props.failure.id}>
      <header>
        <h5>{props.failure.title}</h5>
        <Show when={props.failure.status === "outcome_unknown"}>
          <span class="operational-failure__state">Outcome unconfirmed</span>
        </Show>
      </header>
      <p>{props.failure.detail}</p>
      <dl class="operational-failure__details">
        <div><dt>Plugin</dt><dd>{props.failure.pluginId}</dd></div>
        <div><dt>Operation</dt><dd>{props.failure.operation}</dd></div>
        <div><dt>Scope</dt><dd>{props.failure.scopeLabel}</dd></div>
        <div><dt>First observed</dt><dd><time dateTime={props.failure.firstObservedAt}>{formatObservationTime(props.failure.firstObservedAt)}</time></dd></div>
        <div><dt>Last changed</dt><dd><time dateTime={props.failure.lastObservedAt}>{formatObservationTime(props.failure.lastObservedAt)}</time></dd></div>
      </dl>
      <Show when={props.busy || props.failure.status === "recovering"}>
        <p role="status">Recovery requested. Its outcome has not yet been confirmed.</p>
      </Show>
      <Show when={props.message}>{(message) => <p role="status">{message()}</p>}</Show>
      <div class="operational-actions">
        <Show when={props.failure.pendingRecovery !== null}>
          <Button variant="secondary" type="button" class="system-action"
            disabled={props.unavailable || props.requesting}
            onClick={() => props.onCheckRecovery()}
          >Check recovery outcome</Button>
        </Show>
        <For each={props.failure.actions}>{(action) => (
          <span class="operational-action">
            <Button variant="secondary"
              type="button"
              class="system-action"
              disabled={!action.available || props.unavailable ||
                (action.kind === "command" && (props.busy || props.failure.status === "recovering"))}
              onClick={() => action.id === "rebuild_index" ? setConfirmRebuild(action) : props.onAction(action)}
            >{action.label}</Button>
            <Show when={!action.available && action.unavailableReason}>
              {(reason) => <small>{reason()}</small>}
            </Show>
          </span>
        )}</For>
        <Button variant="quiet"
          type="button"
          class="system-action system-action--quiet"
          aria-expanded={historyOpen()}
          aria-controls={historyId}
          disabled={props.operations === undefined}
          onClick={() => setHistoryOpen((value) => !value)}
        >{historyOpen() ? "Hide history" : "View history"}</Button>
      </div>
      <Show when={historyOpen() && props.operations}>{(operations) => (
        <div id={historyId}><FailureHistory id={props.failure.id} operations={operations()} /></div>
      )}</Show>
      <Show when={confirmRebuild()}>{action => (
        <SystemAgendaDialog title="Rebuild unfinished index?" size="small"
          description="Discard the unfinished index and allow indexing to start again."
          closeLabel="Cancel index rebuild" onClose={() => setConfirmRebuild(undefined)}>
          <p>Rebuilding may repeat an embedding request and incur provider usage. Saved conversations,
            records, and the last usable index are preserved. The failed attempt stays in history.</p>
          <p>New indexing uses your current permissions.</p>
          <div class="operational-actions">
            <Button variant="secondary" onClick={() => setConfirmRebuild(undefined)}>Cancel</Button>
            <Button variant="primary" disabled={props.unavailable || props.busy ||
              !props.failure.actions.some(item => item.id === action().id && item.available)}
              onClick={() => { const selected = action(); setConfirmRebuild(undefined); props.onAction(selected); }}
            >Discard unfinished index and rebuild</Button>
          </div>
        </SystemAgendaDialog>
      )}</Show>
    </article>
  );
}
