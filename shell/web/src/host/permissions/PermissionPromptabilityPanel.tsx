import { Button } from "@brane-uikit";
import { Show, createEffect, createMemo, createSignal, untrack } from "solid-js";

import { ApiClientError } from "../../bridge/transport/apiClient";
import type { TrustedCommandOperations } from "../../bridge/governance/authority/trustedShellSession";
import type { PermissionPromptabilityResponse } from "../../contracts/governance/permissions/permissionPromptability";
import type { PermissionRecoveryResponse } from "../../contracts/governance/permissions/permissionRecovery";
import { UiLoadingIndicator } from "../ui/UiPrimitives";
interface PermissionPromptabilityPanelProps {
  commands: TrustedCommandOperations | undefined;
}

export function PermissionPromptabilityPanel(
  props: PermissionPromptabilityPanelProps,
) {
  const [snapshot, setSnapshot] = createSignal<PermissionPromptabilityResponse>();
  const [error, setError] = createSignal<string>();
  const [loading, setLoading] = createSignal(false);
  const [recoveryResult, setRecoveryResult] =
    createSignal<PermissionRecoveryResponse>();
  const [recoveryError, setRecoveryError] = createSignal<string>();
  const [recoveryLoading, setRecoveryLoading] = createSignal(false);
  let recoverySequence = 0;
  let readSequence = 0;

  const authorityAvailable = createMemo(() => props.commands !== undefined);

  const recoveryAvailable = createMemo(
    () =>
      authorityAvailable() &&
      error() === undefined &&
      snapshot()?.promptability === "promptable" &&
      !loading() &&
      !recoveryLoading(),
  );

  const status = createMemo(() => {
    if (!authorityAvailable()) {
      return {
        badge: "status-badge--warn",
        label: "No authority",
        summary: "Command authority unavailable",
      };
    }
    const message = error();
    if (message !== undefined) {
      return { badge: "status-badge--fail", label: "Failed", summary: message };
    }
    const current = snapshot();
    if (loading() && current === undefined) {
      return { badge: "status-badge--warn", label: "Checking", summary: "Checking" };
    }
    const promptable = current?.promptability === "promptable";
    return {
      badge: promptable ? "status-badge--pass" : "status-badge--warn",
      label: promptable ? "Promptable" : "Not promptable",
      summary: current?.promptabilityReason ?? "Not loaded",
    };
  });

  createEffect(() => {
    if (!authorityAvailable()) {
      readSequence += 1;
      recoverySequence += 1;
      setSnapshot(undefined);
      setError(undefined);
      setLoading(false);
      setRecoveryResult(undefined);
      setRecoveryError(undefined);
      setRecoveryLoading(false);
      return;
    }

    untrack(() => {
      void refreshPromptability();
    });
  });

  async function refreshPromptability() {
    if (!authorityAvailable() || loading()) {
      return;
    }

    const commands = props.commands;
    if (commands === undefined) {
      setSnapshot(undefined);
      setError(undefined);
      setLoading(false);
      return;
    }

    const sequence = readSequence + 1;
    readSequence = sequence;
    setLoading(true);
    setError(undefined);

    try {
      const response = await commands.fetchPermissionPromptability();
      if (readSequence === sequence) {
        setSnapshot(response);
      }
    } catch (caught) {
      if (readSequence === sequence) {
        setSnapshot(undefined);
        setError(promptabilityErrorMessage(caught));
      }
    } finally {
      if (readSequence === sequence) {
        setLoading(false);
      }
    }
  }

  function clearRecoveryStatus() {
    setRecoveryResult(undefined);
    setRecoveryError(undefined);
  }

  async function recoverPromptableGate() {
    if (!recoveryAvailable()) {
      return;
    }

    const commands = props.commands;
    if (commands === undefined) {
      setRecoveryResult(undefined);
      setRecoveryError("Command authority unavailable.");
      setRecoveryLoading(false);
      return;
    }

    const sequence = recoverySequence + 1;
    recoverySequence = sequence;
    setRecoveryLoading(true);
    setRecoveryResult(undefined);
    setRecoveryError(undefined);

    try {
      const response = await commands.recoverPermissionGate();
      if (recoverySequence === sequence) {
        setRecoveryResult(response);
      }
    } catch (caught) {
      if (recoverySequence === sequence) {
        setRecoveryError(recoveryErrorMessage(caught));
      }
    } finally {
      if (recoverySequence === sequence) {
        await refreshPromptability();
        if (recoverySequence === sequence) {
          setRecoveryLoading(false);
        }
      }
    }
  }

  return (
    <section
      class="dogfood-panel permission-promptability-panel"
      aria-labelledby="permission-promptability-title"
      aria-busy={loading() || recoveryLoading()}
    >
      <div class="dogfood-panel__header">
        <div>
          <h2 class="dogfood-title" id="permission-promptability-title">
            Permission promptability
          </h2>
          <div class="dogfood-summary">
            <span class={`status-badge ${status().badge}`}>{status().label}</span>
            <span>{status().summary}</span>
          </div>
        </div>
        <Button variant="secondary"
          class="shell-button"
          type="button"
          disabled={!authorityAvailable() || loading() || recoveryLoading()}
          onClick={() => {
            clearRecoveryStatus();
            void refreshPromptability();
          }}
        >
          Refresh
        </Button>
      </div>

      <Show when={error()}>
        {(message) => (
          <div
            class="status-message status-message--error"
            aria-live="polite"
            role="alert"
          >
            {message()}
          </div>
        )}
      </Show>

      <Show when={!authorityAvailable()}>
        <div class="status-message" aria-live="polite">
          Command authority unavailable.
        </div>
      </Show>

      <Show when={authorityAvailable() && !error() && loading()}>
        <UiLoadingIndicator
          class="status-message"
          label="Reading permission promptability…"
        />
      </Show>

      <Show when={authorityAvailable() && !error() && snapshot()}>
        {(current) => (
          <>
            <Show when={recoveryAvailable()}>
              <div class="dogfood-action-row">
                <Button variant="secondary"
                  class="shell-button"
                  type="button"
                  disabled={!recoveryAvailable()}
                  onClick={() => {
                    void recoverPromptableGate();
                  }}
                >
                  Enable system gate
                </Button>
              </div>
            </Show>
            <Show when={recoveryLoading()}>
              <UiLoadingIndicator
                class="status-message"
                label="Enabling system gate permission…"
              />
            </Show>
            <Show when={recoveryError()}>
              {(message) => (
                <div
                  class="status-message status-message--error"
                  aria-live="polite"
                  role="alert"
                >
                  {message()}
                </div>
              )}
            </Show>
            <Show when={recoveryResult()}>
              {(result) => (
                <dl class="dogfood-result permission-recovery-result" aria-live="polite">
                  <ResultRows fields={recoveryFields} current={result()} />
                </dl>
              )}
            </Show>
            <dl class="dogfood-result" aria-live="polite">
              <ResultRows fields={promptabilityFields} current={current()} />
            </dl>
          </>
        )}
      </Show>
    </section>
  );
}

type Fields<T> = ReadonlyArray<readonly [label: string, value: (snapshot: T) => string]>;

const promptabilityFields: Fields<PermissionPromptabilityResponse> = [
  ["Promptability", (s) => s.promptability],
  ["Reason", (s) => s.promptabilityReason],
  ["Effective grant", (s) => s.effectiveGrantState],
  ["Preflight", (s) => s.preflightState],
  ["Preflight reason", (s) => s.preflightReason],
  ["Admission", (s) => formatNullable(s.admissionState)],
  ["Admission reason", (s) => formatNullable(s.admissionReason)],
  ["Permission allowed", (s) => formatNullableBoolean(s.permissionAllowed)],
  ["Permission reason", (s) => formatNullable(s.permissionReason)],
  ["Caller active", (s) => formatBoolean(s.callerActive)],
  ["Caller declares capability", (s) => formatBoolean(s.callerDeclaresCapability)],
  ["Handler ready", (s) => formatNullableBoolean(s.handlerReady)],
  ["Selected provider", (s) => formatNullable(s.selectedProviderId)],
  ["Selected provider plugin", (s) => formatNullable(s.selectedProviderPluginId)],
  ["Selected capability", (s) => formatNullable(s.selectedCapabilityName)],
  ["Selected risk", (s) => formatNullable(s.selectedRiskClass)],
  ["Requested provider", (s) => formatNullable(s.requestedProviderId)],
  ["Missing facts", (s) => formatList(s.missingSubjectFacts)],
  ["Database diagnostic", (s) => formatNullable(s.databaseError)],
  ["Grant diagnostic", (s) => formatNullable(s.grantReadError)],
  ["Runtime diagnostics", runtimeDiagnosticSummary],
  ["Source diagnostics", sourceDiagnosticSummary],
  ["Diagnostic source", (s) => s.diagnosticSource],
];

const recoveryFields: Fields<PermissionRecoveryResponse> = [
  ["Recovery state", (s) => s.recoveryState],
  ["Recovery reason", (s) => s.recoveryReason],
  ["Effective grant before", (s) => s.effectiveGrantStateBefore],
  ["Grant status", (s) => formatNullable(s.grantStatus)],
  ["Already granted", (s) => formatBoolean(s.alreadyGranted)],
  ["Reactivated", (s) => formatBoolean(s.reactivated)],
  ["Promptability before", (s) => s.promptability],
];

function ResultRows<T>(props: { fields: Fields<T>; current: T }) {
  return props.fields.map(([label, value]) => (
    <div class="dogfood-result__row">
      <dt>{label}</dt>
      <dd>{value(props.current)}</dd>
    </div>
  ));
}

function formatNullable(value: string | null): string {
  return value ?? "none";
}

function formatBoolean(value: boolean): string {
  return value ? "yes" : "no";
}

function formatNullableBoolean(value: boolean | null): string {
  if (value === null) {
    return "unknown";
  }
  return formatBoolean(value);
}

function formatList(values: string[]): string {
  return values.length === 0 ? "none" : values.join(", ");
}

function runtimeDiagnosticSummary(snapshot: PermissionPromptabilityResponse): string {
  const diagnostics = [
    `imports ${snapshot.runtimeFailedImportCount}`,
    `entrypoints ${snapshot.runtimeFailedEntrypointCount}`,
    `provider validations ${snapshot.runtimeFailedProviderValidationCount}`,
  ];
  if (snapshot.runtimeLifecycleError !== null) {
    diagnostics.push(`lifecycle ${snapshot.runtimeLifecycleError}`);
  }
  if (snapshot.runtimeActivationError !== null) {
    diagnostics.push(`activation ${snapshot.runtimeActivationError}`);
  }
  return diagnostics.join(", ");
}

function sourceDiagnosticSummary(snapshot: PermissionPromptabilityResponse): string {
  return `source errors ${snapshot.sourceErrorCount}, source conflicts ${snapshot.sourceConflictCount}`;
}

function promptabilityErrorMessage(caught: unknown): string {
  if (caught instanceof ApiClientError) {
    return caught.message;
  }
  if (caught instanceof Error) {
    return caught.message;
  }
  return "Unable to read permission promptability.";
}

function recoveryErrorMessage(caught: unknown): string {
  if (caught instanceof ApiClientError) {
    return caught.message;
  }
  if (caught instanceof Error) {
    return caught.message;
  }
  return "Unable to enable the system permission gate.";
}
