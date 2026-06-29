import { Show, createEffect, createMemo, createSignal, untrack } from "solid-js";

import { ApiClientError } from "../bridge/apiClient";
import { fetchPermissionPromptability } from "../bridge/permissionPromptabilityClient";
import { recoverPermissionGate } from "../bridge/permissionRecoveryClient";
import type { PermissionPromptabilityResponse } from "../contracts/permissionPromptability";
import type { PermissionRecoveryResponse } from "../contracts/permissionRecovery";
import {
  type ShellAuthorityBootstrapState,
  getCommandAuthorityToken,
} from "./shellAuthority";

interface PermissionPromptabilityPanelProps {
  authorityState: ShellAuthorityBootstrapState;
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

  const authorityAvailable = createMemo(
    () =>
      props.authorityState === "redeemed" &&
      getCommandAuthorityToken() !== undefined,
  );

  const recoveryAvailable = createMemo(
    () =>
      authorityAvailable() &&
      error() === undefined &&
      snapshot()?.promptability === "promptable" &&
      !loading() &&
      !recoveryLoading(),
  );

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

    const authorityToken = getCommandAuthorityToken();
    if (authorityToken === undefined) {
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
      const response = await fetchPermissionPromptability({ authorityToken });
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

    const authorityToken = getCommandAuthorityToken();
    if (authorityToken === undefined) {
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
      const response = await recoverPermissionGate({ authorityToken });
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
            <PromptabilityBadge
              authorityAvailable={authorityAvailable()}
              error={error()}
              loading={loading()}
              snapshot={snapshot()}
            />
            <span>
              {promptabilitySummary(
                authorityAvailable(),
                snapshot(),
                error(),
                loading(),
              )}
            </span>
          </div>
        </div>
        <button
          class="shell-button"
          type="button"
          disabled={!authorityAvailable() || loading() || recoveryLoading()}
          onClick={() => {
            clearRecoveryStatus();
            void refreshPromptability();
          }}
        >
          Refresh
        </button>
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

      <Show when={authorityAvailable() && !error() && loading() && !snapshot()}>
        <div class="status-message" aria-live="polite">
          Reading permission promptability.
        </div>
      </Show>

      <Show when={authorityAvailable() && !error() && snapshot()}>
        {(current) => (
          <>
            <Show when={recoveryAvailable()}>
              <div class="dogfood-action-row">
                <button
                  class="shell-button"
                  type="button"
                  disabled={!recoveryAvailable()}
                  onClick={() => {
                    void recoverPromptableGate();
                  }}
                >
                  Enable system gate
                </button>
              </div>
            </Show>
            <Show when={recoveryLoading()}>
              <div class="status-message" aria-live="polite">
                Enabling system gate permission.
              </div>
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
              {(result) => <RecoveryResult result={result()} />}
            </Show>
            <dl class="dogfood-result" aria-live="polite">
              <PromptabilityResultRow
                label="Promptability"
                value={current().promptability}
              />
              <PromptabilityResultRow
                label="Reason"
                value={current().promptabilityReason}
              />
              <PromptabilityResultRow
                label="Effective grant"
                value={current().effectiveGrantState}
              />
              <PromptabilityResultRow
                label="Preflight"
                value={current().preflightState}
              />
              <PromptabilityResultRow
                label="Preflight reason"
                value={current().preflightReason}
              />
              <PromptabilityResultRow
                label="Admission"
                value={formatNullable(current().admissionState)}
              />
              <PromptabilityResultRow
                label="Admission reason"
                value={formatNullable(current().admissionReason)}
              />
              <PromptabilityResultRow
                label="Permission allowed"
                value={formatNullableBoolean(current().permissionAllowed)}
              />
              <PromptabilityResultRow
                label="Permission reason"
                value={formatNullable(current().permissionReason)}
              />
              <PromptabilityResultRow
                label="Caller active"
                value={formatBoolean(current().callerActive)}
              />
              <PromptabilityResultRow
                label="Caller declares capability"
                value={formatBoolean(current().callerDeclaresCapability)}
              />
              <PromptabilityResultRow
                label="Handler ready"
                value={formatNullableBoolean(current().handlerReady)}
              />
              <PromptabilityResultRow
                label="Selected provider"
                value={formatNullable(current().selectedProviderId)}
              />
              <PromptabilityResultRow
                label="Selected provider plugin"
                value={formatNullable(current().selectedProviderPluginId)}
              />
              <PromptabilityResultRow
                label="Selected capability"
                value={formatNullable(current().selectedCapabilityName)}
              />
              <PromptabilityResultRow
                label="Selected risk"
                value={formatNullable(current().selectedRiskClass)}
              />
              <PromptabilityResultRow
                label="Requested provider"
                value={formatNullable(current().requestedProviderId)}
              />
              <PromptabilityResultRow
                label="Missing facts"
                value={formatList(current().missingSubjectFacts)}
              />
              <PromptabilityResultRow
                label="Database diagnostic"
                value={formatNullable(current().databaseError)}
              />
              <PromptabilityResultRow
                label="Grant diagnostic"
                value={formatNullable(current().grantReadError)}
              />
              <PromptabilityResultRow
                label="Runtime diagnostics"
                value={runtimeDiagnosticSummary(current())}
              />
              <PromptabilityResultRow
                label="Source diagnostics"
                value={sourceDiagnosticSummary(current())}
              />
              <PromptabilityResultRow
                label="Diagnostic source"
                value={current().diagnosticSource}
              />
            </dl>
          </>
        )}
      </Show>
    </section>
  );
}

function PromptabilityBadge(props: {
  authorityAvailable: boolean;
  error: string | undefined;
  loading: boolean;
  snapshot: PermissionPromptabilityResponse | undefined;
}) {
  const badgeClass = () => {
    if (!props.authorityAvailable) {
      return "status-badge--warn";
    }
    if (props.error !== undefined) {
      return "status-badge--fail";
    }
    if (props.loading && props.snapshot === undefined) {
      return "status-badge--warn";
    }
    return props.snapshot?.promptability === "promptable"
      ? "status-badge--pass"
      : "status-badge--warn";
  };
  const badgeLabel = () => {
    if (!props.authorityAvailable) {
      return "No authority";
    }
    if (props.error !== undefined) {
      return "Failed";
    }
    if (props.loading && props.snapshot === undefined) {
      return "Checking";
    }
    if (props.snapshot?.promptability === "promptable") {
      return "Promptable";
    }
    return "Not promptable";
  };
  return <span class={`status-badge ${badgeClass()}`}>{badgeLabel()}</span>;
}

function PromptabilityResultRow(props: { label: string; value: string }) {
  return (
    <div class="dogfood-result__row">
      <dt>{props.label}</dt>
      <dd>{props.value}</dd>
    </div>
  );
}

function RecoveryResult(props: { result: PermissionRecoveryResponse }) {
  return (
    <dl class="dogfood-result permission-recovery-result" aria-live="polite">
      <PromptabilityResultRow
        label="Recovery state"
        value={props.result.recoveryState}
      />
      <PromptabilityResultRow
        label="Recovery reason"
        value={props.result.recoveryReason}
      />
      <PromptabilityResultRow
        label="Effective grant before"
        value={props.result.effectiveGrantStateBefore}
      />
      <PromptabilityResultRow
        label="Grant status"
        value={formatNullable(props.result.grantStatus)}
      />
      <PromptabilityResultRow
        label="Already granted"
        value={formatBoolean(props.result.alreadyGranted)}
      />
      <PromptabilityResultRow
        label="Reactivated"
        value={formatBoolean(props.result.reactivated)}
      />
      <PromptabilityResultRow
        label="Promptability before"
        value={props.result.promptability}
      />
    </dl>
  );
}

function promptabilitySummary(
  authorityAvailable: boolean,
  snapshot: PermissionPromptabilityResponse | undefined,
  error: string | undefined,
  loading: boolean,
): string {
  if (!authorityAvailable) {
    return "Command authority unavailable";
  }
  if (error !== undefined) {
    return error;
  }
  if (loading && snapshot === undefined) {
    return "Checking";
  }
  return snapshot?.promptabilityReason ?? "Not loaded";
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
