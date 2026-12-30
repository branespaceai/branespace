import { Accordion, Button, Icon, type IconName } from "@brane-uikit";
import { For, Match, Show, Switch, createMemo, createSignal, type JSX } from "solid-js";
import type { AgentRunAuthorityGrantKind, ModelOnlyRunAuthority } from "../../../contracts/agents/agentic";
import { authorityGrantLabel, summaryCallDisclosure } from "../../../modules/agentic/profiles/presentation";
import { egressLabel } from "../../permissions/RelevancePermissionPresentation";
import { UiAlert, UiAsyncButton, UiKeyValueTable, UiLoadingIndicator } from "../../ui/UiPrimitives";
import type { OnboardingWizardViewModel } from "./OnboardingWizardView";
import type { OnboardingAccessRow } from "./onboardingAccessRows";

type Model = OnboardingWizardViewModel;
type RelatedDecision = Exclude<OnboardingAccessRow, { kind: "profile" }>;
const icons: Record<OnboardingAccessRow["kind"], IconName> = { profile: "message", query: "search", embedding: "cpu", index: "layers" };

function name(model: Model, id: string): string {
  const snapshot = model.snapshot();
  const provider = snapshot?.providers.find(item => [item.modelProviderId, item.embeddingProviderId, item.pluginId].includes(id));
  const module = model.moduleName?.(id);
  return provider?.label ?? (module && module !== id ? module : snapshot?.foundations.find(item => item.pluginId === id)?.label ?? id);
}

function embeddingProvider(model: Model, decision: Extract<OnboardingAccessRow, { kind: "embedding" }>) {
  const id = decision.route.embeddingPermission?.providerId ?? decision.route.embeddingRecipientId;
  return id ? name(model, id) : "the embedding model";
}

function title(model: Model, decision: OnboardingAccessRow) {
  switch (decision.kind) {
    case "profile": {
      const provider = model.profileAuthorization.authority()?.modelProviderId ?? model.snapshot()?.defaultInference?.providerId;
      return provider ? `Chat with ${name(model, provider)}` : "Conversation profile";
    }
    case "query": return model.permissionReview.rows().filter(row => row.kind === "query").length === 1
      ? "Find related items while chatting" : `Find related items from ${name(model, decision.route.sourcePluginId)}`;
    case "embedding": {
      const permission = decision.route.embeddingPermission;
      const material = permission ? permission.includesImages ? "text and images" : "text" : "items";
      return `Use ${embeddingProvider(model, decision)} to match similar ${material}`;
    }
    case "index": return `Index ${name(model, decision.route.sourcePluginId)}`;
  }
}

function rowState(model: Model, decision: OnboardingAccessRow, expanded: boolean) {
  if (model.permissionReview.commandError()?.key === decision.key) return "Check status";
  if (decision.allowed) return "Allowed";
  if (decision.kind === "index" && decision.prerequisite) return "Needs model access";
  if (decision.kind === "index" && decision.route.settingsReview) return "Review settings";
  if ((decision.kind === "profile" && model.profileAuthorization.error() && !model.profileAuthorization.authority())
      || ((decision.kind === "index" || decision.kind === "query") && decision.route.state === "unavailable")) return "Unavailable";
  return expanded ? "In review" : "To review";
}

function rowId(key: string) { return `onboarding-permission-${key}`; }

export function OnboardingPermissionsStep(props: { model: Model }) {
  const model = props.model, review = model.permissionReview;
  // Key the controls by decision identity so a projection refresh preserves keyboard focus.
  const keys = createMemo(() => review.rows().map(item => item.key));
  return <section class="onboarding__panel permission-review" aria-labelledby="onboarding-step-permissions">
    <header class="onboarding__panel-heading permission-review__heading">
      <h3 id="onboarding-step-permissions">Review permissions</h3>
      <Show when={model.chatOnly()}><p>Your text chat profile is saved. Computer commands are off for this profile.</p></Show>
      <span role="status" aria-live="polite">{review.commandError() ? "Refresh to check progress"
        : !model.profileAuthorization.authority() && model.busy() ? "Checking permissions…"
        : model.profileAuthorization.authority() && !review.readIssue() ? `${review.rows().filter(item => item.allowed).length} of ${keys().length} decisions complete` : undefined}</span>
    </header>
    <div class="permission-review__list"><For each={keys()}>{(key, index) => {
      const row = () => review.rows().find(item => item.key === key)!;
      const expanded = () => review.current()?.key === key;
      const id = rowId(key);
      return <>
        <Show when={index() === 1}><h4>Related items</h4></Show>
        <article class="permission-review__item" data-expanded={expanded()} data-allowed={row().allowed}>
          <Button variant="quiet" class="permission-review__row" id={id}
            aria-expanded={expanded()} aria-controls={id + "-details"} disabled={model.busy()}
            onClick={() => review.select(key)}>
            <Icon name={row().allowed ? "check" : icons[row().kind]} />
            <strong>{title(model, row())}</strong><small>{rowState(model, row(), expanded())}</small>
          </Button>
          <section class="permission-review__body" id={id + "-details"} aria-labelledby={id} hidden={!expanded()}>
            <Show when={expanded()}>
              <Show when={row().kind === "profile"} fallback={<RelatedDetails model={model} decision={row() as RelatedDecision} />}>
                <Show when={model.profileAuthorization.authority()}>{authority => <ProfileDetails model={model} authority={authority()} />}</Show>
                <Show when={model.profileAuthorization.error()}>{text => <UiAlert severity="warning">{text()}</UiAlert>}</Show>
              </Show>
            </Show>
          </section>
        </article>
      </>;
    }}</For></div>
    <Show when={model.profileAuthorization.busy()}><UiLoadingIndicator label="Checking current profile permissions…" variant="linear" /></Show>
    <Show when={!review.busy() && review.readIssue()}>{issue => <UiAlert severity="warning">{issue()}</UiAlert>}</Show>
    <Show when={review.commandError()}>{error => <UiAlert severity="error">{error().message}</UiAlert>}</Show>
    <Show when={review.ready()}><p class="permission-review__ready" role="status">{model.chatOnly() ? "Ready for chat" : "Your permissions are ready. Related items appear as indexing completes."}</p></Show>
  </section>;
}

function ExactPermissions(props: { label: string; children: JSX.Element }) {
  return <Accordion class="br-accordion permission-review__exact" collapsible>
    <Accordion.Item class="br-accordion__item" value="scope">
      <Accordion.Header class="br-accordion__heading">
        <Accordion.Trigger class="br-accordion__trigger">{props.label}<Icon name="chevron" /></Accordion.Trigger>
      </Accordion.Header>
      <Accordion.Content class="br-accordion__content"><UiKeyValueTable label="Exact permission scope" compact>
        {props.children}
      </UiKeyValueTable></Accordion.Content>
    </Accordion.Item>
  </Accordion>;
}

function Fact(props: { label: string; value?: string }) {
  return <Show when={props.value}>{value => <tr><th scope="row">{props.label}</th><td>{value()}</td></tr>}</Show>;
}

function ProfileDetails(props: { model: Model; authority: ModelOnlyRunAuthority }) {
  const grants = () => props.authority.requiredGrants;
  const recipients = createMemo(() => {
    const groups = new Map<string, { provider: string; model: string; egress: string; uses: AgentRunAuthorityGrantKind[] }>();
    for (const grant of grants()) {
      if (grant.kind === "context_compaction") continue;
      const provider = "providerId" in grant ? grant.providerId : props.authority.modelProviderId;
      const model = "modelId" in grant ? grant.modelId : props.authority.modelId;
      const egress = "dataEgressClass" in grant ? grant.dataEgressClass : props.authority.dataEgressClass;
      const key = JSON.stringify([provider, model, egress]);
      const group = groups.get(key);
      if (group) group.uses.push(grant.kind);
      else groups.set(key, { provider, model, egress, uses: [grant.kind] });
    }
    return Array.from(groups.values());
  });
  return <>
    <For each={recipients()}>{grant => <p><strong>{name(props.model, grant.provider)} · {grant.model} · {egressLabel(grant.egress)}</strong>
      {grant.uses.includes("conversation_history") ? "Receives conversation history for context."
        : grant.uses.includes("leaf_model") ? "Receives your prompt to generate a reply." : ""}
      {grant.uses.includes("memory_retention") && " Selects details to remember."}
      {grant.uses.includes("compaction_summary") && ` ${summaryCallDisclosure(grant.egress)}`}
      {grant.uses.includes("memory_embedding") && " Processes memory text for recall."}
      {grant.uses.includes("web_search") && " Receives search queries when the profile uses web search."}
      {grant.uses.includes("image_generation") && " Receives image requests when the profile uses image generation."}</p>}</For>
    <Show when={grants().some(grant => grant.kind === "context_compaction")}><p>Branespace keeps private conversation summaries in your selected database.</p></Show>
    <ExactPermissions label="View exact permissions">
      <Fact label="Profile" value={props.model.profileAuthorization.name()} />
      <Fact label="Model recipient" value={props.authority.modelProviderId} />
      <Show when={grants().some(grant => grant.kind === "conversation_history")}>
        <Fact label="Conversation history" value="Prior requests, including failed and cancelled turns, and completed replies." />
      </Show>
      <Fact label="Profile binding" value={props.authority.bindingDigest} />
      <For each={grants()}>{grant => <tr><th scope="row">{authorityGrantLabel(grant.kind)}</th><td>
        {"providerId" in grant && <>{grant.providerId} · {grant.modelId} · {egressLabel(grant.dataEgressClass)}<br /></>}
        {grant.state === "active" ? "Allowed" : grant.state === "revoked" ? "Revoked" : "Permission needed"} · <code>{grant.authorityScopeDigest}</code>
      </td></tr>}</For>
      <Fact label="Duration" value="Each permission lasts until you revoke it or its binding changes." />
      <Fact label="Attachments" value="Selected files may require additional authorization." />
    </ExactPermissions>
  </>;
}

function RelatedDetails(props: { model: Model; decision: RelatedDecision }) {
  const row = () => props.decision;
  const route = () => row().route;
  const source = () => name(props.model, route().sourcePluginId);
  const query = () => { const item = row(); return item.kind === "query" ? item.route : undefined; };
  const maintenance = () => { const item = row(); return item.kind !== "query" ? item.route : undefined; };
  const embedding = () => { const item = row(); return item.kind === "embedding" ? item : undefined; };
  const permission = () => maintenance()?.embeddingPermission;
  const destination = () => route().destinationId ? name(props.model, route().destinationId!) : undefined;
  return <>
    <Switch>
      <Match when={embedding()}>{item => <p>
        <strong>{permission() ? name(props.model, permission()!.callerPluginId) + " → " : ""}{embeddingProvider(props.model, item())}
          {permission() && ` · ${permission()!.modelId}`} · {egressLabel(permission()?.dataEgressClass ?? maintenance()?.embeddingDataEgressClass)}</strong>
        {permission() ? `Processes ${permission()!.includesImages ? "text and generated images" : "text"} to find items with similar meaning.` : "Model access for related items is already allowed."}
        {" "}Background indexing has a separate permission.</p>}</Match>
      <Match when={row().kind === "index" && permission()}>
        <p>Review embedding access first. Core can then show the exact indexing destination for {source()}.</p>
      </Match>
      <Match when={maintenance()?.settingsReview}>{settings => <p><strong>{name(props.model, settings().pluginId)} needs a settings review</strong>
        Open its settings, review the change from {settings().savedVersion} to {settings().currentVersion}, and save. Then refresh permissions here.</p>}</Match>
      <Match when={route().state === "unavailable"}>
        <p>This permission is unavailable. Check the plugin and its data location in Settings, then refresh permissions.</p>
        <Show when={props.model.snapshot()?.defaultEmbedding?.providerKey === "ollama"}>
          <p>If Ollama is unavailable, start it at the configured address and refresh permissions. To review local setup, choose Finish later and reopen setup from System → Settings. Go to Inference and select Ollama.</p>
        </Show>
      </Match>
      <Match when={query()}>{item => <p><strong>Related-item search · {egressLabel(item().dataEgressClass)}</strong>
        Sends {item().disclosureClass === "query_vector" ? "a derived query vector" : "selected conversation content"} to {destination()} to rank records from {source()}.
        Later conversations can use this same permission.</p>}</Match>
      <Match when={maintenance()}>{item => <p><strong>Background indexing · {source()}</strong>
        Reads eligible source records and maintains the index at {destination()} ({egressLabel(item().dataEgressClass)}).
        {item().embeddingRecipientId && ` Embeddings go to ${name(props.model, item().embeddingRecipientId!)} (${egressLabel(item().embeddingDataEgressClass)}).`}
        {" "}Work can start as soon as you allow it.</p>}</Match>
    </Switch>
    <ExactPermissions label="View exact permission">
      <Fact label="Source" value={embedding()?.sources.join(", ") ?? route().sourcePluginId} />
      <Fact label="Source authority" value={route().authorityId} /><Fact label="Data location" value={route().authorityModeId} />
      <Show when={query()}>{item => <>
        <Fact label="Conversation" value={props.model.permissionReview.focus()?.sessionId} /><Fact label="Turn" value={props.model.permissionReview.focus()?.turnId} />
        <Fact label="Route kind" value={item().routeKind} /><Fact label="Material" value={item().disclosureClass} />
      </>}</Show>
      <Show when={!embedding()}>
        <Fact label={query() ? "Ranking destination" : "Index destination"} value={route().destinationId} />
        <Fact label="Data sharing" value={route().dataEgressClass} /><Fact label="Permission scope" value={route().authorityScopeDigest} />
      </Show>
      <Fact label="Model caller" value={permission()?.callerPluginId} />
      <Fact label="Embedding provider" value={permission()?.providerId ?? maintenance()?.embeddingRecipientId} />
      <Fact label="Embedding model" value={permission()?.modelId} />
      <Fact label="Model inputs" value={permission() ? permission()!.includesImages ? "Text and generated images" : "Text" : undefined} />
      <Fact label="Model data sharing" value={permission()?.dataEgressClass ?? maintenance()?.embeddingDataEgressClass} />
      <Fact label="Model permission scope" value={permission()?.authorityScopeDigest} />
      <Fact label="Embedding binding" value={permission()?.bindingDigest ?? maintenance()?.embeddingBindingDigest} />
      <Fact label="Embedding target" value={maintenance()?.embeddingTargetDigest} />
      <Fact label="Reported reason" value={route().reasonCode} />
      <Fact label="Duration" value="Until you revoke access or the permission binding changes." />
    </ExactPermissions>
  </>;
}

export function OnboardingPermissionFooter(props: { model: Model }) {
  const model = props.model, review = model.permissionReview;
  const [pendingLabel, setPendingLabel] = createSignal<string>();
  const action = createMemo(() => {
    const row = review.current();
    if (review.ready()) return { label: "Finish setup", run: model.complete };
    if (row?.kind === "profile" && !row.allowed) {
      return model.profileAuthorization.authority()
        ? { label: "Allow conversation profile", run: () => review.allow(row) }
        : { label: "Refresh profile permissions", run: () => model.profileAuthorization.refresh() };
    }
    if (review.commandError() || !row || (row.allowed && review.readIssue())) {
      return { label: "Refresh permissions", run: () => review.refresh() };
    }
    if (row.allowed) return { label: "Review next permission", run: () => review.select(undefined) };
    if (row.kind === "index" && row.prerequisite) return { label: "Review embedding access", run: () => review.select(row.prerequisite) };
    if (row.kind === "embedding") return { label: `Allow ${embeddingProvider(model, row)} to process ${row.route.embeddingPermission?.includesImages ? "text and images" : "text"}`, run: () => review.allow(row) };
    if ((row.kind === "query" || row.kind === "index") && row.route.state === "permission_needed") {
      return { label: row.kind === "query" ? "Allow related-item search" : "Allow background indexing", run: () => review.allow(row) };
    }
    return { label: "Refresh permissions", run: () => review.refresh() };
  });
  async function act() {
    if (model.busy()) return;
    const previous = review.current()?.key;
    const command = action();
    setPendingLabel(command.label);
    model.clearPermissionNotice();
    try { await command.run(); }
    finally { setPendingLabel(undefined); }
    const next = review.current()?.key;
    if (next && previous !== next) document.getElementById(rowId(next))?.focus();
  }
  return <div class="onboarding__footer permission-review__footer">
    <Show when={!review.ready() && pendingLabel() !== "Finish setup"}><Button variant="secondary" disabled={model.busy()} onClick={model.confirmClose}>Finish later</Button></Show>
    <UiAsyncButton variant="primary" disabled={model.busy()} onClick={act}>{pendingLabel() ?? action().label}</UiAsyncButton>
  </div>;
}
