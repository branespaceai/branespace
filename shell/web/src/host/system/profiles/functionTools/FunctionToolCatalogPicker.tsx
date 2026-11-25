import { ProfileCheckbox, ProfileIconAction, ProfileTextField } from "../configuration/ProfileControls";
import { Button, DialogWindow } from "@brane-uikit";
import { For, Show, batch, createEffect, createMemo, createSignal, onCleanup, untrack } from "solid-js";
import type { ConnectionRecord } from "../../../../contracts/connections/connections";
import type { OAuthAuthorizationStatus } from "../../../../contracts/connections/oauthConnections";
import { RemoteCatalogLoadError, type RemoteCatalogOperation, type RemoteSource, type RemoteTarget } from "../../../../contracts/connections/remoteTools";
import type { FunctionToolProfileServices } from "./functionToolProfilesController";
import { RemoteToolSetup } from "../../connections/RemoteToolSetup";
import { UiAlert, UiAsyncButton } from "../../../ui/UiPrimitives";
import { ProfileFieldLabel } from "../configuration/ProfileWizard";

export interface FunctionToolConnectionLabel {
  readonly sourceId: string;
  readonly connectionId: string;
  readonly label: string;
}
export interface SelectedFunctionCatalog extends FunctionToolConnectionLabel { readonly operationId: string }
interface ConnectionRow extends FunctionToolConnectionLabel {
  readonly key: string;
  readonly source: RemoteSource;
  readonly connection: ConnectionRecord;
}
interface Observation {
  readonly operation?: RemoteCatalogOperation | null;
  readonly oauth?: OAuthAuthorizationStatus;
  readonly error?: RemoteCatalogLoadError;
  readonly reading?: boolean;
  readonly loading?: boolean;
}

export function FunctionToolCatalogPicker(props: {
  readonly services: FunctionToolProfileServices | undefined;
  readonly selected: readonly SelectedFunctionCatalog[];
  readonly savedConnections?: readonly { sourceId: string; connectionId: string | null }[];
  readonly initialConnection?: RemoteTarget;
  readonly selectedTools?: readonly { sourceId: string; connectionId: string | null }[];
  readonly disabled: boolean;
  readonly onChange: (selected: readonly SelectedFunctionCatalog[]) => void;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly onReady?: () => void;
  readonly onConnectionLabelsChange?: (labels: readonly FunctionToolConnectionLabel[]) => void;
}) {
  const [sources, setSources] = createSignal<readonly RemoteSource[]>([]);
  const [connections, setConnections] = createSignal<readonly ConnectionRecord[]>([]);
  const [after, setAfter] = createSignal<string | null>(null);
  const [chosen, setChosen] = createSignal<readonly string[]>([]);
  const [observations, setObservations] = createSignal<Record<string, Observation>>({});
  const [search, setSearch] = createSignal("");
  const [reading, setReading] = createSignal(false);
  const [loading, setLoading] = createSignal(false);
  const [setup, setSetup] = createSignal<ConnectionRow>();
  const [setupBusy, setSetupBusy] = createSignal(false);
  const [setupCatalog, setSetupCatalog] = createSignal<RemoteCatalogOperation | null>();
  const [error, setError] = createSignal<string>();
  const [now, setNow] = createSignal(Date.now());
  let generation = 0;
  let request: AbortController | undefined;
  let setupTrigger: HTMLElement | undefined;
  let disposed = false;
  const seenRows = new Set<string>();
  const clock = window.setInterval(() => setNow(Date.now()), 1_000);
  const locked = () => props.disabled || reading() || loading() || setupBusy();
  const rows = createMemo(() => sources().filter(item => item.state === "active" || item.state === "declared")
    .flatMap(source => connections().filter(connection => connection.status === "active" &&
      connection.connectionTypeId === source.connectionTypeId && (source.connectionId === null || source.connectionId === connection.connectionId))
      .map(connection => ({ source, connection, sourceId: source.sourceId, connectionId: connection.connectionId,
        key: pairKey(source.sourceId, connection.connectionId),
        label: source.publicName === connection.displayName ? source.publicName : `${source.publicName} · ${connection.displayName}` }))));
  const visible = createMemo(() => rows().filter(row => row.label.toLocaleLowerCase().includes(search().trim().toLocaleLowerCase())));
  const selectedRows = createMemo(() => rows().filter(row => chosen().includes(row.key)));
  const state = (row: ConnectionRow) => observations()[row.key];
  const current = (value: RemoteCatalogOperation | null | undefined) => value?.status === "observed" &&
    value.dispatchStatus !== "unknown" && value.catalogAvailable && (value.expiresAtEpochMs ?? 0) > Math.max(now(), Date.now());
  const selectedToolCount = (row: ConnectionRow) => props.selectedTools?.filter(tool => samePair(tool, row)).length ?? 0;
  const connectionsWithoutTools = createMemo(() => selectedRows().filter(row => {
    const catalog = state(row)?.operation;
    return current(catalog) && catalog?.acceptedCount !== 0 &&
      props.selected.some(item => samePair(item, row)) && selectedToolCount(row) === 0;
  }).map(row => row.label).join(", "));
  createEffect(() => props.onBusyChange?.(reading() || loading() || setupBusy()));
  createEffect(() => props.onConnectionLabelsChange?.(rows().map(({ sourceId, connectionId, label }) => ({ sourceId, connectionId, label }))));
  createEffect(() => {
    props.services?.remoteTools;
    props.services?.connections;
    generation += 1;
    request?.abort();
    seenRows.clear();
    batch(() => {
      setSources([]); setConnections([]); setAfter(null); setChosen([]); setObservations({});
      setSetup(undefined); setReading(false); setLoading(false); setError(undefined);
    });
    untrack(() => void refreshConnections());
  });
  onCleanup(() => {
    disposed = true;
    generation += 1;
    request?.abort();
    window.clearInterval(clock);
    props.onBusyChange?.(false);
  });

  function observe(row: ConnectionRow, value: Observation) {
    setObservations(previous => ({ ...previous, [row.key]: value }));
  }

  async function readRow(row: ConnectionRow, signal: AbortSignal, expected: number) {
    const remote = props.services?.remoteTools, local = props.services?.connections;
    if (!remote || !local) return;
    observe(row, { ...state(row), reading: true });
    const [catalog, oauth] = await Promise.allSettled([
      remote.inspectLatestRemoteCatalog({ sourceId: row.sourceId, connectionId: row.connectionId, signal }),
      row.source.authenticationClass === "oauth_bearer"
        ? local.inspectOAuthAuthorization?.({ connectionId: row.connectionId, signal }) ?? Promise.reject(new Error()) : Promise.resolve(undefined),
    ]);
    if (expected !== generation) return;
    if (signal.aborted) {
      observe(row, { ...state(row), reading: false, error: new RemoteCatalogLoadError("unavailable") });
      return;
    }
    const latest = catalog.status === "fulfilled" ? catalog.value.operation : undefined;
    const wrongAccount = latest != null && !samePair(latest, row);
    const operation = wrongAccount ? undefined : latest;
    observe(row, { operation, oauth: oauth.status === "fulfilled" ? oauth.value : undefined,
      error: wrongAccount || catalog.status === "rejected" || oauth.status === "rejected" ? new RemoteCatalogLoadError("unavailable") : undefined });
  }

  async function refreshConnections(append = false) {
    const remote = props.services?.remoteTools, local = props.services?.connections;
    if (!remote || !local || locked()) return;
    const expected = ++generation;
    const active = (request = new AbortController());
    const timer = window.setTimeout(() => active.abort(), 8_000);
    setReading(true); setError(undefined);
    try {
      const [page, accounts] = await Promise.all([
        remote.listRemoteSources({ limit: 50, afterSourceId: append ? after() ?? undefined : undefined, signal: active.signal }),
        local.listConnections({ signal: active.signal }),
      ]);
      const target = props.initialConnection;
      let pageSources = page.sources;
      if (!append && target && !pageSources.some(source => source.sourceId === target.sourceId)) {
        const source = await remote.inspectRemoteSource({ sourceId: target.sourceId, signal: active.signal });
        if (source.sourceId !== target.sourceId) throw new Error();
        pageSources = [...pageSources, source];
      }
      if (expected !== generation) return;
      if (active.signal.aborted) throw new Error();
      batch(() => {
        setSources(previous => append ? [...previous, ...pageSources.filter(source => !previous.some(item => item.sourceId === source.sourceId))] : pageSources);
        setConnections(accounts.connections); setAfter(page.nextAfterSourceId);
      });
      // Restore exact saved accounts. A legacy source without an account is
      // usable only when there is one unambiguous saved connection.
      setChosen(previous => rows().filter(row => previous.includes(row.key) || props.selected.some(item => samePair(item, row)) ||
        !seenRows.has(row.key) && props.savedConnections?.some(saved => saved.sourceId === row.sourceId &&
          (saved.connectionId === row.connectionId || saved.connectionId === null && rows().filter(other => other.sourceId === row.sourceId).length === 1)))
        .slice(0, 16).map(row => row.key));
      if (target && !append) {
        const row = rows().find(item => samePair(target, item));
        if (row && !seenRows.has(row.key) && !chosen().includes(row.key)) {
          if (chosen().length < 16) setChosen(previous => [...previous, row.key]);
          else setError("This profile already includes 16 connections. Deselect one to add this connection.");
        } else if (!row) setError("This connection is no longer available. Review the saved connection before adding tools.");
      }
      rows().forEach(row => seenRows.add(row.key));
      const inspect = [...rows()];
      // Bound concurrent local reads without truncating the connection list.
      await Promise.all(Array.from({ length: Math.min(4, inspect.length) }, async () => {
        for (let row = inspect.shift(); row && !active.signal.aborted; row = inspect.shift()) await readRow(row, active.signal, expected);
      }));
      if (expected !== generation) return;
      if (active.signal.aborted) throw new Error();
      const restored = selectedRows().flatMap(row => {
        const operation = state(row)?.operation;
        return current(operation) ? [included(row, operation!)] : [];
      });
      // Page loads only read local metadata: no discovery, tool selection,
      // permission approval, or sign-in workflow.
      props.onChange(restored);
    } catch {
      if (expected === generation) setError(active.signal.aborted
        ? "Branespace took too long to load your connections and saved tool lists. Refresh connections to try again."
        : "Branespace couldn’t load your connections and saved tool lists. Refresh connections to try again.");
    } finally {
      window.clearTimeout(timer);
      if (expected === generation) { request = undefined; setReading(false); props.onReady?.(); }
    }
  }

  function choose(row: ConnectionRow, checked: boolean) {
    if (locked() || checked && chosen().length >= 16) return;
    setChosen(previous => checked ? [...previous, row.key] : previous.filter(key => key !== row.key));
    if (!checked) {
      props.onChange(props.selected.filter(item => !samePair(item, row)));
      props.onReady?.();
    }
  }

  async function loadRows(targets: readonly ConnectionRow[], refresh = false) {
    const remote = props.services?.remoteTools;
    if (!remote || locked() || targets.length === 0) return;
    const expected = ++generation;
    const active = (request = new AbortController());
    setLoading(true); setError(undefined);
    const load = async (row: ConnectionRow) => {
      if (expected !== generation || active.signal.aborted) return;
      observe(row, { ...state(row), loading: true, error: undefined });
      try {
        const operation = await remote.loadRemoteCatalog({ sourceId: row.sourceId, connectionId: row.connectionId,
          refresh, signal: active.signal });
        if (expected !== generation || active.signal.aborted) return;
        if (!samePair(operation, row) || !current(operation)) throw new RemoteCatalogLoadError("unavailable");
        observe(row, { ...state(row), loading: false, operation, error: undefined });
        props.onChange([...props.selected.filter(item => !samePair(item, row)), included(row, operation)]);
      } catch (caught) {
        if (expected !== generation || active.signal.aborted) return;
        observe(row, { ...state(row), loading: false, error: caught instanceof RemoteCatalogLoadError
          ? caught : new RemoteCatalogLoadError("unavailable") });
        // Keep the tool choices in the editor, but do not keep an old catalog
        // handle eligible after this connection could no longer be checked.
        props.onChange(props.selected.filter(item => !samePair(item, row)));
        // Other connections remain usable; this connection's unknown effect
        // stays visible and is never retried by this batch.
      }
    };
    // Different accounts can progress together; sources sharing one account
    // stay sequential so they cannot race the same credential refresh.
    const groups = new Map<string, ConnectionRow[]>();
    for (const row of targets) groups.set(row.connectionId, [...groups.get(row.connectionId) ?? [], row]);
    const queued = [...groups.values()];
    try {
      await Promise.all(Array.from({ length: Math.min(2, queued.length) }, async () => {
        for (let group = queued.shift(); group && !active.signal.aborted; group = queued.shift())
          for (const row of group) await load(row);
      }));
    } finally {
      if (expected === generation) { request = undefined; setLoading(false); props.onReady?.(); }
    }
  }

  function openSetup(row: ConnectionRow, trigger: HTMLElement) {
    if (locked()) return;
    setupTrigger = trigger;
    setSetupCatalog(undefined);
    setSetup(row);
  }
  function closeSetup(useCatalog = false) {
    const row = setup(), operation = setupCatalog();
    if (setupBusy() || !row) return;
    if (useCatalog && operation && samePair(operation, row) && current(operation)) {
      if (!chosen().includes(row.key)) {
        if (chosen().length >= 16) return;
        setChosen(previous => [...previous, row.key]);
      }
      props.onChange([...props.selected.filter(item => !samePair(item, row)), included(row, operation)]);
    }
    setSetup(undefined);
    const expected = generation;
    const active = new AbortController();
    const timer = window.setTimeout(() => active.abort(), 8_000);
    void readRow(row, active.signal, expected).finally(() => {
      window.clearTimeout(timer);
      if (!disposed && expected === generation) props.onReady?.();
    });
  }

  function signIn(row: ConnectionRow): string {
    if (row.source.authenticationClass === "none") return "Not required";
    if (row.source.authenticationClass === "static_bearer") return "Saved credential";
    if (["oauth_reauthorization_required", "oauth_recovery_required"].includes(state(row)?.error?.state ?? ""))
      return "Sign-in needs attention";
    const oauth = state(row)?.oauth;
    if (!oauth) return state(row)?.reading ? "Checking…" : "Status unavailable";
    if (oauth.lifecycleState === "ready" && !oauth.disconnectPending &&
        ((oauth.expiresAtEpochMs ?? 0) > now() || oauth.refreshAvailable)) return "Signed in";
    if (["authorizing", "refreshing"].includes(oauth.lifecycleState)) return "Sign-in in progress";
    return "Sign-in needs attention";
  }
  function toolStatus(row: ConnectionRow): string {
    const value = state(row);
    if (value?.loading) return "Loading tools…";
    if (value?.reading) return "Checking…";
    if (value?.error) return {
      permission_required: "Permission needed", client_selection_required: "Setup needed",
      oauth_reauthorization_required: "Sign-in required", oauth_recovery_required: "Check sign-in",
      catalog_caller_unavailable: "Discovery unavailable", outcome_unknown: "Result unknown",
      unavailable: "Unavailable", conflict: "Review connection", busy: "Already loading",
    }[value.error.state];
    const operation = value?.operation;
    if (operation && (!["observed", "rejected"].includes(operation.status) || operation.dispatchStatus === "unknown")) return "Check saved result";
    if (current(operation)) return operation?.acceptedCount === undefined || operation.acceptedCount === null
      ? "Ready" : `${operation.acceptedCount} available`;
    return operation ? "Refresh needed" : "Not loaded";
  }

  return <>
    <fieldset class="function-tool-catalogs" disabled={props.disabled} aria-busy={reading() || loading()}>
      <legend><ProfileFieldLabel label="Connections" help="Reuse your saved MCP connections and sign-ins. Loading tools uses existing access; choosing which tools this profile may use is a separate step." /></legend>
      <Show when={error()}>{message => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
      <div class="function-tool-connection-toolbar">
        <ProfileTextField label="Search connections" search value={search()} onChange={setSearch} placeholder="Search connections…" />
        <div>
          <UiAsyncButton variant="secondary" type="button" disabled={locked() || !selectedRows().length || !props.services?.remoteTools}
            onClick={() => loadRows(selectedRows())}>Load tools</UiAsyncButton>
          <ProfileIconAction icon="reset" label="Refresh connections" busy={reading()} disabled={locked() || !props.services?.remoteTools}
            onClick={() => void refreshConnections()} />
        </div>
      </div>
      <Show when={rows().length > 0}>
        <div class="function-tool-connections-scroll">
          <table class="function-tool-connections" aria-label="MCP connections">
            <thead><tr><th><ProfileCheckbox label="Select all shown connections" hideLabel
              checked={visible().length > 0 && visible().every(row => chosen().includes(row.key))}
              indeterminate={visible().some(row => chosen().includes(row.key)) && visible().some(row => !chosen().includes(row.key))}
              disabled={locked() || !visible().length} onChange={checked => {
                for (const row of visible()) if (chosen().includes(row.key) !== checked) choose(row, checked);
              }} /></th><th>Connection</th><th>Sign-in</th><th>Tools</th><th>Actions</th></tr></thead>
            <tbody><For each={visible()}>{row => <tr data-source-id={row.sourceId} data-connection-id={row.connectionId}>
              <td><ProfileCheckbox label={`Load tools from ${row.label}`} hideLabel checked={chosen().includes(row.key)}
                disabled={locked() || !chosen().includes(row.key) && chosen().length >= 16} onChange={value => choose(row, value)} /></td>
              <td><strong>{row.label}</strong><small>{selectedToolCount(row)} {selectedToolCount(row) === 1 ? "tool" : "tools"} in this profile</small></td>
              <td>{signIn(row)}</td>
              <td><span role={state(row)?.loading ? "status" : undefined}>{toolStatus(row)}</span>
                <Show when={state(row)?.error}>{failure => <small class="function-tool-connection-error">{failure().message}</small>}</Show></td>
              <td><div class="function-tool-connection-actions">
                <UiAsyncButton variant="primary" type="button" aria-label={`Load tools for ${row.label}`}
                  disabled={locked() || !chosen().includes(row.key)} onClick={() => loadRows([row])}>Load</UiAsyncButton>
                <ProfileIconAction icon="sliders" label={`Set up ${row.label}`} disabled={locked()}
                  tooltip={state(row)?.error ? "Review connection setup" : "Set up sign-in and tools"}
                  onClick={event => openSetup(row, event.currentTarget as HTMLElement)} />
                <Show when={current(state(row)?.operation)}><ProfileIconAction icon="reset" label={`Refresh tools for ${row.label}`}
                  disabled={locked() || !chosen().includes(row.key)} onClick={() => void loadRows([row], true)} /></Show>
              </div></td>
            </tr>}</For></tbody>
          </table>
        </div>
        <Show when={visible().length === 0}><p class="system-muted">No connections match your search.</p></Show>
        <Show when={connectionsWithoutTools()}>{labels =>
          <p class="system-muted">Choose individual tools below to use {labels()} in this profile.</p>
        }</Show>
      </Show>
      <Show when={!reading() && !error() && rows().length === 0}>
        <p class="system-muted">No active MCP connections. Add one in Settings → Connections, or browse installed tools below.</p>
      </Show>
      <Show when={after()}><Button variant="secondary" type="button" disabled={locked()} onClick={() => void refreshConnections(true)}>More connections</Button></Show>
    </fieldset>
    <Show when={setup()} keyed>{row => <DialogWindow title={`Set up ${row.connection.displayName}`}
      size={row.source.authenticationClass === "oauth_bearer" ? "medium" : "wide"}
      description="This connection and its sign-in are shared by your profiles. Your profile draft stays open."
      closeLabel="Close connection setup" closeDisabled={setupBusy()} dismissOnOutside={false}
      onClose={() => closeSetup()} onCloseAutoFocus={() => { if (setupTrigger?.isConnected) setupTrigger.focus({ preventScroll: true }); }}
      footer={<div class="br-dialog__actions">
        <Button variant="secondary" type="button" disabled={setupBusy()} onClick={() => closeSetup()}>Back to profile</Button>
        <Button variant="primary" type="button" disabled={setupBusy() || !current(setupCatalog()) || !chosen().includes(row.key) && chosen().length >= 16}
          onClick={() => closeSetup(true)}>Use these tools</Button>
      </div>}>
      <RemoteToolSetup oauthOperations={props.services?.connections} source={row.source} connections={connections()}
        fixedConnectionId={row.connectionId} operations={props.services?.remoteTools} refreshRevision={0} disabled={props.disabled}
        onBusyChange={setSetupBusy} onCatalogChange={value => {
          if (value && !samePair(value, row)) return;
          setSetupCatalog(value);
        }} preferToolsStep />
    </DialogWindow>}</Show>
  </>;
}

function pairKey(sourceId: string, connectionId: string): string { return JSON.stringify([sourceId, connectionId]); }
function samePair(left: { sourceId: string; connectionId: string | null }, right: FunctionToolConnectionLabel): boolean {
  return left.sourceId === right.sourceId && left.connectionId === right.connectionId;
}
function included(row: ConnectionRow, operation: RemoteCatalogOperation): SelectedFunctionCatalog {
  return { sourceId: row.sourceId, connectionId: row.connectionId, label: row.label, operationId: operation.operationId };
}
