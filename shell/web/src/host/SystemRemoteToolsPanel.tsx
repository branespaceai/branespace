import { For, Show, createEffect, createMemo, createSignal, onCleanup, untrack } from "solid-js";
import type { ConnectionOperations, ConnectionRecord } from "../contracts/connections";
import type { ActivatedPluginConnectionType } from "../contracts/pluginSystem";
import { RemoteToolMutationError, type RemoteSource, type RemoteSourcePage, type RemoteToolOperations } from "../contracts/remoteTools";
import { RemoteSourceEditor } from "./RemoteSourceEditor";
import { RemoteToolSetup } from "./RemoteToolSetup";
import { SystemAgendaDialog } from "./SystemAgendaDialog";
import { UiAlert, UiLoadingIndicator, UiRefreshIcon } from "./UiPrimitives";

interface SystemRemoteToolsPanelProps {
  readonly operations: RemoteToolOperations | undefined;
  readonly connectionOperations: ConnectionOperations | undefined;
  readonly connections: readonly ConnectionRecord[];
  readonly declarations: readonly ActivatedPluginConnectionType[];
  readonly refreshRevision: number;
  readonly onConnectionsChanged: () => void;
}

export function SystemRemoteToolsPanel(props: SystemRemoteToolsPanelProps) {
  const [page, setPage] = createSignal<RemoteSourcePage>();
  const [loading, setLoading] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [feedback, setFeedback] = createSignal<string>();
  const [selected, setSelected] = createSignal<RemoteSource>();
  const [editor, setEditor] = createSignal<{ source?: RemoteSource }>();
  const [transition, setTransition] = createSignal<{ source: RemoteSource; action: "disable" | "delete"; key: string }>();
  const [busy, setBusy] = createSignal(false);
  const [unknown, setUnknown] = createSignal(false);
  let generation = 0;
  let controller: AbortController | undefined;
  let mutationController: AbortController | undefined;
  const templates = createMemo(() => (page()?.sources ?? []).filter((source) => source.authenticationClass !== "oauth_bearer" &&
    props.declarations.some((type) => type.connectionTypeId === source.connectionTypeId)));

  createEffect(() => {
    props.refreshRevision;
    const operations = props.operations;
    generation += 1;
    controller?.abort();
    mutationController?.abort();
    setPage(undefined);
    setSelected(undefined);
    setEditor(undefined);
    setTransition(undefined);
    setBusy(false);
    setUnknown(false);
    setLoading(false);
    setError(undefined);
    if (operations !== undefined) untrack(() => void refresh(undefined, operations));
  });

  onCleanup(() => { generation += 1; controller?.abort(); mutationController?.abort(); });

  async function refresh(afterSourceId?: string, operations = props.operations) {
    if (operations === undefined || busy()) return;
    const expected = generation;
    controller?.abort();
    const active = new AbortController();
    controller = active;
    const timeout = window.setTimeout(() => active.abort(), 8_000);
    setLoading(true);
    setError(undefined);
    try {
      const result = await operations.listRemoteSources({ limit: 50, afterSourceId, signal: active.signal });
      if (expected !== generation || controller !== active) return;
      setPage(result);
      const current = selected();
      if (current !== undefined) {
        const record = result.sources.find((source) => source.sourceId === current.sourceId)
          ?? await operations.inspectRemoteSource({ sourceId: current.sourceId, signal: active.signal });
        if (expected === generation && controller === active && selected()?.sourceId === current.sourceId) setSelected(record);
      }
    } catch {
      if (expected === generation && controller === active) {
        setPage(undefined);
        setSelected(undefined);
        setError("MCP sources could not be read. Refresh to inspect the current state.");
      }
    } finally {
      window.clearTimeout(timeout);
      if (controller === active) { controller = undefined; setLoading(false); }
    }
  }

  function reviewTransition(source: RemoteSource, action: "disable" | "delete") {
    setError(undefined);
    setUnknown(false);
    setTransition({ source, action, key: crypto.randomUUID() });
  }

  async function applyTransition() {
    const current = transition();
    const operations = props.operations;
    if (busy() || current === undefined || operations === undefined || current.source.revision === null) return;
    const expected = generation;
    const active = new AbortController();
    mutationController = active;
    const timeout = window.setTimeout(() => active.abort(), 60_000);
    setBusy(true);
    setError(undefined);
    try {
      const request = { sourceId: current.source.sourceId, expectedRevision: current.source.revision, idempotencyKey: current.key, signal: active.signal };
      const result = current.action === "disable" ? await operations.disableRemoteSource(request) : await operations.deleteRemoteSource(request);
      if (expected !== generation) return;
      setTransition(undefined);
      setUnknown(false);
      setFeedback(`${result.source.publicName}: ${sourceState(result.source)}.`);
    } catch (caught) {
      if (expected !== generation) return;
      const failure = caught instanceof RemoteToolMutationError ? caught : new RemoteToolMutationError("outcome_unknown");
      setUnknown(failure.outcome === "outcome_unknown");
      setError(failure.message);
    } finally {
      window.clearTimeout(timeout);
      if (mutationController === active) { mutationController = undefined; setBusy(false); }
    }
    if (expected === generation && transition() === undefined) await refresh();
  }

  return (
    <section class="system-agenda remote-tools-manager" aria-label="MCP tools">
      <div class="system-agenda__toolbar">
        <div class="system-agenda__toolbar-primary"><div class="system-agenda__summary"><span>MCP tools</span><strong>{page()?.returnedCount ?? 0}</strong></div>
          <button class="system-action" type="button" disabled={props.operations === undefined || props.connectionOperations === undefined || loading() || templates().length === 0}
            onClick={() => setEditor({})}>Add MCP server</button>
        </div>
        <button class="system-agenda__icon-action" type="button" aria-label="Refresh MCP sources" disabled={props.operations === undefined || loading() || busy()}
          onClick={() => void refresh()}><UiRefreshIcon /></button>
      </div>
      <p class="system-agenda__help">Save servers, choose their gateways and review access to their tool catalogs. Add individual tools to a Run Profile when you are ready to use them.</p>
      <Show when={props.operations === undefined}><UiAlert>Open Branespace from a trusted launch to manage MCP sources.</UiAlert></Show>
      <Show when={error() && transition() === undefined}>{(message) => <UiAlert severity="error">{message()}</UiAlert>}</Show>
      <Show when={feedback()}>{(message) => <p class="system-success" role="status">{message()}</p>}</Show>
      <Show when={loading()}><UiLoadingIndicator label="Reading MCP sources…" variant="linear" /></Show>
      <Show when={page()?.sources.length === 0}><div class="system-agenda__empty"><strong>No MCP sources available</strong><span>Activate an MCP connection module to add a server.</span></div></Show>
      <Show when={(page()?.sources.length ?? 0) > 0}>
        <div class="system-inventory__scroll" tabIndex={0} aria-label="MCP source inventory">
          <table class="system-inventory__table remote-tools__table"><caption class="system-visually-hidden">MCP source configurations</caption>
            <thead><tr><th scope="col">Source</th><th scope="col">Origin</th><th scope="col">Saved state</th><th scope="col">Actions</th></tr></thead>
            <tbody><For each={page()?.sources ?? []}>{(source) => <tr>
              <td><strong>{source.publicName}</strong></td><td>{source.originClass === "custom_brane" ? "Custom server" : "Module source"}</td><td>{sourceState(source)}</td>
              <td><div class="remote-tools__actions">
                <button class="system-action system-action--quiet" type="button" disabled={loading() || busy()} onClick={() => { setSelected(source); setFeedback(undefined); }}>Inspect setup</button>
                <Show when={source.originClass === "custom_brane"}>
                  <button class="system-action system-action--quiet" type="button" disabled={source.state !== "active" || loading() || busy() || props.connectionOperations === undefined}
                    onClick={() => setEditor({ source })}>Edit source</button>
                  <button class="system-action system-action--quiet" type="button" disabled={source.state !== "active" || loading() || busy()}
                    onClick={() => reviewTransition(source, "disable")}>Disable source</button>
                  <button class="system-action system-action--quiet" type="button" disabled={source.state === "deleted" || loading() || busy()}
                    onClick={() => reviewTransition(source, "delete")}>Delete source</button>
                </Show>
              </div></td>
            </tr>}</For></tbody>
          </table>
        </div>
        <div class="remote-tools__actions">
          <Show when={page()?.nextAfterSourceId}>{(next) => <button class="system-action system-action--quiet" type="button" disabled={loading() || busy()}
            onClick={() => void refresh(next())}>Next sources</button>}</Show>
          <button class="system-action system-action--quiet" type="button" disabled={loading() || busy()} onClick={() => void refresh()}>First page</button>
        </div>
      </Show>
      <Show when={selected()} keyed>{(source) => <RemoteToolSetup source={source} connections={props.connections}
        operations={props.operations} oauthOperations={props.connectionOperations} refreshRevision={props.refreshRevision} />}</Show>
      <Show when={editor() !== undefined && props.operations !== undefined && props.connectionOperations !== undefined}>
        <RemoteSourceEditor source={editor()?.source} templates={templates()} declarations={props.declarations} connections={props.connections}
          operations={props.operations!} connectionOperations={props.connectionOperations!} onConnectionsChanged={props.onConnectionsChanged}
          onClose={() => setEditor(undefined)} onSaved={(result) => {
            setEditor(undefined);
            setFeedback(`${result.source.publicName}: ${sourceState(result.source)}.`);
            setSelected(result.source);
            void refresh();
          }} />
      </Show>
      <Show when={transition()}>{(current) => <SystemAgendaDialog
        title={`${current().action === "disable" ? "Disable" : "Delete"} ${current().source.publicName}?`}
        description={current().action === "disable"
          ? "Disabling a source is permanent. Create a new source if you want to use it again."
          : "This source will remain in history and cannot be used for new discovery."}
        closeLabel="Close source confirmation" closeDisabled={busy()} onClose={() => { setTransition(undefined); setError(undefined); }}>
        <Show when={error()}>{(message) => <UiAlert severity="error">{message()}</UiAlert>}</Show>
        <Show when={unknown()}><p>The result is unknown. Retrying uses the same request.</p></Show>
        <div class="remote-tools__actions"><button class="system-action system-action--quiet" type="button" disabled={busy()}
          onClick={() => { setTransition(undefined); setError(undefined); }}>Close</button>
          <button class="system-action" type="button" disabled={busy()} onClick={() => void applyTransition()}>
            {busy() ? "Working…" : unknown() ? "Retry same request" : current().action === "disable" ? "Confirm disable" : "Confirm delete"}
          </button></div>
      </SystemAgendaDialog>}</Show>
    </section>
  );
}

function sourceState(source: RemoteSource): string {
  return source.state === "declared" ? "Declared" : source.state === "active" ? "Saved" : source.state === "disabled" ? "Disabled" : "Deleted";
}
