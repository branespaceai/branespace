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
import { UiLoadingIndicator } from "./UiPrimitives";

const QUERY_DEADLINE_MS = 8_000;
const SETTINGS_DRAFT_MAX_BYTES = 65_536;

interface SystemConnectionsPanelProps {
  authorityAvailable: boolean;
  operations: ConnectionOperations | undefined;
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
  let requestSequence = 0;
  let requestController: AbortController | undefined;

  const declarations = createMemo(() => props.catalog?.connectionTypes ?? []);
  const recordsByType = createMemo(() => {
    const result = new Map<string, readonly ConnectionRecord[]>();
    for (const declaration of declarations()) {
      result.set(
        declaration.connectionTypeId,
        (projection()?.connections ?? []).filter(
          (record) => record.connectionTypeId === declaration.connectionTypeId,
        ),
      );
    }
    return result;
  });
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
      if (editor()?.connectionId === record.connectionId) clearEditor();
      await refresh(operations);
    } catch (caught) {
      setError(connectionErrorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section class="connections-manager" aria-label="Plugin connections">
      <header class="connections-manager__header">
        <div>
          <h3>Connections</h3>
          <p>
            Configure only connection types declared by activated plugins.
            Credentials are written to the local vault; settings retain references only.
          </p>
        </div>
        <button
          class="system-action system-action--quiet connections-manager__refresh"
          type="button"
          disabled={!props.authorityAvailable || props.catalogLoading || loading() || busy()}
          onClick={() => void refresh()}
        >
          Refresh
        </button>
      </header>

      <Show when={!props.authorityAvailable}>
        <ConnectionAlert message="Command authority is unavailable. Open Branespace from a fresh trusted launch to manage connections." />
      </Show>
      <Show when={props.catalogError}>
        {(message) => <ConnectionAlert message={message()} />}
      </Show>
      <Show when={error()}>
        {(message) => <ConnectionAlert message={message()} />}
      </Show>
      <Show when={status()}>
        {(message) => <p class="system-success" role="status">{message()}</p>}
      </Show>
      <Show when={props.catalogLoading || loading()}>
        <UiLoadingIndicator
          class="system-empty"
          label="Reading activated connection declarations and current connections…"
          variant="linear"
        />
      </Show>

      <Show
        when={!props.catalogLoading && !loading() && declarations().length > 0}
        fallback={
          <Show when={!props.catalogLoading && !loading() && !props.catalogError}>
            <p class="system-empty">
              No activated plugin currently declares a connection type.
            </p>
          </Show>
        }
      >
        <div class="connections-manager__types">
          <For each={declarations()}>
            {(declaration) => {
              const records = () => recordsByType().get(declaration.connectionTypeId) ?? [];
              const defaultProjection = () =>
                projection()?.defaults.find(
                  (item) => item.connectionTypeId === declaration.connectionTypeId,
                );
              return (
                <section class="connection-type-card" data-connection-type={declaration.connectionTypeId}>
                  <header class="connection-type-card__header">
                    <div>
                      <h4>{declaration.displayName}</h4>
                      <code>{declaration.connectionTypeId}</code>
                    </div>
                    <button
                      class="system-action"
                      type="button"
                      disabled={!props.authorityAvailable || busy()}
                      onClick={() => beginCreate(declaration)}
                    >
                      Add connection
                    </button>
                  </header>
                  <Show
                    when={records().length > 0}
                    fallback={<p class="connection-type-card__empty">No connections configured.</p>}
                  >
                    <div class="connection-record-list">
                      <For each={records()}>
                        {(record) => {
                          const isDefault = () =>
                            defaultProjection()?.connectionId === record.connectionId;
                          return (
                            <article class="connection-record" data-connection-id={record.connectionId}>
                              <div class="connection-record__identity">
                                <strong>{record.displayName}</strong>
                                <div class="connection-record__badges">
                                  <span>{record.status}</span>
                                  <Show when={isDefault()}>
                                    <span>{defaultProjection()?.available ? "Default" : "Default unavailable"}</span>
                                  </Show>
                                </div>
                              </div>
                              <div class="connection-record__actions">
                                <button
                                  type="button"
                                  disabled={busy() || record.status !== "active"}
                                  onClick={() => beginEdit(declaration, record)}
                                >
                                  Edit
                                </button>
                                <button
                                  type="button"
                                  disabled={busy() || record.status !== "active" || (isDefault() && defaultProjection()?.available)}
                                  onClick={() => void runRecordAction("default", record)}
                                >
                                  Set default
                                </button>
                                <button
                                  type="button"
                                  disabled={busy() || record.status !== "active"}
                                  onClick={() => void runRecordAction("disable", record)}
                                >
                                  Disable
                                </button>
                                <button
                                  class="connection-record__delete"
                                  type="button"
                                  disabled={busy() || record.status === "deleted"}
                                  onClick={() => void runRecordAction("delete", record)}
                                >
                                  {deleteConfirmation() === record.connectionId
                                    ? "Delete permanently"
                                    : "Delete"}
                                </button>
                              </div>
                            </article>
                          );
                        }}
                      </For>
                    </div>
                  </Show>
                </section>
              );
            }}
          </For>
        </div>
      </Show>

      <Show when={editor() && selectedDeclaration()}>
        <form class="connection-editor" onSubmit={saveConnection}>
          <header>
            <div>
              <h4>{editor()?.mode === "create" ? "Add connection" : "Edit connection"}</h4>
              <code>{selectedDeclaration()?.connectionTypeId}</code>
            </div>
            <button
              class="system-action system-action--quiet"
              type="button"
              disabled={busy()}
              onClick={clearEditor}
            >
              Cancel
            </button>
          </header>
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
            <button class="system-action" type="submit" disabled={busy()}>
              {busy() ? "Saving…" : editor()?.mode === "create" ? "Create connection" : "Save connection"}
            </button>
          </footer>
        </form>
      </Show>
    </section>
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
