import {
  For,
  Show,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
} from "solid-js";

import type {
  ConnectionList,
  ConnectionOperations,
  ConnectionRecord,
} from "../contracts/connections";
import type {
  ActivatedPluginConnectionType,
  ActivatedSettingsCatalog,
} from "../contracts/pluginSystem";
import type { JsonValue } from "../contracts/pluginSettings";
import type { RemoteToolOperations } from "../contracts/remoteTools";
import { SystemAgendaDialog } from "./SystemAgendaDialog";
import { SystemRemoteToolsPanel } from "./SystemRemoteToolsPanel";
import { UiLoadingIndicator, UiTooltip } from "./UiPrimitives";

const QUERY_DEADLINE_MS = 8_000;
const SETTINGS_DRAFT_MAX_BYTES = 65_536;

interface SystemConnectionsPanelProps {
  authorityAvailable: boolean;
  operations: ConnectionOperations | undefined;
  remoteTools?: RemoteToolOperations;
  catalog: ActivatedSettingsCatalog | undefined;
  catalogError: string | undefined;
  catalogLoading: boolean;
  refreshRevision: number;
}

interface ConnectionEditorState {
  readonly mode: "create" | "edit";
  readonly connectionTypeId: string;
  readonly connectionId: string | undefined;
}

export function SystemConnectionsPanel(props: SystemConnectionsPanelProps) {
  const [projection, setProjection] = createSignal<ConnectionList>();
  const [loading, setLoading] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [status, setStatus] = createSignal<string>();
  const [editor, setEditor] = createSignal<ConnectionEditorState>();
  const [displayName, setDisplayName] = createSignal("");
  const [settingsDraft, setSettingsDraft] = createSignal("{}");
  const [secretValues, setSecretValues] = createSignal<Record<string, string>>({});
  const [secretRefs, setSecretRefs] = createSignal<Record<string, string>>({});
  const [setAsDefault, setSetAsDefault] = createSignal(false);
  const [deleteConfirmation, setDeleteConfirmation] = createSignal<string>();
  const [createTypeId, setCreateTypeId] = createSignal("");
  const [detailsConnectionId, setDetailsConnectionId] = createSignal<string>();
  let requestSequence = 0;
  let requestController: AbortController | undefined;

  const declarations = createMemo(() => props.catalog?.connectionTypes ?? []);
  const declarationsByType = createMemo(
    () =>
      new Map(
        declarations().map((declaration) => [
          declaration.connectionTypeId,
          declaration,
        ]),
      ),
  );
  const visibleRecords = createMemo(() =>
    (projection()?.connections ?? []).filter((record) =>
      declarationsByType().has(record.connectionTypeId),
    ),
  );
  const createDeclaration = createMemo(() =>
    declarationsByType().get(createTypeId()),
  );
  const detailsRecord = createMemo(() => {
    const connectionId = detailsConnectionId();
    return connectionId === undefined
      ? undefined
      : visibleRecords().find((record) => record.connectionId === connectionId);
  });
  const catalogUnavailable = createMemo(
    () =>
      props.catalogLoading ||
      loading() ||
      props.catalogError !== undefined,
  );
  const selectedDeclaration = createMemo(() => {
    const current = editor();
    return current === undefined
      ? undefined
      : declarations().find(
          (item) => item.connectionTypeId === current.connectionTypeId,
        );
  });

  createEffect(() => {
    // Re-read after Core configuration changes and whenever command authority
    // is replaced. The query is never retried after an uncertain mutation.
    props.refreshRevision;
    const operations = props.operations;
    if (operations === undefined) {
      requestSequence += 1;
      requestController?.abort();
      requestController = undefined;
      setProjection(undefined);
      setLoading(false);
      clearEditor();
      return;
    }
    void refresh(operations);
  });

  createEffect(() => {
    const connectionId = detailsConnectionId();
    if (
      connectionId !== undefined &&
      !visibleRecords().some((record) => record.connectionId === connectionId)
    ) {
      setDetailsConnectionId(undefined);
    }
  });

  createEffect(() => {
    const current = editor();
    if (
      current !== undefined &&
      !declarations().some(
        (item) => item.connectionTypeId === current.connectionTypeId,
      )
    ) {
      clearEditor();
    }
  });

  createEffect(() => {
    const available = declarations();
    if (available.length === 0) {
      setCreateTypeId("");
      return;
    }
    if (!available.some((item) => item.connectionTypeId === createTypeId())) {
      setCreateTypeId(available[0]?.connectionTypeId ?? "");
    }
  });

  onCleanup(() => {
    requestSequence += 1;
    requestController?.abort();
    clearTransientSecrets();
  });

  async function refresh(operations = props.operations) {
    if (operations === undefined) return;
    const sequence = requestSequence + 1;
    requestSequence = sequence;
    requestController?.abort();
    const controller = new AbortController();
    requestController = controller;
    const timeout = window.setTimeout(() => controller.abort(), QUERY_DEADLINE_MS);
    setLoading(true);
    setError(undefined);
    try {
      const next = await operations.listConnections({ signal: controller.signal });
      if (sequence === requestSequence) setProjection(next);
    } catch (caught) {
      if (sequence === requestSequence) {
        setProjection(undefined);
        setError(connectionErrorMessage(caught));
      }
    } finally {
      window.clearTimeout(timeout);
      if (requestController === controller) requestController = undefined;
      if (sequence === requestSequence) setLoading(false);
    }
  }

  function beginCreate(declaration: ActivatedPluginConnectionType) {
    setDetailsConnectionId(undefined);
    setEditor({
      mode: "create",
      connectionTypeId: declaration.connectionTypeId,
      connectionId: undefined,
    });
    setDisplayName(declaration.displayName);
    setSettingsDraft(formatJson(defaultSettings(declaration.settingsSchema)));
    setSecretRefs({});
    clearTransientSecrets();
    setSetAsDefault(declaration.defaultRecommended);
    setDeleteConfirmation(undefined);
    setError(undefined);
    setStatus(undefined);
  }

  function beginEdit(
    declaration: ActivatedPluginConnectionType,
    record: ConnectionRecord,
  ) {
    setDetailsConnectionId(undefined);
    setEditor({
      mode: "edit",
      connectionTypeId: declaration.connectionTypeId,
      connectionId: record.connectionId,
    });
    setDisplayName(record.displayName);
    setSettingsDraft(formatJson(record.settings));
    setSecretRefs({ ...record.secretRefs });
    clearTransientSecrets();
    setSetAsDefault(false);
    setDeleteConfirmation(undefined);
    setError(undefined);
    setStatus(undefined);
  }

  function clearTransientSecrets() {
    setSecretValues({});
  }

  function clearEditor() {
    setEditor(undefined);
    setDisplayName("");
    setSettingsDraft("{}");
    setSecretRefs({});
    setSetAsDefault(false);
    clearTransientSecrets();
  }

  async function saveConnection(event: SubmitEvent) {
    event.preventDefault();
    const operations = props.operations;
    const current = editor();
    const declaration = selectedDeclaration();
    if (
      operations === undefined ||
      current === undefined ||
      declaration === undefined ||
      busy()
    ) {
      return;
    }
    let settings: Readonly<Record<string, JsonValue>>;
    let refs: Readonly<Record<string, string>>;
    let values: Readonly<Record<string, string>>;
    try {
      settings = parseSettings(settingsDraft());
      refs = validatedSecretInputs(declaration, secretRefs(), false);
      values =
        current.mode === "create"
          ? validatedSecretInputs(declaration, secretValues(), true)
          : {};
      validateRequirements(declaration, refs, values);
      if (!displayName() || displayName() !== displayName().trim()) {
        throw new Error("Display name must not be empty or padded.");
      }
    } catch (caught) {
      setError(connectionErrorMessage(caught));
      return;
    }

    setBusy(true);
    setError(undefined);
    setStatus(undefined);
    // Raw values leave component state before transport starts. JavaScript
    // strings cannot be wiped, but neither the editor nor durable UI state
    // retains them after this point.
    clearTransientSecrets();
    try {
      if (current.mode === "create") {
        await operations.createConnection({
          connectionTypeId: current.connectionTypeId,
          displayName: displayName(),
          settings,
          secretValues: values,
          explicitSecretRefs: refs,
          setDefault: setAsDefault(),
        });
        setStatus("Connection created from the activated declaration.");
      } else {
        const connectionId = current.connectionId;
        if (connectionId === undefined) throw new Error("Connection identity is unavailable.");
        await operations.updateConnection({
          connectionId,
          displayName: displayName(),
          settings,
          secretRefs: refs,
        });
        setStatus("Connection settings and secret references updated.");
      }
      clearEditor();
      await refresh(operations);
    } catch (caught) {
      setError(connectionErrorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  async function runRecordAction(
    action: "default" | "disable" | "delete",
    record: ConnectionRecord,
  ) {
    const operations = props.operations;
    if (operations === undefined || busy()) return;
    if (action === "delete" && deleteConfirmation() !== record.connectionId) {
      setDeleteConfirmation(record.connectionId);
      setError(undefined);
      setStatus("Select Delete permanently again to confirm this connection deletion.");
      return;
    }
    setBusy(true);
    setError(undefined);
    setStatus(undefined);
    try {
      if (action === "default") {
        await operations.setDefaultConnection({
          connectionTypeId: record.connectionTypeId,
          connectionId: record.connectionId,
        });
        setStatus("Global default connection updated.");
      } else if (action === "disable") {
        await operations.disableConnection({ connectionId: record.connectionId });
        setStatus("Connection disabled.");
      } else {
        await operations.deleteConnection({ connectionId: record.connectionId });
        setStatus("Connection deleted.");
      }
      setDeleteConfirmation(undefined);
      if (action === "delete") setDetailsConnectionId(undefined);
      if (editor()?.connectionId === record.connectionId) clearEditor();
      await refresh(operations);
    } catch (caught) {
      setError(connectionErrorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
    <SystemRemoteToolsPanel operations={props.remoteTools} connectionOperations={props.operations}
      connections={projection()?.connections ?? []} declarations={declarations()} refreshRevision={props.refreshRevision}
      onConnectionsChanged={() => void refresh()} />
    <section
      class="connections-manager system-agenda"
      aria-label="Plugin connections"
    >
      <div class="system-agenda__toolbar">
        <div class="system-agenda__toolbar-primary">
          <div
            class="system-agenda__summary"
            aria-label={`${visibleRecords().length} configured connections`}
          >
            <span>Connections</span>
            <strong>{visibleRecords().length}</strong>
          </div>
          <select
            class="system-agenda__select"
            aria-label="Connection type to add"
            value={createTypeId()}
            disabled={
              declarations().length === 0 || busy() || catalogUnavailable()
            }
            onChange={(event) => setCreateTypeId(event.currentTarget.value)}
          >
            <For each={declarations()}>
              {(declaration) => (
                <option value={declaration.connectionTypeId}>
                  {declaration.displayName}
                </option>
              )}
            </For>
          </select>
          <button
            class="system-action"
            type="button"
            disabled={
              !props.authorityAvailable ||
              createDeclaration() === undefined ||
              catalogUnavailable() ||
              busy()
            }
            onClick={() => {
              const declaration = createDeclaration();
              if (declaration !== undefined) beginCreate(declaration);
            }}
          >
            Add connection
          </button>
        </div>
        <div class="system-agenda__toolbar-actions">
          <UiTooltip label="Reload connection types and saved connections from Core">
            {(descriptionId) => (
              <button
                class="system-agenda__icon-action"
                type="button"
                aria-label="Refresh connections"
                aria-describedby={descriptionId}
                disabled={
                  !props.authorityAvailable ||
                  props.catalogLoading ||
                  loading() ||
                  busy()
                }
                onClick={() => void refresh()}
              >
                <RefreshIcon />
              </button>
            )}
          </UiTooltip>
        </div>
      </div>
      <p class="system-agenda__help">
        Connections let modules use accounts and online services you configure.
        Secret values stay in the local vault; settings keep references instead.
      </p>

      <Show when={!props.authorityAvailable}>
        <ConnectionAlert message="Command authority is unavailable. Open Branespace from a fresh trusted launch to manage connections." />
      </Show>
      <Show when={props.catalogError}>
        {(message) => <ConnectionAlert message={message()} />}
      </Show>
      <Show when={editor() === undefined ? error() : undefined}>
        {(message) => <ConnectionAlert message={message()} />}
      </Show>
      <Show when={status()}>
        {(message) => <p class="system-success" role="status">{message()}</p>}
      </Show>
      <Show when={props.catalogLoading || loading()}>
        <UiLoadingIndicator
          class="system-agenda__empty"
          label="Reading activated connection declarations and current connections…"
          variant="linear"
        />
      </Show>

      <Show
        when={!props.catalogLoading && !loading() && declarations().length > 0}
        fallback={
          <Show when={!props.catalogLoading && !loading() && !props.catalogError}>
            <div class="system-agenda__empty">
              <strong>No connection types available</strong>
              <span>Activate a module that provides an account or service connection.</span>
            </div>
          </Show>
        }
      >
        <Show
          when={visibleRecords().length > 0}
          fallback={
            <div class="system-agenda__empty connection-inventory__empty">
              <strong>No saved connections</strong>
              <span>Choose a connection type above, then add the first one.</span>
            </div>
          }
        >
          <div
            class="system-inventory__scroll connection-inventory__scroll"
            aria-label="Configured connections"
            tabIndex={0}
          >
            <table class="system-inventory__table connection-inventory__table">
              <caption class="system-visually-hidden">
                Configured module connections
              </caption>
              <thead>
                <tr>
                  <th scope="col">Connection</th>
                  <th scope="col">Connection type</th>
                  <th scope="col">Status</th>
                  <th scope="col">Default</th>
                  <th class="connection-inventory__actions-heading" scope="col">
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody>
                <For each={visibleRecords()}>
                  {(record) => {
                    const declaration = () =>
                      declarationsByType().get(record.connectionTypeId);
                    const defaultProjection = () =>
                      projection()?.defaults.find(
                        (item) =>
                          item.connectionTypeId === record.connectionTypeId,
                      );
                    const isDefault = () =>
                      defaultProjection()?.connectionId === record.connectionId;
                    return (
                      <tr data-connection-id={record.connectionId}>
                        <td>
                          <strong class="connection-inventory__name">
                            {record.displayName}
                          </strong>
                          <code class="connection-inventory__identity">
                            {record.connectionId}
                          </code>
                        </td>
                        <td>
                          <strong class="connection-inventory__type">
                            {declaration()?.displayName ?? record.connectionTypeId}
                          </strong>
                          <code class="connection-inventory__identity">
                            {record.declaringPluginId}
                          </code>
                        </td>
                        <td>
                          <span
                            class="connection-inventory__state"
                            data-status={record.status}
                          >
                            {record.status}
                          </span>
                        </td>
                        <td>
                          <span class="connection-inventory__default">
                            {isDefault()
                              ? defaultProjection()?.available
                                ? "Default"
                                : "Default unavailable"
                              : "—"}
                          </span>
                        </td>
                        <td>
                          <div class="connection-inventory__row-actions">
                            <button
                              class="system-action system-action--quiet"
                              type="button"
                              disabled={busy()}
                              onClick={() =>
                                setDetailsConnectionId(record.connectionId)
                              }
                            >
                              Details
                            </button>
                            <button
                              class="system-action system-action--quiet"
                              type="button"
                              disabled={busy() || record.status !== "active"}
                              onClick={() => {
                                const current = declaration();
                                if (current !== undefined) beginEdit(current, record);
                              }}
                            >
                              Edit
                            </button>
                            <button
                              class="system-action system-action--quiet"
                              type="button"
                              disabled={
                                busy() ||
                                record.status !== "active" ||
                                (isDefault() && defaultProjection()?.available)
                              }
                              onClick={() =>
                                void runRecordAction("default", record)
                              }
                            >
                              Set default
                            </button>
                            <button
                              class="system-action system-action--quiet"
                              type="button"
                              disabled={busy() || record.status !== "active"}
                              onClick={() =>
                                void runRecordAction("disable", record)
                              }
                            >
                              Disable
                            </button>
                            <button
                              class="system-action system-action--quiet system-action--danger"
                              type="button"
                              disabled={busy() || record.status === "deleted"}
                              onClick={() =>
                                void runRecordAction("delete", record)
                              }
                            >
                              {deleteConfirmation() === record.connectionId
                                ? "Delete permanently"
                                : "Delete"}
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  }}
                </For>
              </tbody>
            </table>
          </div>
        </Show>
      </Show>

      <Show when={detailsRecord()}>
        {(record) => {
          const declaration = () =>
            declarationsByType().get(record().connectionTypeId);
          const defaultProjection = () =>
            projection()?.defaults.find(
              (item) => item.connectionTypeId === record().connectionTypeId,
            );
          const isDefault = () =>
            defaultProjection()?.connectionId === record().connectionId;
          return (
            <SystemAgendaDialog
              title={record().displayName}
              description="Saved connection details. Secret values are never shown here."
              closeLabel="Close connection details"
              onClose={() => setDetailsConnectionId(undefined)}
            >
              <div class="connection-details">
                <dl class="connection-details__summary">
                  <div>
                    <dt>Connection type</dt>
                    <dd>{declaration()?.displayName ?? record().connectionTypeId}</dd>
                  </div>
                  <div>
                    <dt>Declaring module</dt>
                    <dd>{record().declaringPluginId}</dd>
                  </div>
                  <div>
                    <dt>Status</dt>
                    <dd>{record().status}</dd>
                  </div>
                  <div>
                    <dt>Default</dt>
                    <dd>{isDefault() ? "Yes" : "No"}</dd>
                  </div>
                  <div>
                    <dt>Last updated</dt>
                    <dd>{record().updatedAt}</dd>
                  </div>
                </dl>
                <details class="connection-details__technical">
                  <summary>Technical settings and identifiers</summary>
                  <dl>
                    <div>
                      <dt>Connection ID</dt>
                      <dd><code>{record().connectionId}</code></dd>
                    </div>
                    <div>
                      <dt>Type ID</dt>
                      <dd><code>{record().connectionTypeId}</code></dd>
                    </div>
                    <div>
                      <dt>Non-secret settings</dt>
                      <dd><pre>{formatJson(record().settings)}</pre></dd>
                    </div>
                    <div>
                      <dt>Vault references</dt>
                      <dd><pre>{formatJson(record().secretRefs)}</pre></dd>
                    </div>
                  </dl>
                </details>
              </div>
            </SystemAgendaDialog>
          );
        }}
      </Show>

      <Show when={editor() && selectedDeclaration()}>
        <SystemAgendaDialog
          title={editor()?.mode === "create" ? "Add connection" : "Edit connection"}
          description={`${selectedDeclaration()?.displayName ?? "Module connection"} · ${selectedDeclaration()?.connectionTypeId ?? ""}`}
          closeLabel="Close connection editor"
          closeDisabled={busy()}
          onClose={clearEditor}
        >
        <form class="connection-editor" onSubmit={saveConnection}>
          <Show when={error()}>
            {(message) => <ConnectionAlert message={message()} />}
          </Show>
          <label>
            <span>Display name</span>
            <input
              type="text"
              maxlength={255}
              required
              value={displayName()}
              disabled={busy()}
              onInput={(event) => setDisplayName(event.currentTarget.value)}
            />
          </label>
          <label>
            <span>Non-secret settings (JSON object)</span>
            <textarea
              rows={8}
              spellcheck={false}
              value={settingsDraft()}
              disabled={busy()}
              onInput={(event) => setSettingsDraft(event.currentTarget.value)}
            />
          </label>
          <Show when={(selectedDeclaration()?.secretRequirements.length ?? 0) > 0}>
            <fieldset class="connection-editor__secrets">
              <legend>Vault-backed credentials</legend>
              <p>
                Enter a new value or an existing vault reference for each requirement.
                Raw values are not retained by the Shell after submission.
              </p>
              <For each={selectedDeclaration()?.secretRequirements ?? []}>
                {(requirement) => (
                  <div class="connection-secret-requirement">
                    <div>
                      <strong>{requirement.displayName}</strong>
                      <small>{requirement.required ? "Required" : "Optional"} · {requirement.kind}</small>
                    </div>
                    <Show when={editor()?.mode === "create"}>
                      <label>
                        <span>New secret value</span>
                        <input
                          type="password"
                          autocomplete="new-password"
                          value={secretValues()[requirement.name] ?? ""}
                          disabled={busy()}
                          onInput={(event) =>
                            setSecretValues((current) => ({
                              ...current,
                              [requirement.name]: event.currentTarget.value,
                            }))
                          }
                        />
                      </label>
                    </Show>
                    <label>
                      <span>Existing vault reference</span>
                      <input
                        type="text"
                        autocomplete="off"
                        value={secretRefs()[requirement.name] ?? ""}
                        disabled={busy()}
                        onInput={(event) =>
                          setSecretRefs((current) => ({
                            ...current,
                            [requirement.name]: event.currentTarget.value,
                          }))
                        }
                      />
                    </label>
                  </div>
                )}
              </For>
            </fieldset>
          </Show>
          <Show when={editor()?.mode === "create"}>
            <label class="connection-editor__default">
              <input
                type="checkbox"
                checked={setAsDefault()}
                disabled={busy()}
                onChange={(event) => setSetAsDefault(event.currentTarget.checked)}
              />
              <span>Set as the global default for this connection type</span>
            </label>
          </Show>
          <footer>
            <button
              class="system-action system-action--quiet"
              type="button"
              disabled={busy()}
              onClick={clearEditor}
            >
              Cancel
            </button>
            <button class="system-action" type="submit" disabled={busy()}>
              {busy() ? "Saving…" : editor()?.mode === "create" ? "Create connection" : "Save connection"}
            </button>
          </footer>
        </form>
        </SystemAgendaDialog>
      </Show>
    </section>
    </>
  );
}

function RefreshIcon() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <path d="M15.1 7.3A5.8 5.8 0 1 0 15.5 12M15.1 3.8v3.7h-3.7" />
    </svg>
  );
}

function ConnectionAlert(props: { message: string }) {
  return <p class="system-error" role="alert">{props.message}</p>;
}

function parseSettings(source: string): Readonly<Record<string, JsonValue>> {
  if (new TextEncoder().encode(source).byteLength > SETTINGS_DRAFT_MAX_BYTES) {
    throw new Error("Connection settings exceed the 64 KiB editor bound.");
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(source);
  } catch {
    throw new Error("Connection settings must be valid JSON.");
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new Error("Connection settings must be one JSON object.");
  }
  return parsed as Readonly<Record<string, JsonValue>>;
}

function validatedSecretInputs(
  declaration: ActivatedPluginConnectionType,
  source: Readonly<Record<string, string>>,
  value: boolean,
): Readonly<Record<string, string>> {
  const allowed = new Set(declaration.secretRequirements.map((item) => item.name));
  const result: Record<string, string> = {};
  for (const [name, candidate] of Object.entries(source)) {
    if (!allowed.has(name)) throw new Error("Credential requirement is not declared by the activated plugin.");
    if (!candidate) continue;
    if (candidate !== candidate.trim()) {
      throw new Error(value ? "Credential values must not be padded." : "Vault references must not be padded.");
    }
    result[name] = candidate;
  }
  return result;
}

function validateRequirements(
  declaration: ActivatedPluginConnectionType,
  refs: Readonly<Record<string, string>>,
  values: Readonly<Record<string, string>>,
): void {
  for (const requirement of declaration.secretRequirements) {
    if (refs[requirement.name] && values[requirement.name]) {
      throw new Error(`${requirement.displayName} must use either a new value or an existing vault reference, not both.`);
    }
    if (requirement.required && !refs[requirement.name] && !values[requirement.name]) {
      throw new Error(`${requirement.displayName} is required.`);
    }
  }
}

function defaultSettings(schema: JsonValue): Readonly<Record<string, JsonValue>> {
  if (!isJsonObject(schema)) return {};
  const properties = schema["properties"];
  if (!isJsonObject(properties)) return {};
  const defaults: Record<string, JsonValue> = {};
  for (const [name, definition] of Object.entries(properties)) {
    if (isJsonObject(definition) && Object.hasOwn(definition, "default")) {
      defaults[name] = definition["default"] as JsonValue;
    }
  }
  return defaults;
}

function isJsonObject(
  value: JsonValue | undefined,
): value is Readonly<Record<string, JsonValue>> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function formatJson(value: Readonly<Record<string, JsonValue>>): string {
  return JSON.stringify(value, null, 2);
}

function connectionErrorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  return "Core returned an unavailable or invalid connection projection.";
}
