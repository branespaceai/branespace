import { Badge, Button, Icon, type IconName } from "@brane-uikit";
import { For, Show, createSignal, createUniqueId } from "solid-js";
import type { OperationalAction, OperationalFailure, OperationalFailureOperations } from "../../bridge/operational/types";
import { FailureHistory, formatObservationTime } from "./FailureHistory";
import { SystemAgendaDialog } from "../ui/SystemAgendaDialog";
import { UiTooltip } from "../ui/UiPrimitives";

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
      <th scope="row" class="operational-failure__issue">
        <span class="operational-failure__title"><strong>{props.failure.title}</strong>
          <small>Scope: {props.failure.scopeLabel}</small></span>
        <p>{props.failure.detail}</p>
        <Show when={props.busy || props.failure.status === "recovering"}>
          <p role="status" class="operational-failure__note">Recovery requested. Its outcome has not yet been confirmed.</p>
        </Show>
        <Show when={props.message}>{(message) => <p role="status" class="operational-failure__note">{message()}</p>}</Show>
        <For each={props.failure.actions}>{(action) => (
          <Show when={!action.available && action.unavailableReason}>
            {(reason) => <p class="operational-failure__note">{action.label}: {reason()}</p>}
          </Show>
        )}</For>
      </th>
      <td class="operational-failure__source">
        <UiTooltip material="glass" label={`${props.failure.pluginId} · ${props.failure.operation}`}>{() => <span class="operational-failure__source-text">
          <code><bdi>{props.failure.pluginId}</bdi></code><span><bdi>{props.failure.operation}</bdi></span>
        </span>}</UiTooltip>
      </td>
      <td class="operational-failure__state"><Badge class="br-badge" data-tone={props.failure.status === "resolved" ? "success" : "warning"}>
        {props.failure.status === "outcome_unknown" ? "Outcome unconfirmed" : props.failure.status === "recovering" ? "Recovering" : props.failure.status === "resolved" ? "Resolved" : "Needs attention"}
      </Badge><Show when={props.dismissed}><small>Dismissed in this tab</small></Show></td>
      <td class="operational-failure__time"><time dateTime={props.failure.lastObservedAt}>{formatObservationTime(props.failure.lastObservedAt)}</time>
        <small>First observed <time dateTime={props.failure.firstObservedAt}>{formatObservationTime(props.failure.firstObservedAt)}</time></small></td>
      <td class="operational-failure__actions">
      <div class="operational-row-actions">
        <Show when={props.failure.pendingRecovery !== null}>
          <FailureActionButton label="Check recovery outcome" icon="search"
            description="Check the result of the previously requested recovery."
            disabled={props.unavailable || props.requesting}
            onClick={() => props.onCheckRecovery()}
          />
        </Show>
        <For each={props.failure.actions}>{(action) => (
          <FailureActionButton label={action.label}
            icon={actionPresentation(action).icon}
            description={[actionPresentation(action).description,
              !action.available ? action.unavailableReason : null].filter(Boolean).join(" ")}
            danger={action.kind === "plugin" || action.id === "rebuild_index" || action.id === "clean_unused_index"}
            disabled={!action.available || props.unavailable ||
              (action.kind === "command" && (props.busy || props.failure.status === "recovering"))}
            onClick={() => action.id === "rebuild_index" ? setConfirmRebuild(action) : props.onAction(action)}
          />
        )}</For>
        <span class="operational-row-actions__divider" aria-hidden="true" />
        <FailureActionButton label={historyOpen() ? "Hide history" : "View history"} icon="file"
          description={historyOpen() ? "Collapse this issue's recorded history." : "Show this issue's recorded events and recovery attempts."}
          expanded={historyOpen()} controls={historyId}
          disabled={props.operations === undefined}
          onClick={() => setHistoryOpen((value) => !value)}
        />
        <FailureActionButton label={props.dismissed ? "Restore warning" : "Dismiss"}
          icon={props.dismissed ? "reset" : "close"}
          description={props.dismissed ? "Show this warning again in this tab." : "Hide this warning in this tab. The issue stays unresolved."}
          accessibleLabel={`${props.dismissed ? "Restore" : "Dismiss"} warning: ${props.failure.title}`}
          onClick={() => props.dismissed ? props.onRestore() : props.onDismiss()}
        />
      </div>
      </td>
    </tr>
    <Show when={historyOpen() && props.operations}>{(operations) => (
      <tr class="operational-failure-history"><td colSpan={5} id={historyId}><FailureHistory id={props.failure.id} operations={operations()} /></td></tr>
    )}</Show>
      <Show when={confirmRebuild()}>{action => (
        <SystemAgendaDialog title="Rebuild unfinished index?" size="small"
          description="Discard the unfinished index and allow indexing to start again."
          closeLabel="Cancel index rebuild" onClose={() => setConfirmRebuild(undefined)}
          footer={<div class="br-dialog__actions">
            <Button variant="secondary" onClick={() => setConfirmRebuild(undefined)}>Cancel</Button>
            <Button variant="primary" disabled={props.unavailable || props.busy ||
              !props.failure.actions.some(item => item.id === action().id && item.available)}
              onClick={() => { const selected = action(); setConfirmRebuild(undefined); props.onAction(selected); }}
            >Discard unfinished index and rebuild</Button>
          </div>}>
          <div class="operational-confirm">
            <p>Rebuilding may repeat an embedding request and incur provider usage. Saved conversations,
              records, and the last usable index are preserved. The failed attempt stays in history.</p>
            <p>New indexing uses your current permissions.</p>
          </div>
        </SystemAgendaDialog>
      )}</Show>
    </>
  );
}

function FailureActionButton(props: {
  label: string; description: string; icon: IconName; accessibleLabel?: string;
  disabled?: boolean; danger?: boolean; expanded?: boolean; controls?: string;
  onClick(): void;
}) {
  return <UiTooltip material="glass" label={`${props.label}: ${props.description}`}>{id =>
    <Button class="br-icon-button" size="small" variant={props.danger ? "danger-quiet" : "quiet"}
      aria-label={props.accessibleLabel ?? props.label} aria-describedby={id}
      aria-expanded={props.expanded} aria-controls={props.controls}
      disabled={props.disabled} onClick={props.onClick}>
      <Icon name={props.icon} />
    </Button>
  }</UiTooltip>;
}

function actionPresentation(action: OperationalAction): { icon: IconName; description: string } {
  if (action.kind === "settings") return { icon: "sliders", description: "Open settings for this plugin." };
  if (action.kind === "plugin") return { icon: "stop", description: "Open plugin controls to review disabling this plugin." };
  switch (action.id) {
    case "retry_indexing": return { icon: "reset", description: "Retry related-item indexing using current permissions." };
    case "rebuild_index": return { icon: "layers", description: "Review discarding the unfinished index and starting a new build." };
    case "clean_unused_index": return { icon: "trash", description: "Remove an unused index left by an earlier attempt." };
    case "check_index_cleanup": return { icon: "search", description: "Check whether the previously requested index cleanup finished." };
    case "check_indexing_outcome": return { icon: "search", description: "Check the result of the previous indexing attempt." };
    case "check_request_outcome": return { icon: "search", description: "Check the result of the previous request." };
    case "finish_connection_setup": return { icon: "link", description: "Review and finish the affected connection's setup." };
    default: return { icon: "reset", description: "Request recovery for this issue." };
  }
}
