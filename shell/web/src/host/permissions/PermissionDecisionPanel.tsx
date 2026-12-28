import { Show } from "solid-js";

import { fetchPermissionDecision } from "../../bridge/governance/permissions/permissionDecisionClient";
import type { PermissionDecisionResponse } from "../../contracts/governance/permissions/permissionDecision";
import { PermissionReadPanel } from "./PermissionReadPanel";

export function PermissionDecisionPanel() {
  return (
    <PermissionReadPanel
      id="permission-decision"
      title="Permission decision"
      read={fetchPermissionDecision}
      badge={(snapshot) => <DecisionBadge snapshot={snapshot()} />}
      summary={decisionSummary}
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
            <DecisionResultRow label="State" value={decisionState(decision())} />
            <DecisionResultRow label="Reason" value={decision().reason ?? "none"} />
            <DecisionResultRow
              label="Caller"
              value={decision().callerPluginId}
            />
            <DecisionResultRow
              label="Capability"
              value={decision().capabilityName}
            />
            <DecisionResultRow
              label="Provider status"
              value={`${decision().providerStatus} (${decision().providerCount})`}
            />
            <DecisionResultRow
              label="Provider"
              value={decision().providerId ?? "none"}
            />
            <DecisionResultRow
              label="Provider plugin"
              value={decision().providerPluginId ?? "none"}
            />
            <DecisionResultRow
              label="Risk"
              value={decision().riskClass ?? "none"}
            />
            <DecisionResultRow
              label="Caller active"
              value={decision().callerActive ? "yes" : "no"}
            />
            <DecisionResultRow
              label="Caller requires"
              value={decision().callerDeclaresCapability ? "yes" : "no"}
            />
            <DecisionResultRow
              label="Diagnostics"
              value={diagnosticSummary(decision())}
            />
            <DecisionResultRow label="Home" value={decision().appHome} />
          </dl>
        </>
      )}
    </PermissionReadPanel>
  );
}

function DecisionBadge(props: {
  snapshot: PermissionDecisionResponse | undefined;
}) {
  const badgeClass = () => {
    if (props.snapshot === undefined || !props.snapshot.decisionAvailable) {
      return "status-badge--warn";
    }
    return props.snapshot.allowed ? "status-badge--pass" : "status-badge--fail";
  };
  const badgeLabel = () => {
    if (props.snapshot === undefined || !props.snapshot.decisionAvailable) {
      return "Unavailable";
    }
    return props.snapshot.allowed ? "Allowed" : "Denied";
  };
  return <span class={`status-badge ${badgeClass()}`}>{badgeLabel()}</span>;
}

function DecisionResultRow(props: { label: string; value: string }) {
  return (
    <div class="dogfood-result__row">
      <dt>{props.label}</dt>
      <dd>{props.value}</dd>
    </div>
  );
}

function decisionSummary(snapshot: PermissionDecisionResponse): string {
  if (!snapshot.decisionAvailable) {
    return "Unavailable";
  }
  return snapshot.allowed ? "Probe is admitted" : "Probe is denied";
}

function decisionState(snapshot: PermissionDecisionResponse): string {
  if (!snapshot.decisionAvailable) {
    return "unavailable";
  }
  if (snapshot.allowed) {
    return "allowed";
  }
  return "denied";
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
