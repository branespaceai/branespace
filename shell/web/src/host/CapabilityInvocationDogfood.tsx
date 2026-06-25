import { Show, createMemo, createSignal } from "solid-js";

import { ApiClientError } from "../bridge/apiClient";
import { invokeSystemProviderProbe } from "../bridge/capabilityInvocationClient";
import type { CapabilityInvocationResponse } from "../contracts/capabilityInvocation";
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
  const authorityAvailable = createMemo(
    () =>
      props.authorityState === "redeemed" &&
      getCommandAuthorityToken() !== undefined,
  );
  const running = createMemo(() => probeState() === "running");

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
          disabled={!authorityAvailable() || running()}
          onClick={() => {
            void invokeProbe();
          }}
        >
          Invoke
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

      <Show when={!error() && result()}>
        {(snapshot) => (
          <dl class="dogfood-result" aria-live="polite">
            <div class="dogfood-result__row">
              <dt>State</dt>
              <dd>{snapshot().resultState}</dd>
            </div>
            <div class="dogfood-result__row">
              <dt>Reason</dt>
              <dd>{snapshot().resultReason}</dd>
            </div>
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
