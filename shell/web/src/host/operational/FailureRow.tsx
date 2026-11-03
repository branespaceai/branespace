import { Badge, Button } from "@brane-uikit";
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
  dismissed: boolean;
  onAction(action: OperationalAction): void;
  onCheckRecovery(): void;
  onDismiss(): void;
  onRestore(): void;
}) {
  const [historyOpen, setHistoryOpen] = createSignal(false);
  const [confirmRebuild, setConfirmRebuild] = createSignal<OperationalAction>();
  const historyId = `operational-history-${createUniqueId()}`;
  return (
    <>
    <tr class="operational-failure" data-operational-failure={props.failure.id} data-dismissed={props.dismissed || undefined}>
      <th scope="row"><strong>{props.failure.title}</strong><p>{props.failure.detail}</p>
        <small>Scope: {props.failure.scopeLabel}</small></th>
      <td><code>{props.failure.pluginId}</code><p>{props.failure.operation}</p></td>
      <td><Badge class="br-badge" data-tone={props.failure.status === "resolved" ? "success" : "warning"}>
        {props.failure.status === "outcome_unknown" ? "Outcome unconfirmed" : props.failure.status === "recovering" ? "Recovering" : props.failure.status === "resolved" ? "Resolved" : "Needs attention"}
      </Badge><Show when={props.dismissed}><small>Dismissed in this tab</small></Show></td>
      <td><time dateTime={props.failure.lastObservedAt}>{formatObservationTime(props.failure.lastObservedAt)}</time>
        <small>First observed <time dateTime={props.failure.firstObservedAt}>{formatObservationTime(props.failure.firstObservedAt)}</time></small></td>
      <td>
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
        <Button variant="secondary"
          type="button"
          class="system-action"
          aria-expanded={historyOpen()}
          aria-controls={historyId}
          disabled={props.operations === undefined}
          onClick={() => setHistoryOpen((value) => !value)}
        >{historyOpen() ? "Hide history" : "View history"}</Button>
        <Button variant="secondary" type="button" class="system-action"
          aria-label={`${props.dismissed ? "Restore" : "Dismiss"} warning: ${props.failure.title}`}
          onClick={() => props.dismissed ? props.onRestore() : props.onDismiss()}
        >{props.dismissed ? "Restore warning" : "Dismiss"}</Button>
      </div>
      </td>
    </tr>
    <Show when={historyOpen() && props.operations}>{(operations) => (
      <tr class="operational-failure-history"><td colSpan={5} id={historyId}><FailureHistory id={props.failure.id} operations={operations()} /></td></tr>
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
    </>
  );
}
