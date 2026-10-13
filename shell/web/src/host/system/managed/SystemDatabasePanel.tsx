import { Accordion, Badge, Button, Icon } from "@brane-uikit";
import { For, Show, createEffect, createSignal, onCleanup, untrack } from "solid-js";
import type { CoreStorageInfo, CoreStorageOperations } from "../../../contracts/onboarding/coreStorage";
import { UiAlert, UiAsyncButton, UiKeyValueTable, UiLoadingIndicator, UiTooltip } from "../../ui/UiPrimitives";
import { SystemDatabaseMaintenance } from "./SystemDatabaseMaintenance";

const ENGINES: Record<string, string> = { sqlite: "SQLite", postgresql: "PostgreSQL", oracle: "Oracle", mysql: "MySQL", sqlserver: "SQL Server (MSSQL)" };

export function SystemDatabasePanel(props: {
  operations?: CoreStorageOperations; active: boolean; refreshKey?: number; onOpenHosts: () => void;
}) {
  const [info, setInfo] = createSignal<CoreStorageInfo>();
  const [loading, setLoading] = createSignal(false);
  const [error, setError] = createSignal(false);
  const [checkedAt, setCheckedAt] = createSignal<string>();
  let request: AbortController | undefined;
  function cancel() { request?.abort(); request = undefined; setLoading(false); }
  async function inspect() {
    cancel();
    const operations = props.operations;
    if (!props.active || !operations) return;
    const current = new AbortController(); request = current;
    const timeout = window.setTimeout(() => current.abort(), 20_000);
    setLoading(true); setError(false); setInfo(undefined); setCheckedAt(undefined);
    try {
      const value = await operations.inspect({ signal: current.signal });
      if (request !== current || current.signal.aborted) return;
      setInfo(value); setCheckedAt(new Date().toLocaleTimeString());
    } catch { if (request === current) setError(true); }
    finally { window.clearTimeout(timeout); if (request === current) { request = undefined; setLoading(false); } }
  }
  createEffect(() => {
    const active = props.active, operations = props.operations; props.refreshKey;
    cancel(); setInfo(undefined); setError(false); setCheckedAt(undefined);
    if (active && operations) untrack(() => { void inspect(); });
  });
  onCleanup(cancel);
  return <section class="managed-hosts__section" aria-label="Core database">
    <header class="managed-hosts__heading">
      <h3>This Core’s database</h3>
      <p>The storage selected during setup for Personal conversations and this Core’s settings.</p>
    </header>
    <div class="managed-hosts__actions">
      <UiAsyncButton variant="secondary" disabled={!props.operations || loading()} onClick={inspect}>Check database</UiAsyncButton>
      <Show when={checkedAt()}>{time => <span class="br-caption" role="status">Checked at {time()}</span>}</Show>
    </div>
    <Show when={!props.operations}><UiAlert severity="warning">Storage inspection is unavailable. Reconnect to Core to view its database.</UiAlert></Show>
    <Show when={loading()}><UiLoadingIndicator label="Checking this Core’s database…" /></Show>
    <Show when={error()}><UiAlert severity="warning">Database details could not be checked. Confirm Core is running, then try again.</UiAlert></Show>
    <Show when={info()}>{value => <>
      <div class="managed-hosts__status">
        <strong>{ENGINES[value().engine] ?? value().engine}</strong>
        <Badge class="br-badge" data-tone={value().available ? "success" : "warning"}>{value().available ? "Connection verified" : "Connection unavailable"}</Badge>
      </div>
      <Show when={!value().available}><UiAlert severity="warning">Core could not read its selected database. Check the database service and network connection, then check again.</UiAlert></Show>
      <UiKeyValueTable label="Database connection details">
        <For each={value().details}>{row => <tr><th scope="row"><span class="managed-hosts__field-label">{row.label}
          <Show when={row.help}><UiTooltip label={row.help}>{id => <Button variant="quiet" size="small" class="br-icon-button" aria-label={`About ${row.label}`} aria-describedby={id}><Icon name="info" /></Button>}</UiTooltip></Show>
        </span></th><td>{row.value}</td></tr>}</For>
        <tr><th scope="row">Core home</th><td>{value().home}</td></tr>
      </UiKeyValueTable>
      <Accordion class="br-accordion" multiple collapsible>
        <Accordion.Item class="br-accordion__item" value="identity">
          <Accordion.Header class="br-accordion__heading">
            <Accordion.Trigger class="br-accordion__trigger">Provider and storage identity<Icon name="plus" /></Accordion.Trigger>
          </Accordion.Header>
          <Accordion.Content class="br-accordion__content">
            <UiKeyValueTable label="Storage identity">
              <tr><th scope="row">Provider</th><td>{value().provider_id}</td></tr>
              <tr><th scope="row">Profile</th><td>{value().profile}</td></tr>
              <tr><th scope="row">Store ID</th><td>{value().store_id}</td></tr>
              <tr><th scope="row">History ID</th><td>{value().history_id}</td></tr>
              <tr><th scope="row">Selection revision</th><td>{value().selection_revision}</td></tr>
            </UiKeyValueTable>
          </Accordion.Content>
        </Accordion.Item>
        <Accordion.Item class="br-accordion__item" value="maintenance">
          <Accordion.Header class="br-accordion__heading">
            <Accordion.Trigger class="br-accordion__trigger">Database maintenance<Icon name="plus" /></Accordion.Trigger>
          </Accordion.Header>
          <Accordion.Content class="br-accordion__content">
            <SystemDatabaseMaintenance home={value().home} providerId={value().provider_id} />
          </Accordion.Content>
        </Accordion.Item>
      </Accordion>
    </>}</Show>
    <div class="managed-hosts__footer">
      <p>Joined managed hosts keep their data in the database selected by their administrator. The connection above belongs to this Core.</p>
      <Button variant="secondary" onClick={props.onOpenHosts}>Manage host connections</Button>
    </div>
  </section>;
}
