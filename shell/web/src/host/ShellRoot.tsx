import { For, Show, createMemo, createSignal, onCleanup, onMount } from "solid-js";

import { ApiClientError } from "../bridge/apiClient";
import { fetchKernelStatus } from "../bridge/statusClient";
import type { TrustedCommandOperations } from "../bridge/trustedShellSession";
import {
  createStableShellAuthorityController,
  type ShellAuthorityState,
} from "../bridge/stableShellAuthority";
import type { ShellBootstrapResult } from "../bootstrap/trustedShellBootstrap";
import { createBundledSystemModules } from "../bootstrap/bundledSystemModules";
import type { KernelStatus } from "../contracts/status";
import { CapabilityInvocationDogfood } from "./CapabilityInvocationDogfood";
import { OverlayHost } from "./OverlayHost";
import { PermissionDecisionPanel } from "./PermissionDecisionPanel";
import { PermissionGrantAuditPanel } from "./PermissionGrantAuditPanel";
import { PermissionPromptabilityPanel } from "./PermissionPromptabilityPanel";
import { ProductSurfaceHost } from "./SurfaceHost";
import { UiLoadingIndicator } from "./UiPrimitives";

interface ShellRootProps {
  bootstrap: ShellBootstrapResult;
}

export function ShellRoot(props: ShellRootProps) {
  const session =
    props.bootstrap.state === "redeemed" ? props.bootstrap.session : undefined;
  const recovery =
    props.bootstrap.state === "redeemed" ? props.bootstrap.recovery : undefined;
  const authority =
    session === undefined
      ? undefined
      : createStableShellAuthorityController(session, recovery);
  const [authorityState, setAuthorityState] = createSignal<ShellAuthorityState>(
    authority?.snapshot().state ?? "unpaired",
  );
  const commandOperations = createMemo(() =>
    authorityState() === "active" ? authority?.commands : undefined,
  );
  const workspaceAuthorityState = createMemo(() =>
    workspaceStateForAuthority(authorityState()),
  );
  let unsubscribeAuthority: () => void = () => {};
  onMount(() => {
    if (authority !== undefined) {
      unsubscribeAuthority = authority.subscribe((snapshot) => {
        setAuthorityState(snapshot.state);
      });
    }
  });
  onCleanup(() => {
    unsubscribeAuthority();
    authority?.dispose();
  });

  return shellApplicationForPath(window.location.pathname) === "developer" ? (
    <DeveloperConsole commands={commandOperations()} />
  ) : (
    <ProductShell
      commands={commandOperations()}
      workspaceCommands={authority?.commands}
      workspaceAuthorityState={workspaceAuthorityState()}
    />
  );
}

function workspaceStateForAuthority(
  state: ShellAuthorityState,
): "active" | "locked" | "suspended" {
  if (state === "active") return "active";
  if (state === "reconnecting") return "locked";
  return "suspended";
}

interface ShellApplicationProps {
  commands: TrustedCommandOperations | undefined;
}

interface ProductShellProps extends ShellApplicationProps {
  workspaceCommands: TrustedCommandOperations | undefined;
  workspaceAuthorityState: "active" | "locked" | "suspended";
}

function ProductShell(props: ProductShellProps) {
  const systemModules = createBundledSystemModules({
    memoryManager: () => props.commands,
    defaultConnectionCredentials: () => props.commands,
  });
  return (
    <div class="shell-root shell-root--product">
      <main class="shell-main">
        <ProductSurfaceHost
          onboarding={props.commands}
          pluginLifecycle={props.commands}
          pluginSettings={props.commands}
          pluginRegistries={props.commands}
          connections={props.commands}
          browserBindings={props.commands}
          domainRecordAuthorities={props.commands}
          relevanceAuthorizations={props.commands}
          agenticHost={props.commands}
          domainRecords={props.commands}
          pluginViews={props.commands}
          spatialSemanticRecords={props.commands}
          workspaceCommands={props.workspaceCommands}
          workspaceAuthorityState={props.workspaceAuthorityState}
          systemModules={systemModules}
        />
        <OverlayHost />
      </main>
    </div>
  );
}

function DeveloperConsole(props: ShellApplicationProps) {
  const [status, setStatus] = createSignal<KernelStatus>();
  const [error, setError] = createSignal<string>();
  const [loading, setLoading] = createSignal(false);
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
  onMount(() => void refreshStatus());

  return (
    <div class="shell-root shell-root--developer">
      <header class="shell-header">
        <div class="shell-brand">
          <img
            class="shell-brand__logo"
            src="/brane-manifold-logo.png"
            alt=""
            aria-hidden="true"
          />
          <div>
            <p class="shell-name">branespace.ai</p>
            <p class="shell-tagline">
              Your personal AI operating space for agentic, multimodal human-machine
              collaboration.
            </p>
          </div>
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

          <Show when={!error() && loading()}>
            <UiLoadingIndicator
              class="status-message"
              label="Checking local node status…"
            />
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
        <CapabilityInvocationDogfood commands={props.commands} />
        <PermissionDecisionPanel />
        <PermissionPromptabilityPanel commands={props.commands} />
        <PermissionGrantAuditPanel />
        <OverlayHost />
      </main>
    </div>
  );
}

export function shellApplicationForPath(pathname: string): "product" | "developer" {
  return pathname === "/developer" || pathname.startsWith("/developer/")
    ? "developer"
    : "product";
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
