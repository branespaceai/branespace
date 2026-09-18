import { For, Show, createEffect, createMemo, createSignal, onCleanup, onMount, untrack } from "solid-js";
import type { OAuthAuthorizationStatus, OAuthClientSetupInput, OAuthConnectionOperations, OAuthSetupView } from "../../../contracts/connections/oauthConnections";
import { UiAlert, UiAsyncButton } from "../../ui/UiPrimitives";
import { OAuthApprovalContent } from "./OAuthApprovalContent";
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
}

export function OAuthConnectionSetup(props: Props) {
  const [status, setStatus] = createSignal<OAuthAuthorizationStatus>();
  const [loading, setLoading] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [setup, setSetup] = createSignal<OAuthSetupView>();
  const [optionId, setOptionId] = createSignal("");
  const [allowRefresh, setAllowRefresh] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [unconfirmed, setUnconfirmed] = createSignal(false);
  const [recoveryChecked, setRecoveryChecked] = createSignal(false);
  let generation = 0;
  let request: AbortController | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let command: AbortController | undefined;
  createEffect(() => props.onBusyChange?.(busy()));
  const operationId = createMemo(() => status()?.operationId);
  createEffect(() => { operationId(); setRecoveryChecked(false); });

  function showSetup(value: OAuthSetupView) {
    setSetup(value);
    if (value.step === "registration") {
      if (!value.registrationOptions?.items.some((item) => item.optionId === optionId())) setOptionId("");
      return;
    }
    if (!value.options?.items.some((item) => item.optionId === optionId())) {
      setOptionId(value.options?.items.length === 1 ? value.options.items[0].optionId : "");
    }
  }

  function clearRequest() {
    request?.abort();
    if (timer !== undefined) clearTimeout(timer);
    timer = undefined;
  }

  async function refresh() {
    const inspect = props.operations?.inspectOAuthAuthorization;
    if (inspect === undefined) return;
    const expected = generation;
    const connectionId = props.connectionId;
    clearRequest();
    const controller = new AbortController();
    request = controller;
    // Background focus/poll reads must not swallow the click that focused the
    // window. Commands abort this read and Core checks their exact revisions.
    setLoading(status() === undefined);
    setError(undefined);
    try {
      const value = await inspect({ connectionId, signal: controller.signal });
      if (expected !== generation || controller.signal.aborted || value.connectionId !== props.connectionId) return;
      setStatus(value);
      props.onStatusChange?.(value);
      const inspectSetup = props.operations?.inspectOAuthSetup;
      if (!busy() && inspectSetup !== undefined && props.sourceId !== undefined) {
        try {
          const saved = await inspectSetup({ connectionId, signal: controller.signal });
          if (expected !== generation || controller.signal.aborted) return;
          showSetup(saved);
          setUnconfirmed(false);
        } catch {
          if (expected !== generation || controller.signal.aborted) return;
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
      if (expected !== generation || controller.signal.aborted) return;
      setStatus(undefined);
      props.onStatusChange?.(undefined);
      setError("Sign-in status is unavailable. Refresh it before continuing.");
    } finally {
      if (expected === generation && !controller.signal.aborted) setLoading(false);
    }
  }

  createEffect(() => {
    props.connectionId;
    props.sourceId;
    props.sourceRevision;
    props.operations;
    props.refreshRevision;
    generation += 1;
    clearRequest();
    command?.abort();
    setStatus(undefined);
    setError(undefined);
    setLoading(false);
    setSetup(undefined); setOptionId(""); setAllowRefresh(false);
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

  async function runSetup(work: (signal: AbortSignal) => Promise<OAuthSetupView>) {
    if (busy() || loading()) return;
    const expected = generation;
    const controller = new AbortController();
    command = controller;
    clearRequest();
    setBusy(true); setError(undefined); setUnconfirmed(false);
    try {
      const value = await work(controller.signal);
      if (generation !== expected || controller.signal.aborted) return;
      showSetup(value);
      await refresh();
    } catch {
      if (generation !== expected || controller.signal.aborted) return;
      setUnconfirmed(true);
      setError("This step could not be confirmed. Refresh sign-in status to recover the saved review.");
    } finally {
      if (generation === expected && !controller.signal.aborted) setBusy(false);
    }
  }

  function prepare(configureClient = false) {
    const method = props.operations?.prepareOAuthSetup;
    const sourceId = props.sourceId, revision = props.sourceRevision, current = status();
    if (method === undefined || sourceId === undefined || revision === undefined || current === undefined) return;
    const target = { connectionId: props.connectionId, sourceId, expectedSourceRevision: revision,
      consumerClass: props.consumerClass,
      replaceExisting: current.lifecycleState !== "absent", ...(configureClient ? { configureClient: true } : {}) };
    return runSetup((signal) => method({ ...target, signal }));
  }

  function configureClient(clientSetupInput: OAuthClientSetupInput) {
    const method = props.operations?.selectOAuthSetup, view = setup();
    if (method === undefined || view?.requestId == null) return;
    const target = { connectionId: props.connectionId, requestId: view.requestId, optionId: view.requestId,
      allowRefresh: false, clientSetupInput };
    return runSetup(signal => method({ ...target, signal }));
  }

  function select() {
    const method = props.operations?.selectOAuthSetup, view = setup();
    if (method === undefined || view?.requestId == null || optionId() === "") return;
    const target = { connectionId: props.connectionId, requestId: view.requestId,
      optionId: optionId(), allowRefresh: view.step === "registration" ? false : allowRefresh() };
    return runSetup((signal) => method({ ...target, signal }));
  }

  function decide(decision: "approve" | "deny") {
    const method = props.operations?.decideOAuthSetup, view = setup();
    const review = view?.clientSetup ?? view?.review;
    if (method === undefined || view?.requestId == null || review == null) return;
    const target = { connectionId: props.connectionId, requestId: view.requestId, review, decision };
    return runSetup((signal) => method({ ...target, signal }));
  }

  async function act(action: "disconnect" | "reconcile" | "cancel") {
    const current = status(), operations = props.operations;
    if (current === undefined || operations === undefined || busy() || loading()) return;
    const expected = generation, connectionId = props.connectionId;
    const controller = new AbortController();
    command = controller;
    clearRequest();
    setBusy(true); setError(undefined);
    try {
      let value: OAuthAuthorizationStatus;
      if (action === "disconnect") {
        if (current.authorizationId === null || operations.disconnectOAuth === undefined) return;
        value = await operations.disconnectOAuth({ connectionId, authorizationId: current.authorizationId,
          expectedAuthorizationRevision: current.authorizationRevision, expectedLeaseGeneration: current.leaseGeneration,
          signal: controller.signal });
      } else {
        const method = action === "cancel" ? operations.cancelOAuth : operations.reconcileOAuth;
        if (method === undefined || current.operationId === null) return;
        value = await method({ connectionId, operationId: current.operationId, signal: controller.signal });
      }
      if (generation !== expected || controller.signal.aborted) return;
      setStatus(value); props.onStatusChange?.(value);
      if (action === "reconcile") setRecoveryChecked(true);
      await refresh();
    } catch {
      if (generation !== expected || controller.signal.aborted) return;
      setUnconfirmed(true);
      setError("This action could not be confirmed. Refresh sign-in status before trying again.");
    } finally {
      if (generation === expected && !controller.signal.aborted) setBusy(false);
    }
  }

  const locked = createMemo(() => busy() || loading() || unconfirmed());
  const needsRecovery = createMemo(() => status()?.lifecycleState === "outcome_unknown" ||
    ["authorizing", "refreshing"].includes(status()?.lifecycleState ?? "") &&
    (status()?.operationDeadlineEpochMs ?? 0) <= props.nowEpochMs);
  const signedIn = createMemo(() => status()?.lifecycleState === "ready" &&
    (status()?.refreshAvailable === true || (status()?.expiresAtEpochMs ?? 0) > props.nowEpochMs));
  const canStart = createMemo(() => {
    const current = status();
    return current !== undefined && !current.disconnectPending &&
      ["absent", "ready", "action_required", "disconnected", "revoked", "outcome_unknown"].includes(current.lifecycleState) &&
      (current.lifecycleState !== "outcome_unknown" || recoveryChecked()) &&
      (setup() === undefined || setup()?.step === "idle" || setup()?.step === "registration_required" ||
        ["ready", "declined", "failed_no_effect"].includes(setup()?.clientSetup?.state ?? "")) && props.sourceId !== undefined && props.sourceRevision !== undefined &&
      props.operations?.prepareOAuthSetup !== undefined;
  });

  const label = createMemo(() => {
    const current = status();
    if (current === undefined) return loading() ? "Reading sign-in status…" : "Sign-in status unavailable";
    if (current.disconnectPending) return "Disconnecting · local cleanup pending";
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

  return <section class="remote-tools__oauth" aria-label="OAuth sign-in">
    <Show when={!props.embedded}><h4>Sign-in</h4></Show>
    <p role="status">{label()}</p>
    <Show when={error()}>{(message) => <UiAlert severity="error">{message()}</UiAlert>}</Show>
    <Show when={status()?.lifecycleState === "outcome_unknown"}>
      <UiAlert severity="warning">
        {recoveryChecked()
          ? "No completed sign-in was recovered. Start a new sign-in to continue."
          : "The service may have authorized your account, but Branespace could not confirm the local sign-in. Check the saved result to see whether it can be recovered."}
      </UiAlert>
    </Show>
    <Show when={status()?.operationStage === "pending_callback" && (status()?.operationDeadlineEpochMs ?? 0) > props.nowEpochMs}>
      <p>Finish signing in in the browser, then return here.</p>
    </Show>
    <Show when={canStart() && !signedIn()}>
      <UiAsyncButton class="system-action" type="button" disabled={locked()} onClick={() => prepare()}>
        {setup()?.clientSetup?.state === "ready" ? "Continue to sign-in" : setup()?.step === "registration_required" ? "Check registration again" : status()?.lifecycleState === "absent" ? "Connect" : "Sign in again"}
      </UiAsyncButton>
    </Show>
    <Show when={setup()?.step === "registration_required"}>
      <UiAlert title="OAuth client registration required">
        This server has no registered OAuth client in Branespace. Sign-in cannot start yet.
        This service needs a compatible client supplied by a plugin or registered by a local operator.
        Check its sign-in requirements and try again.
      </UiAlert>
    </Show>
    <Show when={setup()?.clientSetup}>{(client) => <div class="remote-tools__client-setup">
      <Show when={client().state === "issuer_selection" || client().state === "client_configuration"}>
        <OAuthClientConfiguration client={client()} locked={locked() || props.nowEpochMs >= client().expires_at_epoch_ms} onContinue={configureClient} />
      </Show>
      <Show when={client().state === "metadata_review" || client().state === "registration_review"}>
        <h5>{client().state === "metadata_review" ? "Find this server’s sign-in settings" : "Review Branespace’s client identity"}</h5>
        <pre class="remote-tools__review-text">{client().display_text}</pre>
        <div class="remote-tools__actions">
          <UiAsyncButton class="system-action" type="button" disabled={locked() || props.nowEpochMs >= client().expires_at_epoch_ms || props.operations?.decideOAuthSetup === undefined} onClick={() => decide("approve")}>
            {client().state === "metadata_review" ? "Read sign-in settings" : "Confirm client setup"}
          </UiAsyncButton>
          <UiAsyncButton class="system-action system-action--quiet" type="button" disabled={locked() || props.nowEpochMs >= client().expires_at_epoch_ms || props.operations?.decideOAuthSetup === undefined} onClick={() => decide("deny")}>Cancel setup</UiAsyncButton>
        </div>
        <Show when={props.nowEpochMs >= client().expires_at_epoch_ms}><p>This review expired. Refresh sign-in status to start a fresh review.</p></Show>
      </Show>
      <Show when={client().state === "ready"}><p>Branespace’s client identity is ready. Continue to sign-in to authorize your account.</p></Show>
      <Show when={client().state === "declined"}><p>Setup cancelled. No account sign-in was started.</p></Show>
      <Show when={client().state === "failed_no_effect"}><UiAlert severity="warning">
        {client().reason === "client_metadata_unavailable"
          ? "The public client metadata document could not be validated. Publish the document at its HTTPS URL, or start Connect again and choose another client setup method."
          : "Client setup stopped. The server’s metadata may be unsupported, unavailable, or the review expired. You can retry Connect."}
      </UiAlert></Show>
      <Show when={client().state === "outcome_unknown"}><UiAlert severity="warning">The service may have registered Branespace, but its response could not be confirmed. This registration will not be retried automatically. Account sign-in has not started.</UiAlert></Show>
      <Show when={client().state === "reading_metadata" || client().state === "registering"}><p>OAuth setup is in progress. Refresh sign-in status to inspect the result.</p></Show>
    </div>}</Show>
    <Show when={setup()?.registrationOptions}>{(options) => <div>
      <label>OAuth client
        <select aria-label="OAuth client registration" disabled={locked()} value={optionId()}
          onChange={(event) => setOptionId(event.currentTarget.value)}>
          <option value="">Choose a client</option>
          <For each={options().items}>{(item) => <option value={item.optionId}>
            {item.clientId} ({item.issuer})
          </option>}</For>
        </select>
      </label>
      <UiAsyncButton class="system-action" type="button" onClick={select}
        disabled={locked() || optionId() === "" || props.nowEpochMs >= options().expiresAtEpochMs}>
        Use this client
      </UiAsyncButton>
    </div>}</Show>
    <Show when={setup()?.options}>{(options) => <div>
      <Show when={options().items.length !== 1}>
      <label>Metadata adapter
        <select aria-label="OAuth metadata adapter" disabled={locked()} value={optionId()}
          onChange={(event) => setOptionId(event.currentTarget.value)}>
          <option value="">Choose an adapter</option>
          <For each={options().items}>{(item) => <option value={item.optionId}>{item.adapterId}</option>}</For>
        </select>
      </label>
      </Show>
      <label class="remote-tools__checkbox"><input type="checkbox" checked={allowRefresh()} disabled={locked()}
        onChange={(event) => setAllowRefresh(event.currentTarget.checked)} /><span>Allow automatic credential refresh after sign-in</span></label>
      <UiAsyncButton class="system-action" type="button" onClick={select}
        disabled={locked() || optionId() === "" || props.nowEpochMs >= options().expiresAtEpochMs}>
        Review connection
      </UiAsyncButton>
    </div>}</Show>
    <Show when={setup()?.review}>{(review) => <div aria-label="OAuth approval review">
      <h5>{review().phase === "metadata_discovery" ? "Review metadata lookup" : "Review browser sign-in"}</h5>
      <OAuthApprovalContent review={review()} />
      <details><summary>Verification fingerprint</summary><code>{review().fingerprint}</code></details>
      <Show when={props.nowEpochMs >= review().expires_at_epoch_ms}>
        <p>This review expired. Refresh sign-in status before continuing.</p>
      </Show>
      <UiAsyncButton class="system-action" type="button" onClick={() => decide("approve")}
        disabled={locked() || props.nowEpochMs >= review().expires_at_epoch_ms || props.operations?.decideOAuthSetup === undefined}>
        {review().phase === "metadata_discovery" ? "Allow metadata lookup" : "Open sign-in page"}
      </UiAsyncButton>
      <UiAsyncButton class="system-action system-action--quiet" type="button" onClick={() => decide("deny")}
        disabled={locked() || props.nowEpochMs >= review().expires_at_epoch_ms || props.operations?.decideOAuthSetup === undefined}>Decline</UiAsyncButton>
    </div>}</Show>
    <Show when={busy()}><p role="status">Saving this step…</p></Show>
    <Show when={status()?.operationStage === "pending_callback" && props.operations?.cancelOAuth !== undefined}>
      <UiAsyncButton class="system-action system-action--quiet" type="button" disabled={locked()}
        onClick={() => act("cancel")}>Cancel sign-in</UiAsyncButton>
    </Show>
    <Show when={status()?.operationId != null && !status()?.disconnectPending &&
      needsRecovery() && !recoveryChecked() &&
      props.operations?.reconcileOAuth !== undefined}>
      <UiAsyncButton class="system-action" type="button" disabled={busy() || loading()}
        onClick={() => act("reconcile")}>Check sign-in result</UiAsyncButton>
    </Show>
    <Show when={error() || unconfirmed()}>
      <UiAsyncButton class="system-action system-action--quiet" type="button"
        disabled={busy() || loading() || props.operations?.inspectOAuthAuthorization === undefined}
        onClick={() => refresh()}>Refresh sign-in status</UiAsyncButton>
    </Show>
    <details class="remote-tools__advanced"><summary>Sign-in options</summary>
      <div class="remote-tools__advanced-body">
      <Show when={canStart() && signedIn()}>
        <UiAsyncButton class="system-action system-action--quiet" type="button" disabled={locked()} onClick={() => prepare()}>Sign in again</UiAsyncButton>
      </Show>
      <Show when={canStart() && (props.consumerClass ?? "remote_mcp") === "remote_mcp"}>
        <p>Change the client identity or permissions if this service requires different sign-in settings.</p>
        <UiAsyncButton class="system-action system-action--quiet" type="button" disabled={locked()} onClick={() => prepare(true)}>Change client setup</UiAsyncButton>
      </Show>
      <Show when={status()?.authorizationId != null && props.operations?.disconnectOAuth !== undefined &&
      (status()?.disconnectPending || ["ready", "action_required", "revoked", "outcome_unknown"].includes(status()?.lifecycleState ?? ""))}>
      <p>Disconnect removes credentials from this device. Manage remote access with your provider.</p>
      <UiAsyncButton class="system-action system-action--quiet" type="button" disabled={locked()}
        onClick={() => act("disconnect")}>{status()?.disconnectPending ? "Finish disconnecting" : "Disconnect"}</UiAsyncButton>
    </Show>
      <Show when={!error() && !unconfirmed()}><UiAsyncButton class="system-action system-action--quiet" type="button"
      disabled={busy() || loading() || props.operations?.inspectOAuthAuthorization === undefined}
      onClick={() => refresh()}>Refresh sign-in status</UiAsyncButton></Show>
      </div>
    </details>
  </section>;
}
