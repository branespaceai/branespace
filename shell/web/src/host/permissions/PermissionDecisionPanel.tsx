import { For, Show } from "solid-js";

import { fetchPermissionDecision } from "../../bridge/governance/permissions/permissionDecisionClient";
import type { PermissionDecisionResponse } from "../../contracts/governance/permissions/permissionDecision";
import { PermissionReadPanel } from "./PermissionReadPanel";

const states = {
  unavailable: { label: "Unavailable", tone: "status-badge--warn", summary: "Unavailable" },
  allowed: { label: "Allowed", tone: "status-badge--pass", summary: "Probe is admitted" },
  denied: { label: "Denied", tone: "status-badge--fail", summary: "Probe is denied" },
};

function decisionState(snapshot: PermissionDecisionResponse | undefined): keyof typeof states {
  if (!snapshot?.decisionAvailable) return "unavailable";
  return snapshot.allowed ? "allowed" : "denied";
}

const rows: readonly [string, (value: PermissionDecisionResponse) => string][] = [
  ["State", decisionState],
  ["Reason", (value) => value.reason ?? "none"],
  ["Caller", (value) => value.callerPluginId],
  ["Capability", (value) => value.capabilityName],
  ["Provider status", (value) => `${value.providerStatus} (${value.providerCount})`],
  ["Provider", (value) => value.providerId ?? "none"],
  ["Provider plugin", (value) => value.providerPluginId ?? "none"],
  ["Risk", (value) => value.riskClass ?? "none"],
  ["Caller active", (value) => (value.callerActive ? "yes" : "no")],
  ["Caller requires", (value) => (value.callerDeclaresCapability ? "yes" : "no")],
  ["Diagnostics", diagnosticSummary],
  ["Home", (value) => value.appHome],
];

export function PermissionDecisionPanel() {
  return (
    <PermissionReadPanel
      id="permission-decision"
      title="Permission decision"
      read={fetchPermissionDecision}
      badge={(snapshot) => {
        const state = () => states[decisionState(snapshot())];
        return <span class={`status-badge ${state().tone}`}>{state().label}</span>;
      }}
      summary={(decision) => states[decisionState(decision)].summary}
    >
      {(decision) => (
        <>
          <Show
            when={
              decision().runtimeLifecycleError ||
              decision().runtimeActivationError ||
              decision().sourceErrorCount > 0 ||
              decision().sourceConflictCount > 0 ||
              decision().runtimeFailedImportCount > 0 ||
              decision().runtimeFailedEntrypointCount > 0 ||
              decision().runtimeFailedProviderValidationCount > 0
            }
          >
            <div class="status-message" aria-live="polite">
              Runtime diagnostics present.
            </div>
          </Show>
          <dl class="dogfood-result permission-decision-result" aria-live="polite">
            <For each={rows}>
              {([label, value]) => (
                <div class="dogfood-result__row">
                  <dt>{label}</dt>
                  <dd>{value(decision())}</dd>
                </div>
              )}
            </For>
          </dl>
        </>
      )}
    </PermissionReadPanel>
  );
}

function diagnosticSummary(snapshot: PermissionDecisionResponse): string {
  const diagnostics = [
    `source errors ${snapshot.sourceErrorCount}`,
    `source conflicts ${snapshot.sourceConflictCount}`,
    `imports ${snapshot.runtimeFailedImportCount}`,
    `entrypoints ${snapshot.runtimeFailedEntrypointCount}`,
    `provider validations ${snapshot.runtimeFailedProviderValidationCount}`,
  ];
  if (snapshot.runtimeLifecycleError !== null) {
    diagnostics.push("lifecycle error");
  }
  if (snapshot.runtimeActivationError !== null) {
    diagnostics.push("activation error");
  }
  return diagnostics.join(", ");
}
