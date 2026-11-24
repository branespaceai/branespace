import { TextField } from "@brane-uikit";
import { For, Show, createEffect, createMemo, createSignal, onCleanup } from "solid-js";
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
  SchemaFields,
  schemaDefaults,
  schemaFields,
  schemaValuesIssue,
} from "../../ui/SchemaFields";
import { UiAlert, UiAsyncButton, UiKeyValueTable } from "../../ui/UiPrimitives";
import { ConnectionWizard, type ConnectionWizardStep } from "./ConnectionWizard";

import { ConnectionCheckbox, ConnectionDisclosure, ConnectionSelect, ConnectionTextField } from "./ConnectionControls";

export function ConnectionEditor(props: {
  record?: ConnectionRecord;
  updateReview?: boolean;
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
  const [jsonDraft, setJsonDraft] = createSignal("");
  createEffect(() => setJsonDraft(JSON.stringify(settings(), null, 2)));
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
    schemaFields(type()?.settingsSchema ?? {}).filter(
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
    const issue = schemaValuesIssue(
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
  const steps = (): ConnectionWizardStep[] => [
    ...(original ? [] : [{
      id: "type",
      label: "Service",
      title: "Choose a service",
      description: "Connect an account, model provider or MCP server supplied by an active plugin.",
      issue: typeIssue(),
    }]),
    {
      id: "details",
      label: "Connection details",
      title: props.updateReview && original ? original.displayName : "Configure your connection",
      description: props.updateReview && !mcp()
        ? "Check the settings for the updated service. You can keep your current choices or change them here."
        : mcp()
        ? "Name your MCP server and choose how to authenticate."
        : "Give this connection a name and configure the service.",
      issue: locked() ? undefined : detailsIssue(),
    },
    ...(props.updateReview && original && !mcp() ? [] : [{
      id: "review",
      label: "Review",
      title: "Review your connection",
      description: mcp()
        ? "Review the connection, then save it to continue to sign-in and tool setup."
        : "Review the connection before saving your changes.",
    }]),
  ];
  function choose(value: string) {
    // Catalogue refreshes can emit selection callbacks without a user choice.
    if (original || locked() || value === typeId()) return;
    setTypeId(value);
    const declaration = props.declarations.find(
      (item) => item.connectionTypeId === value,
    );
    setName(declaration?.displayName ?? "");
    setSettings(schemaDefaults(declaration?.settingsSchema ?? {}));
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
              : caught instanceof RemoteToolMutationError && caught.reason === "oauth_runtime_unavailable"
                ? caught.message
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
    <ConnectionWizard
      steps={steps()}
      step={step()}
      onStep={setStep}
      editing={!!original}
      finishLabel={!original && mcp() && auth() === "oauth_bearer" ? "Save and set up sign-in" : undefined}
      busy={busy()}
      canFinish={
        !typeIssue() &&
        !detailsIssue() &&
        !unknownConnection() &&
        !sourceRetry()
      }
      onFinish={() => void save()}
      onClose={props.onClose}
      notices={
        <>
          <Show when={error() || sourceRetry()}>
            <UiAlert severity={busy() ? "info" : "error"} class="connection-wizard__notice"
              title={savedConnection() ? busy() ? "Completing tool setup" : "Connection saved; tool setup needs attention" : "Connection needs attention"}>
              <p>{error() ?? "Your connection is saved. Waiting for tool setup to finish."}</p>
              <Show when={sourceRetry()}>
                <UiAsyncButton variant="secondary" type="button" disabled={busy()} onClick={() => save(true)}>
                  Retry MCP setup
                </UiAsyncButton>
              </Show>
            </UiAlert>
          </Show>
        </>
      }
    >
      <Show when={!original}>
        <section hidden={step() !== "type"} class="connection-editor__fields">
          <ConnectionSelect label="Service" ariaLabel="Connection service" required
            value={typeId()} disabled={locked()} onChange={choose}
            placeholder="Choose a service" options={props.declarations.map(item => ({ value: item.connectionTypeId, label: item.displayName }))} />
        </section>
      </Show>
      <section
        hidden={step() !== "details"}
        class="connection-editor__fields"
      >
        <Show when={original}>
          <UiKeyValueTable label="Connection service" compact>
            <tr><th scope="row">Service</th><td>{type()?.displayName}</td></tr>
          </UiKeyValueTable>
        </Show>
        <ConnectionTextField label="Connection name" required maxLength={mcp() ? 128 : 255}
          value={name()} disabled={locked()} onChange={setName}
          help="A name you recognize in Settings and profile selectors, such as Cloudflare or Work account." />
        <SchemaFields
          schema={type()?.settingsSchema ?? {}}
          values={settings()}
          showDefaultHints={props.updateReview}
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
            <ConnectionSelect label="Authentication" ariaLabel="MCP authentication" required
              value={authentication()} disabled={locked()} placeholder="Choose authentication"
              onChange={value => setAuthentication(value as RemoteAuthenticationClass)}
              options={[
                { value: "oauth_bearer", label: "OAuth · sign in with your account" },
                { value: "static_bearer", label: "API token (Bearer)" },
                { value: "none", label: "No authentication" },
              ]} />
            <Show when={endpointFields().length > 1}>
              <ConnectionSelect label="Server URL setting" required value={field()} disabled={locked()} onChange={setEndpointField}
                options={endpointFields().map(([name]) => ({ value: name, label: name }))} />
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
                      ? "Saved credential reference retained. You do not need to enter it again."
                      : "Not configured"}
                  </p>
                }
              >
                <ConnectionTextField label={requirement.displayName} type="password"
                  required={requirement.required && !refs()[requirement.name]} value={values()[requirement.name] ?? ""} disabled={locked()}
                  help="Stored in your device's credential vault. This value is cleared from the form as soon as it is submitted."
                  error={refs()[requirement.name] && values()[requirement.name] ? "Use a new credential or a saved reference, not both." : undefined}
                  onChange={value => setValues(current => ({ ...current, [requirement.name]: value }))} />
              </Show>
              <ConnectionDisclosure title={original ? "Change saved credential reference" : "Use an existing vault reference"}>
                <ConnectionTextField label={`${requirement.displayName} vault reference`} value={refs()[requirement.name] ?? ""}
                  disabled={locked()} onChange={value => setRefs(current => ({ ...current, [requirement.name]: value }))} />
              </ConnectionDisclosure>
            </div>
          )}
        </For>
        <ConnectionDisclosure title="Advanced settings document">
          <p>
            Non-secret settings declared by this plugin. Do not paste
            credentials here.
          </p>
          <TextField class="br-field" value={jsonDraft()} onChange={setJsonDraft} disabled={locked()}
            validationState={jsonError() ? "invalid" : "valid"}>
            <TextField.Label class="br-label">Settings (JSON)</TextField.Label>
            <TextField.TextArea class="br-input"
              aria-label="Connection settings JSON"
              rows={7}
              onBlur={(event) => {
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
            <TextField.ErrorMessage class="br-error">{jsonError()}</TextField.ErrorMessage>
          </TextField>
        </ConnectionDisclosure>
        <Show when={!original && !mcp()}>
          <ConnectionCheckbox label="Use as the default connection for this service" checked={isDefault()}
            disabled={locked()} onChange={setIsDefault} />
        </Show>
      </section>
      <section hidden={step() !== "review"} class="connection-editor__fields">
        <UiKeyValueTable label="Connection review" compact>
          <tr>
            <th scope="row">Name</th>
            <td>{name()}</td>
          </tr>
          <tr>
            <th scope="row">Service</th>
            <td>{type()?.displayName}</td>
          </tr>
          <Show when={mcp()}>
            <tr>
              <th scope="row">Server</th>
              <td>{String(settings()[field()] ?? "")}</td>
            </tr>
            <tr>
              <th scope="row">Authentication</th>
              <td>{authenticationLabel(auth())}</td>
            </tr>
          </Show>
          <Show when={!original && !mcp()}>
            <tr><th scope="row">Default connection</th><td>{isDefault() ? "Yes" : "No"}</td></tr>
          </Show>
          <tr>
            <th scope="row">Credentials</th>
            <td>
              {auth() === "oauth_bearer"
                ? "Sign in after saving"
                : (type()?.secretRequirements.length ?? 0)
                  ? "Stored in the local vault"
                  : "Not required"}
            </td>
          </tr>
        </UiKeyValueTable>
      </section>
    </ConnectionWizard>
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
