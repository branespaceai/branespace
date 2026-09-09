import { For, Show, createEffect, createMemo, createSignal, onCleanup, untrack } from "solid-js";
import type { OAuthAuthorizationStatus, OAuthConnectionOperations, OAuthSetupView } from "../contracts/oauthConnections";
import { UiAlert } from "./UiPrimitives";

interface Props {
  readonly connectionId: string;
  readonly sourceId?: string;
  readonly consumerClass?: "remote_mcp" | "typed_capability";
  readonly sourceRevision?: number | null;
  readonly operations: Partial<OAuthConnectionOperations> | undefined;
  readonly refreshRevision: number;
  readonly nowEpochMs: number;
  readonly onStatusChange?: (status: OAuthAuthorizationStatus | undefined) => void;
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
  let generation = 0;
  let request: AbortController | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let command: AbortController | undefined;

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
    setLoading(true);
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
          setSetup(undefined); setUnconfirmed(true);
          setError("The saved review is unavailable in this Shell session. The displayed sign-in status remains current.");
        }
      }
      if ((value.operationDeadlineEpochMs ?? 0) > Date.now() &&
          (value.disconnectPending || ["authorizing", "refreshing"].includes(value.lifecycleState))) {
        timer = setTimeout(() => void refresh(), 5000);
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
    setBusy(false); setUnconfirmed(false);
    props.onStatusChange?.(undefined);
    untrack(() => void refresh());
  });
  onCleanup(() => { generation += 1; clearRequest(); command?.abort(); props.onStatusChange?.(undefined); });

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

  function prepare() {
    const method = props.operations?.prepareOAuthSetup;
    const sourceId = props.sourceId, revision = props.sourceRevision, current = status();
    if (method === undefined || sourceId === undefined || revision === undefined || current === undefined) return;
    const target = { connectionId: props.connectionId, sourceId, expectedSourceRevision: revision,
      consumerClass: props.consumerClass,
      replaceExisting: current.lifecycleState !== "absent" };
    void runSetup((signal) => method({ ...target, signal }));
  }

  function select() {
    const method = props.operations?.selectOAuthSetup, view = setup();
    if (method === undefined || view?.requestId == null || optionId() === "") return;
    const target = { connectionId: props.connectionId, requestId: view.requestId,
      optionId: optionId(), allowRefresh: view.step === "registration" ? false : allowRefresh() };
    void runSetup((signal) => method({ ...target, signal }));
  }

  function decide(decision: "approve" | "deny") {
    const method = props.operations?.decideOAuthSetup, view = setup();
    if (method === undefined || view?.requestId == null || view.review === null) return;
    const target = { connectionId: props.connectionId, requestId: view.requestId, review: view.review, decision };
    void runSetup((signal) => method({ ...target, signal }));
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
  const canStart = createMemo(() => {
    const current = status();
    return current !== undefined && !current.disconnectPending &&
      ["absent", "ready", "action_required", "disconnected", "revoked", "outcome_unknown"].includes(current.lifecycleState) &&
      (setup() === undefined || setup()?.step === "idle") && props.sourceId !== undefined && props.sourceRevision !== undefined &&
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
      disconnected: "Disconnected", revoked: "Access revoked", outcome_unknown: "Sign-in outcome unknown",
    }[current.lifecycleState];
  });

  return <section class="remote-tools__oauth" aria-label="OAuth sign-in">
    <h4>Sign-in</h4>
    <p role="status">{label()}</p>
    <Show when={error()}>{(message) => <UiAlert severity="error">{message()}</UiAlert>}</Show>
    <Show when={status()?.lifecycleState === "outcome_unknown"}>
      <p>The provider may have completed this request. Inspect recovery before starting another sign-in.</p>
    </Show>
    <Show when={status()?.operationStage === "pending_callback" && (status()?.operationDeadlineEpochMs ?? 0) > props.nowEpochMs}>
      <p>Finish signing in in the browser, then return here.</p>
    </Show>
    <Show when={canStart()}>
      <button class="system-action" type="button" disabled={locked()} onClick={prepare}>
        {status()?.lifecycleState === "absent" ? "Connect" : "Sign in again"}
      </button>
    </Show>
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
      <button class="system-action" type="button" onClick={select}
        disabled={locked() || optionId() === "" || props.nowEpochMs >= options().expiresAtEpochMs}>
        Use this client
      </button>
    </div>}</Show>
    <Show when={setup()?.options}>{(options) => <div>
      <label>Metadata adapter
        <select aria-label="OAuth metadata adapter" disabled={locked()} value={optionId()}
          onChange={(event) => setOptionId(event.currentTarget.value)}>
          <option value="">Choose an adapter</option>
          <For each={options().items}>{(item) => <option value={item.optionId}>{item.adapterId}</option>}</For>
        </select>
      </label>
      <label><input type="checkbox" checked={allowRefresh()} disabled={locked()}
        onChange={(event) => setAllowRefresh(event.currentTarget.checked)} /> Allow automatic credential refresh after sign-in</label>
      <button class="system-action" type="button" onClick={select}
        disabled={locked() || optionId() === "" || props.nowEpochMs >= options().expiresAtEpochMs}>
        Review connection
      </button>
    </div>}</Show>
    <Show when={setup()?.review}>{(review) => <div aria-label="OAuth approval review">
      <h5>{review().phase === "metadata_discovery" ? "Review metadata lookup" : "Review browser sign-in"}</h5>
      <pre style={{ "max-height": "24rem", overflow: "auto", "white-space": "pre-wrap", "overflow-wrap": "anywhere" }}>{review().display_text}</pre>
      <p>Review fingerprint: <code>{review().fingerprint}</code></p>
      <Show when={props.nowEpochMs >= review().expires_at_epoch_ms}>
        <p>This review expired. Refresh sign-in status before continuing.</p>
      </Show>
      <button class="system-action" type="button" onClick={() => decide("approve")}
        disabled={locked() || props.nowEpochMs >= review().expires_at_epoch_ms || props.operations?.decideOAuthSetup === undefined}>
        {review().phase === "metadata_discovery" ? "Allow metadata lookup" : "Open sign-in page"}
      </button>
      <button class="system-action system-action--quiet" type="button" onClick={() => decide("deny")}
        disabled={locked() || props.nowEpochMs >= review().expires_at_epoch_ms || props.operations?.decideOAuthSetup === undefined}>Decline</button>
    </div>}</Show>
    <Show when={busy()}><p role="status">Saving this step…</p></Show>
    <Show when={status()?.operationStage === "pending_callback" && props.operations?.cancelOAuth !== undefined}>
      <button class="system-action system-action--quiet" type="button" disabled={locked()}
        onClick={() => void act("cancel")}>Cancel sign-in</button>
    </Show>
    <Show when={status()?.operationId != null && !status()?.disconnectPending &&
      (status()?.lifecycleState === "outcome_unknown" ||
        ["authorizing", "refreshing"].includes(status()?.lifecycleState ?? "") &&
        (status()?.operationDeadlineEpochMs ?? 0) <= props.nowEpochMs) &&
      props.operations?.reconcileOAuth !== undefined}>
      <button class="system-action system-action--quiet" type="button" disabled={locked()}
        onClick={() => void act("reconcile")}>Inspect and recover</button>
    </Show>
    <Show when={status()?.authorizationId != null && props.operations?.disconnectOAuth !== undefined &&
      (status()?.disconnectPending || ["ready", "action_required", "revoked", "outcome_unknown"].includes(status()?.lifecycleState ?? ""))}>
      <p>Disconnect removes credentials from this device. Manage remote access with your provider.</p>
      <button class="system-action system-action--quiet" type="button" disabled={locked()}
        onClick={() => void act("disconnect")}>{status()?.disconnectPending ? "Finish disconnecting" : "Disconnect"}</button>
    </Show>
    <button class="system-action system-action--quiet" type="button"
      disabled={busy() || loading() || props.operations?.inspectOAuthAuthorization === undefined}
      onClick={() => void refresh()}>Refresh sign-in status</button>
  </section>;
}
