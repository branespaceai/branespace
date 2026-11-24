import { ConnectionDisclosure, ConnectionSelect, ConnectionCheckbox } from "./ConnectionControls";
import { Show, createEffect, createMemo, createSignal, onCleanup, onMount, untrack } from "solid-js";
import type { OAuthAuthorizationStatus, OAuthClientSetupInput, OAuthConnectionOperations, OAuthSetupView } from "../../../contracts/connections/oauthConnections";
import { UiAlert, UiAsyncButton } from "../../ui/UiPrimitives";
import { OAuthApprovalContent, OAuthClientReviewContent } from "./OAuthApprovalContent";
import { OAuthClientConfiguration } from "./OAuthClientConfiguration";

interface Props {
  readonly connectionId: string;
  readonly sourceId?: string;
  readonly consumerClass?: "remote_mcp" | "typed_capability";
  readonly sourceRevision?: number | null;
  readonly operations: Partial<OAuthConnectionOperations> | undefined;
  readonly refreshRevision: number;
  readonly nowEpochMs: number;
  readonly onStatusChange?: (status: OAuthAuthorizationStatus | undefined) => void;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly embedded?: boolean;
  readonly reauthorizationRequired?: boolean;
  readonly takeSignInRequest?: () => boolean;
}

export function OAuthConnectionSetup(props: Props) {
  const [status, setStatus] = createSignal<OAuthAuthorizationStatus>();
  const [loading, setLoading] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [setup, setSetup] = createSignal<OAuthSetupView>();
  const [optionId, setOptionId] = createSignal("");
  const [manualClientRequest, setManualClientRequest] = createSignal<string>();
  const [allowRefresh, setAllowRefresh] = createSignal(true);
  const [customClient, setCustomClient] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [unconfirmed, setUnconfirmed] = createSignal(false);
  const [recoveryChecked, setRecoveryChecked] = createSignal(false);
  let generation = 0;
  let request: AbortController | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let command: AbortController | undefined;
  let inspectedTarget: string | undefined;
  let inspectedOperations: Props["operations"];
  let openFirstReview = props.takeSignInRequest?.() === true;
  createEffect(() => props.onBusyChange?.(busy()));
  const operationId = createMemo(() => status()?.operationId);
  createEffect(() => { operationId(); setRecoveryChecked(false); });

  function showSetup(value: OAuthSetupView) {
    if (value.step !== "registration" || value.requestId !== manualClientRequest()) setManualClientRequest(undefined);
    setSetup(value);
    if (value.step === "registration") {
      const items = value.registrationOptions?.items;
      if (!items?.some((item) => item.optionId === optionId())) setOptionId(items?.length === 1 ? items[0].optionId : "");
      return;
    }
    if (!value.options?.items.some((item) => item.optionId === optionId())) {
      setOptionId(value.options?.items.length === 1 ? value.options.items[0].optionId : "");
    }
  }

  function clearRequest() {
    request?.abort();
    request = undefined;
    if (timer !== undefined) clearTimeout(timer);
    timer = undefined;
  }

  async function refresh(recoverSetupAfterCommand = false) {
    if (request !== undefined) return;
    const inspect = props.operations?.inspectOAuthAuthorization;
    if (inspect === undefined) return;
    const expected = generation;
    const connectionId = props.connectionId;
    clearRequest();
    const controller = new AbortController();
    request = controller;
    const timeout = window.setTimeout(() => controller.abort(), 8_000);
    // Background focus/poll reads must not swallow the click that focused the
    // window. Commands abort this read and Core checks their exact revisions.
    setLoading(status() === undefined);
    setError(undefined);
    try {
      const value = await untilAborted(inspect({ connectionId, signal: controller.signal }), controller.signal);
      if (expected !== generation || controller.signal.aborted || value.connectionId !== props.connectionId) return;
      setStatus(value);
      props.onStatusChange?.(value);
      const inspectSetup = props.operations?.inspectOAuthSetup;
      if ((!busy() || recoverSetupAfterCommand) && inspectSetup !== undefined && props.sourceId !== undefined) {
        try {
          const saved = await untilAborted(inspectSetup({ connectionId, signal: controller.signal }), controller.signal);
          if (expected !== generation || request !== controller) return;
          showSetup(saved);
          setUnconfirmed(false);
        } catch {
          if (expected !== generation || request !== controller) return;
          // Missing presentation is not an uncertain command. Canonical
          // status still permits explicit recovery or a fresh review.
          setSetup(undefined);
          setError("The saved review is unavailable in this Shell session. The displayed sign-in status remains current.");
        }
      }
      if ((value.operationDeadlineEpochMs ?? 0) > Date.now() &&
          (value.disconnectPending || ["authorizing", "refreshing"].includes(value.lifecycleState))) {
        timer = setTimeout(() => refresh(), 2000);
      }
    } catch {
      if (expected !== generation || request !== controller) return;
      setStatus(undefined);
      props.onStatusChange?.(undefined);
      setError("Sign-in status is unavailable. Refresh it before continuing.");
    } finally {
      window.clearTimeout(timeout);
      if (expected === generation && request === controller) {
        request = undefined;
        setLoading(false);
      }
    }
    if (expected === 1 && generation === expected && openFirstReview) {
      openFirstReview = false;
      if (!error() && status()?.lifecycleState === "absent" && setup()?.step === "idle") await prepare();
    }
  }

  createEffect(() => {
    const target = JSON.stringify([props.connectionId, props.sourceId, props.sourceRevision, props.consumerClass]);
    const operations = props.operations;
    props.refreshRevision;
    if (inspectedTarget === target && inspectedOperations === operations) {
      untrack(() => {
        if (busy()) return;
        clearRequest();
        void refresh();
      });
      return;
    }
    inspectedTarget = target;
    inspectedOperations = operations;
    setCustomClient(false);
    generation += 1;
    clearRequest();
    command?.abort();
    setStatus(undefined);
    setError(undefined);
    setLoading(false);
    setSetup(undefined); setOptionId(""); setAllowRefresh(true);
    setBusy(false); setUnconfirmed(false); setRecoveryChecked(false);
    props.onStatusChange?.(undefined);
    untrack(() => refresh());
  });
  onCleanup(() => { generation += 1; clearRequest(); command?.abort(); props.onStatusChange?.(undefined); props.onBusyChange?.(false); });
  onMount(() => {
    const returned = () => {
      if (!busy() && !loading() && document.visibilityState !== "hidden") void refresh();
    };
    window.addEventListener("focus", returned);
    document.addEventListener("visibilitychange", returned);
    onCleanup(() => {
      window.removeEventListener("focus", returned);
      document.removeEventListener("visibilitychange", returned);
    });
  });

  async function runSetup(work: (signal: AbortSignal) => Promise<OAuthSetupView>, phase: "prepare" | "submit" = "submit") {
    if (busy() || loading()) return;
    const expected = generation;
    const controller = new AbortController();
    command = controller;
    // This bounds Shell waiting, not Core's effect. An unconfirmed submission
    // needs inspection; preparing a local review can be requested again explicitly.
    const timeout = window.setTimeout(() => controller.abort(), 120_000);
    clearRequest();
    setBusy(true); setError(undefined); setUnconfirmed(false);
    try {
      const value = await untilAborted(work(controller.signal), controller.signal);
      if (generation !== expected || command !== controller) return;
      showSetup(value);
      await refresh();
      if (generation === expected && command === controller && setup() === value) return value;
    } catch {
      if (generation !== expected || command !== controller) return;
      setUnconfirmed(phase !== "prepare");
      setError(phase === "prepare"
        ? "The sign-in review could not be opened. Refresh sign-in status or try opening it again."
        : "This step could not be confirmed. Refresh sign-in status to recover the saved review.");
    } finally {
      window.clearTimeout(timeout);
      if (generation === expected && command === controller) {
        command = undefined;
        setBusy(false);
      }
    }
  }

  function prepare(configureClient = false) {
    const method = props.operations?.prepareOAuthSetup;
    const sourceId = props.sourceId, revision = props.sourceRevision, current = status();
    if (method === undefined || sourceId === undefined || revision === undefined || current === undefined) return;
    const target = { connectionId: props.connectionId, sourceId, expectedSourceRevision: revision,
      consumerClass: props.consumerClass,
      replaceExisting: current.lifecycleState !== "absent", ...(configureClient ? { configureClient: true } : {}) };
    return runSetup((signal) => method({ ...target, signal }), "prepare");
  }

  function configureClient(clientSetupInput: OAuthClientSetupInput) {
    const method = props.operations?.selectOAuthSetup, view = setup();
    if (method === undefined || view?.requestId == null) return;
    const target = { connectionId: props.connectionId, requestId: view.requestId, optionId: view.requestId,
      allowRefresh: false, clientSetupInput };
    return runSetup(signal => method({ ...target, signal }));
  }

  function select(expectedClientSetupId?: string) {
    const method = props.operations?.selectOAuthSetup, view = setup();
    if (method === undefined || view?.requestId == null || optionId() === "") return;
    const target = { connectionId: props.connectionId, requestId: view.requestId,
      optionId: optionId(), allowRefresh: view.step === "registration" ? false : allowRefresh(),
      ...(expectedClientSetupId === undefined ? {} : { expectedClientSetupId }) };
    return runSetup((signal) => method({ ...target, signal }));
  }

  async function decide(decision: "approve" | "deny", reviewPublicClient = false) {
    const method = props.operations?.decideOAuthSetup, view = setup();
    const review = view?.clientSetup ?? view?.review;
    if (method === undefined || view?.requestId == null || review == null) return;
    const target = { connectionId: props.connectionId, requestId: view.requestId, review, decision };
    const expected = generation;
    const next = await runSetup((signal) => method({ ...target, signal }));
    if (!next || expected !== generation || next.connectionId !== props.connectionId || next !== setup() ||
        decision !== "approve" || status()?.lifecycleState !== "absent") return;
    const client = next.clientSetup;
    const configuration = client?.configuration;
    if (reviewPublicClient && client?.state === "client_configuration" && configuration?.issuer &&
        configuration.methods.includes("metadata_document") && configuration.metadata_uri &&
        props.nowEpochMs < client.expires_at_epoch_ms) {
      await configureClient({ method: "metadata_document", metadata_uri: configuration.metadata_uri,
        client_id: null, scopes: [] });
    } else if (view.clientSetup?.state === "registration_review" && client?.state === "ready" &&
        client.operation_id === view.clientSetup.operation_id) {
      const choices = await prepare();
      if (expected === generation && choices && choices === setup() && choices.connectionId === props.connectionId &&
          choices.step === "registration" && choices.registrationOptions?.items.length === 1 &&
          props.nowEpochMs < choices.registrationOptions.expiresAtEpochMs && status()?.lifecycleState === "absent") {
        const selected = await select(client.operation_id);
        if (expected === generation && selected === setup() && selected?.step === "registration" && selected.requestId) {
          setManualClientRequest(selected.requestId);
        }
      }
    }
  }

  async function act(action: "disconnect" | "reconcile" | "cancel") {
    const current = status(), operations = props.operations;
    if (current === undefined || operations === undefined || busy() || loading()) return;
    const expected = generation, connectionId = props.connectionId;
    const controller = new AbortController();
    command = controller;
    const timeout = window.setTimeout(() => controller.abort(), 120_000);
    clearRequest();
    setBusy(true); setError(undefined);
    try {
      let value: OAuthAuthorizationStatus;
      if (action === "disconnect") {
        if (current.authorizationId === null || operations.disconnectOAuth === undefined) return;
        value = await untilAborted(operations.disconnectOAuth({ connectionId, authorizationId: current.authorizationId,
          expectedAuthorizationRevision: current.authorizationRevision, expectedLeaseGeneration: current.leaseGeneration,
          signal: controller.signal }), controller.signal);
      } else {
        const method = action === "cancel" ? operations.cancelOAuth : operations.reconcileOAuth;
        if (method === undefined || current.operationId === null) return;
        value = await untilAborted(method({ connectionId, operationId: current.operationId, signal: controller.signal }), controller.signal);
      }
      if (generation !== expected || command !== controller) return;
      setStatus(value); props.onStatusChange?.(value);
      if (action === "reconcile") setRecoveryChecked(true);
      // The command has settled. Keep its controls busy while reading the
      // saved review; a status result alone cannot clear an uncertain step.
      await refresh(true);
    } catch {
      if (generation !== expected || command !== controller) return;
      setUnconfirmed(true);
      setError("This action could not be confirmed. Refresh sign-in status before trying again.");
    } finally {
      window.clearTimeout(timeout);
      if (generation === expected && command === controller) {
        command = undefined;
        setBusy(false);
      }
    }
  }

  const locked = createMemo(() => busy() || loading() || unconfirmed());
  const inspectionIssue = () => Boolean(error() || unconfirmed());
  const unknownSignIn = () => status()?.lifecycleState === "outcome_unknown";
  const needsRecovery = createMemo(() => status()?.lifecycleState === "outcome_unknown" ||
    ["authorizing", "refreshing"].includes(status()?.lifecycleState ?? "") &&
    (status()?.operationDeadlineEpochMs ?? 0) <= props.nowEpochMs);
  const canCheckResult = createMemo(() => status()?.operationId != null && !status()?.disconnectPending &&
    needsRecovery() && !recoveryChecked() && props.operations?.reconcileOAuth !== undefined);
  const signedIn = createMemo(() => status()?.lifecycleState === "ready" &&
    (status()?.refreshAvailable === true || (status()?.expiresAtEpochMs ?? 0) > props.nowEpochMs));
  const scopeMismatch = createMemo(() => status()?.diagnosticCode === "scope_changed" &&
    ["action_required", "outcome_unknown"].includes(status()?.lifecycleState ?? ""));
  const clientSetupReady = createMemo(() => setup()?.clientSetup?.state === "ready");
  const savedScopes = createMemo(() => clientSetupReady() ? setup()?.clientSetup?.configuration?.scopes : undefined);
  const savedNamedPermissions = createMemo(() => (savedScopes()?.length ?? 0) > 0);
  const changePermissions = createMemo(() => scopeMismatch() && !clientSetupReady() &&
    (props.consumerClass ?? "remote_mcp") === "remote_mcp");
  const canStart = createMemo(() => {
    const current = status();
    const needsNewReview = current?.lifecycleState === "authorizing" && setup()?.step === "idle" &&
      ["discovery_approval", "ceremony_approval"].includes(current.operationStage ?? "");
    return current !== undefined && !current.disconnectPending &&
      (needsNewReview || ["absent", "ready", "action_required", "disconnected", "revoked", "outcome_unknown"].includes(current.lifecycleState)) &&
      (current.lifecycleState !== "outcome_unknown" || recoveryChecked()) &&
      (setup() === undefined || setup()?.step === "idle" || setup()?.step === "registration_required" ||
        ["ready", "declined", "failed_no_effect"].includes(setup()?.clientSetup?.state ?? "")) && props.sourceId !== undefined && props.sourceRevision !== undefined &&
      props.operations?.prepareOAuthSetup !== undefined;
  });

  const label = createMemo(() => {
    const current = status();
    if (current === undefined) return loading() ? "Reading sign-in status…" : "Sign-in status unavailable";
    if (current.disconnectPending) return "Disconnecting · local cleanup pending";
    if (scopeMismatch() && clientSetupReady()) return "Client setup saved · sign-in required";
    if (props.reauthorizationRequired && current.lifecycleState === "ready") return "Sign-in needs review";
    if (["authorizing", "refreshing"].includes(current.lifecycleState) &&
        (current.operationDeadlineEpochMs ?? 0) <= props.nowEpochMs) return "Sign-in needs recovery";
    if (current.lifecycleState === "ready" && current.expiresAtEpochMs !== null && current.expiresAtEpochMs <= props.nowEpochMs) {
      return current.refreshAvailable ? "Credential refresh needed" : "Sign-in expired";
    }
    return {
      absent: "Not signed in", authorizing: "Sign-in in progress", ready: "Signed in",
      refreshing: "Refreshing sign-in", action_required: "Sign-in needs attention",
      disconnected: "Disconnected", revoked: "Access revoked", outcome_unknown: "Sign-in needs attention",
    }[current.lifecycleState];
  });

  function RefreshStatusAction() {
    return <UiAsyncButton variant="secondary" class="system-action" type="button"
      disabled={busy() || loading() || props.operations?.inspectOAuthAuthorization === undefined}
      onClick={() => refresh()}>Refresh sign-in status</UiAsyncButton>;
  }

  function CheckResultAction() {
    return <UiAsyncButton variant="primary" class="system-action" type="button" disabled={busy() || loading()}
      onClick={() => act("reconcile")}>Check sign-in result</UiAsyncButton>;
  }

  return <section class="remote-tools__oauth" aria-label="OAuth sign-in">
    <Show when={!props.embedded}><h4>Sign-in</h4></Show>
    <p class="remote-tools__signin-status" role="status">{label()}</p>
    <Show when={inspectionIssue() || unknownSignIn()}><UiAlert severity={inspectionIssue() ? "error" : "warning"} actions={<>
      <Show when={inspectionIssue()}><RefreshStatusAction /></Show>
      <Show when={canCheckResult()}><CheckResultAction /></Show>
    </>}>
      <Show when={inspectionIssue()}><p>{error() ?? "Refresh sign-in status to recover the saved review."}</p></Show>
      <Show when={unknownSignIn()}><p>
        {status()?.outcome === "no_effect" && !recoveryChecked()
          ? "The latest setup attempt stopped. An earlier sign-in result is still unconfirmed. Check the saved result before starting again."
          : status()?.diagnosticCode === "refresh_outcome_unknown"
          ? recoveryChecked()
            ? "The sign-in refresh could not be recovered. Start a new sign-in to continue."
            : "The sign-in refresh result could not be confirmed. Check the saved result before starting a new sign-in."
          : recoveryChecked()
            ? "No completed sign-in was recovered. Start a new sign-in to continue."
            : "The service may have authorized your account, but Branespace could not confirm the local sign-in. Check the saved result to see whether it can be recovered."}
      </p></Show>
    </UiAlert></Show>
    <Show when={!inspectionIssue() && !unknownSignIn() && scopeMismatch() && !clientSetupReady()}>
      <UiAlert severity="warning" title="Previous sign-in was not accepted">
        The service returned permissions that do not match the requested or previously approved access. Change the sign-in permissions,
        then start a new sign-in. To approve permissions on the service’s page, select
        “Choose permissions on the service’s sign-in page” during client setup.
      </UiAlert>
    </Show>
    <Show when={!inspectionIssue() && !unknownSignIn() && scopeMismatch() && clientSetupReady()}>
      <UiAlert severity={savedNamedPermissions() ? "warning" : "info"}
        title={savedNamedPermissions() ? "Saved permission limit still applies" : "Client setup saved"}>
        <Show when={savedNamedPermissions()} fallback={<>
          Your client setup is saved. The previous sign-in was not accepted; no new sign-in has completed yet.
        </>}>
          The saved client setup still uses a fixed permission limit. Continuing keeps this limit and may lead to the same rejection.
          Change the sign-in permissions if you want to choose them on the service’s sign-in page.
        </Show>
      </UiAlert>
    </Show>
    <Show when={status()?.operationStage === "pending_callback" && (status()?.operationDeadlineEpochMs ?? 0) > props.nowEpochMs}>
      <p>Finish signing in in the browser, then return here.</p>
    </Show>
    <Show when={!inspectionIssue() && !unknownSignIn() && canCheckResult()}><CheckResultAction /></Show>
    <Show when={canStart() && (!signedIn() || props.reauthorizationRequired)}>
      <Show when={clientSetupReady()}>
        <p><strong>Saved sign-in permissions: </strong><Show when={savedScopes() !== undefined}
          fallback="Permission details are unavailable. Review client setup to check them.">
          <Show when={savedNamedPermissions()} fallback="Choose permissions on the service’s sign-in page">
            Request specific permissions — <code>{savedScopes()?.join(" ")}</code>
          </Show>
        </Show></p>
      </Show>
      <div class="remote-tools__actions">
        <UiAsyncButton variant="primary" class="system-action" type="button" disabled={locked()} onClick={() => prepare(changePermissions())}>
          {setup()?.clientSetup?.state === "ready" ? "Continue to sign-in" : changePermissions() ? "Change sign-in permissions" : setup()?.step === "registration_required" ? "Check registration again" : status()?.lifecycleState === "absent" ? "Connect" : "Sign in again"}
        </UiAsyncButton>
        <Show when={scopeMismatch() && savedNamedPermissions() && (props.consumerClass ?? "remote_mcp") === "remote_mcp"}>
          <UiAsyncButton variant="secondary" class="system-action" type="button" disabled={locked()}
            onClick={() => prepare(true)}>Change sign-in permissions</UiAsyncButton>
        </Show>
      </div>
    </Show>
    <Show when={setup()?.step === "registration_required"}>
      <UiAlert title="OAuth client registration required">
        This server has no registered OAuth client in Branespace. Sign-in cannot start yet.
        This service needs a compatible client supplied by a plugin or registered by a local operator.
        Check its sign-in requirements and try again.
      </UiAlert>
    </Show>
    <Show when={setup()?.clientSetup}>{(client) => <div class="remote-tools__client-setup"
      classList={{ "remote-tools__decision": ["issuer_selection", "client_configuration", "metadata_review", "registration_review"].includes(client().state) }}>
      <Show when={client().state === "issuer_selection" || client().state === "client_configuration"}>
        <OAuthClientConfiguration client={client()} locked={locked() || props.nowEpochMs >= client().expires_at_epoch_ms} onContinue={configureClient} />
      </Show>
      <Show when={client().state === "metadata_review" || client().state === "registration_review"}>
        <h4>{client().state === "metadata_review" ? "Find this server’s sign-in settings" : "Review Branespace’s client identity"}</h4>
        <OAuthClientReviewContent review={client()} />
        <Show when={client().state === "metadata_review" && status()?.lifecycleState === "absent"}>
          <p>Branespace will use its public client when available. Choose your account permissions at sign-in, or customize them in Sign-in options.</p>
        </Show>
        <div class="remote-tools__actions">
          <UiAsyncButton variant="primary" class="system-action" type="button" disabled={locked() || props.nowEpochMs >= client().expires_at_epoch_ms || props.operations?.decideOAuthSetup === undefined} onClick={() => decide("approve", client().state === "metadata_review" && !customClient())}>
            {client().state === "metadata_review" ? "Read sign-in settings"
              : client().display_text.startsWith("Register Branespace as a public native OAuth client at ")
                ? status()?.lifecycleState === "absent" ? "Register and use this client" : "Register OAuth client"
                : status()?.lifecycleState === "absent" ? "Save and use this client" : "Confirm client setup"}
          </UiAsyncButton>
          <UiAsyncButton variant="quiet" class="system-action system-action--quiet" type="button" disabled={locked() || props.nowEpochMs >= client().expires_at_epoch_ms || props.operations?.decideOAuthSetup === undefined} onClick={() => decide("deny")}>Cancel setup</UiAsyncButton>
        </div>
        <Show when={props.nowEpochMs >= client().expires_at_epoch_ms}><p>This review expired. Refresh sign-in status to start a fresh review.</p></Show>
      </Show>
      <Show when={client().state === "ready" && !scopeMismatch() && (!signedIn() || props.reauthorizationRequired)}><p>Client setup is saved. Continue to sign-in to authorize your account.</p></Show>
      <Show when={client().state === "declined"}><p>Setup cancelled. No account sign-in was started.</p></Show>
      <Show when={client().state === "failed_no_effect"}><UiAlert severity="warning">
        {client().reason === "client_metadata_unavailable"
          ? "The public client metadata document could not be validated. Publish the document at its HTTPS URL, or start Connect again and choose another client setup method."
          : "Client setup stopped. The server’s metadata may be unsupported, unavailable, or the review expired. You can retry Connect."}
      </UiAlert></Show>
      <Show when={client().state === "outcome_unknown"}><UiAlert severity="warning">The service may have registered Branespace, but its response could not be confirmed. This registration will not be retried automatically. Account sign-in has not started.</UiAlert></Show>
      <Show when={client().state === "reading_metadata" || client().state === "registering"}><p>OAuth setup is in progress. Refresh sign-in status to inspect the result.</p></Show>
    </div>}</Show>
    <Show when={setup()?.registrationOptions}>{(options) => <div class="remote-tools__decision">
      <h4>Sign-in client</h4>
      <Show when={manualClientRequest() && manualClientRequest() === setup()?.requestId}>
        <p role="status">Core couldn’t select the client you just reviewed. Confirm the current client below.</p>
      </Show>
      <Show when={options().items.length !== 1} fallback={<p>Use <strong>{options().items[0].clientId}</strong> to sign in with {options().items[0].issuer}.</p>}>
        <ConnectionSelect label="OAuth client" ariaLabel="OAuth client registration" value={optionId()} disabled={locked()}
        onChange={setOptionId} placeholder="Choose a client"
        options={options().items.map(item => ({ value: item.optionId, label: `${item.clientId} (${item.issuer})` }))} />
      </Show>
      <UiAsyncButton variant="primary" class="system-action" type="button" onClick={() => select()}
        disabled={locked() || optionId() === "" || props.nowEpochMs >= options().expiresAtEpochMs}>
        Use this client
      </UiAsyncButton>
    </div>}</Show>
    <Show when={setup()?.options}>{(options) => <div class="remote-tools__decision">
      <h4>Sign-in preferences</h4>
      <Show when={options().items.length !== 1} fallback={<p>Sign-in settings will be read using <strong>{options().items[0].adapterId}</strong>.</p>}>
      <ConnectionSelect label="Metadata adapter" ariaLabel="OAuth metadata adapter" value={optionId()} disabled={locked()}
        onChange={setOptionId} placeholder="Choose an adapter"
        options={options().items.map(item => ({ value: item.optionId, label: item.adapterId }))} />
      </Show>
      <ConnectionCheckbox label="Allow automatic credential refresh after sign-in" checked={allowRefresh()} disabled={locked()} onChange={setAllowRefresh} />
      <UiAsyncButton variant="primary" class="system-action" type="button" onClick={() => select()}
        disabled={locked() || optionId() === "" || props.nowEpochMs >= options().expiresAtEpochMs}>
        Review connection
      </UiAsyncButton>
    </div>}</Show>
    <Show when={setup()?.review}>{(review) => <div class="remote-tools__decision" aria-label="OAuth approval review">
      <h4>{review().phase === "metadata_discovery" ? "Check the sign-in addresses" : "Authorize your account"}</h4>
      <OAuthApprovalContent review={review()} />
      <Show when={props.nowEpochMs >= review().expires_at_epoch_ms}>
        <p>This review expired. Refresh sign-in status before continuing.</p>
      </Show>
      <div class="remote-tools__actions"><UiAsyncButton variant="primary" class="system-action" type="button" onClick={() => decide("approve")}
        disabled={locked() || props.nowEpochMs >= review().expires_at_epoch_ms || props.operations?.decideOAuthSetup === undefined}>
        {review().phase === "metadata_discovery" ? "Allow metadata lookup" : "Open sign-in page"}
      </UiAsyncButton>
      <UiAsyncButton variant="quiet" class="system-action system-action--quiet" type="button" onClick={() => decide("deny")}
        disabled={locked() || props.nowEpochMs >= review().expires_at_epoch_ms || props.operations?.decideOAuthSetup === undefined}>Decline</UiAsyncButton></div>
    </div>}</Show>
    <Show when={busy()}><p role="status">Saving this step…</p></Show>
    <Show when={status()?.operationStage === "pending_callback" && props.operations?.cancelOAuth !== undefined}>
      <UiAsyncButton variant="quiet" class="system-action system-action--quiet" type="button" disabled={locked()}
        onClick={() => act("cancel")}>Cancel sign-in</UiAsyncButton>
    </Show>
    <ConnectionDisclosure title="Sign-in options">
      <div class="remote-tools__advanced-body">
      <Show when={setup()?.clientSetup?.state === "metadata_review" && status()?.lifecycleState === "absent"}>
        <ConnectionCheckbox label="Customize the client or limit account permissions" checked={customClient()} disabled={locked()} onChange={setCustomClient} />
      </Show>
      <Show when={canStart() && signedIn()}>
        <UiAsyncButton variant="secondary" class="system-action" type="button" disabled={locked()} onClick={() => prepare()}>Sign in again</UiAsyncButton>
      </Show>
      <Show when={canStart() && (props.consumerClass ?? "remote_mcp") === "remote_mcp"}>
        <p>Change the client identity or permissions if this service requires different sign-in settings.</p>
        <UiAsyncButton variant="secondary" class="system-action" type="button" disabled={locked()} onClick={() => prepare(true)}>Change client setup</UiAsyncButton>
      </Show>
      <Show when={status()?.authorizationId != null && props.operations?.disconnectOAuth !== undefined &&
      (status()?.disconnectPending || ["ready", "action_required", "revoked", "outcome_unknown"].includes(status()?.lifecycleState ?? ""))}>
      <p>Disconnect removes credentials from this device. Manage remote access with your provider.</p>
      <UiAsyncButton variant="secondary" class="system-action" type="button" disabled={locked()}
        onClick={() => act("disconnect")}>{status()?.disconnectPending ? "Finish disconnecting" : "Disconnect"}</UiAsyncButton>
    </Show>
      <Show when={!error() && !unconfirmed()}><UiAsyncButton variant="secondary" class="system-action" type="button"
      disabled={busy() || loading() || props.operations?.inspectOAuthAuthorization === undefined}
      onClick={() => refresh()}>Refresh sign-in status</UiAsyncButton></Show>
      </div>
    </ConnectionDisclosure>
  </section>;
}

function untilAborted<T>(pending: Promise<T>, signal: AbortSignal): Promise<T> {
  return new Promise((resolve, reject) => {
    const abort = () => reject(new DOMException("Sign-in request cancelled.", "AbortError"));
    pending.then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
    if (signal.aborted) abort();
    else signal.addEventListener("abort", abort, { once: true });
  });
}
