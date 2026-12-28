import { For, Show } from "solid-js";

import { fetchPermissionGrantAudit } from "../../bridge/governance/permissions/permissionGrantAuditClient";
import type {
  InvalidPermissionGrantAuditEntry,
  PermissionGrantAuditEntry,
  PermissionGrantAuditResponse,
} from "../../contracts/governance/permissions/permissionGrantAudit";
import { PermissionReadPanel } from "./PermissionReadPanel";

export function PermissionGrantAuditPanel() {
  return (
    <PermissionReadPanel
      id="permission-audit"
      title="Permission audit"
      read={fetchPermissionGrantAudit}
      badge={() => <span class="status-badge status-badge--pass">Read only</span>}
      summary={permissionAuditSummary}
    >
      {(audit) => (
        <Show
          when={
            audit().entries.length > 0 || audit().invalidEntries.length > 0
          }
          fallback={
            <div class="status-message" aria-live="polite">
              No permission audit entries.
            </div>
          }
        >
          <div class="permission-audit-list" aria-live="polite">
            <For each={audit().entries}>
              {(entry) => <PermissionAuditEntryRow entry={entry} />}
            </For>
            <For each={audit().invalidEntries}>
              {(entry) => <InvalidPermissionAuditEntryRow entry={entry} />}
            </For>
          </div>
        </Show>
      )}
    </PermissionReadPanel>
  );
}

function PermissionAuditEntryRow(props: {
  entry: PermissionGrantAuditEntry;
}) {
  return (
    <article class="permission-audit-entry">
      <div class="permission-audit-entry__header">
        <span>#{props.entry.sequence}</span>
        <span>{props.entry.action}</span>
        <span>{props.entry.riskClass}</span>
      </div>
      <dl class="permission-audit-entry__details">
        <div>
          <dt>Caller</dt>
          <dd>{props.entry.callerPluginId}</dd>
        </div>
        <div>
          <dt>Capability</dt>
          <dd>{props.entry.capabilityName}</dd>
        </div>
        <div>
          <dt>Actor</dt>
          <dd>{props.entry.actorId ?? "system"}</dd>
        </div>
        <div>
          <dt>Created</dt>
          <dd>{props.entry.createdAt}</dd>
        </div>
      </dl>
    </article>
  );
}

function InvalidPermissionAuditEntryRow(props: {
  entry: InvalidPermissionGrantAuditEntry;
}) {
  return (
    <article class="permission-audit-entry permission-audit-entry--invalid">
      <div class="permission-audit-entry__header">
        <span>#{props.entry.sequence}</span>
        <span>invalid</span>
        <span>{props.entry.eventType}</span>
      </div>
      <dl class="permission-audit-entry__details">
        <div>
          <dt>Created</dt>
          <dd>{props.entry.createdAt}</dd>
        </div>
        <div>
          <dt>Error</dt>
          <dd>{props.entry.error}</dd>
        </div>
      </dl>
    </article>
  );
}

function permissionAuditSummary(snapshot: PermissionGrantAuditResponse): string {
  if (snapshot.invalidEntryCount > 0) {
    return `${snapshot.returnedCount} returned, ${snapshot.invalidEntryCount} invalid`;
  }
  return `${snapshot.returnedCount} returned`;
}
