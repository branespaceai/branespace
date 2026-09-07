import { For, Show, createMemo, createSignal, onCleanup } from "solid-js";
import { ConnectionMutationError, type ConnectionOperations, type ConnectionRecord } from "../contracts/connections";
import type { ActivatedPluginConnectionType } from "../contracts/pluginSystem";
import type { JsonValue } from "../contracts/pluginSettings";
import {
  RemoteToolMutationError, type RemoteSource, type RemoteSourceCreate,
  type RemoteSourceMutation, type RemoteToolOperations,
} from "../contracts/remoteTools";
import { SystemAgendaDialog } from "./SystemAgendaDialog";
import { UiAlert } from "./UiPrimitives";

interface RemoteSourceEditorProps {
  readonly source?: RemoteSource;
  readonly templates: readonly RemoteSource[];
  readonly declarations: readonly ActivatedPluginConnectionType[];
  readonly connections: readonly ConnectionRecord[];
  readonly operations: RemoteToolOperations;
  readonly connectionOperations: ConnectionOperations;
  readonly onSaved: (result: RemoteSourceMutation) => void;
  readonly onConnectionsChanged: () => void;
  readonly onClose: () => void;
}

export function RemoteSourceEditor(props: RemoteSourceEditorProps) {
  const editingSource = props.source;
  const [templateId, setTemplateId] = createSignal(props.source?.sourceId ?? "");
  const [publicName, setPublicName] = createSignal(props.source?.publicName ?? "");
  const [mode, setMode] = createSignal<"new" | "existing">(props.source === undefined ? "new" : "existing");
  const [connectionId, setConnectionId] = createSignal(props.source?.connectionId ?? "");
  const [endpoint, setEndpoint] = createSignal("");
  const [secretValues, setSecretValues] = createSignal<Record<string, string>>({});
  const [busy, setBusy] = createSignal(false);
  const [stage, setStage] = createSignal("");
  const [error, setError] = createSignal<string>();
  const [onboardingUnknown, setOnboardingUnknown] = createSignal(false);
  const [pendingSource, setPendingSource] = createSignal<RemoteSourceCreate>();
  let controller: AbortController | undefined;
  let live = true;

  const templates = createMemo(() => {
    const all = props.source === undefined ? props.templates : [props.source, ...props.templates];
    const seen = new Set<string>();
    return all.filter((source) => {
      const signature = JSON.stringify([source.connectionTypeId, source.endpointSettingField, source.authenticationClass]);
      if (source.authenticationClass === "oauth_bearer" || seen.has(signature)) return false;
      seen.add(signature);
      return props.declarations.some((declaration) => declaration.connectionTypeId === source.connectionTypeId);
    });
  });
  const template = createMemo(() => templates().find((item) => item.sourceId === templateId()));
  const declaration = createMemo(() => props.declarations.find((item) => item.connectionTypeId === template()?.connectionTypeId));
  const existing = createMemo(() => props.connections.filter((item) => item.connectionTypeId === template()?.connectionTypeId && item.status === "active"));
  const simpleConnection = createMemo(() => supportsEndpointForm(template(), declaration()));
  const locked = createMemo(() => busy() || pendingSource() !== undefined);

  onCleanup(() => {
    live = false;
    controller?.abort();
    setSecretValues({});
    setEndpoint("");
    setPendingSource(undefined);
  });

  function changeTemplate(value: string) {
    setTemplateId(value);
    setConnectionId("");
    setEndpoint("");
    setSecretValues({});
    setError(undefined);
  }

  async function saveSource(request: RemoteSourceCreate) {
    return editingSource === undefined
      ? props.operations.createRemoteSource(request)
      : props.operations.updateRemoteSource({ ...request, sourceId: editingSource.sourceId, expectedRevision: editingSource.revision! });
  }

  async function submit(retry = false) {
    if (busy()) return;
    const selected = template();
    const type = declaration();
    const pending = pendingSource();
    if (!retry && (selected === undefined || type === undefined || pending !== undefined)) return;
    const name = publicName().trim();
    let selectedConnectionId = connectionId();
    if (!retry) {
      if (name.length < 1 || name.length > 128) { setError("Enter a name of up to 128 characters."); return; }
      if (mode() === "existing" && !existing().some((item) => item.connectionId === selectedConnectionId)) {
        setError("Choose an active saved connection."); return;
      }
      if (mode() === "new") {
        if (onboardingUnknown() || !simpleConnection()) return;
        try {
          const url = new URL(endpoint());
          if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || url.hash || endpoint().length > 2048) throw new Error();
        } catch { setError("Enter an HTTP or HTTPS endpoint without a username, password or fragment."); return; }
        if (type!.secretRequirements.some((requirement) => requirement.required && !secretValues()[requirement.name])) {
          setError("Enter the required credential."); return;
        }
      }
    } else if (pending === undefined) return;

    setBusy(true);
    setError(undefined);
    const active = new AbortController();
    controller = active;
    const timeout = window.setTimeout(() => active.abort(), 60_000);
    let sourceRequest = pending;
    try {
      if (!retry && mode() === "new") {
        setStage("Saving connection…");
        const values = secretValues();
        setSecretValues({});
        try {
          const created = await props.connectionOperations.createConnection({
            connectionTypeId: type!.connectionTypeId, displayName: name,
            settings: { [selected!.endpointSettingField]: endpoint() }, secretValues: values,
            explicitSecretRefs: {}, setDefault: false, signal: active.signal,
          });
          if (!live) return;
          selectedConnectionId = created.connectionId;
          setConnectionId(selectedConnectionId);
          setMode("existing");
          setEndpoint("");
          props.onConnectionsChanged();
        } catch (caught) {
          if (!live) return;
          const uncertain = !(caught instanceof ConnectionMutationError) || caught.outcome === "outcome_unknown";
          setOnboardingUnknown(uncertain);
          setError(uncertain
            ? "The connection result is unknown. Refresh connections, then explicitly choose the saved connection before creating this source."
            : "The connection was not accepted. Review its details before trying again.");
          return;
        }
      }
      if (!live) return;
      sourceRequest ??= { connectionId: selectedConnectionId, publicName: name,
        endpointSettingField: selected!.endpointSettingField, authenticationClass: selected!.authenticationClass as "none" | "static_bearer",
        idempotencyKey: crypto.randomUUID() };
      setStage("Saving MCP source…");
      const result = await saveSource({ ...sourceRequest, signal: active.signal });
      if (!live) return;
      setPendingSource(undefined);
      props.onSaved(result);
    } catch (caught) {
      if (!live) return;
      const failure = caught instanceof RemoteToolMutationError ? caught : new RemoteToolMutationError("outcome_unknown");
      setError(failure.message);
      if (failure.outcome === "outcome_unknown" && sourceRequest !== undefined) setPendingSource(sourceRequest);
    } finally {
      window.clearTimeout(timeout);
      if (controller === active) controller = undefined;
      if (live) { setBusy(false); setStage(""); }
    }
  }

  return (
    <SystemAgendaDialog title={props.source === undefined ? "Add MCP server" : "Edit MCP source"}
      description="Save a connection and source, then choose a gateway and review catalog access."
      closeLabel="Close MCP source editor" closeDisabled={busy()} onClose={props.onClose}>
      <form class="connection-editor remote-source-editor" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
        <label>Name<input type="text" aria-label="MCP source name" maxLength={128} value={publicName()} disabled={locked()}
          onInput={(event) => setPublicName(event.currentTarget.value)} /></label>
        <label>Connection type
          <select class="system-agenda__select" aria-label="MCP connection type" value={templateId()} disabled={locked() || onboardingUnknown()}
            onChange={(event) => changeTemplate(event.currentTarget.value)}>
            <option value="">Choose a connection type</option>
            <For each={templates()}>{(item) => <option value={item.sourceId}>
              {props.declarations.find((type) => type.connectionTypeId === item.connectionTypeId)?.displayName ?? item.publicName}
            </option>}</For>
          </select>
        </label>
        <Show when={template() !== undefined}>
          <fieldset disabled={locked()}><legend>Connection</legend>
            <label><input type="radio" name="mcp-connection-mode" checked={mode() === "new"} disabled={onboardingUnknown()}
              onChange={() => { setMode("new"); setSecretValues({}); }} /> Create a connection</label>
            <label><input type="radio" name="mcp-connection-mode" checked={mode() === "existing"}
              onChange={() => { setMode("existing"); setSecretValues({}); }} /> Use a saved connection</label>
          </fieldset>
          <Show when={mode() === "existing"} fallback={<>
            <Show when={simpleConnection()} fallback={<p>Create this connection in Connections, then choose it here.</p>}>
              <label>Server URL<input type="url" aria-label="MCP server URL" value={endpoint()} maxLength={2048} disabled={locked() || onboardingUnknown()}
                placeholder="https://example.com/mcp" onInput={(event) => setEndpoint(event.currentTarget.value)} /></label>
              <For each={declaration()?.secretRequirements ?? []}>{(requirement) => <label>{requirement.displayName}
                <input type="password" aria-label={requirement.displayName} autocomplete="new-password" value={secretValues()[requirement.name] ?? ""}
                  disabled={locked() || onboardingUnknown()} onInput={(event) => setSecretValues((current) => ({ ...current, [requirement.name]: event.currentTarget.value }))} />
              </label>}</For>
            </Show>
          </>}>
            <label>Saved connection<select class="system-agenda__select" aria-label="Saved MCP connection" value={connectionId()} disabled={locked()}
              onChange={(event) => setConnectionId(event.currentTarget.value)}>
              <option value="">Choose a saved connection</option>
              <For each={existing()}>{(item) => <option value={item.connectionId}>{item.displayName}</option>}</For>
            </select></label>
          </Show>
        </Show>
        <Show when={error()}>{(message) => <UiAlert severity="error">{message()}</UiAlert>}</Show>
        <Show when={stage()}>{(message) => <p role="status">{message()}</p>}</Show>
        <Show when={onboardingUnknown()}>
          <button type="button" class="system-action" disabled={busy()} onClick={() => { setMode("existing"); props.onConnectionsChanged(); }}>Refresh saved connections</button>
        </Show>
        <Show when={pendingSource() !== undefined}>
          <p>The source result is unknown. The retry below reuses this exact request.</p>
          <button type="button" class="system-action" disabled={busy()} onClick={() => void submit(true)}>Retry same source request</button>
        </Show>
        <footer>
          <button type="button" class="system-action system-action--quiet" disabled={busy()} onClick={props.onClose}>Close</button>
          <button type="submit" class="system-action" disabled={locked() || template() === undefined || (mode() === "new" && (onboardingUnknown() || !simpleConnection()))}>
            {busy() ? "Saving…" : "Save MCP source"}
          </button>
        </footer>
      </form>
    </SystemAgendaDialog>
  );
}

function supportsEndpointForm(source: RemoteSource | undefined, declaration: ActivatedPluginConnectionType | undefined): boolean {
  if (source === undefined || declaration === undefined) return false;
  const schema = declaration.settingsSchema;
  if (!jsonObject(schema)) return false;
  const properties = schema.properties;
  if (schema.type !== "object" || !jsonObject(properties)) return false;
  const endpoint = properties[source.endpointSettingField];
  return jsonObject(endpoint) && endpoint.type === "string" &&
    (!Array.isArray(schema.required) || schema.required.every((field) => field === source.endpointSettingField));
}

function jsonObject(value: JsonValue | undefined): value is Record<string, JsonValue> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
