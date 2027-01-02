import { Accordion, Button, Icon } from "@brane-uikit";
import { Show, createEffect, createSignal } from "solid-js";
import type { RelevanceAuthorizationFocus } from "../../contracts/relevance/relevanceAuthorizations";
import { UiAlert, UiKeyValueTable } from "../ui/UiPrimitives";
import { PermissionState, egressLabel, permissionKindLabel, type PermissionRoute } from "./RelevancePermissionPresentation";

export function RelevancePermissionDetails(props: {
  selection: PermissionRoute;
  moduleName: string;
  settingsModuleName?: string;
  focus: RelevanceAuthorizationFocus | undefined;
  reviewing: boolean;
  reviewDisabled: boolean;
  onReviewSaved: () => void;
}) {
  const [expanded, setExpanded] = createSignal<string[]>([]);
  const route = () => props.selection.route;
  const query = () => props.selection.kind === "query" ? props.selection.route : undefined;
  const maintenance = () => props.selection.kind === "maintenance" ? props.selection.route : undefined;
  createEffect(() => { if (props.reviewing) setExpanded(["technical"]); });

  return <div class="relevance-permission-details">
    <UiKeyValueTable label="Permission details" compact>
      <tr><th scope="row">Module</th><td>{props.moduleName}</td></tr>
      <tr><th scope="row">Permission</th><td>{permissionKindLabel(props.selection.kind)}</td></tr>
      <tr><th scope="row">Status</th><td><PermissionState state={route().state} embeddingNeeded={!!maintenance()?.embeddingPermission} settingsReviewNeeded={!!maintenance()?.settingsReview} /></td></tr>
      <Show when={maintenance()?.embeddingPermission}>{permission => <>
        <Fact label="Relevance module" value={permission().callerPluginId} code />
        <Fact label="Embedding provider" value={permission().providerId} code />
        <Fact label="Embedding model" value={permission().modelId} code />
        <Fact label="Embedding inputs" value={permission().includesImages ? "Text and generated images" : "Text"} />
        <Fact label="Embedding data sharing" value={egressLabel(permission().dataEgressClass)} />
      </>}</Show>
      <Show when={route().authorityId}><Fact label="Source authority" value={route().authorityId} code /></Show>
      <Fact label="Data location" value={route().authorityModeId} code />
      <Fact label={props.selection.kind === "query" ? "Ranking destination" : "Index destination"} value={route().destinationId} code />
      <Show when={route().dataEgressClass}><Fact label={props.selection.kind === "query" ? "Data sharing" : "Index data sharing"} value={egressLabel(route().dataEgressClass)} /></Show>
      <Show when={maintenance()}>{item => <>
        <Fact label="Embedding recipient" value={item().embeddingRecipientId} code />
        <Show when={item().embeddingDataEgressClass}><Fact label="Embedding data sharing" value={egressLabel(item().embeddingDataEgressClass)} /></Show>
      </>}</Show>
    </UiKeyValueTable>
    <Show when={query()?.disclosureClass}>
      <div class="relevance-permission-disclosure" aria-label="Conversation data disclosure">
        <strong>{query()?.disclosureClass === "query_content" ? "Conversation content for ranking" : "A derived query vector for ranking"}</strong>
        <p>{query()?.disclosureClass === "query_content"
          ? "This route sends selected conversation material to the ranking destination shown above."
          : "This route sends a derived query vector, not raw conversation content, to the ranking destination shown above."}</p>
        <p>{route().dataEgressClass === "local_process"
          ? "The declared ranking destination runs on this device."
          : route().dataEgressClass === "external_provider" || route().dataEgressClass === "user_owned_remote"
            ? "This data leaves this device for the declared recipient."
            : "Review the declared data-sharing class above before authorizing this destination."} Authorization applies to this exact source, purpose, and destination until revoked or its binding changes. It can be used by later conversations with the same scope.</p>
      </div>
    </Show>
    <Show when={maintenance() && route().authorityScopeDigest}>
      <div class="relevance-permission-disclosure" aria-label="Indexing data disclosure">
        <strong>Source records and embedding access</strong>
        <p>Branespace may read this source's selected corpus and send its declared semantic material to the exact embedding recipient shown above. Model access alone does not authorize indexing.</p>
        <p>Index storage and embedding requests have separate destinations. The data-sharing values above describe each one.</p>
      </div>
    </Show>
    <Show when={maintenance()?.embeddingPermission}>
      <UiAlert severity="warning" title="Embedding model permission needed">
        The relevance module needs access to the embedding model shown above before semantic indexing can be authorized.
        <p>{maintenance()?.embeddingPermission?.includesImages ? "Text and generated image content sent for embedding go to this provider." : "Text sent for embedding goes to this provider."} Authorizing model access is separate from allowing this source to be indexed.</p>
      </UiAlert>
    </Show>
    <Show when={maintenance()?.settingsReview}>{review =>
      <UiAlert severity="warning" title="Review settings after the plugin update">
        {props.settingsModuleName ?? review().pluginId} has saved settings for version {review().savedVersion};
        the active plugin is version {review().currentVersion}.
        <p>Open its module settings, review and save them, then refresh semantic indexing permissions. Saving settings does not grant permission to index your data.</p>
      </UiAlert>
    }</Show>
    <Show when={route().state === "unavailable" && !maintenance()?.embeddingPermission && !maintenance()?.settingsReview}>
      <UiAlert severity="warning" title="Permission route unavailable">
        This source is not ready to accept permission changes. Check its plugin and data-location setup, then refresh permissions.
        <Show when={route().reasonCode}><p class="relevance-permission-reason">Reported reason: <code>{route().reasonCode}</code></p></Show>
      </UiAlert>
    </Show>
    <Show when={route().state === "not_declared" || route().state === "not_participating"}>
      <p class="relevance-permission-explanation">{route().state === "not_declared"
        ? "This module does not declare a relevance route. There is no permission to grant."
        : "This source does not participate in ranking for the selected data location. There is no permission to grant."}</p>
    </Show>
    <Accordion class="br-accordion" multiple collapsible value={expanded()} onChange={setExpanded}>
      <Accordion.Item class="br-accordion__item" value="technical">
        <Accordion.Header class="br-accordion__heading"><Accordion.Trigger class="br-accordion__trigger">Exact scope and technical details<Icon name="plus" /></Accordion.Trigger></Accordion.Header>
        <Accordion.Content class="br-accordion__content">
          <UiKeyValueTable label="Exact permission scope" compact>
            <Fact label="Module ID" value={route().sourcePluginId} code />
            <Show when={query()}>
              <Fact label="Conversation" value={props.focus?.sessionId} code />
              <Fact label="Turn" value={props.focus?.turnId} code />
              <Fact label="Route kind" value={query()?.routeKind} code />
              <Fact label="Disclosure class" value={query()?.disclosureClass} code />
            </Show>
            <Fact label="Data egress" value={route().dataEgressClass} code />
            <Show when={maintenance()}>{item => <>
              <Fact label="Model permission scope" value={item().embeddingPermission?.authorityScopeDigest} code />
              <Fact label="Selected model binding" value={item().embeddingPermission?.bindingDigest} code />
              <Fact label="Embedding egress" value={item().embeddingDataEgressClass} code />
              <Fact label="Embedding target" value={item().embeddingTargetDigest} code />
              <Fact label="Embedding binding" value={item().embeddingBindingDigest} code />
            </>}</Show>
            <Fact label="Exact scope" value={route().authorityScopeDigest} code />
          </UiKeyValueTable>
        </Accordion.Content>
      </Accordion.Item>
      <Show when={!props.reviewing && (maintenance()?.embeddingPermission || (route().state === "permission_needed" && route().authorityScopeDigest))}>
        <Accordion.Item class="br-accordion__item" value="restore">
          <Accordion.Header class="br-accordion__heading"><Accordion.Trigger class="br-accordion__trigger">After restoring a backup<Icon name="plus" /></Accordion.Trigger></Accordion.Header>
          <Accordion.Content class="br-accordion__content">
            <Show when={maintenance()?.embeddingPermission} fallback={<>
              <p>If you restored this workspace, revoke any saved permission for this scope before authorizing it again.</p>
              <Button variant="quiet" disabled={props.reviewDisabled} onClick={props.onReviewSaved}>Review saved permission</Button>
            </>}>
              <p>Check <strong>Model permission scope</strong> under <strong>Exact scope and technical details</strong> before revoking a saved permission. Revoking it affects everyone using that scope.</p>
              <Show when={maintenance()?.embeddingPermission?.includesImages} fallback={
                <>
                  <p>After a provider update, the same model name can refer to a different permission. For a compatible saved text index, check <code>model-embedding authority revoke --help</code> and use <code>--restored-index-source</code> with the <strong>Module ID</strong> above.</p>
                  <p>Checking the model may contact its provider. Compare the terminal’s <code>authority_scope_digest</code> with <strong>Model permission scope</strong>. If the review is unavailable or they differ, stop. Omitting the source option can revoke a different permission.</p>
                  <p>If the result is unknown, do not repeat the revoke. In the same workspace, use <code>model-embedding authority inspect --help</code> to check the original caller and scope. This panel can still show <strong>Model permission needed</strong> after revocation.</p>
                </>
              }>
                <p>This permission includes images. Do not use the text embedding command to revoke it.</p>
              </Show>
            </Show>
          </Accordion.Content>
        </Accordion.Item>
      </Show>
    </Accordion>
  </div>;
}

function Fact(props: { label: string; value?: string; code?: boolean }) {
  return <Show when={props.value}><tr><th scope="row">{props.label}</th><td>
    <Show when={props.code} fallback={props.value}><code>{props.value}</code></Show>
  </td></tr></Show>;
}
