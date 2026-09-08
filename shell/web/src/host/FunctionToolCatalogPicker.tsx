import {
  For,
  Show,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  untrack,
} from "solid-js";
import type { ConnectionRecord } from "../contracts/connections";
import type {
  RemoteCatalogOperation,
  RemoteSource,
} from "../contracts/remoteTools";
import type { FunctionToolProfileServices } from "./functionToolProfilesController";
import { RemoteToolSetup } from "./RemoteToolSetup";
import { UiAlert } from "./UiPrimitives";

export interface SelectedFunctionCatalog {
  readonly operationId: string;
  readonly sourceId: string;
  readonly connectionId: string;
  readonly label: string;
}

export function FunctionToolCatalogPicker(props: {
  readonly services: FunctionToolProfileServices | undefined;
  readonly selected: readonly SelectedFunctionCatalog[];
  readonly disabled: boolean;
  readonly onChange: (selected: readonly SelectedFunctionCatalog[]) => void;
  readonly onBusyChange?: (busy: boolean) => void;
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
  const source = createMemo(() =>
    sources().find((item) => item.sourceId === sourceId()),
  );
  const candidates = createMemo(() =>
    connections().filter(
      (item) =>
        item.status === "active" &&
        item.connectionTypeId === source()?.connectionTypeId,
    ),
  );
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
  createEffect(() => props.onBusyChange?.(setupBusy()));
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
      setSources((previous) =>
        append
          ? [...previous, ...sourcePage.value.sources]
          : sourcePage.value.sources,
      );
      setAfter(sourcePage.value.nextAfterSourceId);
      setConnections(connectionPage.value.connections);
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
      if (expected === generation && !active.signal.aborted)
        showCatalog(result.operation);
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
      selectedPair()?.operationId === result.operationId ||
      (!selectedPair() && props.selected.length >= 16)
    )
      return;
    const included = {
      operationId: result.operationId,
      sourceId: current.sourceId,
      connectionId: selectedConnection.connectionId,
      label: `${current.publicName} · ${selectedConnection.displayName}`,
    };
    props.onChange(
      selectedPair()
        ? props.selected.map((item) =>
            item === selectedPair() ? included : item,
          )
        : [...props.selected, included],
    );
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
    <fieldset
      class="function-tool-catalogs"
      disabled={props.disabled}
      aria-busy={loading()}
    >
      <legend>MCP catalogs (optional)</legend>
      <p class="system-muted">
        Inspect a saved catalog or review access and discover it here. Include
        the catalog, then select its current tool definitions below.
      </p>
      <Show when={error()}>
        {(message) => <UiAlert severity="warning">{message()}</UiAlert>}
      </Show>
      <div class="profile-editor-fields">
        <label>
          <span>MCP source</span>
          <select
            aria-label="MCP catalog source"
            value={sourceId()}
            disabled={loading() || locked()}
            onChange={(event) => changeSource(event.currentTarget.value)}
          >
            <option value="">Choose a source</option>
            <For
              each={sources().filter(
                (item) => item.state === "active" || item.state === "declared",
              )}
            >
              {(item) => (
                <option value={item.sourceId}>{item.publicName}</option>
              )}
            </For>
          </select>
        </label>
        <Show when={source()}>
          <label>
            <span>Connection</span>
            <select
              aria-label="MCP catalog connection"
              disabled={
                loading() || locked() || source()?.connectionId !== null
              }
              value={source()?.connectionId ?? connectionId()}
              onChange={(event) => {
                setConnectionId(event.currentTarget.value);
                setSetupOpen(false);
                setOperation(undefined);
              }}
            >
              <option value="">Choose a connection</option>
              <For each={candidates()}>
                {(item) => (
                  <option value={item.connectionId}>{item.displayName}</option>
                )}
              </For>
            </select>
          </label>
        </Show>
      </div>
      <div class="profile-subdialog__actions">
        <button
          type="button"
          class="system-action system-action--quiet"
          disabled={loading() || locked() || !props.services?.remoteTools}
          onClick={() => void refreshSources()}
        >
          Refresh sources
        </button>
        <Show when={after()}>
          <button
            type="button"
            class="system-action system-action--quiet"
            disabled={loading() || locked()}
            onClick={() => void refreshSources(true)}
          >
            More sources
          </button>
        </Show>
        <button
          type="button"
          class="system-action"
          disabled={loading() || locked() || !connection()}
          onClick={() => void inspectCatalog()}
        >
          Inspect saved catalog
        </button>
        <button
          type="button"
          class="system-action"
          disabled={
            loading() ||
            locked() ||
            !connection() ||
            !props.services?.remoteTools
          }
          onClick={() => setSetupOpen((previous) => !previous)}
        >
          {setupOpen() ? "Close catalog setup" : "Review or renew catalog"}
        </button>
        <button
          type="button"
          class="system-action"
          disabled={
            loading() ||
            locked() ||
            !available() ||
            selectedPair()?.operationId === operation()?.operationId ||
            (!selectedPair() && props.selected.length >= 16)
          }
          onClick={include}
        >
          {selectedPair() ? "Update included catalog" : "Include catalog"}
        </button>
      </div>
      <Show when={operation() !== undefined && !available()}>
        <p class="system-callout">
          No current catalog is available. Review or renew this catalog, then
          include it and review the current tool definitions before saving.
        </p>
      </Show>
      <Show when={setupOpen() && source() && connection()}>
        <RemoteToolSetup
          source={source()!}
          connections={connections()}
          fixedConnectionId={connection()!.connectionId}
          operations={props.services?.remoteTools}
          refreshRevision={0}
          disabled={props.disabled}
          onBusyChange={setSetupBusy}
          onCatalogChange={showCatalog}
        />
      </Show>
      <For each={props.selected}>
        {(item) => (
          <div class="function-tool-selected-catalog">
            <span>{item.label}</span>
            <button
              type="button"
              class="system-action system-action--quiet"
              aria-label={`Remove catalog ${item.label}`}
              disabled={locked()}
              onClick={() =>
                props.onChange(
                  props.selected.filter(
                    (other) => other.operationId !== item.operationId,
                  ),
                )
              }
            >
              Remove
            </button>
          </div>
        )}
      </For>
    </fieldset>
  );
}
