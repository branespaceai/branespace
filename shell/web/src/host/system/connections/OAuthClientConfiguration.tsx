import { Show, createEffect, createSignal } from "solid-js";
import { UiAsyncButton } from "../../ui/UiPrimitives";
import type { OAuthClientSetupInput, OAuthClientSetupView } from "../../../contracts/connections/oauthConnections";

import { ConnectionSelect, ConnectionTextField } from "./ConnectionControls";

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
      <ConnectionSelect label="Client setup method" value={method()} disabled={props.locked}
        onChange={value => setMethod(value as ReturnType<typeof method>)}
        options={configuration().methods.map(item => ({ value: item, label: names[item] }))} />
      <Show when={method() === "metadata_document"}>
        <ConnectionTextField label="Public client metadata URL" type="url" required
          value={metadataUri()} disabled={props.locked} onChange={setMetadataUri} />
        <p>The provider reads this public application description. Sign-in returns to Branespace on this computer.</p>
      </Show>
      <Show when={method() === "manual"}>
        <ConnectionTextField label="Public client ID" required value={clientId()} disabled={props.locked} onChange={setClientId}
          help="Use the client ID supplied by this service for a native application with PKCE. This field is not a client secret." />
      </Show>
      <ConnectionTextField label="Requested OAuth scopes" value={scopes()} disabled={props.locked} onChange={setScopes}
        help="Space-separated scope names supplied by the service. Leave empty if the provider chooses permissions during sign-in." />
      <UiAsyncButton variant="primary" class="system-action" type="button" disabled={props.locked || (method() === "manual" && !clientId().trim()) || (method() === "metadata_document" && !metadataUri().trim())}
        onClick={() => props.onContinue({ method: method(), client_id: method() === "manual" ? clientId().trim() : null,
          metadata_uri: metadataUri().trim(), scopes: scopes().trim() ? scopes().trim().split(/\s+/) : [] })}>Review client setup</UiAsyncButton>
    </>}>
      <h5>Choose the sign-in service</h5>
      <p>This MCP server supports multiple authorization servers. Choose the one that manages your account.</p>
      <ConnectionSelect label="Authorization server" value={issuer()} disabled={props.locked} onChange={setIssuer}
        placeholder="Choose a service" options={configuration().issuers.map(item => ({ value: item, label: item }))} />
      <UiAsyncButton variant="primary" class="system-action" type="button" disabled={props.locked || !issuer()} onClick={() => props.onContinue({issuer: issuer()})}>Use this sign-in service</UiAsyncButton>
    </Show>
    <UiAsyncButton variant="quiet" class="system-action system-action--quiet" type="button" disabled={props.locked} onClick={() => props.onContinue({ cancel: true })}>Cancel setup</UiAsyncButton>
  </div>}</Show>;
}
