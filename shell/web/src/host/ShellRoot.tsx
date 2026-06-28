import { For, Show, createSignal, onMount } from "solid-js";

import { ApiClientError } from "../bridge/apiClient";
import { fetchKernelStatus } from "../bridge/statusClient";
import type { KernelStatus } from "../contracts/status";
import { CapabilityInvocationDogfood } from "./CapabilityInvocationDogfood";
import { OverlayHost } from "./OverlayHost";
import { PermissionDecisionPanel } from "./PermissionDecisionPanel";
import { PermissionGrantAuditPanel } from "./PermissionGrantAuditPanel";
import { PermissionPromptabilityPanel } from "./PermissionPromptabilityPanel";
import {
  type ShellAuthorityBootstrapState,
  bootstrapShellAuthorityFromLocation,
} from "./shellAuthority";
import { SurfaceHost } from "./SurfaceHost";

export function ShellRoot() {
  const [status, setStatus] = createSignal<KernelStatus>();
  const [error, setError] = createSignal<string>();
  const [loading, setLoading] = createSignal(false);
  const [authorityState, setAuthorityState] =
    createSignal<ShellAuthorityBootstrapState>("absent");

  async function refreshStatus() {
    setLoading(true);
    setError(undefined);

    try {
      setStatus(await fetchKernelStatus());
    } catch (caught) {
      setStatus(undefined);
      setError(statusErrorMessage(caught));
    } finally {
      setLoading(false);
    }
  }

  onMount(() => {
    void bootstrapShellAuthorityFromLocation().then((result) => {
      setAuthorityState(result.state);
    });
    void refreshStatus();
  });

  return (
    <div class="shell-root">
      <header class="shell-header">
        <div class="shell-brand">
          <p class="shell-name">branespace.ai</p>
          <p class="shell-tagline">
            Your personal AI operating space for agentic, multimodal human-machine
            collaboration.
          </p>
        </div>
      </header>
      <main class="shell-main">
        <section
          class="status-panel"
          aria-busy={loading()}
          aria-labelledby="status-title"
        >
          <div class="status-panel__header">
            <div>
              <h1 class="status-title" id="status-title">
                Local node
              </h1>
              <StatusSummary status={status()} loading={loading()} />
            </div>
            <div class="status-actions">
              <button
                class="shell-button"
                type="button"
                disabled={loading()}
                onClick={() => {
                  void refreshStatus();
                }}
              >
                Refresh
              </button>
            </div>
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

          <Show when={!error() && loading() && !status()}>
            <div class="status-message" aria-live="polite">
              Checking status
            </div>
          </Show>

          <Show when={!error() && status()}>
            {(snapshot) => (
              <ul
                class="status-list"
                aria-label="Kernel status checks"
                aria-live="polite"
              >
                <For each={snapshot().checks}>
                  {(check) => (
                    <li class={`status-row status-row--${check.state}`}>
                      <span class="status-dot" aria-hidden="true" />
                      <span class="status-check-name">{check.name}</span>
                      <span class="status-check-detail">{check.detail}</span>
                    </li>
                  )}
                </For>
              </ul>
            )}
          </Show>
        </section>
        <CapabilityInvocationDogfood authorityState={authorityState()} />
        <PermissionDecisionPanel />
        <PermissionPromptabilityPanel authorityState={authorityState()} />
        <PermissionGrantAuditPanel />
        <SurfaceHost />
        <OverlayHost />
      </main>
    </div>
  );
}

interface StatusSummaryProps {
  status: KernelStatus | undefined;
  loading: boolean;
}

function StatusSummary(props: StatusSummaryProps) {
  return (
    <div class="status-summary">
      <Show
        when={props.status}
        fallback={<span>{props.loading ? "Checking" : "Not connected"}</span>}
      >
        {(snapshot) => (
          <>
            <span
              class={`status-badge status-badge--${snapshot().healthy ? "pass" : "fail"}`}
            >
              {snapshot().healthy ? "Healthy" : "Unhealthy"}
            </span>
            <span>{snapshot().checks.length} checks</span>
          </>
        )}
      </Show>
    </div>
  );
}

function statusErrorMessage(caught: unknown): string {
  if (caught instanceof ApiClientError) {
    return caught.message;
  }
  if (caught instanceof Error) {
    return caught.message;
  }
  return "Unable to read local branespace status.";
}
