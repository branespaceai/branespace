import { Badge, Button, Icon, type IconName } from "@brane-uikit";
import { For, Show, createSignal } from "solid-js";
import type { OperationalAction, OperationalFailure, OperationalFailureOperations } from "../../bridge/operational/types";
import { formatObservationTime } from "./FailureHistory";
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
  onViewHistory(): void;
}) {
  const [confirmRebuild, setConfirmRebuild] = createSignal<OperationalAction>();
  return (
    <>
    <tr class="operational-failure" data-operational-failure={props.failure.id} data-dismissed={props.dismissed || undefined}>
      <th scope="row" class="operational-failure__issue">
        <span class="operational-failure__title"><strong>{props.failure.title}</strong>
          <small>Scope: {props.failure.scopeLabel}</small></span>
        <p>{props.failure.detail}</p>
        <Show when={props.busy || props.failure.status === "recovering"}>
          <p role="status" class="operational-failure__note">
            {props.failure.actions.some(item => item.id === "check_memory_native_step")
              ? "Checking saved database status. No index rebuild will be repeated."
              : "Recovery requested. Its outcome has not yet been confirmed."}
          </p>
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
        <For each={props.failure.actions}>{(action) => {
          if (action.kind === "settings" && (action.id === "open_profiles" || action.id === "open_memory_collection")) {
            return <Button variant="quiet" size="small" disabled={props.unavailable || !action.available}
              onClick={() => props.onAction(action)}>{action.label}</Button>;
          }
          if (action.kind === "command" && action.id === "check_memory_native_step") {
            return <Button variant="secondary" size="small"
              disabled={!action.available || props.unavailable || props.busy || props.failure.status === "recovering"}
              onClick={() => props.onAction(action)}>{action.label}</Button>;
          }
          const presentation = actionPresentation(action);
          return <FailureActionButton label={action.label}
            icon={presentation.icon}
            description={[presentation.description,
              !action.available ? action.unavailableReason : null].filter(Boolean).join(" ")}
            danger={presentation.danger}
            disabled={!action.available || props.unavailable ||
              (action.kind === "command" && (props.busy || props.failure.status === "recovering"))}
            onClick={() => action.id === "rebuild_index" ? setConfirmRebuild(action) : props.onAction(action)}
          />;
        }}</For>
        <span class="operational-row-actions__divider" aria-hidden="true" />
        <FailureActionButton label="View history" icon="file"
          description="Show this issue's recorded events and recovery attempts."
          disabled={props.operations === undefined}
          onClick={() => props.onViewHistory()}
        />
        <FailureActionButton label={props.dismissed ? "Restore warning" : "Dismiss"}
          icon={props.dismissed ? "reset" : "close"}
          description={props.dismissed ? "Show this warning in the attention list and System badge." : "Dismiss this warning from the attention list and System badge. The issue stays unresolved."}
          accessibleLabel={`${props.dismissed ? "Restore" : "Dismiss"} warning: ${props.failure.title}`}
          onClick={() => props.dismissed ? props.onRestore() : props.onDismiss()}
        />
      </div>
      </td>
    </tr>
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
  disabled?: boolean; danger?: boolean;
  onClick(): void;
}) {
  return <UiTooltip material="glass" label={`${props.label}: ${props.description}`}>{id =>
    <Button class="br-icon-button" size="small" variant={props.danger ? "danger-quiet" : "quiet"}
      aria-label={props.accessibleLabel ?? props.label} aria-describedby={id}
      disabled={props.disabled} onClick={props.onClick}>
      <Icon name={props.icon} />
    </Button>
  }</UiTooltip>;
}

function actionPresentation(action: OperationalAction): { icon: IconName; description: string; danger?: boolean } {
  if (action.kind === "settings") return { icon: "sliders", description: "Open settings for this plugin." };
  if (action.kind === "plugin") {
    if (action.id === "view_plugin") return { icon: "eye", description: "Show this plugin in Settings → Plugins." };
    return { icon: "stop", description: "Open plugin controls to review disabling this plugin.", danger: true };
  }
  switch (action.id) {
    case "retry_indexing": return { icon: "reset", description: "Retry related-item indexing using current permissions." };
    case "rebuild_index": return { icon: "layers", description: "Review discarding the unfinished index and starting a new build.", danger: true };
    case "clean_unused_index": return { icon: "trash", description: "Remove an unused index left by an earlier attempt.", danger: true };
    case "check_index_cleanup": return { icon: "search", description: "Check whether the previously requested index cleanup finished." };
    case "check_indexing_outcome": return { icon: "search", description: "Check the result of the previous indexing attempt." };
    case "check_request_outcome": return { icon: "search", description: "Check the result of the previous request." };
    case "check_memory_native_step": return { icon: "search", description: "Verify whether the recorded database step completed without repeating DDL." };
    case "finish_connection_setup": return { icon: "link", description: "Review and finish the affected connection's setup." };
    default: return { icon: "reset", description: "Request recovery for this issue." };
  }
}
