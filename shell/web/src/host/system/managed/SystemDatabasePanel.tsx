import { Accordion, Badge, Button, Icon } from "@brane-uikit";
import { For, Show, createEffect, createSignal, createUniqueId, onCleanup, untrack } from "solid-js";
import type { CoreStorageInfo, CoreStorageOperations } from "../../../contracts/onboarding/coreStorage";
import { UiAlert, UiAsyncButton, UiKeyValueTable, UiLoadingIndicator, UiTooltip } from "../../ui/UiPrimitives";
import { SystemDatabaseMaintenance } from "./SystemDatabaseMaintenance";

const ENGINES: Record<string, string> = { sqlite: "SQLite", postgresql: "PostgreSQL", oracle: "Oracle", mysql: "MySQL", sqlserver: "SQL Server (MSSQL)" };

export function SystemDatabasePanel(props: {
  operations?: CoreStorageOperations; active: boolean; refreshKey?: number;
}) {
  const [info, setInfo] = createSignal<CoreStorageInfo>();
  const [loading, setLoading] = createSignal(false);
  const [error, setError] = createSignal(false);
  const [checkedAt, setCheckedAt] = createSignal<string>();
  const updateHintId = createUniqueId();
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
    <header class="managed-hosts__bar">
      <h3>Core database</h3>
      <UiAsyncButton variant="secondary" size="small" disabled={!props.operations || loading()} onClick={inspect}><Icon name="reset" />Check database</UiAsyncButton>
    </header>
    <Show when={!props.operations}><UiAlert severity="warning">Reconnect to Core to check its database.</UiAlert></Show>
    <Show when={loading()}><UiLoadingIndicator label="Checking this Core’s database…" /></Show>
    <Show when={error()}><UiAlert severity="warning">Database details could not be checked. Reconnect to Core and try again.</UiAlert></Show>
    <Show when={info()}>{value => <>
      <div class="managed-hosts__summary">
        <div class="managed-hosts__summary-text">
          <div class="managed-hosts__status"><strong>{ENGINES[value().engine] ?? value().engine}</strong>
            <Badge class="br-badge" data-tone={value().available ? "success" : "warning"}>{value().available ? "Connection verified" : "Connection unavailable"}</Badge>
          </div>
          <p class="managed-hosts__home">Core home <code>{value().home}</code></p>
        </div>
        <Show when={checkedAt()}>{time => <span class="br-caption" role="status">Checked at {time()}</span>}</Show>
      </div>
      <Show when={!value().available}><UiAlert severity="warning">Check the database service and network connection, then choose Check database.</UiAlert></Show>
      <Accordion class="br-accordion managed-hosts__disclosures" collapsible>
        <Accordion.Item class="br-accordion__item" value="connection">
          <Accordion.Header class="br-accordion__heading">
            <Accordion.Trigger class="br-accordion__trigger">Connection details<Icon name="plus" /></Accordion.Trigger>
          </Accordion.Header>
          <Accordion.Content class="br-accordion__content">
            <UiKeyValueTable label="Database connection details" compact>
              <For each={value().details}>{row => <tr><th scope="row"><span class="managed-hosts__field-label">{row.label}
                <Show when={row.help}><UiTooltip label={row.help}>{id => <Button variant="quiet" size="small" class="br-icon-button" aria-label={`About ${row.label}`} aria-describedby={id}><Icon name="info" /></Button>}</UiTooltip></Show>
              </span></th><td>{row.value}</td></tr>}</For>
              <tr><th scope="row">Provider</th><td>{value().provider_id}</td></tr>
              <tr><th scope="row">Profile</th><td>{value().profile}</td></tr>
              <tr><th scope="row">Store ID</th><td>{value().store_id}</td></tr>
              <tr><th scope="row">History ID</th><td>{value().history_id}</td></tr>
              <tr><th scope="row">Selection revision</th><td>{value().selection_revision}</td></tr>
            </UiKeyValueTable>
          </Accordion.Content>
        </Accordion.Item>
      </Accordion>
    </>}</Show>
    <Accordion class="br-accordion managed-hosts__disclosures" collapsible>
      <Accordion.Item class="br-accordion__item" value="updates">
        <Accordion.Header class="br-accordion__heading">
          <Accordion.Trigger class="br-accordion__trigger managed-hosts__update-trigger" aria-label="Storage updates" aria-describedby={updateHintId}>
            <span><strong>Storage updates</strong><small id={updateHintId}>Start in the Branespace desktop app with <b>Review storage…</b></small></span><Icon name="plus" />
          </Accordion.Trigger>
        </Accordion.Header>
        <Accordion.Content class="br-accordion__content">
          <div class="managed-hosts__update-help">
            <p>Save your work, then confirm the desktop app can stop this instance and open Database Setup.</p>
            <p>If setup offers <strong>Review storage maintenance…</strong>, select it, then <strong>Apply storage update</strong>. When Personal storage is ready, choose <strong>Open Branespace</strong>.</p>
            <p><strong>Using a terminal launcher?</strong> Stop it, then rerun the same <code>serve --shell-url</code> or <code>shell launch</code> command with <code>--storage-setup</code> added. Keep the same Core home and open the new setup link.</p>
            <Show when={info()}>{value => <Accordion class="br-accordion" collapsible>
              <Accordion.Item class="br-accordion__item" value="commands">
                <Accordion.Header class="br-accordion__heading"><Accordion.Trigger class="br-accordion__trigger">Manual maintenance commands<Icon name="plus" /></Accordion.Trigger></Accordion.Header>
                <Accordion.Content class="br-accordion__content"><SystemDatabaseMaintenance home={value().home} providerId={value().provider_id} /></Accordion.Content>
              </Accordion.Item>
            </Accordion>}</Show>
          </div>
        </Accordion.Content>
      </Accordion.Item>
    </Accordion>
  </section>;
}
