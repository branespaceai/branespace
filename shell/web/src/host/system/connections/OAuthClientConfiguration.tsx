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
  const [scopeChoice, setScopeChoice] = createSignal("named");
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
    setScopeChoice(current.configuration?.scopes.length ? "named" : "provider");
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
      <ConnectionSelect label="Sign-in permissions" value={scopeChoice()} disabled={props.locked}
        onChange={setScopeChoice} options={[
          { value: "named", label: "Request specific permissions" },
          { value: "provider", label: "Choose permissions on the service’s sign-in page" },
        ]} />
      <Show when={scopeChoice() === "named"} fallback={<p>Review and choose permissions on the service’s sign-in page. Branespace will use the permissions you authorize there.</p>}>
        <ConnectionTextField label="Requested OAuth scopes" value={scopes()} disabled={props.locked} onChange={setScopes} required
          help="Space-separated permission names. The service must not return extra permissions beyond the next sign-in review." />
      </Show>
      <UiAsyncButton variant="primary" class="system-action" type="button" disabled={props.locked || (scopeChoice() === "named" && !scopes().trim()) || (method() === "manual" && !clientId().trim()) || (method() === "metadata_document" && !metadataUri().trim())}
        onClick={() => props.onContinue({ method: method(), client_id: method() === "manual" ? clientId().trim() : null,
          metadata_uri: metadataUri().trim(), scopes: scopeChoice() === "provider" ? [] : scopes().trim().split(/\s+/) })}>Review client setup</UiAsyncButton>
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
