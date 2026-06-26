import { Show, createEffect, createMemo, createSignal } from "solid-js";

import { ApiClientError } from "../bridge/apiClient";
import {
  invokeSystemProviderProbe,
  preflightSystemProviderProbe,
} from "../bridge/capabilityInvocationClient";
import type {
  CapabilityInvocationPreflightResponse,
  CapabilityInvocationResponse,
} from "../contracts/capabilityInvocation";
import {
  type ShellAuthorityBootstrapState,
  getCommandAuthorityToken,
} from "./shellAuthority";

type ProbeState = "idle" | "running" | "succeeded" | "failed";

interface CapabilityInvocationDogfoodProps {
  authorityState: ShellAuthorityBootstrapState;
}

export function CapabilityInvocationDogfood(
  props: CapabilityInvocationDogfoodProps,
) {
  const [probeState, setProbeState] = createSignal<ProbeState>("idle");
  const [result, setResult] = createSignal<CapabilityInvocationResponse>();
  const [error, setError] = createSignal<string>();
  const [preflight, setPreflight] =
    createSignal<CapabilityInvocationPreflightResponse>();
  const [preflightError, setPreflightError] = createSignal<string>();
  const [preflightLoading, setPreflightLoading] = createSignal(false);
  const authorityAvailable = createMemo(
    () =>
      props.authorityState === "redeemed" &&
      getCommandAuthorityToken() !== undefined,
  );
  const running = createMemo(() => probeState() === "running");
  const preflightReady = createMemo(
    () => preflight()?.preflightState === "ready",
  );

  createEffect(() => {
    const authorityToken = getCommandAuthorityToken();
    if (!authorityAvailable() || authorityToken === undefined) {
      setPreflight(undefined);
      setPreflightError(undefined);
      setPreflightLoading(false);
      return;
    }

    setPreflight(undefined);
    setPreflightError(undefined);
    setPreflightLoading(true);
    void preflightSystemProviderProbe({ authorityToken })
      .then((response) => {
        setPreflight(response);
      })
      .catch((caught) => {
        setPreflight(undefined);
        setPreflightError(invocationErrorMessage(caught));
      })
      .finally(() => {
        setPreflightLoading(false);
      });
  });

  async function invokeProbe() {
    const authorityToken = getCommandAuthorityToken();
    if (authorityToken === undefined) {
      setProbeState("failed");
      setResult(undefined);
      setError("Command authority unavailable.");
      return;
    }

    setProbeState("running");
    setResult(undefined);
    setError(undefined);

    try {
      const response = await invokeSystemProviderProbe({
        authorityToken,
        idempotencyKey: generateCapabilityInvocationIdempotencyKey(),
      });
      setResult(response);
      setProbeState("succeeded");
    } catch (caught) {
      setProbeState("failed");
      setError(invocationErrorMessage(caught));
    }
  }

  return (
    <section
      class="dogfood-panel"
      aria-labelledby="dogfood-title"
      aria-busy={running()}
    >
      <div class="dogfood-panel__header">
        <div>
          <h2 class="dogfood-title" id="dogfood-title">
            Capability probe
          </h2>
          <div class="dogfood-summary">
            <span
              class={`status-badge status-badge--${
                authorityAvailable() ? "pass" : "warn"
              }`}
            >
              {authorityAvailable() ? "Ready" : "No authority"}
            </span>
            <span>{probeStateLabel(probeState())}</span>
          </div>
        </div>
        <button
          class="shell-button"
          type="button"
          disabled={
            !authorityAvailable() ||
            !preflightReady() ||
            preflightLoading() ||
            running()
          }
          onClick={() => {
            void invokeProbe();
          }}
        >
          Invoke
        </button>
      </div>

      <Show when={preflightLoading()}>
        <div class="status-message" aria-live="polite">
          Checking probe readiness.
        </div>
      </Show>

      <Show when={!preflightLoading() && preflightError()}>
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

      <Show when={!preflightLoading() && !preflightError() && preflight()}>
        {(snapshot) => (
          <dl class="dogfood-result" aria-live="polite">
            <DogfoodResultRow
              label="Readiness"
              value={snapshot().preflightState}
            />
            <DogfoodResultRow
              label="Readiness reason"
              value={snapshot().preflightReason}
            />
            <DogfoodResultRow
              label="Command origin"
              value={snapshot().commandOrigin}
            />
            <DogfoodResultRow
              label="Command allowed"
              value={formatBoolean(snapshot().commandAllowed)}
            />
            <DogfoodResultRow
              label="Command reason"
              value={snapshot().commandReason}
            />
            <DogfoodResultRow label="Caller" value={snapshot().callerPluginId} />
            <DogfoodResultRow
              label="Capability"
              value={snapshot().capabilityName}
            />
            <DogfoodResultRow
              label="Requested provider"
              value={formatNullable(snapshot().requestedProviderId)}
            />
            <DogfoodResultRow
              label="Selected provider"
              value={formatNullable(snapshot().selectedProviderId)}
            />
            <DogfoodResultRow
              label="Selected provider plugin"
              value={formatNullable(snapshot().selectedProviderPluginId)}
            />
            <DogfoodResultRow
              label="Selected capability"
              value={formatNullable(snapshot().selectedCapabilityName)}
            />
            <DogfoodResultRow
              label="Selected risk"
              value={formatNullable(snapshot().selectedRiskClass)}
            />
            <DogfoodResultRow
              label="Handler ready"
              value={formatNullableBoolean(snapshot().handlerReady)}
            />
          </dl>
        )}
      </Show>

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

      <Show when={!error() && result()}>
        {(snapshot) => (
          <dl class="dogfood-result" aria-live="polite">
            <DogfoodResultRow label="State" value={snapshot().resultState} />
            <DogfoodResultRow label="Reason" value={snapshot().resultReason} />
            <Show when={snapshot().selectedProviderId}>
              {(providerId) => (
                <div class="dogfood-result__row">
                  <dt>Provider</dt>
                  <dd>{providerId()}</dd>
                </div>
              )}
            </Show>
            <Show when={snapshot().responseProbe}>
              {(probe) => (
                <div class="dogfood-result__row">
                  <dt>Probe</dt>
                  <dd>{probe()}</dd>
                </div>
              )}
            </Show>
            <Show when={snapshot().traceEventSequence !== null}>
              <div class="dogfood-result__row">
                <dt>Trace</dt>
                <dd>#{snapshot().traceEventSequence}</dd>
              </div>
            </Show>
          </dl>
        )}
      </Show>
    </section>
  );
}

export function generateCapabilityInvocationIdempotencyKey(): string {
  if (typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join(
    "",
  );
}

function DogfoodResultRow(props: { label: string; value: string }) {
  return (
    <div class="dogfood-result__row">
      <dt>{props.label}</dt>
      <dd>{props.value}</dd>
    </div>
  );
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

function probeStateLabel(state: ProbeState): string {
  if (state === "running") {
    return "Running";
  }
  if (state === "succeeded") {
    return "Complete";
  }
  if (state === "failed") {
    return "Failed";
  }
  return "Idle";
}

function invocationErrorMessage(caught: unknown): string {
  if (caught instanceof ApiClientError) {
    return caught.message;
  }
  if (caught instanceof Error) {
    return caught.message;
  }
  return "Capability probe failed.";
}
