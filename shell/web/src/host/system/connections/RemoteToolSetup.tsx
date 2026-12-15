import { ConnectionDisclosure, ConnectionSelect } from "./ConnectionControls";
import { Button, Icon } from "@brane-uikit";
import { For, Show, createEffect, createMemo, createSignal, onCleanup, untrack } from "solid-js";
import type { ConnectionRecord } from "../../../contracts/connections/connections";
import type { OAuthAuthorizationStatus, OAuthConnectionOperations } from "../../../contracts/connections/oauthConnections";
import { OAuthConnectionSetup } from "./OAuthConnectionSetup";
import { createFunctionToolProfilesController } from "../profiles/functionTools/functionToolProfilesController";
import type { FunctionToolProfile, FunctionToolProfileOperations } from "../../../contracts/functionTools/functionTools";
import {
  RemoteCatalogAccessReviewError, RemoteCatalogLoadError, RemoteToolMutationError, type RemoteCatalogAccess, type RemoteCatalogOperation,
  type RemoteClientOptions, type RemoteClientSelection, type RemoteSource,
  type RemoteTarget, type RemoteToolOperations,
} from "../../../contracts/connections/remoteTools";
import { UiAlert, UiAsyncButton, UiLoadingIndicator, UiKeyValueTable } from "../../ui/UiPrimitives";

export interface ConnectionProfileDestination {
  readonly profile: FunctionToolProfile;
  readonly target: RemoteTarget;
}

interface RemoteToolSetupProps {
  readonly source: RemoteSource;
  readonly connections: readonly ConnectionRecord[];
  readonly operations: RemoteToolOperations | undefined;
  readonly oauthOperations?: Partial<OAuthConnectionOperations>;
  readonly refreshRevision: number;
  readonly fixedConnectionId?: string;
  readonly disabled?: boolean;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly onCatalogChange?: (operation: RemoteCatalogOperation | null | undefined) => void;
  readonly onDone?: () => void;
  readonly onOpenProfiles?: (destination?: ConnectionProfileDestination) => void;
  readonly profileOperations?: FunctionToolProfileOperations;
  readonly onOpenPlugins?: () => void;
  readonly doneLabel?: string;
  readonly preferToolsStep?: boolean;
  readonly takeSignInRequest?: () => boolean;
}

export function RemoteToolSetup(props: RemoteToolSetupProps) {
  type Step = "signin" | "gateway" | "tools";
  const [step, setStep] = createSignal<Step>(props.source.authenticationClass === "oauth_bearer" ? "signin" : "gateway");
  const [connectionId, setConnectionId] = createSignal("");
  const [selection, setSelection] = createSignal<RemoteClientSelection>();
  const [options, setOptions] = createSignal<RemoteClientOptions>();
  const [optionId, setOptionId] = createSignal("");
  const [access, setAccess] = createSignal<RemoteCatalogAccess>();
  const [gatewayReviewRequired, setGatewayReviewRequired] = createSignal(false);
  const [operation, setOperation] = createSignal<RemoteCatalogOperation | null>();
  const [attemptedOperationId, setAttemptedOperationId] = createSignal<string>();
  const [oauthStatus, setOAuthStatus] = createSignal<OAuthAuthorizationStatus>();
  const [rejectedAuthorization, setRejectedAuthorization] = createSignal<{
    authorizationId: string | null; generation: number | null;
  }>();
  const [loading, setLoading] = createSignal(false);
  const [activity, setActivity] = createSignal<string>();
  const busy = () => activity() !== undefined;
  const [oauthBusy, setOAuthBusy] = createSignal(false);
  const [error, setError] = createSignal<string | RemoteCatalogAccessReviewError | RemoteCatalogLoadError | RemoteToolMutationError>();
  const [oauthInspectionRevision, setOAuthInspectionRevision] = createSignal(0);
  const [feedback, setFeedback] = createSignal<string>();
  const [unknownAttempt, setUnknownAttempt] = createSignal<(() => Promise<void>)>();
  const [now, setNow] = createSignal(Date.now());
  const [optionsDeadline, setOptionsDeadline] = createSignal(0);
  const [accessDeadline, setAccessDeadline] = createSignal(0);
  let generation = 0;
  let recoveryScope: string | undefined;
  let recoveryOperations: RemoteToolOperations | undefined;
  let readController: AbortController | undefined;
  let commandController: AbortController | undefined;
  let openedTools = false;
  let gatewayHeading: HTMLHeadingElement | undefined;
  let toolsHeading: HTMLHeadingElement | undefined;
  const clock = window.setInterval(() => setNow(Date.now()), 1_000);

  const candidates = createMemo(() => props.connections.filter((connection) =>
    connection.connectionTypeId === props.source.connectionTypeId && connection.status === "active"));
  const selectedConnectionId = createMemo(() => props.source.connectionId ?? props.fixedConnectionId ?? connectionId());
  const connection = createMemo(() => candidates().find((item) => item.connectionId === selectedConnectionId()));
  const target = createMemo(() => selectedConnectionId() === "" ? undefined : {
    sourceId: props.source.sourceId, connectionId: selectedConnectionId(),
  });
  const sourceEnabled = createMemo(() => props.source.state === "declared" || props.source.state === "active");
  const enabled = createMemo(() => props.operations !== undefined && sourceEnabled() && connection() !== undefined);
  const unresolved = createMemo(() => {
    const current = operation();
    return current !== undefined && current !== null && ["reserved", "dispatch_started", "unavailable"].includes(current.status);
  });
  const oauthReady = createMemo(() => props.source.authenticationClass !== "oauth_bearer" || (
    oauthStatus()?.connectionId === selectedConnectionId() && oauthStatus()?.lifecycleState === "ready" &&
    !oauthStatus()?.disconnectPending && (oauthStatus()?.refreshAvailable === true || (oauthStatus()?.expiresAtEpochMs ?? 0) > now())
  ));
  const reauthorizationRequired = () => rejectedAuthorization() !== undefined;
  const locked = createMemo(() => props.disabled === true || !enabled() || !oauthReady() || reauthorizationRequired() || busy() || oauthBusy() || loading() || unknownAttempt() !== undefined);
  const freshOptions = createMemo(() => options() !== undefined && now() < optionsDeadline());
  const freshAccess = createMemo(() => access() !== undefined && now() < accessDeadline());
  const errorMessage = () => { const value = error(); return typeof value === "string" ? value : value?.message; };
  const oauthRecoveryRequired = () => {
    const value = error();
    return value instanceof RemoteToolMutationError && value.reason === "oauth_recovery_required";
  };
  const catalogCallerUnavailable = () => {
    const value = error();
    return value instanceof RemoteCatalogAccessReviewError && value.reason === "catalog_caller_unavailable";
  };
  const savedGatewayName = createMemo(() => options()?.options.find((item) => item.clientId === selection()?.clientId)?.publicName ?? "Saved gateway unavailable");
  const usesOAuth = () => props.source.authenticationClass === "oauth_bearer";
  const soleGateway = () => {
    const choices = options()?.options;
    return usesOAuth() && choices?.length === 1 ? choices[0] : undefined;
  };
  const steps = createMemo(() => [
    usesOAuth() ? { id: "signin" as const, title: "Sign in" } : { id: "gateway" as const, title: "Connection method" },
    { id: "tools" as const, title: "Tools" },
  ]);
  const toolsStep = () => selection()?.state === "selected" && !gatewayReviewRequired() ? "tools" : "gateway";
  const catalogReady = createMemo(() => operation()?.status === "observed" && operation()?.dispatchStatus !== "unknown" && operation()?.catalogAvailable === true &&
    (operation()?.expiresAtEpochMs ?? 0) > now());
  const showResult = () => !busy() && !loading() && !unknownAttempt() && !errorMessage();
  const currentToolCount = () => catalogReady() && showResult() ? operation()?.acceptedCount : undefined;
  createEffect(() => props.onBusyChange?.(busy() || oauthBusy()));

  function navigate(next: Step) {
    if (busy() || oauthBusy() || next !== "signin" && (!oauthReady() || reauthorizationRequired()) || next === "tools" && selection()?.state !== "selected") return;
    setStep(next);
    setFeedback(undefined);
    if (next === "tools" && !freshAccess()) void review();
    if (next === "gateway" && !freshOptions() && !loading()) void refresh();
  }

  function continueToTools() {
    const next = toolsStep();
    navigate(next);
    if (step() === next) (next === "tools" ? toolsHeading : gatewayHeading)?.focus();
  }

  function showCatalog(value: RemoteCatalogOperation | null | undefined, fromRequest = false) {
    if (fromRequest) setAttemptedOperationId(value?.operationId);
    setOperation(value);
    props.onCatalogChange?.(value);
  }

  function showOAuthStatus(value: OAuthAuthorizationStatus | undefined) {
    untrack(() => {
      const rejected = rejectedAuthorization();
      if (rejected !== undefined && value?.connectionId === selectedConnectionId() && value.lifecycleState === "ready" &&
          value.authorizationId !== null && value.generation !== null &&
          (value.authorizationId !== rejected.authorizationId || value.generation !== rejected.generation)) {
        setRejectedAuthorization(undefined);
        setError(undefined);
      }
      setOAuthStatus(value);
      if (value?.lifecycleState === "ready" && oauthRecoveryRequired()) setError(undefined);
    });
  }

  createEffect(() => {
    props.refreshRevision;
    const operations = props.operations;
    const scope = target();
    props.source.revision;
    connection()?.updatedAt;
    const nextRecoveryScope = JSON.stringify([scope?.sourceId, scope?.connectionId, props.source.revision, connection()?.updatedAt]);
    if (nextRecoveryScope === recoveryScope && recoveryOperations === operations) {
      untrack(async () => {
        if (busy() || oauthBusy() || unknownAttempt()) return;
        const expected = generation;
        await refresh(operations, scope);
        if (expected === generation && step() === "tools" && !catalogReady() && !error()) await review();
      });
      return;
    }
    recoveryScope = nextRecoveryScope;
    recoveryOperations = operations;
    setGatewayReviewRequired(false);
    setRejectedAuthorization(undefined);
    setAttemptedOperationId(undefined);
    openedTools = false;
    generation += 1;
    readController?.abort();
    commandController?.abort();
    setSelection(undefined);
    setOptions(undefined);
    setAccess(undefined);
    setOperation(undefined);
    setOptionId("");
    setError(undefined);
    setFeedback(undefined);
    setLoading(false);
    setActivity(undefined);
    setUnknownAttempt(undefined);
    setStep(props.source.authenticationClass === "oauth_bearer" ? "signin" : "gateway");
    if (operations !== undefined && scope !== undefined) untrack(() => void refresh(operations, scope));
  });

  // Reading a completed browser callback advances presentation, never permissions.
  createEffect((previous: boolean | undefined) => {
    const ready = oauthReady();
    const pending = busy() || oauthBusy() || loading();
    if (props.source.authenticationClass === "oauth_bearer") {
      if (!ready) setStep("signin");
      else if (!previous) {
        if (pending) return false;
        untrack(() => navigate(toolsStep()));
      }
    }
    return ready;
  });

  createEffect(() => {
    if (props.preferToolsStep && !openedTools && !loading() && !busy() && !oauthBusy() &&
        oauthReady() && selection()?.state === "selected") {
      openedTools = true;
      untrack(() => { if (step() !== "tools") navigate("tools"); });
    }
  });

  onCleanup(() => {
    generation += 1;
    readController?.abort();
    commandController?.abort();
    window.clearInterval(clock);
    props.onBusyChange?.(false);
  });

  async function refresh(operations = props.operations, scope = target()) {
    if (operations === undefined || scope === undefined || busy() || props.disabled) return;
    const expected = generation;
    readController?.abort();
    const controller = new AbortController();
    readController = controller;
    const timeout = window.setTimeout(() => controller.abort(), 8_000);
    setLoading(true);
    setError(undefined);
    setAccess(undefined);
    setOptions(undefined);
    setOptionId("");
    try {
      const request = { ...scope, signal: controller.signal };
      const [chosen, available, latest] = await Promise.allSettled([
        operations.inspectRemoteClientSelection(request), operations.listRemoteClientOptions(request), operations.inspectLatestRemoteCatalog(request),
      ]);
      if (expected !== generation || controller !== readController) return;
      if (available.status === "fulfilled" && chosen.status === "fulfilled" && available.value.selectionRevision !== chosen.value.revision) {
        setSelection(undefined);
        showCatalog(undefined);
        if (step() === "tools") setStep("gateway");
        setError("The gateway choice changed. Reload connection methods before continuing.");
        return;
      }
      setSelection(chosen.status === "fulfilled" ? chosen.value : undefined);
      showCatalog(latest.status === "fulfilled" ? latest.value.operation : undefined);
      if (available.status === "fulfilled") {
        setOptions(available.value);
        setOptionsDeadline(Date.now() + available.value.expiresInSeconds * 1_000);
        const saved = chosen.status === "fulfilled" ? chosen.value.clientId : undefined;
        setOptionId(available.value.options.find(item => item.clientId === saved)?.optionId ??
          (available.value.options.length === 1 ? available.value.options[0]!.optionId : ""));
      }
      if ([chosen, available, latest].some((result) => result.status === "rejected")) {
        setError("Some MCP setup details are unavailable. Refresh to inspect the current state.");
      }
    } finally {
      window.clearTimeout(timeout);
      if (controller === readController) {
        readController = undefined;
        setLoading(false);
      }
    }
  }

  async function refreshToolStatus() {
    const expected = generation;
    await refresh();
    if (expected !== generation || step() !== "tools" || error() || unknownAttempt()) return;
    if (selection()?.state === "selected") await review();
    else navigate("gateway");
  }

  async function review() {
    const operations = props.operations;
    const scope = target();
    if (operations === undefined || scope === undefined || locked() || selection()?.state !== "selected") return;
    const expected = generation;
    const controller = new AbortController();
    readController = controller;
    const timeout = window.setTimeout(() => controller.abort(), 8_000);
    setLoading(true);
    setAccess(undefined);
    setError(undefined);
    try {
      const result = await operations.reviewRemoteCatalogAccess({ ...scope, signal: controller.signal });
      if (expected !== generation || controller !== readController) return;
      if (result.connectionId !== scope.connectionId || result.sourceId !== scope.sourceId ||
          result.selectionRevision !== selection()?.revision) {
        setError("The gateway choice changed. Refresh before reviewing catalog access.");
        return;
      }
      setAccess(result);
      setGatewayReviewRequired(false);
      setRejectedAuthorization(undefined);
      setAccessDeadline(Math.min(Date.now() + result.expiresInSeconds * 1_000,
        result.recipientReview === undefined ? Infinity : Date.parse(result.recipientReview.expires_at)));
      return result;
    } catch (caught) {
      if (expected !== generation || controller !== readController) return;
      if (caught instanceof RemoteCatalogAccessReviewError) {
        if (caught.reason === "client_selection_required") {
          setGatewayReviewRequired(true);
          setOptionsDeadline(0);
        } else if (caught.reason === "oauth_reauthorization_required") setRejectedAuthorization({ authorizationId: oauthStatus()?.authorizationId ?? null,
          generation: oauthStatus()?.generation ?? null });
        setError(caught);
      } else setError("Catalog access cannot be reviewed for this connection right now.");
    } finally {
      window.clearTimeout(timeout);
      if (controller === readController) {
        readController = undefined;
        setLoading(false);
      }
    }
  }

  async function attempt(label: string, action: (signal: AbortSignal) => Promise<{ message: string | undefined; apply: () => void }>, timeoutMs = 60_000) {
    if (busy() || props.disabled) return false;
    const expected = generation;
    const controller = new AbortController();
    commandController = controller;
    const timeout = window.setTimeout(() => controller.abort(), timeoutMs);
    setActivity(label);
    setError(undefined);
    setFeedback(undefined);
    try {
      const result = await action(controller.signal);
      if (expected !== generation) return false;
      result.apply();
      setUnknownAttempt(undefined);
      setFeedback(result.message);
      return true;
    } catch (caught) {
      if (expected !== generation) return false;
      if (caught instanceof RemoteCatalogLoadError) {
        const rejected = caught.rejectedOperation;
        if (rejected?.status === "rejected" && rejected.connectionId === target()?.connectionId && rejected.sourceId === target()?.sourceId) {
          showCatalog(rejected, true);
          setUnknownAttempt(undefined);
          return false;
        }
        setError(caught);
        if (caught.state === "oauth_recovery_required" || caught.state === "oauth_reauthorization_required") {
          setOAuthStatus(undefined); setStep("signin");
          setOAuthInspectionRevision(value => value + 1);
        }
        setAccess(undefined); setOptions(undefined);
        return false;
      }
      const failure = caught instanceof RemoteToolMutationError ? caught : new RemoteToolMutationError("outcome_unknown");
      if (failure.reason === "oauth_recovery_required" && props.source.authenticationClass === "oauth_bearer") {
        // Core proved this catalog request never dispatched. OAuth uncertainty
        // stays with its own durable recovery flow; never repeat token refresh.
        setError(failure);
        setUnknownAttempt(undefined);
        setOAuthStatus(undefined);
        setStep("signin");
        setOAuthInspectionRevision(value => value + 1);
      } else {
        setError(failure.message);
        if (failure.outcome === "outcome_unknown") setUnknownAttempt(() => async () => { await attempt(label, action, timeoutMs); });
      }
      setAccess(undefined);
      setOptions(undefined);
      return false;
    } finally {
      window.clearTimeout(timeout);
      if (commandController === controller) {
        commandController = undefined;
        setActivity(undefined);
      }
    }
  }

  async function saveGateway(clear = false) {
    const operations = props.operations;
    const scope = target();
    const chosen = selection();
    const available = options();
    const option = available?.options.find((item) => item.optionId === optionId());
    if (operations === undefined || scope === undefined || locked() || chosen === undefined) return;
    if (!clear && (!freshOptions() || available === undefined || option === undefined || available.selectionRevision !== chosen.revision)) return;
    if (clear && chosen.state !== "selected") return;
    const request = { ...scope, expectedRevision: chosen.revision, idempotencyKey: crypto.randomUUID() };
    const save = clear ? undefined : { ...request, snapshotId: available!.snapshotId, optionId: option!.optionId };
    const saved = await attempt("Saving gateway…", async (signal) => {
      const result = clear
        ? await operations.clearRemoteClientSelection({ ...request, signal })
        : await operations.saveRemoteClientSelection({ ...save!, signal });
      return {
        message: result.selection.state === "selected" ? "Gateway choice saved. Review catalog access next." : "Gateway choice cleared.",
        apply() {
          setSelection(result.selection);
          if (catalogReady()) showCatalog(undefined);
          setGatewayReviewRequired(false);
          setOptionsDeadline(0);
          setOptionId("");
          setAccess(undefined);
        },
      };
    });
    if (saved && !clear) navigate("tools");
  }

  async function catalogAction(action: "authorize" | "revoke" | "discover") {
    const operations = props.operations;
    const scope = target();
    const reviewed = access();
    if (operations === undefined || scope === undefined || reviewed === undefined || locked() ||
        (action !== "revoke" && unresolved())) return;
    const expected = generation;
    if (!freshAccess()) {
      if (action !== "discover" || reviewed.grantStatus !== "active" || unresolved()) return;
      await attempt("Discovering tools…", async signal => {
        const result = await operations.loadRemoteCatalog({ ...scope, refresh: true, signal });
        return { message: undefined, apply: () => showCatalog(result, true) };
      }, 120_000);
      return;
    }
    if (action === "discover" && (reviewed.grantStatus !== "active" || reviewed.grantRevision === null || unresolved())) return;
    const request = { ...scope, requirementId: reviewed.requirementId, expectedSelectionRevision: reviewed.selectionRevision,
      expectedGrantRevision: reviewed.grantRevision, idempotencyKey: crypto.randomUUID() };
    // Core's 60-second discovery budget starts after admission. Allow the
    // preceding review checks and subsequent result inspection to finish too.
    const label = { discover: "Discovering tools…", authorize: "Saving catalog access…", revoke: "Revoking catalog access…" }[action];
    const saved = await attempt(label, async (signal) => {
      if (action === "discover") {
        const result = await operations.discoverRemoteCatalog({ ...request, expectedGrantRevision: reviewed.grantRevision!, signal });
        return { message: undefined, apply: () => showCatalog(result, true) };
      }
      const result = action === "authorize" ? await operations.authorizeRemoteCatalog({ ...request, recipientReview: reviewed.recipientReview, signal }) : await operations.revokeRemoteCatalog({ ...request, signal });
      return { message: result.action === "revoke" ? "Catalog access removed." : undefined,
        apply: () => setAccess(undefined) };
    }, action === "discover" ? 120_000 : 60_000);
    if (!saved || action === "discover" || generation !== expected) return;
    const current = await review();
    if (action !== "authorize" || generation !== expected || !current || access() !== current) return;
    if (current.grantStatus !== "active" || current.grantRevision === null || !freshAccess() ||
        current.clientId !== reviewed.clientId || current.endpoint !== reviewed.endpoint ||
        current.authorityScopeDigest !== reviewed.authorityScopeDigest || current.selectionRevision !== reviewed.selectionRevision) {
      setError("Tool access changed during setup. Review the current access before loading tools.");
      return;
    }
    await catalogAction("discover");
  }

  function nextGateway() {
    const saved = selection(), option = options()?.options.find(item => item.optionId === optionId());
    if (!gatewayReviewRequired() && saved?.state === "selected" && option?.clientId === saved.clientId) navigate("tools");
    else return saveGateway();
  }

  return (
    <section class="remote-tool-setup remote-tool-setup--wizard" aria-label={`MCP setup for ${props.source.publicName}`}>
      <Show when={props.fixedConnectionId === undefined}>
        <header><h3>{props.source.publicName}</h3></header>
      </Show>
      <Show when={props.source.connectionId === null && props.fixedConnectionId === undefined}>
        <ConnectionSelect label="Connection" ariaLabel="MCP connection" value={connectionId()} disabled={busy() || oauthBusy()}
          onChange={setConnectionId} placeholder="Choose a connection"
          options={candidates().map(item => ({ value: item.connectionId, label: item.displayName }))} />
      </Show>
      <nav class="remote-tools__steps" aria-label="MCP setup steps"><ol>
        <For each={steps()}>{(item, index) => <li>
          <Button variant="quiet" type="button" aria-current={(usesOAuth() && step() === "gateway" ? "tools" : step()) === item.id ? "step" : undefined}
            disabled={busy() || oauthBusy() || item.id !== "signin" && (!oauthReady() || reauthorizationRequired()) || !usesOAuth() && item.id === "tools" && selection()?.state !== "selected"}
            onClick={() => navigate(usesOAuth() && item.id === "tools" ? toolsStep() : item.id)}>
            <span aria-hidden="true">{index() + 1}</span>{item.title}{item.id === "signin" && reauthorizationRequired() ? " · Needs review" : ""}
          </Button>
        </li>}</For>
      </ol></nav>
      <Show when={target() !== undefined}>
        <Show when={props.source.authenticationClass === "oauth_bearer"}>
          <section class="remote-tools__step" hidden={step() !== "signin"} aria-label="Sign-in step">
            <Show when={oauthRecoveryRequired()}><p role="status">{errorMessage()}</p></Show>
            <OAuthConnectionSetup connectionId={selectedConnectionId()} operations={props.oauthOperations}
              sourceId={props.source.sourceId} sourceRevision={props.source.revision}
              refreshRevision={props.refreshRevision + oauthInspectionRevision()} nowEpochMs={now()} onStatusChange={showOAuthStatus} onBusyChange={setOAuthBusy}
              reauthorizationRequired={reauthorizationRequired()} takeSignInRequest={props.takeSignInRequest}
              nextStep={<Show when={oauthReady() && !reauthorizationRequired()}>
                <div class="oauth-account__next">
                  <Button variant="primary" disabled={busy() || oauthBusy()} onClick={continueToTools}>
                    Continue to tools<Icon name="arrow" />
                  </Button>
                  <Show when={currentToolCount() != null}>
                    <small>{currentToolCount()} {currentToolCount() === 1 ? "tool" : "tools"} in the current catalog</small>
                  </Show>
                </div>
              </Show>} />
          </section>
        </Show>
        <section class="remote-tools__step" hidden={step() !== "gateway"} aria-label="Connection method step">
          <header><h3 ref={gatewayHeading} tabIndex={-1}>{soleGateway() ? "Tool access" : "Connect a gateway"}</h3>
            <Show when={!soleGateway()}><p>Choose which plugin will read this server’s tool list.</p></Show></header>
          <Show when={loading()}><UiLoadingIndicator label="Reading connection methods…" variant="linear" /></Show>
          <Show when={soleGateway()} fallback={<ConnectionSelect label="Gateway" ariaLabel="MCP gateway" value={optionId()} disabled={locked() || !freshOptions()}
            onChange={setOptionId} placeholder="Choose a gateway"
            options={(options()?.options ?? []).map(item => ({ value: item.optionId, label: item.publicName }))} />}>
            {gateway => <p><strong>{gateway().publicName}</strong> will read this server’s tool list.</p>}
          </Show>
          <Show when={!soleGateway() && selection()?.state === "selected"}><p>Current method: {savedGatewayName()}</p></Show>
          <Show when={!freshOptions()}>
            <UiAsyncButton variant="quiet" class="system-action system-action--quiet" type="button" disabled={busy() || loading()} onClick={() => refresh()}>Reload connection methods</UiAsyncButton>
          </Show>
          <Show when={options()?.options.length === 0}><UiAlert>No compatible gateway is available. Enable an MCP gateway plugin to continue.</UiAlert></Show>
          <ConnectionDisclosure title="Connection options"><div class="remote-tools__advanced-body">
            <UiAsyncButton disabled={busy() || loading() || props.operations === undefined} onClick={() => refresh()}>Refresh saved state</UiAsyncButton>
            <Show when={selection()?.state === "selected"}>
              <Show when={!gatewayReviewRequired()}>
                <UiAsyncButton disabled={locked() || !freshOptions() || optionId() === ""}
                  onClick={() => saveGateway()}>Confirm gateway choice</UiAsyncButton>
              </Show>
              <UiAsyncButton variant="danger-quiet" disabled={locked()} onClick={() => saveGateway(true)}>Clear gateway</UiAsyncButton>
            </Show>
          </div></ConnectionDisclosure>
          <div class="remote-tools__footer">
            <Show when={props.source.authenticationClass === "oauth_bearer"}>
              <Button variant="quiet" class="system-action system-action--quiet" type="button" disabled={busy() || oauthBusy()} onClick={() => navigate("signin")}>Previous</Button>
            </Show>
            <UiAsyncButton variant="primary" class="system-action" type="button" disabled={locked() || !freshOptions() || optionId() === "" || selection() === undefined}
              onClick={nextGateway}>{gatewayReviewRequired() ? "Confirm gateway choice" : usesOAuth() ? "Review tool access" : "Next"}</UiAsyncButton>
          </div>
        </section>
        <section class="remote-tools__step" hidden={step() !== "tools"} aria-label="Tools step">
          <header><h3 ref={toolsHeading} tabIndex={-1}>{catalogReady() ? operation()?.acceptedCount === 0 ? "No usable tools were found" :
            operation()?.acceptedCount == null ? "Tools available" :
            `${operation()!.acceptedCount} ${operation()!.acceptedCount === 1 ? "tool" : "tools"} available` : "Discover tools"}</h3>
            <p>{catalogReady() ? operation()?.acceptedCount === 0
              ? "Review the server’s available tools and account permissions, then discover tools again."
              : props.onOpenProfiles ? "Choose tools for a Run Profile and review their permissions." : "Return to your profile to choose tools and review their permissions."
              : "Read the available tools from this server, then choose which ones to use in a Run Profile."}</p>
          </header>
          <Show when={loading()}><UiLoadingIndicator label="Checking tool access…" variant="linear" /></Show>
          <Show when={(!access() || !freshAccess() && access()?.grantStatus !== "active") && (!catalogReady() || operation()?.acceptedCount === 0)}>
            <UiAsyncButton variant="primary" class="system-action" type="button" disabled={locked() || selection()?.state !== "selected"}
              onClick={() => review()}>Review catalog access</UiAsyncButton>
          </Show>
          <Show when={(!catalogReady() || operation()?.acceptedCount === 0) && access()}>{(reviewed) =>
            <section class="remote-tool-review" aria-label="Catalog access review">
              <UiKeyValueTable label="Catalog access details" compact>
                <tr><th scope="row">Server</th><td>{reviewed().endpoint}</td></tr>
                <tr><th scope="row">Branespace catalog access</th><td>{reviewed().grantStatus === "active" ? "Allowed" : "Needs your approval"}</td></tr>
              </UiKeyValueTable>
              <Show when={reviewed().recipientReview}>{(recipient) => <section aria-label="Credential recipient review">
                <p>This server receives the connection’s credential. Continue only if you trust it to keep that credential private. Response scans cannot guarantee confidentiality.</p>
                <ConnectionDisclosure title="Exact recipient and permission review"><pre class="remote-tools__review-text">{recipient().rendering}</pre></ConnectionDisclosure>
              </section>}</Show>
              <ConnectionDisclosure title="Technical scope"><UiKeyValueTable label="Catalog access details" compact>
                <tr><th scope="row">Risk</th><td>{reviewed().riskClass}</td></tr>
                <tr><th scope="row">Capability</th><td>{reviewed().capabilityName}</td></tr>
                <tr><th scope="row">Provider</th><td>{reviewed().providerId}</td></tr>
                <tr><th scope="row">Network policy</th><td>{reviewed().networkPolicyClass}</td></tr>
                <tr><th scope="row">Data egress</th><td>{reviewed().dataEgressClass}</td></tr>
              </UiKeyValueTable></ConnectionDisclosure>
              <Show when={!freshAccess() && reviewed().grantStatus !== "active"}><p>This review expired. Review catalog access again to continue.</p></Show>
              <div class="remote-tools__actions">
                <Show when={reviewed().grantStatus !== "active"} fallback={
                  <UiAsyncButton variant="primary" class="system-action" type="button" disabled={locked() || unresolved()}
                    onClick={() => catalogAction("discover")}>{activity() === "Discovering tools…" ? activity() : "Discover tools"}</UiAsyncButton>
                }>
                  <UiAsyncButton variant="primary" class="system-action" type="button" disabled={locked() || !freshAccess() || unresolved()}
                    onClick={() => catalogAction("authorize")}>{reviewed().recipientReview === undefined ? "Allow access and discover tools" : "Trust recipient and discover tools"}</UiAsyncButton>
                </Show>
              </div>
            </section>
          }</Show>
          <Show when={showResult() && operation() != null && (!catalogReady() || operation()?.acceptedCount === 0)}>
            <Show when={operation()!.status === "rejected"} fallback={<p role="status">
              {catalogStatus(operation()!, now())}
              <Show when={operation()!.diagnosticCode}>{code => <> Diagnostic code <code>{code()}</code></>}</Show>
            </p>}>
              <Show when={operation()!.operationId === attemptedOperationId()} fallback={
                <ConnectionDisclosure title="Previous discovery">
                  <p>{catalogStatus(operation()!, now())}</p>
                  <Show when={operation()!.diagnosticCode}>{code => <small>Diagnostic code <code>{code()}</code></small>}</Show>
                </ConnectionDisclosure>
              }>
                <UiAlert severity="error" title="Tool discovery failed">
                <p>{catalogStatus(operation()!, now())}</p>
                <Show when={operation()!.diagnosticCode}>{code => <small>Diagnostic code <code>{code()}</code></small>}</Show>
                <Show when={usesOAuth() && operation()!.diagnosticCode === "authorization_required"}>
                  <Button variant="secondary" class="system-action" type="button" disabled={busy() || oauthBusy()} onClick={() => navigate("signin")}>Review account sign-in</Button>
                </Show>
                </UiAlert>
              </Show>
            </Show>
          </Show>
          <Show when={catalogReady() && operation()?.acceptedCount !== 0 && !unknownAttempt() && props.onOpenProfiles && props.profileOperations}>{profiles =>
            <ConnectionProfileChoice operations={profiles()} disabled={locked()}
              onChoose={profile => { const scope = target(); if (scope) props.onOpenProfiles?.({ profile, target: scope }); }}
              onManage={() => props.onOpenProfiles?.()} />
          }</Show>
          <ConnectionDisclosure title="Tool access options"><div class="remote-tools__advanced-body">
            <Show when={usesOAuth()}><Button variant="secondary" type="button" disabled={busy() || oauthBusy() || loading()} onClick={() => navigate("gateway")}>Change gateway</Button></Show>
            <UiAsyncButton disabled={busy() || oauthBusy() || loading() || props.operations === undefined}
              onClick={refreshToolStatus}>Refresh saved state</UiAsyncButton>
            <Show when={!access() && error() && selection()?.state === "selected" && catalogReady() && operation()?.acceptedCount !== 0}>
              <UiAsyncButton disabled={locked()} onClick={() => review()}>Review catalog access</UiAsyncButton>
            </Show>
            <Show when={access()?.grantStatus === "active"}>
              <UiAsyncButton variant="danger-quiet" disabled={locked() || !freshAccess()}
                onClick={() => catalogAction("revoke")}>Revoke catalog access</UiAsyncButton>
            </Show>
          </div></ConnectionDisclosure>
          <div class="remote-tools__footer">
            <Show when={!usesOAuth()}><Button variant="quiet" class="system-action system-action--quiet" type="button" disabled={busy() || oauthBusy()} onClick={() => navigate("gateway")}>Previous</Button></Show>
            <Show when={catalogReady() && operation()?.acceptedCount !== 0 && props.onOpenProfiles !== undefined && !props.profileOperations}>
              <Button variant="primary" class="system-action" type="button" disabled={locked()}
                onClick={() => props.onOpenProfiles?.()}>Open profiles</Button>
            </Show>
            <Show when={catalogReady() && props.onDone !== undefined}>
              <Button variant="secondary" class="system-action" type="button" disabled={busy()} onClick={() => props.onDone?.()}>{props.doneLabel ?? "Finish"}</Button>
            </Show>
          </div>
        </section>
        <Show when={!unknownAttempt() && (!oauthRecoveryRequired() || step() !== "signin") && errorMessage()}>{(message) => <UiAlert severity={oauthRecoveryRequired() ? "warning" : "error"}>
          {message()}
          <Show when={catalogCallerUnavailable() && props.onOpenPlugins !== undefined}>
            <Button variant="secondary" class="system-action" type="button" disabled={busy() || oauthBusy() || loading()}
              onClick={() => props.onOpenPlugins?.()}>Open plugins</Button>
          </Show>
        </UiAlert>}</Show>
        <Show when={gatewayReviewRequired() && step() === "tools"}>
          <Button variant="secondary" class="system-action" type="button" disabled={locked()}
            onClick={() => navigate("gateway")}>Review connection method</Button>
        </Show>
        <Show when={reauthorizationRequired() && step() !== "signin"}>
          <Button variant="secondary" class="system-action" type="button" disabled={busy() || oauthBusy() || loading()}
            onClick={() => navigate("signin")}>Review sign-in</Button>
        </Show>
        <Show when={showResult() && feedback()}>{(message) => <p class="system-success" role="status">{message()}</p>}</Show>
        <Show when={unknownAttempt()}>{(retry) => <UiAlert severity="warning" title="Request result unknown">
          Inspect the saved state. Retrying uses the same request key, which Core checks against its recorded state.
          <UiAsyncButton variant="secondary" type="button" class="system-action" disabled={busy() || oauthBusy() || loading() || props.operations === undefined}
            onClick={() => { void refresh(); setOAuthInspectionRevision(value => value + 1); }}>Inspect saved state</UiAsyncButton>
          <UiAsyncButton type="button" class="system-action" disabled={busy() || oauthBusy() || loading() || props.operations === undefined}
            onClick={() => retry()()}>Retry same request</UiAsyncButton>
        </UiAlert>}</Show>
        <Show when={!sourceEnabled()}><UiAlert>This source is {props.source.state}.</UiAlert></Show>
        <Show when={connection() === undefined}><UiAlert>Saved connection unavailable. Choose an active connection to continue.</UiAlert></Show>
      </Show>
    </section>
  );
}

function catalogStatus(operation: RemoteCatalogOperation | null, now: number): string {
  if (operation === null) return "No catalog discovery recorded.";
  if (["reserved", "dispatch_started", "unavailable"].includes(operation.status)) return "Discovery is unresolved. Refresh to inspect it before starting another request.";
  if (operation.status === "rejected") {
    if (!operation.diagnosticCode) return "Core recorded a rejection without a reason. Check the server address and gateway.";
    return {
      authorization_required: "The server refused access to its tool list. Check the account permissions for this connection.",
      catalog_invalid: "The gateway could not validate the tool list. Check that the gateway is up to date and supports the server’s tool definitions.",
      catalog_limit_exceeded: "The tool list exceeds the gateway’s discovery limits. Choose a smaller catalog if the server offers one.",
      endpoint_rejected: "The server address failed the network check. Review the HTTPS endpoint saved for this connection.",
      credential_reflection_blocked: "The response failed the credential safety check. Review the server and the connection’s credential before using it again.",
      provider_unavailable: "Core could not verify the saved connection or finish discovery through its gateway. Refresh the connection details and try again.",
    }[operation.diagnosticCode];
  }
  const counts = operation.acceptedCount == null ? "" : `${operation.acceptedCount} ${operation.acceptedCount === 1 ? "tool" : "tools"} discovered. `;
  if (!operation.catalogAvailable || (operation.expiresAtEpochMs ?? 0) <= now) return counts + "The previous tool discovery succeeded, but its live contents are unavailable or expired. Discover tools again, then select this connection’s tools in your Run Profile. Signing in does not add tools to a profile.";
  return counts;
}

function ConnectionProfileChoice(props: {
  operations: FunctionToolProfileOperations;
  disabled: boolean;
  onChoose: (profile: FunctionToolProfile) => void;
  onManage: () => void;
}) {
  const profiles = createFunctionToolProfilesController({ get operations() { return props.operations; } });
  const active = createMemo(() => profiles.presets().filter(profile => profile.status === "active"));
  return <section class="remote-tools__profile-choice" aria-label="Use tools in a Run Profile">
    <Show when={profiles.loading()}><UiLoadingIndicator variant="linear" label="Reading Run Profiles…" /></Show>
    <Show when={profiles.error()}>{message => <UiAlert>
      {message()} <UiAsyncButton variant="quiet" disabled={props.disabled} onClick={() => profiles.refresh()}>Retry</UiAsyncButton>
    </UiAlert>}</Show>
    <Show when={active().length}>
      <ul aria-label="Run Profiles">
        <For each={active()}>{profile => <li>
          <strong>{profile.displayName}</strong>
          <Button variant={active().length === 1 && !profiles.nextAfter() ? "primary" : "secondary"}
            type="button" disabled={props.disabled || profiles.loading()}
            aria-label={active().length > 1 ? `Choose tools for ${profile.displayName}` : undefined}
            onClick={() => props.onChoose(profile)}>Choose tools</Button>
        </li>}</For>
      </ul>
    </Show>
    <Show when={profiles.nextAfter()}>
      <UiAsyncButton variant="quiet" disabled={props.disabled || profiles.loading()} onClick={() => profiles.refresh(true)}>Load more profiles</UiAsyncButton>
    </Show>
    <Show when={!profiles.loading() && !profiles.error() && !profiles.nextAfter() && !active().length}>
      <p>Create a Run Profile with function tools to use this connection.</p>
      <Button variant="primary" class="system-action" disabled={props.disabled} onClick={props.onManage}>Open profiles</Button>
    </Show>
  </section>;
}
