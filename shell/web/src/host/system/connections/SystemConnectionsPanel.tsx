import {
  For,
  Show,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  untrack,
} from "solid-js";
import type {
  ConnectionList,
  ConnectionOperations,
  ConnectionRecord,
} from "../../../contracts/connections/connections";
import type { ActivatedSettingsCatalog } from "../../../contracts/plugins/pluginSystem";
import type {
  RemoteSource,
  RemoteToolOperations,
} from "../../../contracts/connections/remoteTools";
import { ConnectionEditor, authenticationLabel } from "./ConnectionEditor";
import { RemoteToolSetup } from "./RemoteToolSetup";
import { SystemAgendaDialog } from "../../ui/SystemAgendaDialog";
import { UiAlert, UiLoadingIndicator, UiRefreshIcon } from "../../ui/UiPrimitives";

interface SystemConnectionsPanelProps {
  authorityAvailable: boolean;
  operations: ConnectionOperations | undefined;
  remoteTools?: RemoteToolOperations;
  catalog: ActivatedSettingsCatalog | undefined;
  catalogError: string | undefined;
  catalogLoading: boolean;
  refreshRevision: number;
}

export function SystemConnectionsPanel(props: SystemConnectionsPanelProps) {
  const [projection, setProjection] = createSignal<ConnectionList>();
  const [sources, setSources] = createSignal<readonly RemoteSource[]>([]);
  const [loading, setLoading] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [sourceError, setSourceError] = createSignal<string>();
  const [status, setStatus] = createSignal<string>();
  const [query, setQuery] = createSignal("");
  const [showDeleted, setShowDeleted] = createSignal(false);
  const [editor, setEditor] = createSignal<{
    record?: ConnectionRecord;
    source?: RemoteSource;
  }>();
  const [detailsId, setDetailsId] = createSignal<string>();
  const [detailsPage, setDetailsPage] = createSignal<"overview" | "setup">(
    "overview",
  );
  const [sourceId, setSourceId] = createSignal("");
  const [setupBusy, setSetupBusy] = createSignal(false);
  const [transition, setTransition] = createSignal<{
    action: "disable" | "delete";
    record: ConnectionRecord;
  }>();
  const [uncertain, setUncertain] = createSignal(false);
  let generation = 0;
  let read: AbortController | undefined;
  let command: AbortController | undefined;
  const declarations = () => props.catalog?.connectionTypes ?? [];
  const declarationFor = (record: ConnectionRecord) =>
    declarations().find(
      (item) => item.connectionTypeId === record.connectionTypeId,
    );
  const records = () => projection()?.connections ?? [];
  const details = createMemo(() =>
    records().find((item) => item.connectionId === detailsId()),
  );
  const customSources = (record: ConnectionRecord) =>
    sources().filter(
      (item) =>
        item.connectionId === record.connectionId && item.state !== "deleted",
    );
  const setupSources = (record: ConnectionRecord) => {
    const custom = customSources(record);
    return custom.length
      ? custom
      : sources().filter(
          (item) =>
            item.connectionId === null &&
            item.connectionTypeId === record.connectionTypeId,
        );
  };
  const selectedSource = createMemo(() => {
    const record = details();
    if (!record) return;
    const options = setupSources(record);
    return (
      options.find((item) => item.sourceId === sourceId()) ??
      (options.length === 1 ? options[0] : undefined)
    );
  });
  const canManage = () =>
    props.authorityAvailable && props.operations !== undefined;
  const locked = () => !canManage() || busy() || loading() || uncertain();
  const visible = createMemo(() =>
    records().filter(
      (record) =>
        (showDeleted() || record.status !== "deleted") &&
        `${record.displayName} ${declarationFor(record)?.displayName ?? record.connectionTypeId}`
          .toLowerCase()
          .includes(query().trim().toLowerCase()),
    ),
  );
  const isDefault = (record: ConnectionRecord) =>
    projection()?.defaults.some(
      (item) => item.connectionId === record.connectionId,
    ) === true;
  const isMcp = (record: ConnectionRecord) =>
    setupSources(record).length > 0 ||
    declarationFor(record)?.advertisedRoles.includes(
      "agent.tool.remote_source",
    ) === true;

  createEffect(() => {
    props.operations;
    props.remoteTools;
    props.authorityAvailable;
    props.refreshRevision;
    generation += 1;
    read?.abort();
    command?.abort();
    setEditor(undefined);
    setDetailsId(undefined);
    setTransition(undefined);
    setSetupBusy(false);
    setProjection(undefined);
    setSources([]);
    setBusy(false);
    setUncertain(false);
    setError(undefined);
    setStatus(undefined);
    if (canManage()) untrack(() => void refresh());
    else setLoading(false);
  });
  onCleanup(() => {
    generation += 1;
    read?.abort();
    command?.abort();
  });

  async function listSources(
    signal: AbortSignal,
  ): Promise<readonly RemoteSource[]> {
    if (!props.remoteTools) return [];
    const rows: RemoteSource[] = [];
    const visited = new Set<string>();
    let cursor: string | undefined;
    do {
      const page = await props.remoteTools.listRemoteSources({
        limit: 100,
        afterSourceId: cursor,
        signal,
      });
      rows.push(...page.sources);
      cursor = page.nextAfterSourceId ?? undefined;
      if (cursor && (visited.has(cursor) || visited.size >= 100))
        throw new Error("Source inventory pagination unavailable");
      if (cursor) visited.add(cursor);
    } while (cursor);
    return rows;
  }
  async function refresh() {
    const operations = props.operations;
    if (!operations || !props.authorityAvailable) return;
    const expected = generation;
    read?.abort();
    const active = new AbortController();
    read = active;
    const timeout = window.setTimeout(() => active.abort(), 8_000);
    setLoading(true);
    setError(undefined);
    setSourceError(undefined);
    try {
      const [connections, remote] = await Promise.allSettled([
        operations.listConnections({ signal: active.signal }),
        listSources(active.signal),
      ]);
      if (expected !== generation || active.signal.aborted || read !== active)
        return;
      if (connections.status === "fulfilled") {
        setProjection(connections.value);
        setUncertain(false);
      } else {
        setProjection(undefined);
        setError("Connections could not be read. Refresh to try again.");
      }
      if (remote.status === "fulfilled") setSources(remote.value);
      else {
        setSources([]);
        setSourceError(
          "MCP setup details are unavailable. Refresh before editing an MCP connection.",
        );
      }
    } finally {
      window.clearTimeout(timeout);
      if (expected === generation && read === active) {
        if (active.signal.aborted) {
          setProjection(undefined);
          setSources([]);
          setError("Reading Connections timed out. Refresh to try again.");
        }
        read = undefined;
        setLoading(false);
      }
    }
  }
  function inspect(
    record: ConnectionRecord,
    page: "overview" | "setup" = "overview",
  ) {
    setSourceId("");
    setDetailsPage(page);
    setDetailsId(record.connectionId);
  }
  function edit(record: ConnectionRecord) {
    setDetailsId(undefined);
    setError(undefined);
    const custom = customSources(record).filter(
      (item) => item.state === "active",
    );
    setEditor({ record, source: custom.length === 1 ? custom[0] : undefined });
  }
  async function act(
    action: "default" | "disable" | "delete",
    record: ConnectionRecord,
  ) {
    const operations = props.operations;
    if (!operations || locked()) return;
    const expected = generation;
    const active = new AbortController();
    command = active;
    const timeout = window.setTimeout(() => active.abort(), 60_000);
    setBusy(true);
    setError(undefined);
    setStatus(undefined);
    try {
      const target = {
        connectionId: record.connectionId,
        signal: active.signal,
      };
      if (action === "default")
        await operations.setDefaultConnection({
          ...target,
          connectionTypeId: record.connectionTypeId,
        });
      else if (action === "disable") await operations.disableConnection(target);
      else await operations.deleteConnection(target);
      if (expected !== generation) return;
      setTransition(undefined);
      setDetailsId(undefined);
      setStatus(
        action === "default"
          ? "Default connection updated."
          : action === "disable"
            ? "Connection disabled."
            : "Connection deleted.",
      );
      await refresh();
    } catch {
      if (expected !== generation) return;
      setUncertain(true);
      setError(
        "The change could not be confirmed. Close this dialog and refresh Connections to inspect its state before trying again.",
      );
    } finally {
      window.clearTimeout(timeout);
      if (expected === generation) setBusy(false);
    }
  }
  return (
    <section class="connections-manager system-agenda" aria-label="Connections">
      <div class="system-agenda__toolbar">
        <div class="system-agenda__toolbar-primary">
          <div class="system-agenda__summary">
            <span>Connections</span>
            <strong>{visible().length}</strong>
          </div>
          <button
            class="system-action"
            type="button"
            disabled={
              locked() ||
              props.catalogLoading ||
              !!props.catalogError ||
              declarations().length === 0
            }
            onClick={() => {
              setError(undefined);
              setEditor({});
            }}
          >
            Add connection
          </button>
        </div>
        <button
          class="system-agenda__icon-action"
          aria-label="Refresh connections"
          type="button"
          disabled={!canManage() || busy() || loading() || setupBusy()}
          onClick={() => void refresh()}
        >
          <UiRefreshIcon />
        </button>
      </div>
      <p class="system-agenda__help">
        Manage accounts, model providers and MCP servers in one place. Select a
        connection to configure it or set up its tools.
      </p>
      <div class="connections-manager__filters">
        <input
          type="search"
          aria-label="Search connections"
          placeholder="Search connections…"
          value={query()}
          onInput={(event) => setQuery(event.currentTarget.value)}
        />
        <label>
          <input
            type="checkbox"
            checked={showDeleted()}
            onChange={(event) => setShowDeleted(event.currentTarget.checked)}
          />
          Show deleted
        </label>
      </div>
      <Show when={!canManage()}>
        <UiAlert>
          Open Branespace from a trusted launch to manage connections.
        </UiAlert>
      </Show>
      <Show when={props.catalogError}>
        <UiAlert severity="error">
          Connection types could not be read. Refresh Settings.
        </UiAlert>
      </Show>
      <Show when={sourceError()}>
        {(message) => <UiAlert severity="warning">{message()}</UiAlert>}
      </Show>
      <Show when={error() && !transition()}>
        {(message) => <UiAlert severity="error">{message()}</UiAlert>}
      </Show>
      <Show when={status()}>
        {(message) => (
          <p class="system-success" role="status">
            {message()}
          </p>
        )}
      </Show>
      <Show when={loading()}>
        <UiLoadingIndicator label="Reading connections…" variant="linear" />
      </Show>
      <Show when={projection() && !visible().length}>
        <div class="system-agenda__empty">
          <strong>
            {query() ? "No matching connections" : "No connections yet"}
          </strong>
          <span>Add an account, a provider or an MCP server.</span>
        </div>
      </Show>
      <Show when={visible().length > 0}>
        <div
          class="system-inventory__scroll"
          tabIndex={0}
          aria-label="Configured connections"
        >
          <table class="system-inventory__table connection-inventory__table">
            <caption class="system-visually-hidden">Connections</caption>
            <thead>
              <tr>
                <th scope="col">Connection</th>
                <th scope="col">Service</th>
                <th scope="col">Status</th>
                <th scope="col">Default</th>
                <th scope="col" class="connection-inventory__actions-heading">
                  Actions
                </th>
              </tr>
            </thead>
            <tbody>
              <For each={visible()}>
                {(record) => (
                  <tr>
                    <td>
                      <strong class="connection-inventory__name">
                        {record.displayName}
                      </strong>
                      <Show when={isMcp(record)}>
                        <small class="connection-inventory__identity">
                          MCP server
                        </small>
                      </Show>
                    </td>
                    <td>
                      {declarationFor(record)?.displayName ??
                        "Plugin unavailable"}
                    </td>
                    <td>
                      <span
                        class="connection-inventory__state"
                        data-status={record.status}
                      >
                        {record.status === "active" ? "Saved" : record.status}
                      </span>
                    </td>
                    <td>{isDefault(record) ? "Default" : "—"}</td>
                    <td>
                      <div class="connection-inventory__row-actions">
                        <button
                          class="system-action system-action--quiet"
                          type="button"
                          aria-label={`Details for ${record.displayName}`}
                          onClick={() => inspect(record)}
                        >
                          Details
                        </button>
                        <Show
                          when={isMcp(record) && record.status === "active"}
                        >
                          <button
                            class="system-action"
                            type="button"
                            aria-label={`Set up ${record.displayName}`}
                            disabled={locked() || !!sourceError()}
                            onClick={() => inspect(record, "setup")}
                          >
                            Setup
                          </button>
                        </Show>
                        <button
                          class="system-action system-action--quiet"
                          type="button"
                          aria-label={`Edit ${record.displayName}`}
                          disabled={
                            locked() ||
                            record.status !== "active" ||
                            !declarationFor(record) ||
                            (isMcp(record) &&
                              (!!sourceError() ||
                                customSources(record).length > 1))
                          }
                          onClick={() => edit(record)}
                        >
                          Edit
                        </button>
                        <button
                          class="system-action system-action--quiet"
                          type="button"
                          aria-label={`Delete ${record.displayName}`}
                          disabled={locked() || record.status === "deleted"}
                          onClick={() => {
                            setError(undefined);
                            setTransition({ action: "delete", record });
                          }}
                        >
                          Delete
                        </button>
                      </div>
                    </td>
                  </tr>
                )}
              </For>
            </tbody>
          </table>
        </div>
      </Show>
      <Show when={editor() !== undefined && props.operations}>
        <ConnectionEditor
          record={editor()?.record}
          source={editor()?.source}
          declarations={declarations()}
          sources={sources()}
          operations={props.operations!}
          remoteTools={sourceError() ? undefined : props.remoteTools}
          onClose={() => {
            setEditor(undefined);
            void refresh();
          }}
          onSaved={(record, source) => {
            setProjection((previous) =>
              previous
                ? {
                    ...previous,
                    connections: [
                      ...previous.connections.filter(
                        (item) => item.connectionId !== record.connectionId,
                      ),
                      record,
                    ],
                  }
                : undefined,
            );
            if (source)
              setSources((previous) => [
                ...previous.filter((item) => item.sourceId !== source.sourceId),
                source,
              ]);
            setEditor(undefined);
            setStatus("Connection saved.");
            if (source) inspect(record, "setup");
            else void refresh();
          }}
        />
      </Show>
      <Show when={details()} keyed>
        {(record) => (
          <SystemAgendaDialog
            title={record.displayName}
            description="Manage this connection and follow the setup steps to make its tools available."
            closeLabel="Close connection details"
            closeDisabled={setupBusy()}
            onClose={() => setDetailsId(undefined)}
          >
            <Show when={isMcp(record)}>
              <div
                class="connections-manager__tabs"
                role="tablist"
                aria-label="Connection sections"
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={detailsPage() === "overview"}
                  disabled={setupBusy()}
                  onClick={() => setDetailsPage("overview")}
                >
                  Overview
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={detailsPage() === "setup"}
                  disabled={setupBusy()}
                  onClick={() => setDetailsPage("setup")}
                >
                  Sign-in and tools
                </button>
              </div>
            </Show>
            <Show
              when={detailsPage() === "overview"}
              fallback={
                <>
                  <Show when={setupSources(record).length > 1}>
                    <label>
                      MCP tool source
                      <select
                        aria-label="MCP tool source"
                        value={sourceId()}
                        disabled={setupBusy()}
                        onChange={(event) =>
                          setSourceId(event.currentTarget.value)
                        }
                      >
                        <option value="">Choose a tool source</option>
                        <For each={setupSources(record)}>
                          {(item) => (
                            <option value={item.sourceId}>
                              {item.publicName}
                            </option>
                          )}
                        </For>
                      </select>
                    </label>
                  </Show>
                  <Show
                    when={selectedSource()}
                    keyed
                    fallback={
                      <p>
                        {setupSources(record).length
                          ? "Choose the tool source to configure."
                          : "This connection has no MCP setup yet. Edit the connection to save its server configuration."}
                      </p>
                    }
                  >
                    {(source) => (
                      <RemoteToolSetup
                        source={source}
                        connections={[record]}
                        fixedConnectionId={record.connectionId}
                        operations={props.remoteTools}
                        oauthOperations={props.operations}
                        refreshRevision={props.refreshRevision}
                        onBusyChange={setSetupBusy}
                        onDone={() => setDetailsId(undefined)}
                      />
                    )}
                  </Show>
                </>
              }
            >
              <div class="connection-details">
                <dl class="connection-details__summary">
                  <div>
                    <dt>Service</dt>
                    <dd>
                      {declarationFor(record)?.displayName ??
                        record.connectionTypeId}
                    </dd>
                  </div>
                  <div>
                    <dt>Status</dt>
                    <dd>
                      {record.status === "active" ? "Saved" : record.status}
                    </dd>
                  </div>
                  <Show when={selectedSource()}>
                    {(source) => (
                      <>
                        <div>
                          <dt>Server</dt>
                          <dd>
                            {String(
                              record.settings[source().endpointSettingField] ??
                                "",
                            )}
                          </dd>
                        </div>
                        <div>
                          <dt>Authentication</dt>
                          <dd>
                            {authenticationLabel(source().authenticationClass)}
                          </dd>
                        </div>
                      </>
                    )}
                  </Show>
                  <div>
                    <dt>Last updated</dt>
                    <dd>{record.updatedAt}</dd>
                  </div>
                </dl>
                <div class="remote-tools__actions">
                  <button
                    class="system-action"
                    type="button"
                    disabled={
                      locked() ||
                      record.status !== "active" ||
                      !declarationFor(record) ||
                      (isMcp(record) &&
                        (!!sourceError() || customSources(record).length > 1))
                    }
                    onClick={() => edit(record)}
                  >
                    Edit connection
                  </button>
                  <Show when={!isMcp(record)}>
                    <button
                      class="system-action system-action--quiet"
                      type="button"
                      disabled={
                        locked() ||
                        record.status !== "active" ||
                        isDefault(record)
                      }
                      onClick={() => void act("default", record)}
                    >
                      Set default
                    </button>
                  </Show>
                  <button
                    class="system-action system-action--quiet"
                    type="button"
                    disabled={locked() || record.status !== "active"}
                    onClick={() => {
                      setDetailsId(undefined);
                      setTransition({ action: "disable", record });
                    }}
                  >
                    Disable connection
                  </button>
                </div>
                <details class="connection-details__technical">
                  <summary>Technical details</summary>
                  <dl>
                    <div>
                      <dt>Connection ID</dt>
                      <dd>{record.connectionId}</dd>
                    </div>
                    <div>
                      <dt>Owning plugin</dt>
                      <dd>{record.declaringPluginId}</dd>
                    </div>
                    <div>
                      <dt>Non-secret settings</dt>
                      <dd>
                        <pre>{JSON.stringify(record.settings, null, 2)}</pre>
                      </dd>
                    </div>
                  </dl>
                </details>
              </div>
            </Show>
          </SystemAgendaDialog>
        )}
      </Show>
      <Show when={transition()}>
        {(current) => (
          <SystemAgendaDialog
            title={`${current().action === "delete" ? "Delete" : "Disable"} ${current().record.displayName}?`}
            description={
              current().action === "delete"
                ? "This connection will no longer be available. Profiles using it may need another connection. Saved history is preserved."
                : "Disabling prevents new use of this connection. Create another connection to use the service again."
            }
            closeLabel="Close connection confirmation"
            closeDisabled={busy()}
            onClose={() => setTransition(undefined)}
          >
            <Show when={error()}>
              {(message) => <UiAlert severity="error">{message()}</UiAlert>}
            </Show>
            <div class="remote-tools__actions">
              <button
                class="system-action system-action--quiet"
                type="button"
                disabled={busy()}
                onClick={() => setTransition(undefined)}
              >
                Cancel
              </button>
              <button
                class="system-action"
                type="button"
                disabled={locked()}
                onClick={() => void act(current().action, current().record)}
              >
                {busy()
                  ? "Saving…"
                  : current().action === "delete"
                    ? "Delete connection"
                    : "Disable connection"}
              </button>
            </div>
          </SystemAgendaDialog>
        )}
      </Show>
    </section>
  );
}
