import { Button } from "@brane-uikit";
import { For, Show, createSignal, onMount } from "solid-js";

import { ApiClientError } from "../../bridge/transport/apiClient";
import { fetchPermissionGrantAudit } from "../../bridge/governance/permissions/permissionGrantAuditClient";
import type {
  InvalidPermissionGrantAuditEntry,
  PermissionGrantAuditEntry,
  PermissionGrantAuditResponse,
} from "../../contracts/governance/permissions/permissionGrantAudit";
import { UiLoadingIndicator } from "../ui/UiPrimitives";

export function PermissionGrantAuditPanel() {
  const [snapshot, setSnapshot] = createSignal<PermissionGrantAuditResponse>();
  const [error, setError] = createSignal<string>();
  const [loading, setLoading] = createSignal(false);

  async function refreshAudit() {
    setLoading(true);
    setError(undefined);

    try {
      setSnapshot(await fetchPermissionGrantAudit());
    } catch (caught) {
      setSnapshot(undefined);
      setError(permissionAuditErrorMessage(caught));
    } finally {
      setLoading(false);
    }
  }

  onMount(() => {
    void refreshAudit();
  });

  return (
    <section
      class="dogfood-panel permission-audit-panel"
      aria-labelledby="permission-audit-title"
      aria-busy={loading()}
    >
      <div class="dogfood-panel__header">
        <div>
          <h2 class="dogfood-title" id="permission-audit-title">
            Permission audit
          </h2>
          <div class="dogfood-summary">
            <span class="status-badge status-badge--pass">Read only</span>
            <span>{permissionAuditSummary(snapshot(), loading())}</span>
          </div>
        </div>
        <Button variant="secondary"
          class="shell-button"
          type="button"
          disabled={loading()}
          onClick={() => {
            void refreshAudit();
          }}
        >
          Refresh
        </Button>
      </div>

      <Show when={error()}>
        {(message) => (
          <div
            class="status-message status-message--error"
            aria-live="polite"
            role="alert"
          >
            {message()}
          </div>
        )}
      </Show>

      <Show when={!error() && loading()}>
        <UiLoadingIndicator
          class="status-message"
          label="Reading permission audit…"
        />
      </Show>

      <Show when={!error() && snapshot()}>
        {(audit) => (
          <>
            <Show when={audit().databaseError}>
              {(databaseError) => (
                <div class="status-message" aria-live="polite">
                  Database diagnostic: {databaseError()}
                </div>
              )}
            </Show>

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
          </>
        )}
      </Show>
    </section>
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

function permissionAuditSummary(
  snapshot: PermissionGrantAuditResponse | undefined,
  loading: boolean,
): string {
  if (loading && snapshot === undefined) {
    return "Checking";
  }
  if (snapshot === undefined) {
    return "Not loaded";
  }
  if (snapshot.invalidEntryCount > 0) {
    return `${snapshot.returnedCount} returned, ${snapshot.invalidEntryCount} invalid`;
  }
  return `${snapshot.returnedCount} returned`;
}

function permissionAuditErrorMessage(caught: unknown): string {
  if (caught instanceof ApiClientError) {
    return caught.message;
  }
  if (caught instanceof Error) {
    return caught.message;
  }
  return "Unable to read permission audit.";
}
