import { Button, Tabs, TextField } from "@brane-uikit";
import {
  For,
  batch,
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
import { RemoteToolSetup, type ConnectionProfileDestination } from "./RemoteToolSetup";
import type { FunctionToolProfileOperations } from "../../../contracts/functionTools/functionTools";
import { SystemAgendaDialog } from "../../ui/SystemAgendaDialog";
import { UiAlert, UiAsyncButton, UiKeyValueTable } from "../../ui/UiPrimitives";

import { ConnectionCheckbox, ConnectionDisclosure, ConnectionIconAction, ConnectionSelect, ConnectionStatus } from "./ConnectionControls";

export interface ConnectionToolsSetupRequest {
  readonly id: number;
  readonly sourceId: string;
  readonly connectionId: string;
}
export interface ConnectionReviewRequest {
  readonly id: number;
  readonly connectionId: string;
  readonly connectionTypeId: string;
}

interface SystemConnectionsPanelProps {
  authorityAvailable: boolean;
  operations: ConnectionOperations | undefined;
  remoteTools?: RemoteToolOperations;
  catalog: ActivatedSettingsCatalog | undefined;
  catalogError: string | undefined;
  catalogLoading: boolean;
  refreshRevision: number;
  setupRequest?: ConnectionToolsSetupRequest;
  reviewRequest?: ConnectionReviewRequest;
  onReviewClose?: () => void;
  profileOperations?: FunctionToolProfileOperations;
  onOpenProfiles?: (destination?: ConnectionProfileDestination) => void;
  onOpenPlugins?: () => void;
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
  const [detailsRefreshRevision, setDetailsRefreshRevision] = createSignal(0);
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
  let setupRequestId: number | undefined;
  let openingSetup: ConnectionToolsSetupRequest | undefined;
  let reviewRequestId: number | undefined;
  let editorReview: ConnectionReviewRequest | undefined;
  let signInRequest: { connectionId: string; sourceId: string } | undefined;
  let read: AbortController | undefined;
  let command: AbortController | undefined;
  const editorRemoteTools = () => sourceError() ? undefined : props.remoteTools;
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
    return sourceId() ? options.find((item) => item.sourceId === sourceId())
      : options.length === 1 ? options[0] : undefined;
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
    generation += 1;
    signInRequest = undefined;
    read?.abort();
    command?.abort();
    setEditor(undefined);
    editorReview = undefined;
    setDetailsId(undefined);
    setTransition(undefined);
    setSetupBusy(false);
    setProjection(undefined);
    setSources([]);
    setBusy(false);
    setUncertain(false);
    setError(undefined);
    setStatus(undefined);
    setLoading(false);
  });
  // Inventory polling must not replace a review or abort a submitted command.
  // Authority changes still invalidate the whole workflow above. Core validates
  // current declarations/revisions again when a user explicitly submits.
  createEffect(() => {
    if (!canManage()) return;
    if (props.reviewRequest) return;
    if (editor() || detailsId() || transition() || busy() || setupBusy()) {
      read?.abort();
      read = undefined;
      setLoading(false);
      return;
    }
    props.remoteTools;
    props.refreshRevision;
    untrack(() => void refresh());
  });
  createEffect(() => {
    const navigation = props.setupRequest;
    if (!navigation || navigation.id === setupRequestId || !canManage()) return;
    untrack(() => {
      setupRequestId = navigation.id;
      if (busy() || setupBusy() || uncertain() || editor() || transition()) {
        setError("Close the current connection review before opening the requested setup.");
        return;
      }
      setDetailsId(undefined);
      void refresh(navigation);
    });
  });
  createEffect(() => {
    const navigation = props.reviewRequest;
    if (!navigation || navigation.id === reviewRequestId || !canManage() || props.catalogLoading) return;
    untrack(() => {
      reviewRequestId = navigation.id;
      if (busy() || setupBusy() || uncertain() || editor() || transition()) {
        setError("Close the current connection review before opening the requested setup.");
        return;
      }
      setDetailsId(undefined);
      void refresh(undefined, navigation);
    });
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
  async function refresh(navigation?: ConnectionToolsSetupRequest, reviewNavigation?: ConnectionReviewRequest) {
    const operations = props.operations;
    if (!operations || !props.authorityAvailable) return;
    // Reselecting the Connections tab can also schedule an inventory poll.
    // Let the read that opens the requested account finish first.
    if (!navigation && !reviewNavigation && openingSetup && openingSetup === props.setupRequest) return;
    const expected = generation;
    read?.abort();
    const active = new AbortController();
    read = active;
    if (navigation) openingSetup = navigation;
    const timeout = window.setTimeout(() => active.abort(), 8_000);
    setLoading(true);
    setError(undefined);
    setSourceError(undefined);
    try {
      const [connections, remote] = await Promise.allSettled([
        operations.listConnections({ signal: active.signal }),
        listSources(active.signal),
      ]);
      if (expected !== generation || active.signal.aborted || read !== active ||
          (navigation && props.setupRequest !== navigation) ||
          (reviewNavigation && props.reviewRequest !== reviewNavigation)) return;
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
      if (reviewNavigation) {
        const record = connections.status === "fulfilled" ? connections.value.connections.find(item =>
          item.connectionId === reviewNavigation.connectionId && item.connectionTypeId === reviewNavigation.connectionTypeId && item.status === "active") : undefined;
        if (!record || props.catalogError || !declarationFor(record) ||
            (isMcp(record) && (remote.status !== "fulfilled" || customSources(record).length > 1))) {
          setError("This connection could not be opened for review. Return to setup to check its current state.");
          return;
        }
        read = undefined;
        batch(() => {
          setLoading(false);
          editorReview = reviewNavigation;
          edit(record);
        });
        return;
      }
      if (navigation) {
        const record = connections.status === "fulfilled" ? connections.value.connections.find(item => item.connectionId === navigation.connectionId && item.status === "active") : undefined;
        const source = record && remote.status === "fulfilled" ? setupSources(record).find(item => item.sourceId === navigation.sourceId &&
          (item.state === "active" || item.state === "declared") && item.connectionTypeId === record.connectionTypeId &&
          (item.connectionId === null || item.connectionId === record.connectionId)) : undefined;
        if (!record || !source) {
          setError("The requested connection setup is unavailable. Review the current connections and tool sources.");
          return;
        }
        read = undefined;
        batch(() => {
          setLoading(false);
          setSourceId(source.sourceId);
          setDetailsRefreshRevision(props.refreshRevision);
          setDetailsPage("setup");
          setDetailsId(record.connectionId);
        });
      }
    } finally {
      if (navigation && openingSetup === navigation) openingSetup = undefined;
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
    openSignIn = false,
  ) {
    const options = setupSources(record);
    signInRequest = openSignIn && options.length === 1 && options[0].authenticationClass === "oauth_bearer"
      ? { connectionId: record.connectionId, sourceId: options[0].sourceId } : undefined;
    setSourceId("");
    setDetailsRefreshRevision(props.refreshRevision);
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
  function closeEditor() {
    const navigation = editorReview;
    editorReview = undefined;
    setEditor(undefined);
    if (navigation && props.reviewRequest === navigation) props.onReviewClose?.();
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
          <Button variant="primary"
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
          </Button>
        </div>
        <div class="connections-manager__filters">
          <TextField class="br-field connections-manager__search" value={query()} onChange={setQuery}>
            <TextField.Input class="br-input" type="search" aria-label="Search connections" placeholder="Search connections…" />
          </TextField>
          <ConnectionCheckbox label="Show deleted" checked={showDeleted()} onChange={setShowDeleted} />
          <ConnectionIconAction label="About connections" icon="info"
            tooltip="Manage saved accounts, model providers and MCP servers. Edit a connection to change its settings, or open its details to choose a default and configure sign-in and tools." />
          <ConnectionIconAction label="Refresh connections" tooltip="Reload saved connections and available tool sources" icon="reset"
            busy={loading()} disabled={!canManage() || busy() || loading() || setupBusy()} onClick={() => void refresh(undefined, props.reviewRequest)} />
        </div>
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
      <Show when={!transition() ? error() : undefined}>
        {(message) => <UiAlert severity="error">{message()}</UiAlert>}
      </Show>
      <Show when={props.reviewRequest && !editor()}>
        <Button variant="secondary" onClick={() => props.onReviewClose?.()}>Back to setup</Button>
      </Show>
      <Show when={status()}>
        {(message) => (
          <p class="system-success" role="status">
            {message()}
          </p>
        )}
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
                      <ConnectionStatus status={record.status} />
                    </td>
                    <td>{isDefault(record) ? "Default" : "—"}</td>
                    <td>
                      <div class="connection-inventory__row-actions">
                        <ConnectionIconAction label={`Details for ${record.displayName}`} tooltip="Connection details" icon="info" onClick={() => inspect(record)} />
                        <Show when={isMcp(record) && record.status === "active"}>
                          <ConnectionIconAction label={`Set up ${record.displayName}`} tooltip="Set up sign-in and tools" icon="sliders"
                            disabled={locked() || !!sourceError()} onClick={() => inspect(record, "setup", true)} />
                        </Show>
                        <ConnectionIconAction label={`Edit ${record.displayName}`} tooltip="Edit connection" icon="edit" primary
                          disabled={locked() || record.status !== "active" || !declarationFor(record) ||
                            (isMcp(record) && (!!sourceError() || customSources(record).length > 1))}
                          onClick={() => edit(record)} />
                        <ConnectionIconAction label={`Delete ${record.displayName}`} tooltip="Delete connection" icon="trash" danger
                          disabled={locked() || record.status === "deleted"}
                          onClick={() => { setError(undefined); setTransition({ action: "delete", record }); }} />
                      </div>
                    </td>
                  </tr>
                )}
              </For>
            </tbody>
          </table>
        </div>
      </Show>
      <Show when={projection()}>
        <p class="connections-manager__count">Connections: <strong>{visible().length}</strong></p>
      </Show>
      <Show when={editor() !== undefined && props.operations}>
        <ConnectionEditor
          record={editor()?.record}
          updateReview={editorReview !== undefined}
          source={editor()?.source}
          declarations={declarations()}
          sources={sources()}
          operations={props.operations!}
          remoteTools={editorRemoteTools()}
          onClose={closeEditor}
          onSaved={(record, source) => batch(() => {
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
            const returning = editorReview !== undefined;
            const created = !editor()?.record;
            closeEditor();
            setStatus("Connection saved.");
            if (source && !returning) inspect(record, "setup", created);
          })}
        />
      </Show>
      <Show when={details()} keyed>
        {(record) => (
          <SystemAgendaDialog
            title={record.displayName}
            size={selectedSource()?.authenticationClass === "oauth_bearer" ? "medium" : undefined}
            description=""
            titleInfo="Review saved connection settings, choose a default, or configure sign-in and tool access for an MCP server."
            closeLabel="Close connection details"
            closeDisabled={setupBusy()}
            onClose={() => setDetailsId(undefined)}
          >
            <Tabs class="br-tabs connection-details-tabs" value={detailsPage()}
              onChange={value => { if (!setupBusy()) setDetailsPage(value as "overview" | "setup"); }}>
              <Show when={isMcp(record)}>
                <Tabs.List class="br-tab-list" aria-label="Connection sections">
                  <Tabs.Trigger class="br-tab" value="overview" disabled={setupBusy()}>Overview</Tabs.Trigger>
                  <Tabs.Trigger class="br-tab" value="setup" disabled={setupBusy()}>Sign-in and tools</Tabs.Trigger>
                  <Tabs.Indicator class="br-tab-indicator" />
                </Tabs.List>
              </Show>
              <Tabs.Content class="connection-details-panel" value="setup">
                  <Show when={setupSources(record).length > 1}>
                    <ConnectionSelect label="MCP tool source" value={sourceId()} disabled={setupBusy()}
                      placeholder="Choose a tool source" onChange={setSourceId}
                      options={setupSources(record).map(item => ({ value: item.sourceId, label: item.publicName }))} />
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
                        preferToolsStep
                        operations={props.remoteTools}
                        oauthOperations={props.operations}
                        takeSignInRequest={() => {
                          const requested = signInRequest;
                          signInRequest = undefined;
                          return requested?.connectionId === record.connectionId && requested.sourceId === source.sourceId;
                        }}
                        refreshRevision={detailsRefreshRevision()}
                        onBusyChange={setSetupBusy}
                        onDone={() => setDetailsId(undefined)}
                        profileOperations={props.profileOperations}
                        onOpenProfiles={props.onOpenProfiles === undefined ? undefined : destination => {
                          setDetailsId(undefined);
                          props.onOpenProfiles?.(destination);
                        }}
                        onOpenPlugins={props.onOpenPlugins === undefined ? undefined : () => {
                          setDetailsId(undefined);
                          props.onOpenPlugins?.();
                        }}
                      />
                    )}
                  </Show>
              </Tabs.Content>
              <Tabs.Content class="connection-details-panel" value="overview"
                role={isMcp(record) ? "tabpanel" : "region"} aria-label={isMcp(record) ? undefined : "Connection details"}>
              <div class="connection-details">
                <UiKeyValueTable label="Connection details" compact>
                  <tr><th scope="row">Service</th><td>{declarationFor(record)?.displayName ?? record.connectionTypeId}</td></tr>
                  <tr><th scope="row">Status</th><td><ConnectionStatus status={record.status} /></td></tr>
                  <tr><th scope="row">Default connection</th><td>{isDefault(record) ? "Yes" : "No"}</td></tr>
                  <Show when={selectedSource()}>{source => <>
                    <tr><th scope="row">Server</th><td>{String(record.settings[source().endpointSettingField] ?? "")}</td></tr>
                    <tr><th scope="row">Authentication</th><td>{authenticationLabel(source().authenticationClass)}</td></tr>
                  </>}</Show>
                  <tr><th scope="row">Last updated</th><td><time dateTime={record.updatedAt}>{new Date(record.updatedAt).toLocaleString()}</time></td></tr>
                </UiKeyValueTable>
                <div class="remote-tools__actions">
                  <Button variant="primary"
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
                  </Button>
                  <Show when={!isMcp(record)}>
                    <Button variant="quiet"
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
                    </Button>
                  </Show>
                  <Button variant="quiet"
                    class="system-action system-action--quiet"
                    type="button"
                    disabled={locked() || record.status !== "active"}
                    onClick={() => {
                      setDetailsId(undefined);
                      setTransition({ action: "disable", record });
                    }}
                  >
                    Disable connection
                  </Button>
                </div>
                <ConnectionDisclosure title="Technical details">
                  <UiKeyValueTable label="Connection technical details" compact>
                    <tr><th scope="row">Connection ID</th><td><code>{record.connectionId}</code></td></tr>
                    <tr><th scope="row">Owning plugin</th><td><code>{record.declaringPluginId}</code></td></tr>
                    <tr><th scope="row">Non-secret settings</th><td><pre class="remote-tools__review-text">{JSON.stringify(record.settings, null, 2)}</pre></td></tr>
                  </UiKeyValueTable>
                </ConnectionDisclosure>
              </div>
              </Tabs.Content>
            </Tabs>
          </SystemAgendaDialog>
        )}
      </Show>
      <Show when={transition()}>
        {(current) => (
          <SystemAgendaDialog
            size="small"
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
              <Button variant="quiet"
                class="system-action system-action--quiet"
                type="button"
                disabled={busy()}
                onClick={() => setTransition(undefined)}
              >
                Cancel
              </Button>
              <UiAsyncButton variant="quiet"
                class="system-action connection-action--danger"
                type="button"
                disabled={locked()}
                onClick={() => act(current().action, current().record)}
              >
                {current().action === "delete"
                    ? "Delete connection"
                    : "Disable connection"}
              </UiAsyncButton>
            </div>
          </SystemAgendaDialog>
        )}
      </Show>
    </section>
  );
}
