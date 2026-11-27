import { BraneMark, Button, DialogWindow } from "@brane-uikit";
import {
  For,
  Show,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  onMount,
  type JSX,
} from "solid-js";

import { ApiClientError } from "../../bridge/transport/apiClient";
import { fetchKernelStatus } from "../../bridge/operational/statusClient";
import { restartBranespace } from "../../bridge/operational/runtimeRestartClient";
import type { TrustedCommandOperations } from "../../bridge/governance/authority/trustedShellSession";
import {
  createStableShellAuthorityController,
  type ShellAuthorityRecoveryGuidance,
  type ShellAuthorityState,
} from "../../bridge/governance/authority/stableShellAuthority";
import type { ShellBootstrapResult } from "../../bootstrap/trustedShellBootstrap";
import { createRunControlsState } from "../../bootstrap/runControlsState";
import type {
  FullRestartRecoveryNotice,
  ManagedRuntimeReconciler,
} from "../../contracts/plugins/pluginLifecycle";
import type { KernelStatus } from "../../contracts/operational/status";
import { CapabilityInvocationDogfood } from "../system/status/CapabilityInvocationDogfood";
import { OverlayHost } from "./OverlayHost";
import { PermissionDecisionPanel } from "../permissions/PermissionDecisionPanel";
import { PermissionGrantAuditPanel } from "../permissions/PermissionGrantAuditPanel";
import { PermissionPromptabilityPanel } from "../permissions/PermissionPromptabilityPanel";
import { ProductSurfaceHost } from "./SurfaceHost";
import { RestartDialog } from "./RestartDialog";
import { DatabasePreparation } from "../system/plugins/manager/DatabasePreparation";
import type { RecordPreparationMonitor } from "../../contracts/plugins/recordPreparation";
import { UiAlert, UiLoadingIndicator } from "../ui/UiPrimitives";

interface ShellRootProps {
  bootstrap: ShellBootstrapResult;
}

export function ShellRoot(props: ShellRootProps) {
  const [restartOpen, setRestartOpen] = createSignal(false);
  const restartRuntime = (signal?: AbortSignal) => restartBranespace({ signal });
  if (props.bootstrap.state === "runtime_restart_required") {
    return (
      <div class="shell-root shell-root--product">
        <main class="shell-main">
          <section
            class="workspace-empty"
            data-runtime-restart-required
            role="alert"
            aria-labelledby="runtime-restart-required-title"
          >
            <div>
              <h3 id="runtime-restart-required-title">
                Finish the plugin update
              </h3>
              <p>{props.bootstrap.message}</p>
              <Button onClick={() => setRestartOpen(true)}>Restart Branespace…</Button>
            </div>
          </section>
          <Show when={restartOpen()}>
            <RestartDialog restart={restartRuntime} onClose={() => setRestartOpen(false)} />
          </Show>
        </main>
      </div>
    );
  }
  const session =
    props.bootstrap.state === "redeemed" ? props.bootstrap.session : undefined;
  const recovery =
    props.bootstrap.state === "redeemed" ? props.bootstrap.recovery : undefined;
  const initialRecoveryNotice =
    props.bootstrap.state === "redeemed"
      ? props.bootstrap.recoveryNotice
      : undefined;
  const authority =
    session === undefined
      ? undefined
      : createStableShellAuthorityController(session, recovery, {
          runtimeKind: import.meta.env.DEV ? "development" : "installed",
        });
  const initialAuthoritySnapshot = authority?.snapshot();
  const [preparation, setPreparation] = createSignal(initialAuthoritySnapshot?.preparation);
  const [preferenceScope, setPreferenceScope] = createSignal(initialAuthoritySnapshot?.preferenceScope);
  const [authorityState, setAuthorityState] = createSignal<ShellAuthorityState>(
    initialAuthoritySnapshot?.state ?? "unpaired",
  );
  const [recoveryGuidance, setRecoveryGuidance] = createSignal(
    initialAuthoritySnapshot?.recoveryGuidance,
  );
  const [recoveryNotice, setRecoveryNotice] =
    createSignal(initialRecoveryNotice);
  const [recoveryNoticeError, setRecoveryNoticeError] = createSignal<string>();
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
        setPreparation(snapshot.preparation);
        setPreferenceScope(snapshot.preferenceScope);
        setRecoveryGuidance(snapshot.recoveryGuidance);
        if (snapshot.recoveryNotice !== undefined) {
          setRecoveryNotice(snapshot.recoveryNotice);
          setRecoveryNoticeError(undefined);
        }
      });
    }
  });
  onCleanup(() => {
    unsubscribeAuthority();
    authority?.dispose();
  });

  async function acknowledgeRecoveryNotice(): Promise<void> {
    const notice = recoveryNotice();
    if (notice === undefined) return;
    try {
      await notice.acknowledge();
      if (recoveryNotice() === notice) {
        setRecoveryNotice(undefined);
        setRecoveryNoticeError(undefined);
      }
    } catch {
      setRecoveryNoticeError(
        "The recovery notice could not be dismissed yet. Try again.",
      );
    }
  }

  const recoveryRegion = () => (
    <ShellRecoveryRegion
      preparation={preparation()}
      bootstrapUnavailable={session === undefined}
      manualReconnect={authorityState() === "reconnecting" && recovery === undefined}
      guidance={recoveryGuidance()}
      notice={recoveryNotice()}
      noticeError={recoveryNoticeError()}
      onAcknowledgeNotice={() => void acknowledgeRecoveryNotice()}
    />
  );
  return (
    shellApplicationForPath(window.location.pathname) === "developer" ? (
      <DeveloperConsole
        commands={commandOperations()}
        recoveryRegion={recoveryRegion()}
      />
    ) : (
      <ProductShell
        interruptedPluginId={props.bootstrap.state === "redeemed" ? props.bootstrap.interruptedPluginId : undefined}
        restartRuntime={restartRuntime}
        commands={commandOperations()}
        preferenceScope={preferenceScope()}
        reconcileManagedRuntime={authority?.reconcileManagedRuntime}
        recoveryRegion={recoveryRegion()}
        workspaceCommands={authority?.commands}
        workspaceAuthorityState={workspaceAuthorityState()}
      />
    )
  );
}

interface ShellRecoveryRegionProps {
  preparation?: RecordPreparationMonitor;
  bootstrapUnavailable: boolean;
  manualReconnect: boolean;
  guidance: ShellAuthorityRecoveryGuidance | undefined;
  notice: FullRestartRecoveryNotice | undefined;
  noticeError: string | undefined;
  onAcknowledgeNotice: () => void;
}

function ShellRecoveryRegion(props: ShellRecoveryRegionProps) {
  const [showProgress, setShowProgress] = createSignal(false);
  return (
    <div class="shell-recovery-region">
      <Show when={props.preparation}>{(monitor) => <div class="status-message">
        <span>A plugin update is in progress.</span>
        <Button variant="quiet" onClick={() => setShowProgress(true)}>View update progress</Button>
        <Show when={showProgress()}><DialogWindow title="Plugin update" onClose={() => setShowProgress(false)}>
          <DatabasePreparation monitor={monitor()} onVerify={() => window.location.reload()} />
        </DialogWindow></Show>
      </div>}</Show>
      <Show when={props.bootstrapUnavailable}>
        <div data-shell-connect-browser>
          <UiAlert severity="warning" role="alert"
            title="Browser disconnected"
            actions={<a class="br-button" data-variant="secondary" href={window.location.href}>Reconnect</a>}>
            This browser is not connected to Branespace. Try reconnecting, or use
            a browser pairing link from Branespace. Your saved work and setup
            remain on this computer.
          </UiAlert>
        </div>
      </Show>
      <Show when={props.manualReconnect}>
        <div class="status-message" data-shell-manual-reconnect role="alert">
          <span>
            Reload this page to reconnect to Branespace. Your saved work and
            setup remain on this computer.
          </span>
          <a class="system-action system-action--quiet" href={window.location.href}>
            Reload page
          </a>
        </div>
      </Show>
      <Show when={props.guidance}>
        {(guidance) => (
          <div
            class="status-message"
            data-managed-runtime-held-guidance
            role="alert"
          >
            <span>{guidance().message}</span>
            <a
              class="system-action system-action--quiet"
              href={window.location.href}
            >
              Reload page
            </a>
          </div>
        )}
      </Show>
      <Show when={props.notice}>
        {(notice) => (
          <div
            class="status-message"
            data-full-restart-recovery-notice
            role="status"
          >
            <span>{notice().message}</span>
            <Button variant="quiet"
              class="system-action system-action--quiet"
              type="button"
              onClick={props.onAcknowledgeNotice}
            >
              Dismiss recovery notice
            </Button>
            <Show when={props.noticeError}>
              {(message) => <span role="alert">{message()}</span>}
            </Show>
          </div>
        )}
      </Show>
    </div>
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
  recoveryRegion: JSX.Element;
}

interface ProductShellProps extends ShellApplicationProps {
  interruptedPluginId?: string;
  restartRuntime: (signal?: AbortSignal) => Promise<void>;
  preferenceScope?: string;
  reconcileManagedRuntime: ManagedRuntimeReconciler | undefined;
  workspaceCommands: TrustedCommandOperations | undefined;
  workspaceAuthorityState: "active" | "locked" | "suspended";
}

function ProductShell(props: ProductShellProps) {
  const runControls = createRunControlsState();
  createEffect(() => runControls.setAuthority(props.commands));
  onCleanup(() => runControls.dispose());
  return (
    <div class="shell-root shell-root--product">
      <main class="shell-main">
        <ProductSurfaceHost
          interruptedPluginId={props.interruptedPluginId}
          restartRuntime={props.restartRuntime}
          runControls={runControls.source}
          runControlOperations={props.commands ? runControls.operations : undefined}
          onboarding={props.commands}
          pluginLifecycle={props.commands}
          recoveryRegion={props.recoveryRegion}
          reconcileManagedRuntime={props.reconcileManagedRuntime}
          managedContexts={props.commands?.managedContexts}
          managedConversations={props.commands?.managedConversations}
          managedQueue={props.commands?.managedQueue}
          coreStorage={props.commands?.coreStorage}
          nativeStats={props.commands?.nativeStats}
          agentDebugger={props.commands?.agentDebugger}
          pluginSettings={props.commands}
          defaultConnectionCredentials={props.commands}
          memoryRebuilds={props.commands}
          pluginRegistries={props.commands}
          pluginPreviews={props.commands}
          connections={props.commands}
          remoteTools={props.commands}
          functionToolProfiles={props.commands}
          updateSetup={props.commands?.updateSetup}
          updateSetupPreferenceScope={props.preferenceScope}
          routingProfiles={props.commands?.routingProfiles}
          scheduler={props.commands?.scheduler}
          functionToolGrants={props.commands}
          browserBindings={props.commands}
          domainRecordAuthorities={props.commands}
          relevanceAuthorizations={props.commands}
          relevanceIndexes={props.commands}
          agenticHost={props.commands}
          domainRecords={props.commands}
          pluginViews={props.commands}
          channels={props.commands}
          spatialSemanticRecords={props.commands}
          feedback={props.commands}
          operationalFailures={props.commands}
          notifications={props.commands}
          workspaceCommands={props.workspaceCommands}
          workspaceAuthorityState={props.workspaceAuthorityState}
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
          <BraneMark class="shell-brand__logo" />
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
        {props.recoveryRegion}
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
              <Button variant="secondary"
                class="shell-button"
                type="button"
                disabled={loading()}
                onClick={() => {
                  void refreshStatus();
                }}
              >
                Refresh
              </Button>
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
