import { ConnectionDisclosure } from "./ConnectionControls";
import { UiAlert, UiKeyValueTable } from "../../ui/UiPrimitives";
import { For, Show, createMemo } from "solid-js";
import type { OAuthClientSetupView, OAuthReview } from "../../../contracts/connections/oauthConnections";

export function OAuthClientReviewContent(props: { review: OAuthClientSetupView }) {
  const lines = createMemo(() => props.review.display_text.split("\n"));
  const rows = createMemo((): [string, string][] | undefined => {
    const labels = ["Issuer", "Resource", "Callback", "Authentication", "Requested scopes"];
    if (lines().length !== 7 || !labels.every((label, index) => lines()[index + 1].startsWith(label + ": "))) return;
    const value = (index: number) => lines()[index + 1].slice(labels[index].length + 2);
    const scopes = value(4);
    return [["Sign-in service", value(0)], ["MCP server", value(1)],
      ["Account permissions", scopes === "(none named; review permissions at the provider)." ? "Choose at sign-in" : scopes]];
  });
  return <Show when={rows()} fallback={<p class="remote-tools__client-text">{props.review.display_text}</p>}>{fields => <>
    <p>{lines()[0]}</p>
    <UiKeyValueTable label="Client identity" compact>
      <For each={fields()}>
        {([label, value]) => <tr><th scope="row">{label}</th><td>{value}</td></tr>}
      </For>
    </UiKeyValueTable>
    <ConnectionDisclosure title="Technical details">
      <pre class="remote-tools__review-text">{props.review.display_text}</pre>
    </ConnectionDisclosure>
  </>}</Show>;
}

/** A readable projection of the exact signed review; full evidence stays available. */
export function OAuthApprovalContent(props: { review: OAuthReview }) {
  const summary = createMemo(() => summarize(props.review));
  return <>
    <Show when={summary()} fallback={<pre class="remote-tools__review-text">{props.review.display_text}</pre>}>{(view) => <>
      <p>{view().description}</p>
      <UiKeyValueTable label="Sign-in review" compact>
        <For each={view().fields}>{([label, value]) => <tr><th scope="row">{label}</th><td>{value}</td></tr>}</For>
      </UiKeyValueTable>
      <Show when={view().fixedPermissionLimit}><UiAlert severity="warning">
        Only the listed permissions will be accepted. If the service grants additional permissions, sign-in will be rejected.
      </UiAlert></Show>
      <Show when={view().replacement}><p>This replaces the previous sign-in. Existing tool access will need a fresh review.</p></Show>
    </>}</Show>
    <ConnectionDisclosure title="Technical details">
      <Show when={summary()}><pre class="remote-tools__review-text">{props.review.display_text}</pre></Show>
      <p>Verification fingerprint <code>{props.review.fingerprint}</code></p>
    </ConnectionDisclosure>
  </>;
}

function summarize(review: OAuthReview) {
  try {
    const start = review.display_text.indexOf("\n{\n"), end = review.display_text.lastIndexOf("\n}\n");
    if (start < 0 || end <= start) return;
    const doc = JSON.parse(review.display_text.slice(start + 1, end + 2));
    if (doc.schema_id !== review.rendering_schema_id || doc.schema_version !== 1 ||
        doc.review?.approval_id !== review.approval_id || doc.review?.operation_id !== review.operation_id ||
        doc.review?.phase !== review.phase) return;
    const client = doc.registration_record;
    const fields: [string, string][] = [["MCP server", client.protected_resource]];
    let description: string;
    if (review.phase === "metadata_discovery") {
      description = "Allow Branespace to read the public settings for this sign-in.";
      fields.push(["Resource metadata", doc.metadata_urls.protected_resource], ["Service metadata", doc.metadata_urls.authorization_server]);
    } else {
      if (!Array.isArray(doc.requested_scopes) || !doc.requested_scopes.every((scope: unknown) => typeof scope === "string") ||
          typeof doc.allow_refresh !== "boolean") return;
      description = "Sign in with the service to authorize this MCP server. Branespace saves the resulting credential on this device.";
      fields.push(["Sign-in page", doc.network_binding.endpoints.authorization_endpoint.uri],
        ["Token service", doc.network_binding.endpoints.token_endpoint.uri],
        [doc.requested_scopes.length ? "Fixed permission limit" : "Permission selection", doc.requested_scopes.length ? doc.requested_scopes.join(", ") : "Choose permissions on the service’s sign-in page."],
        ["Automatic refresh", doc.allow_refresh ? "Allowed for these permissions" : "Off"]);
    }
    if (fields.some(([, value]) => typeof value !== "string" || value.length === 0)) return;
    return { fields, description, replacement: doc.operation_kind === "reauthorize",
      fixedPermissionLimit: review.phase === "browser_ceremony" && doc.requested_scopes.length > 0 };
  } catch { return; }
}
