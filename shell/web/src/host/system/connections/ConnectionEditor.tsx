import { For, Show, createMemo, createSignal, onCleanup } from "solid-js";
import {
  ConnectionMutationError,
  type ConnectionOperations,
  type ConnectionRecord,
} from "../../../contracts/connections/connections";
import type { ActivatedPluginConnectionType } from "../../../contracts/plugins/pluginSystem";
import type { JsonValue } from "../../../contracts/plugins/pluginSettings";
import {
  RemoteToolMutationError,
  type RemoteAuthenticationClass,
  type RemoteSource,
  type RemoteSourceCreate,
  type RemoteToolOperations,
} from "../../../contracts/connections/remoteTools";
import {
  ConnectionSettingsFields,
  connectionDefaults,
  connectionFields,
  connectionSettingsIssue,
} from "./ConnectionSettingsFields";
import { ProfileFieldLabel, ProfileWizard } from "../profiles/configuration/ProfileWizard";
import { SystemAgendaDialog } from "../../ui/SystemAgendaDialog";
import { UiAlert } from "../../ui/UiPrimitives";

export function ConnectionEditor(props: {
  record?: ConnectionRecord;
  source?: RemoteSource;
  declarations: readonly ActivatedPluginConnectionType[];
  sources: readonly RemoteSource[];
  operations: ConnectionOperations;
  remoteTools?: RemoteToolOperations;
  onSaved: (connection: ConnectionRecord, source?: RemoteSource) => void;
  onClose: () => void;
}) {
  const original = props.record;
  const [typeId, setTypeId] = createSignal(original?.connectionTypeId ?? "");
  const [name, setName] = createSignal(original?.displayName ?? "");
  const [settings, setSettings] = createSignal<Record<string, JsonValue>>({
    ...original?.settings,
  });
  const [values, setValues] = createSignal<Record<string, string>>({});
  const [refs, setRefs] = createSignal<Record<string, string>>({
    ...original?.secretRefs,
  });
  const [isDefault, setIsDefault] = createSignal(false);
  const [step, setStep] = createSignal(original ? "details" : "type");
  const [authentication, setAuthentication] = createSignal<
    RemoteAuthenticationClass | ""
  >(props.source?.authenticationClass ?? "");
  const [endpointField, setEndpointField] = createSignal(
    props.source?.endpointSettingField ?? "",
  );
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [unknownConnection, setUnknownConnection] = createSignal(false);
  const [savedConnection, setSavedConnection] =
    createSignal<ConnectionRecord>();
  const [pendingSource, setPendingSource] = createSignal<RemoteSourceCreate>();
  const [sourceRetry, setSourceRetry] = createSignal(false);
  const [jsonError, setJsonError] = createSignal<string>();
  let live = true;
  let controller: AbortController | undefined;
  const type = createMemo(() =>
    props.declarations.find((item) => item.connectionTypeId === typeId()),
  );
  const mcp = createMemo(
    () => type()?.advertisedRoles.includes("agent.tool.remote_source") === true,
  );
  const sourceTemplate = createMemo(
    () =>
      props.source ??
      props.sources.find(
        (item) =>
          item.connectionTypeId === typeId() &&
          item.originClass === "plugin_facet",
      ),
  );
  const auth = () => authentication() || sourceTemplate()?.authenticationClass;
  const field = () =>
    endpointField() ||
    sourceTemplate()?.endpointSettingField ||
    endpointFields()[0]?.[0] ||
    "";
  const endpointFields = () =>
    connectionFields(type()?.settingsSchema ?? {}).filter(
      ([, definition]) => definition.type === "string",
    );
  const locked = () =>
    busy() || unknownConnection() || savedConnection() !== undefined;
  const typeIssue = () =>
    !type() ? "Choose the service you want to connect." : undefined;
  const detailsIssue = () => {
    if (!name().trim() || name().trim().length > (mcp() ? 128 : 255))
      return "Enter a connection name.";
    if (jsonError()) return jsonError();
    const issue = connectionSettingsIssue(
      type()?.settingsSchema ?? {},
      settings(),
    );
    if (issue) return issue;
    if (mcp()) {
      if (!auth()) return "Choose an authentication method.";
      if (props.remoteTools === undefined)
        return "MCP setup is unavailable. Refresh Settings before saving.";
      try {
        const endpoint = settings()[field()];
        if (typeof endpoint !== "string" || endpoint !== endpoint.trim())
          throw new Error();
        const url = new URL(endpoint);
        if (
          !["http:", "https:"].includes(url.protocol) ||
          url.username ||
          url.password ||
          url.hash ||
          endpoint.length > 2048
        )
          throw new Error();
        if (auth() === "oauth_bearer" && url.protocol !== "https:")
          return "OAuth requires a public HTTPS server URL.";
      } catch {
        return "Enter an HTTP or HTTPS server URL without credentials or a fragment.";
      }
    }
    for (const requirement of type()?.secretRequirements ?? []) {
      if (refs()[requirement.name] && values()[requirement.name])
        return `Use a new value or a saved reference for ${requirement.displayName}, not both.`;
      if (
        requirement.required &&
        !refs()[requirement.name] &&
        !values()[requirement.name] &&
        !savedConnection()
      )
        return `${requirement.displayName} is required.`;
    }
  };
  const steps = () => [
    {
      id: "type",
      title: "Service",
      description: "Choose a connection supplied by an active plugin.",
      issue: typeIssue(),
    },
    {
      id: "details",
      title: "Connection details",
      description: mcp()
        ? "Name your MCP server and choose how to authenticate."
        : "Give this connection a name and configure the service.",
      issue: detailsIssue(),
    },
    {
      id: "review",
      title: "Review",
      description: mcp()
        ? "Save this connection, then continue to sign-in and tool setup."
        : "Check the connection before saving it.",
    },
  ];
  function choose(value: string) {
    setTypeId(value);
    const declaration = props.declarations.find(
      (item) => item.connectionTypeId === value,
    );
    setName(declaration?.displayName ?? "");
    setSettings(connectionDefaults(declaration?.settingsSchema ?? {}));
    setValues({});
    setRefs({});
    setAuthentication("");
    setEndpointField("");
    setError(undefined);
    setJsonError(undefined);
    setIsDefault(declaration?.defaultRecommended ?? false);
  }
  async function save(retry = false) {
    if (
      busy() ||
      unknownConnection() ||
      !type() ||
      (!retry && (typeIssue() || detailsIssue()))
    )
      return;
    setBusy(true);
    setError(undefined);
    const active = new AbortController();
    controller = active;
    const timeout = window.setTimeout(() => active.abort(), 60_000);
    let record = savedConnection();
    try {
      if (record === undefined) {
        const credentials = values();
        setValues({});
        try {
          record = original
            ? await props.operations.updateConnection({
                connectionId: original.connectionId,
                displayName: name().trim(),
                settings: settings(),
                secretRefs: refs(),
                signal: active.signal,
              })
            : await props.operations.createConnection({
                connectionTypeId: typeId(),
                displayName: name().trim(),
                settings: settings(),
                secretValues: credentials,
                explicitSecretRefs: refs(),
                setDefault: isDefault(),
                signal: active.signal,
              });
        } catch (caught) {
          if (!live) return;
          const unknown =
            !(caught instanceof ConnectionMutationError) ||
            caught.outcome === "outcome_unknown";
          setUnknownConnection(unknown);
          setError(
            unknown
              ? "The save result is unknown. Close this dialog and refresh Connections to inspect the saved state before trying again."
              : caught.message,
          );
          return;
        }
        if (!live) return;
        setSavedConnection(record);
      }
      if (mcp() && props.remoteTools) {
        const request = pendingSource() ?? {
          connectionId: record.connectionId,
          publicName: name().trim(),
          endpointSettingField: field(),
          authenticationClass: auth()!,
          idempotencyKey: crypto.randomUUID(),
        };
        setPendingSource(request);
        try {
          const result = props.source
            ? await props.remoteTools.updateRemoteSource({
                ...request,
                sourceId: props.source.sourceId,
                expectedRevision: props.source.revision!,
                signal: active.signal,
              })
            : await props.remoteTools.createRemoteSource({
                ...request,
                signal: active.signal,
              });
          if (live) props.onSaved(record, result.source);
        } catch (caught) {
          if (!live) return;
          const uncertain =
            !(caught instanceof RemoteToolMutationError) ||
            caught.outcome === "outcome_unknown";
          setSourceRetry(true);
          setError(
            uncertain
              ? "The connection is saved, but MCP setup could not be confirmed. Retry checks the same saved request; it does not create another connection."
              : "The connection is saved, but its MCP setup was not accepted. You can close this dialog and edit the saved connection, or retry this setup.",
          );
        }
      } else if (live) props.onSaved(record);
    } finally {
      window.clearTimeout(timeout);
      if (live) setBusy(false);
    }
  }
  onCleanup(() => {
    live = false;
    controller?.abort();
    setValues({});
  });
  return (
    <SystemAgendaDialog
      wizard
      title={original ? "Edit connection" : "Add connection"}
      description="A guided setup for accounts, services and MCP servers."
      closeLabel="Close connection editor"
      closeDisabled={busy()}
      onClose={props.onClose}
    >
      <ProfileWizard
        subject="Connection"
        class="connection-editor"
        steps={steps()}
        step={step()}
        onStep={setStep}
        editing={!!original}
        busy={busy()}
        canFinish={
          !typeIssue() &&
          !detailsIssue() &&
          !unknownConnection() &&
          !sourceRetry()
        }
        onFinish={() => void save()}
        onCancel={props.onClose}
        saveNotice={
          savedConnection()
            ? "Connection saved. MCP setup still needs attention."
            : undefined
        }
        notices={
          <>
            <Show when={error()}>
              {(message) => <UiAlert severity="error">{message()}</UiAlert>}
            </Show>
            <Show when={sourceRetry()}>
              <button
                type="button"
                class="system-action"
                disabled={busy()}
                onClick={() => void save(true)}
              >
                Retry MCP setup
              </button>
            </Show>
          </>
        }
      >
        <section hidden={step() !== "type"} class="connection-editor__fields">
          <label>
            <ProfileFieldLabel
              label="Service"
              help="Connection types come from active plugins. MCP connects remote tools; provider connections supply models and other services."
            />
            <select
              aria-label="Connection service"
              value={typeId()}
              disabled={!!original || locked()}
              onChange={(event) => choose(event.currentTarget.value)}
            >
              <option value="">Choose a service</option>
              <For each={props.declarations}>
                {(item) => (
                  <option value={item.connectionTypeId}>
                    {item.displayName}
                  </option>
                )}
              </For>
            </select>
          </label>
          <Show when={original}>
            <p>
              The service type of a saved connection is fixed. Add a connection
              to use a different service or authentication type.
            </p>
          </Show>
          <Show when={mcp()}>
            <p>
              MCP servers make their tools available to your Agent
              profiles. Saving a server does not run any tools.
            </p>
          </Show>
        </section>
        <section
          hidden={step() !== "details"}
          class="connection-editor__fields"
        >
          <label>
            <ProfileFieldLabel
              label="Connection name"
              help="A name you recognize in Settings and profile selectors, such as Cloudflare or Work account."
            />
            <input
              aria-label="Connection name"
              maxLength={mcp() ? 128 : 255}
              value={name()}
              disabled={locked()}
              onInput={(event) => setName(event.currentTarget.value)}
            />
          </label>
          <ConnectionSettingsFields
            schema={type()?.settingsSchema ?? {}}
            settings={settings()}
            disabled={locked()}
            onChange={setSettings}
          />
          <Show when={mcp()}>
            <Show
              when={!sourceTemplate()}
              fallback={
                <p>
                  Authentication: <strong>{authenticationLabel(auth())}</strong>
                </p>
              }
            >
              <label>
                <ProfileFieldLabel
                  label="Authentication"
                  help="Choose the method supported by this server and connection plugin. OAuth opens the provider's sign-in page; an API token is a manually supplied credential."
                />
                <select
                  aria-label="MCP authentication"
                  value={authentication()}
                  disabled={locked()}
                  onChange={(event) =>
                    setAuthentication(
                      event.currentTarget.value as RemoteAuthenticationClass,
                    )
                  }
                >
                  <option value="">Choose authentication</option>
                  <option value="oauth_bearer">
                    OAuth · sign in with your account
                  </option>
                  <option value="static_bearer">API token (Bearer)</option>
                  <option value="none">No authentication</option>
                </select>
              </label>
              <Show when={endpointFields().length > 1}>
                <label>
                  Server URL setting
                  <select
                    aria-label="Server URL setting"
                    value={field()}
                    disabled={locked()}
                    onChange={(event) =>
                      setEndpointField(event.currentTarget.value)
                    }
                  >
                    <For each={endpointFields()}>
                      {([name]) => <option value={name}>{name}</option>}
                    </For>
                  </select>
                </label>
              </Show>
            </Show>
            <Show when={auth() === "oauth_bearer"}>
              <UiAlert title="OAuth sign-in">
                After saving, review this server’s sign-in settings. Branespace
                can register a public OAuth client when the service supports it,
                then opens the provider’s sign-in page for your account authorization.
              </UiAlert>
            </Show>
          </Show>
          <For each={type()?.secretRequirements ?? []}>
            {(requirement) => (
              <div class="connection-editor__fields">
                <Show
                  when={!original}
                  fallback={
                    <p>
                      {requirement.displayName}:{" "}
                      {refs()[requirement.name]
                        ? "Saved in the local vault"
                        : "Not configured"}
                    </p>
                  }
                >
                  <label>
                    <ProfileFieldLabel
                      label={requirement.displayName}
                      help="Stored in your device's credential vault. This value is cleared from the form as soon as it is submitted."
                    />
                    <input
                      type="password"
                      aria-label={requirement.displayName}
                      autocomplete="new-password"
                      value={values()[requirement.name] ?? ""}
                      disabled={locked()}
                      onInput={(event) =>
                        setValues((current) => ({
                          ...current,
                          [requirement.name]: event.currentTarget.value,
                        }))
                      }
                    />
                  </label>
                </Show>
                <details>
                  <summary>
                    {original
                      ? "Change saved credential reference"
                      : "Use an existing vault reference"}
                  </summary>
                  <label>
                    Vault reference
                    <input
                      aria-label={`${requirement.displayName} vault reference`}
                      value={refs()[requirement.name] ?? ""}
                      disabled={locked()}
                      onInput={(event) =>
                        setRefs((current) => ({
                          ...current,
                          [requirement.name]: event.currentTarget.value,
                        }))
                      }
                    />
                  </label>
                </details>
              </div>
            )}
          </For>
          <details>
            <summary>Advanced settings document</summary>
            <p>
              Non-secret settings declared by this plugin. Do not paste
              credentials here.
            </p>
            <label>
              Settings (JSON)
              <textarea
                aria-label="Connection settings JSON"
                rows={7}
                value={JSON.stringify(settings(), null, 2)}
                disabled={locked()}
                onChange={(event) => {
                  try {
                    const parsed = JSON.parse(event.currentTarget.value);
                    if (
                      !parsed ||
                      Array.isArray(parsed) ||
                      typeof parsed !== "object" ||
                      new TextEncoder().encode(event.currentTarget.value)
                        .length > 65536
                    )
                      throw new Error();
                    setSettings(parsed);
                    setJsonError(undefined);
                  } catch {
                    setJsonError("Enter a JSON object of up to 64 KiB.");
                  }
                }}
              />
            </label>
          </details>
          <Show when={!original && !mcp()}>
            <label class="connection-editor__default">
              <input
                type="checkbox"
                checked={isDefault()}
                disabled={locked()}
                onChange={(event) => setIsDefault(event.currentTarget.checked)}
              />
              Use as the default for this service
            </label>
          </Show>
        </section>
        <section hidden={step() !== "review"} class="connection-editor__fields">
          <dl class="profile-wizard__review">
            <div>
              <dt>Name</dt>
              <dd>{name()}</dd>
            </div>
            <div>
              <dt>Service</dt>
              <dd>{type()?.displayName}</dd>
            </div>
            <Show when={mcp()}>
              <div>
                <dt>Server</dt>
                <dd>{String(settings()[field()] ?? "")}</dd>
              </div>
              <div>
                <dt>Authentication</dt>
                <dd>{authenticationLabel(auth())}</dd>
              </div>
            </Show>
            <div>
              <dt>Credentials</dt>
              <dd>
                {auth() === "oauth_bearer"
                  ? "Sign in after saving"
                  : (type()?.secretRequirements.length ?? 0)
                    ? "Stored in the local vault"
                    : "Not required"}
              </dd>
            </div>
          </dl>
          <Show when={mcp()}>
            <p>
              Next, open Setup to sign in and review access to this server's
              tool catalog. Tool use is configured separately in Profiles.
            </p>
          </Show>
        </section>
      </ProfileWizard>
    </SystemAgendaDialog>
  );
}

export function authenticationLabel(
  value: RemoteAuthenticationClass | undefined,
): string {
  return value === "oauth_bearer"
    ? "OAuth sign-in"
    : value === "static_bearer"
      ? "API token (Bearer)"
      : value === "none"
        ? "No authentication"
        : "Choose authentication";
}
