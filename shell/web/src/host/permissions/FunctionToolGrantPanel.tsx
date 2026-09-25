import { Button } from "@brane-uikit";
import { For, Show, createEffect, createSignal, onCleanup } from "solid-js";
import type {
  FunctionToolGrantOperations,
  FunctionToolGrantRequirement,
} from "../../contracts/functionTools/functionToolGrants";
import type { FunctionToolProfile } from "../../contracts/functionTools/functionTools";
import type { RunRequestControlsSource } from "../../contracts/agents/runRequestControls";
import { createFunctionToolGrantController } from "./functionToolGrantController";
import { UiAlert } from "../ui/UiPrimitives";
import { RememberedToolConsents } from "./RememberedToolConsents";

export function FunctionToolGrantPanel(props: {
  readonly profile: FunctionToolProfile;
  readonly operations: FunctionToolGrantOperations | undefined;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly runControls?: RunRequestControlsSource;
  readonly onOpenRunControls?: () => void;
  readonly onReviewTools?: () => void;
}) {
  const [consentBusy, setConsentBusy] = createSignal(false);
  const controller = createFunctionToolGrantController({
    get profile() { return props.profile; },
    get operations() { return props.operations; },
    get runControls() { return props.runControls; },
  });
  createEffect(() => props.onBusyChange?.(controller.mutating() || consentBusy()));
  onCleanup(() => props.onBusyChange?.(false));
  const pending = () => controller.review()?.requirements.filter((item) => item.grantStatus !== "active") ?? [];
  const allowed = () => controller.review()?.requirements.filter((item) => item.grantStatus === "active") ?? [];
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
      case "agent_use": return `${name} · Agent use`;
      case "leaf_effect": return `${name} · MCP invocation`;
      case "native_image_generation": return "Generate images";
      case "native_web_search": return "Search the web";
      case "memory_retention": return "Process memories";
      case "memory_embedding": return "Index memories";
    }
  };
  const Requirement = (row: { requirement: FunctionToolGrantRequirement }) => (
    <li>
      <div class="function-tool-grants__requirement-heading">
        <strong>{roleLabel(row.requirement)}</strong>
        <span class="function-tool-grants__status">{row.requirement.grant.riskClass} risk</span>
      </div>
      <p class="function-tool-grants__destination">Destination: {row.requirement.destination}</p>
      <Show when={row.requirement.authenticationClass === "static_bearer" || row.requirement.authenticationClass === "oauth_bearer"}>
        <p class="function-tool-grants__destination">Uses the connection’s sign-in credential.</p>
      </Show>
      <Show when={row.requirement.role === "conversation_context"}>
        <p>Send prior requests (including failed or cancelled turns), completed replies, and selected artifacts to the saved model.</p>
      </Show>
      <Show when={row.requirement.role === "model_tools"}><p>Send the conversation and tool definitions to the selected model.</p></Show>
      <Show when={row.requirement.role === "agent_use"}><p>Let the agent choose this tool while working on your request.</p></Show>
      <Show when={row.requirement.role === "leaf_effect"}><p>Let this tool call the connected service after any required operation approval.</p></Show>
      <details class="function-tool-grants__permission-details">
        <summary>Permission details</summary>
        <p>{row.requirement.dataEgressClass.replaceAll("_", " ")} · {row.requirement.effectClass.replaceAll("_", " ")}</p>
        <Show when={row.requirement.role === "conversation_context"}>
          <p>This saved Profile context permission survives ordinary restarts while the approved provider, model, tools, policies and limits stay the same. Tool arguments and computer actions require their own permissions.</p>
        </Show>
        <Show when={row.requirement.authenticationClass === "static_bearer" || row.requirement.authenticationClass === "oauth_bearer"}>
          <p>The destination must be trusted not to reflect or disclose the credential. Fixed response scans do not guarantee credential confidentiality. Returned content may contain prompt injection. Admitted catalog entries may be shown in the Shell; catalog entries and tool results may be sent to this Profile's selected model.</p>
        </Show>
        <Show when={row.requirement.operationApprovalClass === "per_operation"}>
          <p>Each invocation requires approval unless you explicitly remember consent for this MCP tool and connection.</p>
        </Show>
        <details>
          <summary>Technical identifiers</summary>
          <dl>
            <dt>Caller</dt><dd>{row.requirement.grant.callerPluginId}</dd>
            <dt>Capability</dt><dd>{row.requirement.grant.capabilityName}</dd>
            <dt>Scope</dt><dd>{row.requirement.grant.authorityScopeSchemaId}</dd>
            <dt>Scope digest</dt><dd>{row.requirement.grant.authorityScopeDigest}</dd>
          </dl>
        </details>
      </details>
      <Show when={row.requirement.grantStatus === "active"}>
        <Button variant="danger"
          class="system-action system-action--danger"
          type="button"
          disabled={!controller.revocable()}
          aria-label={`Revoke ${roleLabel(row.requirement)} for all exact grant dependents`}
          onClick={() => void controller.revoke(row.requirement)}
        >Revoke shared permission</Button>
      </Show>
    </li>
  );
  return (
    <section class="function-tool-grants" aria-label="Profile permissions" aria-busy={controller.reading() || controller.mutating() || consentBusy()}>
      <div class="function-tool-grants__heading">
        <h5>Permissions</h5>
        <Button variant="secondary"
          class={`system-action${controller.review() ? " function-tool-grants__text-action" : ""}`}
          type="button"
          disabled={!props.operations || !props.runControls || controller.reading() || controller.mutating()}
          onClick={() => void controller.inspect()}
        >
          {controller.reading()
            ? controller.checkingControls() ? "Checking run controls…" : controller.checkingTools() ? "Checking and refreshing tools…" : "Reviewing permissions…"
            : controller.review() ? "Refresh status" : "Review current permissions"}
        </Button>
      </div>
      <div class="function-tool-grants__limits">
        <Show when={controller.validPolicy()} fallback={<span>Saved Run controls are unavailable.</span>}>
          <span>Computer authority limits: {controller.allowance()} computer action{controller.allowance() === 1 ? "" : "s"} · delegation expires after {duration()}.</span>
        </Show>
        <Show when={props.onOpenRunControls}>
          <Button variant="secondary" class="system-action function-tool-grants__text-action" type="button" disabled={controller.mutating() || consentBusy()} onClick={() => props.onOpenRunControls?.()}>Run controls</Button>
        </Show>
      </div>
      <Show when={!props.operations}><p class="system-muted">Reconnect to review or change permissions.</p></Show>
      <Show when={!controller.validPolicy()}><UiAlert severity="warning">Open Run controls to check the saved limits, or review permissions to reload them.</UiAlert></Show>
      <Show when={controller.notice()}>{(notice) => <UiAlert severity={notice().severity}>{notice().text}</UiAlert>}</Show>
      <Show when={controller.toolsChanged() && props.onReviewTools}>
        <Button variant="secondary" class="system-action" type="button"
          disabled={controller.reading() || controller.mutating() || consentBusy()}
          onClick={() => props.onReviewTools?.()}>Review profile tools</Button>
      </Show>
      <Show when={controller.review()} fallback={<Show when={!controller.reading() && !controller.notice()}><p class="system-muted">Review what this profile needs, then allow the permissions you want to use.</p></Show>}>
        <Show when={pending().length > 0} fallback={<p class="function-tool-grants__ready" role="status">All {allowed().length} permissions are allowed. You can return to your conversation.</p>}>
          <div class="function-tool-grants__pending">
            <p><strong>{pending().length === 1 ? "1 permission needs your approval" : `${pending().length} permissions need your approval`}</strong></p>
            <ul class="function-tool-grants__requirements" aria-label="Permissions needing approval">
              <For each={pending()}>{(requirement) => <Requirement requirement={requirement} />}</For>
            </ul>
            <Show when={pending().some((item) => item.authenticationClass === "static_bearer" || item.authenticationClass === "oauth_bearer")}>
              <p class="function-tool-grants__disclosure">The services marked above receive your sign-in credential. Trust them to keep it private; response checks cannot guarantee this. Tool descriptions may appear here and, with results, go to the selected model. Treat returned content as untrusted.</p>
            </Show>
            <p class="system-muted">MCP calls still use your explicit operation or remembered approval choices. Allowing permissions does not start a Run.</p>
            <Button variant="secondary" class="system-action function-tool-grants__allow" type="button" disabled={!controller.writable()} onClick={() => void controller.authorize()}>
              {controller.reading()
                ? controller.checkingControls() ? "Checking settings…" : controller.checkingTools() ? "Checking tools…" : "Checking permissions…"
                : controller.mutating() ? "Allowing permissions…" : pending().length === 1 ? "Allow permission" : `Allow ${pending().length} permissions`}
            </Button>
            <Show when={controller.expired()}><p class="system-muted">Permissions will be checked again when you allow them.</p></Show>
          </div>
        </Show>
        <Show when={allowed().length > 0}>
          <details class="function-tool-grants__secondary">
            <summary>Allowed permissions ({allowed().length})</summary>
            <p class="system-muted">Revoking a permission affects every Profile, running task, or direct caller that depends on the same grant. Use “Show shared permission” under a selected MCP tool to inspect saved Profile dependencies.</p>
            <Show when={controller.expired()}><p class="system-muted">Refresh status before revoking a permission.</p></Show>
            <ul class="function-tool-grants__requirements" aria-label="Allowed permissions">
              <For each={allowed()}>{(requirement) => <Requirement requirement={requirement} />}</For>
            </ul>
          </details>
        </Show>
      </Show>
      <details class="function-tool-grants__secondary function-tool-grants__remembered">
        <summary>Remembered approvals</summary>
        <RememberedToolConsents profileId={props.profile.presetId} operations={props.operations} onBusyChange={setConsentBusy} />
      </details>
    </section>
  );
}
