import { For, Show, createEffect, createSignal } from "solid-js";
import { UiAsyncButton } from "../../ui/UiPrimitives";
import type { OAuthClientSetupInput, OAuthClientSetupView } from "../../../contracts/connections/oauthConnections";

export function OAuthClientConfiguration(props: {
  client: OAuthClientSetupView;
  locked: boolean;
  onContinue: (value: OAuthClientSetupInput) => Promise<unknown> | void;
}) {
  const [issuer, setIssuer] = createSignal("");
  const [method, setMethod] = createSignal<"metadata_document" | "dynamic" | "manual">("manual");
  const [metadataUri, setMetadataUri] = createSignal("");
  const [clientId, setClientId] = createSignal("");
  const [scopes, setScopes] = createSignal("");
  let revision = "";
  createEffect(() => {
    const current = props.client;
    if (current.record_digest === revision) return;
    revision = current.record_digest;
    setIssuer(current.configuration?.issuer ?? "");
    setMethod(current.configuration?.methods[0] ?? "manual");
    setMetadataUri(current.configuration?.metadata_uri ?? "");
    setClientId("");
    setScopes(current.configuration?.scopes.join(" ") ?? "");
  });
  const names = { metadata_document: "Public client metadata (recommended)", dynamic: "Register a native client", manual: "Use a supplied client ID" };
  return <Show when={props.client.configuration}>{(configuration) => <div class="remote-tools__client-configuration">
    <Show when={props.client.state === "issuer_selection"} fallback={<>
      <h5>Client identity</h5>
      <p>Service: {configuration().issuer}. Choose how this service identifies Branespace. Account sign-in follows this step.</p>
      <label>Client setup method
        <select aria-label="Client setup method" disabled={props.locked} value={method()}
          onChange={event => setMethod(event.currentTarget.value as ReturnType<typeof method>)}>
          <For each={configuration().methods}>{item => <option value={item}>{names[item]}</option>}</For>
        </select>
      </label>
      <Show when={method() === "metadata_document"}>
        <label>Public client metadata URL
          <input type="url" aria-label="Public client metadata URL" value={metadataUri()} disabled={props.locked}
            onInput={event => setMetadataUri(event.currentTarget.value)} />
        </label>
        <p>The provider reads this public application description. Sign-in returns to Branespace on this computer.</p>
      </Show>
      <Show when={method() === "manual"}>
        <label>Public client ID
          <input aria-label="Public client ID" value={clientId()} disabled={props.locked}
            onInput={event => setClientId(event.currentTarget.value)} />
        </label>
        <p>Use the client ID supplied by this service for a native application with PKCE. This field is not a client secret.</p>
      </Show>
      <label>Requested permissions (scopes)
        <input aria-label="Requested OAuth scopes" value={scopes()} disabled={props.locked}
          onInput={event => setScopes(event.currentTarget.value)} />
      </label>
      <p>Space-separated scope names supplied by the service. Leave empty if the provider chooses permissions during sign-in.</p>
      <UiAsyncButton class="system-action" type="button" disabled={props.locked || (method() === "manual" && !clientId().trim()) || (method() === "metadata_document" && !metadataUri().trim())}
        onClick={() => props.onContinue({ method: method(), client_id: method() === "manual" ? clientId().trim() : null,
          metadata_uri: metadataUri().trim(), scopes: scopes().trim() ? scopes().trim().split(/\s+/) : [] })}>Review client setup</UiAsyncButton>
    </>}>
      <h5>Choose the sign-in service</h5>
      <p>This MCP server supports multiple authorization servers. Choose the one that manages your account.</p>
      <label>Authorization server
        <select aria-label="Authorization server" value={issuer()} disabled={props.locked} onChange={event => setIssuer(event.currentTarget.value)}>
          <option value="">Choose a service</option>
          <For each={configuration().issuers}>{item => <option value={item}>{item}</option>}</For>
        </select>
      </label>
      <UiAsyncButton class="system-action" type="button" disabled={props.locked || !issuer()} onClick={() => props.onContinue({issuer: issuer()})}>Use this sign-in service</UiAsyncButton>
    </Show>
    <UiAsyncButton class="system-action system-action--quiet" type="button" disabled={props.locked} onClick={() => props.onContinue({ cancel: true })}>Cancel setup</UiAsyncButton>
  </div>}</Show>;
}
