import {
  For,
  Show,
  batch,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  untrack,
} from "solid-js";
import type { ConnectionRecord } from "../../../../contracts/connections/connections";
import type {
  RemoteCatalogOperation,
  RemoteSource,
} from "../../../../contracts/connections/remoteTools";
import type { FunctionToolProfileServices } from "./functionToolProfilesController";
import { RemoteToolSetup } from "../../connections/RemoteToolSetup";
import { UiAlert, UiAsyncButton } from "../../../ui/UiPrimitives";
import { ProfileFieldLabel } from "../configuration/ProfileWizard";

export interface FunctionToolConnectionLabel {
  readonly sourceId: string;
  readonly connectionId: string;
  readonly label: string;
}

export interface SelectedFunctionCatalog extends FunctionToolConnectionLabel {
  readonly operationId: string;
}

export function FunctionToolCatalogPicker(props: {
  readonly services: FunctionToolProfileServices | undefined;
  readonly selected: readonly SelectedFunctionCatalog[];
  readonly savedSourceIds?: readonly string[];
  readonly disabled: boolean;
  readonly onChange: (selected: readonly SelectedFunctionCatalog[]) => void;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly onReady?: () => void;
  readonly onConnectionLabelsChange?: (labels: readonly FunctionToolConnectionLabel[]) => void;
}) {
  const [sources, setSources] = createSignal<readonly RemoteSource[]>([]);
  const [connections, setConnections] = createSignal<
    readonly ConnectionRecord[]
  >([]);
  const [after, setAfter] = createSignal<string | null>(null);
  const [sourceId, setSourceId] = createSignal("");
  const [connectionId, setConnectionId] = createSignal("");
  const [operation, setOperation] =
    createSignal<RemoteCatalogOperation | null>();
  const [loading, setLoading] = createSignal(false);
  const [setupOpen, setSetupOpen] = createSignal(false);
  const [setupBusy, setSetupBusy] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [now, setNow] = createSignal(Date.now());
  let read: AbortController | undefined;
  let generation = 0;
  const clock = window.setInterval(() => setNow(Date.now()), 1_000);
  const connectionsFor = (source: RemoteSource) =>
    connections().filter(
      (item) =>
        item.status === "active" &&
        item.connectionTypeId === source.connectionTypeId &&
        (source.connectionId === null ||
          item.connectionId === source.connectionId),
    );
  const selectableSources = createMemo(() =>
    sources().filter(
      (item) =>
        (item.state === "active" || item.state === "declared") &&
        connectionsFor(item).length > 0,
    ),
  );
  createEffect(() => props.onConnectionLabelsChange?.(selectableSources().flatMap((source) =>
    connectionsFor(source).map((connection) => ({ sourceId: source.sourceId, connectionId: connection.connectionId,
      label: source.publicName === connection.displayName ? source.publicName : `${source.publicName} · ${connection.displayName}` })))));
  const source = createMemo(() =>
    selectableSources().find((item) => item.sourceId === sourceId()),
  );
  const candidates = createMemo(() => {
    const current = source();
    return current ? connectionsFor(current) : [];
  });
  const connection = createMemo(() =>
    candidates().find(
      (item) =>
        item.connectionId === (source()?.connectionId ?? connectionId()),
    ),
  );
  const selectedPair = createMemo(() =>
    props.selected.find(
      (item) =>
        item.sourceId === sourceId() &&
        item.connectionId === connection()?.connectionId,
    ),
  );
  const locked = createMemo(() => props.disabled || setupBusy());
  createEffect(() => props.onBusyChange?.(setupBusy() || loading()));
  const available = createMemo(
    () =>
      operation()?.catalogAvailable === true &&
      (operation()?.expiresAtEpochMs ?? 0) > now(),
  );

  createEffect(() => {
    props.services?.remoteTools;
    props.services?.connections;
    generation += 1;
    read?.abort();
    read = undefined;
    setSources([]);
    setConnections([]);
    setAfter(null);
    setSourceId("");
    setSetupOpen(false);
    setConnectionId("");
    setOperation(undefined);
    setLoading(false);
    setError(undefined);
    untrack(() => void refreshSources());
  });
  onCleanup(() => {
    generation += 1;
    read?.abort();
    window.clearInterval(clock);
    props.onBusyChange?.(false);
  });

  async function refreshSources(append = false) {
    const remote = props.services?.remoteTools,
      local = props.services?.connections;
    if (!remote || !local || locked()) return;
    const expected = ++generation;
    read?.abort();
    const active = (read = new AbortController());
    const timer = window.setTimeout(() => active.abort(), 8_000);
    setLoading(true);
    setError(undefined);
    setOperation(undefined);
    try {
      const results = await Promise.allSettled([
        remote.listRemoteSources({
          limit: 50,
          afterSourceId: append ? (after() ?? undefined) : undefined,
          signal: active.signal,
        }),
        local.listConnections({ signal: active.signal }),
      ]);
      if (expected !== generation || active.signal.aborted) return;
      const [sourcePage, connectionPage] = results;
      if (
        sourcePage.status !== "fulfilled" ||
        connectionPage.status !== "fulfilled"
      )
        throw new Error();
      batch(() => {
        setSources((previous) =>
          append
            ? [...previous, ...sourcePage.value.sources]
            : sourcePage.value.sources,
        );
        setAfter(sourcePage.value.nextAfterSourceId);
        setConnections(connectionPage.value.connections);
        if (!source()) {
          setSourceId("");
          setConnectionId("");
          setSetupOpen(false);
        } else if (!connection()) {
          setConnectionId("");
          setSetupOpen(false);
        }
      });
      if (!append && props.selected.length === 0 && props.savedSourceIds?.length) {
        // Restore only locally admitted catalogs for sources already selected in
        // this profile. No discovery, sign-in, grant, or tool selection occurs.
        const savedPairs = selectableSources().filter((item) => props.savedSourceIds!.includes(item.sourceId))
          .flatMap((item) => connectionsFor(item).map((account) => ({ source: item, connection: account })));
        if (savedPairs.length <= 16) {
          const catalogs = await Promise.allSettled(savedPairs.map((pair) => remote.inspectLatestRemoteCatalog({
            sourceId: pair.source.sourceId, connectionId: pair.connection.connectionId, signal: active.signal,
          })));
          if (expected !== generation || active.signal.aborted) return;
          const restored: SelectedFunctionCatalog[] = [];
          catalogs.forEach((result, index) => {
            const pair = savedPairs[index]!;
            if (result.status !== "fulfilled") return;
            const value = result.value.operation;
            if (!value?.catalogAvailable || (value.expiresAtEpochMs ?? 0) <= Date.now() ||
                value.sourceId !== pair.source.sourceId || value.connectionId !== pair.connection.connectionId) return;
            restored.push({ operationId: value.operationId, sourceId: value.sourceId, connectionId: value.connectionId,
              label: pair.source.publicName === pair.connection.displayName ? pair.source.publicName : `${pair.source.publicName} · ${pair.connection.displayName}` });
          });
          if (savedPairs.length === 1) {
            setSourceId(savedPairs[0]!.source.sourceId);
            setConnectionId(savedPairs[0]!.connection.connectionId);
          }
          if (restored.length) props.onChange(restored);
          if (props.savedSourceIds.some((id) => !restored.some((item) => item.sourceId === id)))
            setError("A saved connection needs a current tool list. Choose the connection and load its tools.");
        } else setError("Choose the saved connection accounts to load their tools.");
      }
    } catch {
      if (expected === generation)
        setError(
          "Saved MCP sources could not be read. Manage sources and discovery in Connections.",
        );
    } finally {
      window.clearTimeout(timer);
      if (expected === generation) {
        read = undefined;
        setLoading(false);
        props.onReady?.();
      }
    }
  }

  async function inspectCatalog() {
    const remote = props.services?.remoteTools,
      selectedSource = source(),
      selectedConnection = connection();
    if (
      !remote ||
      !selectedSource ||
      !selectedConnection ||
      locked() ||
      loading()
    )
      return;
    const expected = ++generation;
    const active = (read = new AbortController());
    const timer = window.setTimeout(() => active.abort(), 8_000);
    setLoading(true);
    setError(undefined);
    setOperation(undefined);
    try {
      const result = await remote.inspectLatestRemoteCatalog({
        sourceId: selectedSource.sourceId,
        connectionId: selectedConnection.connectionId,
        signal: active.signal,
      });
      if (expected === generation && !active.signal.aborted) {
        showCatalog(result.operation);
        if (available()) include();
        else setSetupOpen(true);
      }
    } catch {
      if (expected === generation)
        setError(
          "The saved catalog is unavailable. Open Connections to review access and run discovery.",
        );
    } finally {
      window.clearTimeout(timer);
      if (expected === generation) {
        read = undefined;
        setLoading(false);
      }
    }
  }

  function changeSource(value: string) {
    if (locked()) return;
    generation += 1;
    read?.abort();
    read = undefined;
    setLoading(false);
    setSourceId(value);
    setSetupOpen(false);
    setConnectionId("");
    setOperation(undefined);
    setError(undefined);
  }
  function include() {
    const result = operation(),
      current = source(),
      selectedConnection = connection();
    if (
      !available() ||
      !result ||
      !current ||
      !selectedConnection ||
      locked() ||
      (!selectedPair() && props.selected.length >= 16)
    )
      return;
    const included = {
      operationId: result.operationId,
      sourceId: current.sourceId,
      connectionId: selectedConnection.connectionId,
      label: current.publicName === selectedConnection.displayName
        ? current.publicName : `${current.publicName} · ${selectedConnection.displayName}`,
    };
    props.onChange(
      selectedPair()
        ? props.selected.map((item) =>
            item === selectedPair() ? included : item,
          )
        : [...props.selected, included],
    );
    setSetupOpen(false);
    props.onReady?.();
  }

  function showCatalog(value: RemoteCatalogOperation | null | undefined) {
    if (
      value &&
      (value.sourceId !== sourceId() ||
        value.connectionId !== connection()?.connectionId)
    )
      return;
    setOperation(value);
    const included = selectedPair();
    if (
      included &&
      (included.operationId !== value?.operationId ||
        !value?.catalogAvailable ||
        (value.expiresAtEpochMs ?? 0) <= Date.now())
    )
      props.onChange([...props.selected]);
  }

  return (
    <fieldset class="function-tool-catalogs" disabled={props.disabled} aria-busy={loading()}>
      <legend><ProfileFieldLabel label="Connections" help="Load tools from a saved MCP connection. Loading a list does not select tools or grant permission to run them." /></legend>
      <Show when={error()}>{(message) => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
      <div class="function-tool-connection-bar">
        <label>
          <span class="system-visually-hidden">MCP connection</span>
          <select aria-label="MCP connection" value={sourceId()} disabled={loading() || locked()}
            onChange={(event) => changeSource(event.currentTarget.value)}>
            <option value="">Choose a connection…</option>
            <For each={selectableSources()}>{(item) => <option value={item.sourceId}>{item.publicName}</option>}</For>
          </select>
        </label>
        <Show when={source()?.connectionId === null}>
          <label>
            <span class="system-visually-hidden">Connection account</span>
            <select aria-label="Connection account" disabled={loading() || locked()} value={connectionId()}
              onChange={(event) => { setConnectionId(event.currentTarget.value); setSetupOpen(false); setOperation(undefined); }}>
              <option value="">Choose an account…</option>
              <For each={candidates()}>{(item) => <option value={item.connectionId}>{item.displayName}</option>}</For>
            </select>
          </label>
        </Show>
        <UiAsyncButton type="button" class="system-action" disabled={loading() || locked() || !connection()}
          onClick={() => inspectCatalog()}>Load connection tools</UiAsyncButton>
        <button type="button" class="system-action system-action--quiet function-tool-refresh"
          aria-label="Refresh connections" title="Refresh connections" disabled={loading() || locked() || !props.services?.remoteTools}
          onClick={() => void refreshSources()}>↻</button>
        <Show when={after()}><button type="button" class="system-action system-action--quiet"
          disabled={loading() || locked()} onClick={() => void refreshSources(true)}>More connections</button></Show>
      </div>
      <Show when={!loading() && selectableSources().length === 0}>
        <p class="system-muted">No active MCP connections. Add one in Settings → Connections, or browse installed tools below.</p>
      </Show>
      <Show when={setupOpen() && source() && connection()}>
        <div class="function-tool-connection-setup">
          <div class="function-tool-toolbar"><strong>Prepare {connection()!.displayName}</strong>
            <button type="button" class="system-action system-action--quiet" disabled={locked()}
              onClick={() => setSetupOpen(false)}>Close setup</button></div>
          <p class="system-muted">This connection needs a current tool list. Complete setup, then choose “Use these tools”.</p>
          <RemoteToolSetup oauthOperations={props.services?.connections} source={source()!}
            connections={connections()} fixedConnectionId={connection()!.connectionId}
            operations={props.services?.remoteTools} refreshRevision={0} disabled={props.disabled}
            onBusyChange={setSetupBusy} onCatalogChange={showCatalog} onDone={include} preferToolsStep doneLabel="Use these tools" />
        </div>
      </Show>
      <Show when={props.selected.length > 0}>
        <div class="function-tool-loaded" aria-label="Loaded connections">
          <For each={props.selected}>{(item) => <span class="function-tool-loaded-chip">
            {item.label}
            <button type="button" aria-label={`Remove connection ${item.label}`} title={`Remove ${item.label}`}
              disabled={locked()} onClick={() => props.onChange(props.selected.filter((other) => other.operationId !== item.operationId))}>×</button>
          </span>}</For>
        </div>
      </Show>
    </fieldset>
  );
}
