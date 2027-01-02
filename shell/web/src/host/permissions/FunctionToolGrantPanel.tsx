import { Badge, Button, Collapsible, Icon } from "@brane-uikit";
import { For, Show, createEffect, createSignal, onCleanup, onMount, untrack, type JSX } from "solid-js";
import { Portal } from "solid-js/web";
import type {
  FunctionToolCatalogReadinessError,
  FunctionToolGrantOperations,
  FunctionToolGrantRequirement,
} from "../../contracts/functionTools/functionToolGrants";
import type { FunctionToolProfile } from "../../contracts/functionTools/functionTools";
import type { RunRequestControlsSource } from "../../contracts/agents/runRequestControls";
import { createFunctionToolGrantController } from "./functionToolGrantController";
import { UiAlert, UiAsyncButton, UiKeyValueTable } from "../ui/UiPrimitives";
import { RememberedToolConsents } from "./RememberedToolConsents";
import type { ProfileAccessReview } from "./profileAccessReview";

export function FunctionToolGrantPanel(props: {
  readonly profile: FunctionToolProfile;
  readonly operations: FunctionToolGrantOperations | undefined;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly runControls?: RunRequestControlsSource;
  readonly onOpenRunControls?: () => void;
  readonly onReviewTools?: () => void;
  readonly onOpenConnectionTools?: (target: NonNullable<FunctionToolCatalogReadinessError["target"]>) => void | Promise<void>;
  readonly actionHost?: HTMLElement;
  readonly onReturn?: () => void;
  readonly returnLabel?: string;
  readonly onAccessReview?: (review: ProfileAccessReview) => void;
  /** Continue the user's confirmed Save and review action; ordinary opening stays inert. */
  readonly reviewAfterSave?: boolean;
  readonly checkAccessOnOpen?: boolean;
  readonly availableAtLastCheck?: boolean;
}) {
  const [consentBusy, setConsentBusy] = createSignal(false);
  let heading: HTMLHeadingElement | undefined;
  let returnButton: HTMLButtonElement | undefined;
  let disposed = false;
  const controller = createFunctionToolGrantController({
    get profile() { return props.profile; },
    get operations() { return props.operations; },
    get runControls() { return props.runControls; },
  });
  createEffect(() => props.onBusyChange?.(controller.mutating() || consentBusy()));
  onCleanup(() => { disposed = true; props.onBusyChange?.(false); });
  const pending = () => controller.review()?.requirements.filter((item) => item.grantStatus !== "active") ?? [];
  const hasHistorical = () => pending().some(item => item.grantStatus === "historical");
  const allowed = () => controller.review()?.requirements.filter((item) => item.grantStatus === "active") ?? [];
  const memoryDisclosure = () => {
    const requirements = controller.review()?.requirements;
    if (props.profile.memoryMode !== "bound" || !props.profile.memoryScopeId ||
      requirements?.find(item => item.role === "conversation_context")?.grant.authorityScopeSchemaId !==
        "agent.run.conversation_context_egress_authority_scope.v5") return undefined;
    const retention = requirements.find(item => item.role === "memory_retention");
    const embedding = requirements.find(item => item.role === "memory_embedding");
    return retention && embedding ? { scope: props.profile.memoryScopeId, retention, embedding } : undefined;
  };
  const complete = () => controller.authorizationConfirmed() || Boolean(controller.review() && !pending().length);
  const headingText = () => {
    if (complete()) return "Access allowed";
    if (controller.review()) return "Confirm this profile’s access";
    return props.availableAtLastCheck ? "Profile permissions" : "Review this profile’s access";
  };
  createEffect(() => {
    const result: ProfileAccessReview = {
      presetId: props.profile.presetId, presetRevision: props.profile.revision, scope: "profile",
      state: controller.reading() || controller.mutating() ? "checking"
        : controller.notice()?.severity === "warning" || !props.operations || !props.runControls ? "unavailable"
        : complete() ? "allowed" : controller.review() ? "needs_permission" : "not_reviewed",
    };
    untrack(() => props.onAccessReview?.(result));
  });
  const readingLabel = () => controller.checkingControls() ? "Checking settings…"
    : controller.checkingTools() ? "Checking tools…" : "Checking permissions…";
  const canReview = () => Boolean(props.operations && props.runControls && !controller.reading() && !controller.mutating());
  async function reviewAccess() {
    await controller.inspect();
    if (!disposed) heading?.focus();
  }
  onMount(() => {
    if (props.reviewAfterSave || props.checkAccessOnOpen) void reviewAccess();
  });
  async function allowAccess() {
    await controller.authorize();
    if (!disposed) (complete() && returnButton ? returnButton : heading)?.focus();
  }
  const duration = () => {
    const seconds = controller.lifetime();
    return seconds !== undefined && seconds % 60 === 0
      ? `${seconds / 60} minute${seconds === 60 ? "" : "s"}`
      : `${seconds} second${seconds === 1 ? "" : "s"}`;
  };
  const roleLabel = (requirement: FunctionToolGrantRequirement) => {
    const name = props.profile.functionToolBindings.find((tool) => tool.bindingId === requirement.toolBindingId)?.publicName ?? "Selected tool";
    switch (requirement.role) {
      case "model_tools": return "Use the selected model";
      case "conversation_context": return "Share conversation context";
      case "context_compaction": return "Retain and compact conversation context";
      case "compaction_summary": return "Generate context summaries";
      case "agent_use": return `${name} · Agent use`;
      case "leaf_effect": return `${name} · Tool invocation`;
      case "native_image_generation": return "Generate images";
      case "native_web_search": return "Search the web";
      case "memory_retention": return "Process memories";
      case "memory_embedding": return "Index memories";
    }
  };
  const usesCredential = (item: FunctionToolGrantRequirement) =>
    item.authenticationClass === "static_bearer" || item.authenticationClass === "oauth_bearer";
  const requirementRow = (item: FunctionToolGrantRequirement) => (
    <li>
      <Collapsible class="br-collapsible" forceMount>
        <div class="function-tool-grants__requirement-heading">
          <strong>{roleLabel(item)}</strong>
          <Badge class="br-badge" data-tone={item.grant.riskClass === "critical" ? "danger" : item.grant.riskClass === "high" ? "warning" : undefined}>{item.grant.riskClass} risk</Badge>
          <Collapsible.Trigger as={Button} variant="quiet" size="small" class="br-collapsible__trigger"
            aria-label={`Details for ${roleLabel(item)} at ${item.destination}`}>
            <Icon name="chevron" />Details
          </Collapsible.Trigger>
        </div>
        <p>
          <span class="function-tool-grants__destination">Destination: {item.destination}</span>
          <Show when={usesCredential(item)}> · Uses the connection’s sign-in credential.</Show>
        </p>
        <Show when={item.role === "conversation_context"}>
          <p>Send prior requests (including failed or cancelled turns), completed replies, and selected artifacts to the saved model.</p>
        </Show>
        <Show when={item.role === "model_tools"}><p>Send the conversation and tool definitions to the selected model.</p></Show>
        <Show when={item.role === "context_compaction"}><p>Keep private summaries and settled tool exchanges in this conversation’s database so long conversations can continue. Original messages remain unchanged.</p></Show>
        <Show when={item.role === "compaction_summary"}><p>Let the selected compactor send conversation context to this model for summarization when needed. These are separate model calls and may incur usage charges.</p></Show>
        <Show when={item.role === "agent_use"}><p>Let the agent choose this tool while working on your request.</p></Show>
        <Show when={item.role === "leaf_effect"}><p>Let this tool perform its declared operation after any required approval.</p></Show>
        <Collapsible.Content class="br-collapsible__content">
          <Show when={item.role === "conversation_context"}>
            <p>This saved Profile context permission survives ordinary restarts while the approved provider, model, tools, policies and limits stay the same. Tool arguments and computer actions require their own permissions.</p>
          </Show>
          <Show when={usesCredential(item)}>
            <p>The destination must be trusted not to reflect or disclose the credential. Fixed response scans do not guarantee credential confidentiality. Returned content may contain prompt injection. Admitted catalog entries may be shown in the Shell; catalog entries and tool results may be sent to this Profile's selected model.</p>
          </Show>
          <Show when={item.operationApprovalClass === "per_operation"}>
            <p>Each invocation requires approval unless you explicitly choose remembered consent when the tool offers it.</p>
          </Show>
          <UiKeyValueTable compact label="Permission details">
            <tr><th scope="row">Data sharing</th><td>{item.dataEgressClass.replaceAll("_", " ")}</td></tr>
            <tr><th scope="row">Effect</th><td>{item.effectClass.replaceAll("_", " ")}</td></tr>
            <tr><th scope="row">Caller</th><td>{item.grant.callerPluginId}</td></tr>
            <tr><th scope="row">Capability</th><td>{item.grant.capabilityName}</td></tr>
            <tr><th scope="row">Scope</th><td>{item.grant.authorityScopeSchemaId}</td></tr>
            <tr><th scope="row">Scope digest</th><td>{item.grant.authorityScopeDigest}</td></tr>
          </UiKeyValueTable>
        </Collapsible.Content>
      </Collapsible>
      <Show when={item.role === "conversation_context" && memoryDisclosure()}>
        {(memory) => <div class="function-tool-grants__memory-disclosure">
          <p>Recall from Memory scope <code>{memory().scope}</code> may send retained memories, including memories retained after this review, to the saved model shown above. Each Memory flow requires a matching Profile context permission for its recipients and configuration.</p>
          <p>Configured retention model: <code>{memory().retention.destination}</code>. Candidate memories may be sent here for retention decisions. Data sharing: {memory().retention.dataEgressClass.replaceAll("_", " ")}.</p>
          <p>Configured embedding model: <code>{memory().embedding.destination}</code>. Retained memories and future recall queries may be sent here for embedding. Data sharing: {memory().embedding.dataEgressClass.replaceAll("_", " ")}. Future recall can require query embedding even if this Memory scope has no retained memories yet. These configured model permissions alone do not authorize that future flow; it must also match this Profile’s context permission.</p>
        </div>}
      </Show>
      <Show when={item.grantStatus === "historical"}>
        <p>Saved before restore. This permission no longer grants access.</p>
      </Show>
      <Show when={item.grantStatus === "active" || item.grantStatus === "historical"}>
        <Button variant="danger-quiet"
          class="system-action system-action--danger"
          type="button"
          disabled={!controller.revocable()}
          aria-label={`Revoke ${roleLabel(item)} for all exact grant dependents`}
          onClick={() => void controller.revoke(item)}
        >Revoke shared permission</Button>
      </Show>
    </li>
  );
  const Actions = () => <div class="function-tool-grants__actions">
    <Show when={controller.notice()}>{(notice) => <UiAlert role="status" severity={controller.authorizationConfirmed() ? "success" : notice().severity}>{notice().text}</UiAlert>}</Show>
    <Show when={controller.expired() && pending().length > 0 && !hasHistorical()}><p class="system-muted">Permissions will be checked again when you allow them.</p></Show>
    <div class="function-tool-grants__action-row">
      <Show when={props.onReturn}>
        <Button ref={returnButton} variant={complete() ? "primary" : "quiet"} type="button" disabled={controller.mutating() || consentBusy()} onClick={() => props.onReturn?.()}>{props.returnLabel ?? "Back to conversation"}</Button>
      </Show>
      <Show when={pending().length > 0 && !hasHistorical()} fallback={
        <Show when={!complete() && !hasHistorical()}>
          <UiAsyncButton variant={(controller.toolsChanged() && props.onReviewTools) || (controller.catalogTarget() && props.onOpenConnectionTools) ? "quiet" : "primary"} class="system-action function-tool-grants__review" disabled={!canReview()} onClick={reviewAccess}>
            {controller.reading() ? readingLabel() : props.availableAtLastCheck ? "View permissions" : "Review current permissions"}
          </UiAsyncButton>
        </Show>
      }>
        <div class="function-tool-grants__confirm">
          <span>Allow only the {pending().length === 1 ? "permission" : `${pending().length} permissions`} listed above.</span>
          <UiAsyncButton variant="primary" class="system-action function-tool-grants__allow" disabled={!controller.writable()} onClick={allowAccess}>
            {controller.reading() ? readingLabel() : controller.mutating() ? "Allowing permissions…" : pending().length === 1 ? "Allow permission" : `Allow ${pending().length} permissions`}
          </UiAsyncButton>
        </div>
      </Show>
      <Show when={controller.catalogTarget() && props.onOpenConnectionTools}>
        <UiAsyncButton variant="primary" class="system-action" disabled={controller.reading() || controller.mutating() || consentBusy()}
          onClick={async () => { const target = controller.catalogTarget(); if (target) await props.onOpenConnectionTools?.(target); }}>Open connection setup</UiAsyncButton>
      </Show>
      <Show when={controller.toolsChanged() && props.onReviewTools}>
        <Button variant="primary" class="system-action" type="button"
          disabled={controller.reading() || controller.mutating() || consentBusy()}
          onClick={() => props.onReviewTools?.()}>Review profile tools</Button>
      </Show>
    </div>
  </div>;
  return (
    <section class="function-tool-grants" data-dialog-review={props.actionHost ? "" : undefined} aria-label="Profile permissions" aria-busy={controller.reading() || controller.mutating() || consentBusy()}>
      <Show when={props.reviewAfterSave}>
        <p role="status">Profile changes saved. {complete() ? "This profile’s permissions are allowed." : "Review the permissions below to finish setup."} Your draft has not been sent.</p>
      </Show>
      <Show when={!props.availableAtLastCheck}><ol class="function-tool-grants__steps" aria-label="Permission review steps">
        <li aria-current={!controller.review() && !complete() ? "step" : undefined}><span>1</span>Review access</li>
        <li aria-current={controller.review() && !complete() ? "step" : undefined}><span>2</span>{hasHistorical() ? "Review saved permissions" : "Allow permissions"}</li>
        <li aria-current={complete() ? "step" : undefined}><Icon name="check" />Done</li>
      </ol></Show>
      <div class="function-tool-grants__heading">
        <h5 ref={heading} tabIndex={-1}>{headingText()}</h5>
        <Show when={controller.review() || complete()}>
        <Button variant="quiet" class="system-action function-tool-grants__review" type="button" disabled={!canReview()}
          onClick={() => void reviewAccess()}
        >
          Refresh status
        </Button>
        </Show>
      </div>
      <div class="function-tool-grants__limits">
        <Show when={controller.validPolicy()} fallback={<span>Saved Run controls are unavailable.</span>}>
          <span>Computer authority limits: {controller.allowance()} computer action{controller.allowance() === 1 ? "" : "s"} · delegation expires after {duration()}.</span>
        </Show>
        <Show when={props.onOpenRunControls}>
          <Button variant="quiet" class="system-action function-tool-grants__text-action" type="button" disabled={controller.mutating() || consentBusy()} onClick={() => props.onOpenRunControls?.()}>Run controls</Button>
        </Show>
      </div>
      <Show when={!props.operations}><p class="system-muted">Reconnect to review or change permissions.</p></Show>
      <Show when={!controller.validPolicy()}><UiAlert severity="warning">Open Run controls to check the saved limits, or review permissions to reload them.</UiAlert></Show>
      <Show when={controller.review()} fallback={<Show when={!controller.reading() && !controller.notice()}><p class="system-muted">{props.availableAtLastCheck ? "All required permissions were allowed at the last check." : "Review what this profile needs, then allow the permissions you want to use."}</p></Show>}>
        <Show when={pending().length > 0} fallback={<p class="function-tool-grants__ready" role="status">All {allowed().length} permissions are allowed. You can return to your conversation.</p>}>
          <div class="function-tool-grants__pending">
            <p><strong>{pending().length === 1 ? "1 permission needs your approval" : `${pending().length} permissions need your approval`}</strong></p>
            <Show when={hasHistorical()} fallback={
              <p class="system-muted">These cover model, conversation and tool access. One tool can need more than one permission. Review the listed access, then allow it with one action below.</p>
            }>
              <p>Review and revoke each saved permission before allowing access again. Revocation affects all profiles and tasks that share that permission. Check permissions again after each change.</p>
              <Show when={controller.expired()}><p role="status">This review expired. Refresh status before revoking a permission.</p></Show>
            </Show>
            <ul class="function-tool-grants__requirements" aria-label="Permissions needing approval">
              <For each={pending()}>{requirementRow}</For>
            </ul>
            <Show when={pending().some(usesCredential)}>
              <p class="function-tool-grants__disclosure">The services marked above receive your sign-in credential. Trust them to keep it private; response checks cannot guarantee this. Tool descriptions may appear here and, with results, go to the selected model. Treat returned content as untrusted.</p>
            </Show>
            <p class="system-muted">Tool calls still use your explicit operation or remembered approval choices. Allowing permissions does not start a Run.</p>
          </div>
        </Show>
      </Show>
      <Show when={props.actionHost} fallback={<Actions />}>
        {(host) => <Portal mount={host()}><Actions /></Portal>}
      </Show>
      <Show when={allowed().length > 0}>
          <PermissionDisclosure title={`Allowed permissions (${allowed().length})`} class="function-tool-grants__secondary">
            <p class="system-muted">Revoking a permission affects every Profile, running task, or direct caller that depends on the same grant. Use “Show shared permission” under a selected MCP tool to inspect saved Profile dependencies.</p>
            <Show when={controller.expired()}><p class="system-muted">Refresh status before revoking a permission.</p></Show>
            <ul class="function-tool-grants__requirements" aria-label="Allowed permissions">
              <For each={allowed()}>{requirementRow}</For>
            </ul>
          </PermissionDisclosure>
        </Show>
      <PermissionDisclosure title="Remembered approvals" class="function-tool-grants__secondary function-tool-grants__remembered">
        <RememberedToolConsents profileId={props.profile.presetId} operations={props.operations} onBusyChange={setConsentBusy} />
      </PermissionDisclosure>
    </section>
  );
}

function PermissionDisclosure(props: { title: string; class?: string; children: JSX.Element }) {
  return <Collapsible class={`br-collapsible ${props.class ?? ""}`} forceMount>
    <Collapsible.Trigger as={Button} variant="quiet" class="br-collapsible__trigger"><Icon name="chevron" />{props.title}</Collapsible.Trigger>
    <Collapsible.Content class="br-collapsible__content"><div class="function-tool-grants__detail-body">{props.children}</div></Collapsible.Content>
  </Collapsible>;
}
