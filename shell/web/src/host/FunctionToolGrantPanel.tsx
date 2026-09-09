import { For, Show } from "solid-js";
import type {
  FunctionToolGrantOperations,
  FunctionToolGrantRequirement,
} from "../contracts/functionToolGrants";
import type { FunctionToolProfile } from "../contracts/functionTools";
import { createFunctionToolGrantController } from "./functionToolGrantController";
import { UiAlert } from "./UiPrimitives";
import { RememberedToolConsents } from "./RememberedToolConsents";

export function FunctionToolGrantPanel(props: {
  readonly profile: FunctionToolProfile;
  readonly operations: FunctionToolGrantOperations | undefined;
  readonly onBusyChange?: (busy: boolean) => void;
}) {
  const controller = createFunctionToolGrantController(props);
  const roleLabel = (requirement: FunctionToolGrantRequirement) => {
    const name =
      props.profile.functionToolBindings.find(
        (tool) => tool.bindingId === requirement.toolBindingId,
      )?.publicName ?? "Selected tool";
    switch (requirement.role) {
      case "model_tools":
        return "Model inference with tools";
      case "conversation_context":
        return "Conversation context disclosure";
      case "agent_use":
        return `${name} · Agent use`;
      case "leaf_effect":
        return `${name} · MCP invocation`;
      case "native_image_generation":
        return "Native image generation";
      case "native_web_search":
        return "Native Web search";
      case "memory_retention":
        return "Memory retention model";
      case "memory_embedding":
        return "Memory embedding model";
    }
  };
  return (
    <section
      class="function-tool-grants"
      aria-label="Profile permissions"
      aria-busy={controller.reading() || controller.mutating()}
    >
      <h5>Profile permissions</h5>
      <RememberedToolConsents profileId={props.profile.presetId} operations={props.operations} onBusyChange={props.onBusyChange} />
      <p class="system-muted">
        Review model, conversation context, and selected tool permissions for
        these computer limits. MCP calls use your explicit operation or remembered
        approval choices.
      </p>
      <div class="profile-editor-fields function-tool-grants__policy">
        <label>
          Computer action limit
          <input
            type="number"
            min="1"
            max="16"
            step="1"
            value={controller.allowance()}
            disabled={controller.mutating()}
            onInput={(event) =>
              controller.setAllowance(event.currentTarget.valueAsNumber)
            }
          />
        </label>
        <label>
          Run lifetime (seconds)
          <input
            type="number"
            min="1"
            max="3600"
            step="1"
            value={controller.lifetime()}
            disabled={controller.mutating()}
            onInput={(event) =>
              controller.setLifetime(event.currentTarget.valueAsNumber)
            }
          />
        </label>
      </div>
      <Show when={!controller.validPolicy()}>
        <UiAlert severity="warning">
          Choose a whole number from 1 to 16 actions and 1 to 3600 seconds.
        </UiAlert>
      </Show>
      <button
        class="system-action"
        type="button"
        disabled={
          !props.operations ||
          controller.reading() ||
          controller.mutating() ||
          !controller.validPolicy()
        }
        onClick={() => void controller.inspect()}
      >
        {controller.reading()
          ? "Reviewing permissions…"
          : "Review current permissions"}
      </button>
      <Show when={!props.operations}>
        <p class="system-muted">Reconnect to review or change permissions.</p>
      </Show>
      <Show when={controller.notice()}>
        {(notice) => (
          <UiAlert severity={notice().severity}>{notice().text}</UiAlert>
        )}
      </Show>
      <Show when={controller.review()}>
        {(review) => (
          <>
            <p class="system-muted">
              Computer: {review().computerDisplayLabel}. One initial goal; up to{" "}
              {review().computerAllowance} computer actions over{" "}
              {review().delegationLifetimeSeconds} seconds. This review does not
              start a Run.
            </p>
            <Show
              when={controller.expired()}
              fallback={
                <p class="system-muted">
                  This captured review is valid for at most{" "}
                  {review().expiresInSeconds} seconds.
                </p>
              }
            >
              <UiAlert severity="warning">
                This permission review expired. Review current permissions again
                before making a change.
              </UiAlert>
            </Show>
            <p class="system-muted">
              Revoking a permission affects every Profile, running task, or
              direct caller that depends on the exact same grant. Use “Show
              shared permission” under a selected MCP tool to inspect saved
              Profile dependencies.
            </p>
            <ol class="function-tool-grants__requirements">
              <For each={review().requirements}>
                {(requirement) => (
                  <li>
                    <div>
                      <strong>{roleLabel(requirement)}</strong>
                      <span class="function-tool-grants__status">
                        {requirement.grantStatus}
                      </span>
                    </div>
                    <p>Destination: {requirement.destination}</p>
                    <Show
                      when={requirement.authenticationClass === "static_bearer" || requirement.authenticationClass === "oauth_bearer"}
                    >
                      <p>
                        This destination receives the connection's bearer
                        credential. It must be trusted not to reflect or
                        disclose it. Fixed response scans do not guarantee
                        credential confidentiality. Returned content remains
                        untrusted and may contain prompt injection. Admitted
                        catalog entries may be shown in the Shell; catalog
                        entries and tool results may be sent to this Profile's
                        selected model.
                      </p>
                    </Show>
                    <p>
                      {requirement.grant.riskClass} risk ·{" "}
                      {requirement.dataEgressClass.replaceAll("_", " ")} ·{" "}
                      {requirement.effectClass.replaceAll("_", " ")}
                    </p>
                    <Show
                      when={
                        requirement.operationApprovalClass === "per_operation"
                      }
                    >
                      <p>Each invocation requires approval unless you explicitly remember consent for this MCP tool and connection.</p>
                    </Show>
                    <details>
                      <summary>Exact permission identity</summary>
                      <dl>
                        <dt>Caller</dt>
                        <dd>{requirement.grant.callerPluginId}</dd>
                        <dt>Capability</dt>
                        <dd>{requirement.grant.capabilityName}</dd>
                        <dt>Scope</dt>
                        <dd>{requirement.grant.authorityScopeSchemaId}</dd>
                        <dt>Scope digest</dt>
                        <dd>{requirement.grant.authorityScopeDigest}</dd>
                      </dl>
                    </details>
                    <Show when={requirement.grantStatus === "active"}>
                      <button
                        class="system-action system-action--danger"
                        type="button"
                        disabled={!controller.writable()}
                        aria-label={`Revoke ${roleLabel(requirement)} for all exact grant dependents`}
                        onClick={() => void controller.revoke(requirement)}
                      >
                        Revoke shared permission
                      </button>
                    </Show>
                  </li>
                )}
              </For>
            </ol>
            <button
              class="system-action"
              type="button"
              disabled={
                !controller.writable() ||
                review().requirements.every(
                  (item) => item.grantStatus === "active",
                )
              }
              onClick={() => void controller.authorize()}
            >
              Authorize captured permission set
            </button>
          </>
        )}
      </Show>
    </section>
  );
}
