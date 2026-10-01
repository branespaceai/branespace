import { Badge, Button } from "@brane-uikit";
import { For, Show, createEffect, createMemo, createSignal, onCleanup, onMount } from "solid-js";
import type { ChannelDestination, ChannelModule, ChannelNativeStatus, ChannelRoute, ChannelSetupCatalog,
  ChannelSetupOperation, ChannelSetupOperations, ChannelSetupResult, ChannelSetupReview } from "../../../contracts/channels/channelSetup";
import type { JsonValue } from "../../../contracts/plugins/pluginSettings";
import { UiAlert, UiAsyncButton, UiKeyValueTable } from "../../ui/UiPrimitives";
import { ChannelConsent, ChannelSelect } from "./ChannelControls";
import "./channel-setup.css";

/** The local operator's controls. No plugin-authored script can confirm these actions. */
export function ChannelSetupPanel(props: { module: ChannelModule; operations: ChannelSetupOperations; signal: AbortSignal }) {
  const [catalog, setCatalog] = createSignal<ChannelSetupCatalog>();
  const [native, setNative] = createSignal<ChannelNativeStatus>();
  const [destinations, setDestinations] = createSignal<readonly ChannelDestination[]>();
  const [direction, setDirection] = createSignal<"self" | "incoming">("self");
  const [destinationIndex, setDestinationIndex] = createSignal("");
  const [profileId, setProfileId] = createSignal("");
  const [submit, setSubmit] = createSignal(false);
  const [reply, setReply] = createSignal(false);
  const [approval, setApproval] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [step, setStep] = createSignal<"native" | "conversation">("native");
  const [pairing, setPairing] = createSignal(false);
  const [unverifiedRemoval, setUnverifiedRemoval] = createSignal(false);
  const [review, setReview] = createSignal<{ value: ChannelSetupReview; operation: ChannelSetupOperation; expiresAt: number }>();
  const [expired, setExpired] = createSignal(false);
  const [revokeTarget, setRevokeTarget] = createSignal<{ route: ChannelRoute; pairAgain: boolean }>();
  const [notice, setNotice] = createSignal<{ tone: "info" | "error" | "warning" | "success"; text: string }>();
  const [uncertain, setUncertain] = createSignal<{ message: string }>();
  let expiryTimer: number | undefined;
  let reviewElement: HTMLElement | undefined;
  let revokeElement: HTMLElement | undefined;
  let pairingElement: HTMLElement | undefined;
  const currentRoutes = createMemo(() => catalog()?.routes.filter(route => route.plugin_id === props.module.plugin_id) ?? []);
  const profiles = () => catalog()?.profiles ?? [];
  const blocked = () => busy() || !!review() || !!revokeTarget() || props.signal.aborted;
  const selectedProfile = () => profiles().find(profile => profile.profile_id === profileId());
  const selectedDestination = () => destinationIndex() === "" ? undefined : destinations()?.[Number(destinationIndex())];
  const profileChanged = (route: ChannelRoute) => {
    const current = profiles().find(profile => profile.profile_id === route.profile_id);
    return !!current && current.revision !== route.profile_revision;
  };

  onMount(() => void refresh());
  onCleanup(() => window.clearTimeout(expiryTimer));
  createEffect(() => {
    const pending = review();
    if (pending) queueMicrotask(() => {
      if (props.signal.aborted || review() !== pending || !reviewElement?.isConnected) return;
      reviewElement.focus({ preventScroll: true });
      reviewElement.scrollIntoView?.({ block: "start" });
    });
  });
  createEffect(() => {
    const pending = revokeTarget();
    if (pending) queueMicrotask(() => {
      if (props.signal.aborted || revokeTarget() !== pending || !revokeElement?.isConnected) return;
      revokeElement.focus({ preventScroll: true });
      revokeElement.scrollIntoView?.({ block: "start" });
    });
  });

  async function readCatalog() {
    const result = await props.operations.listChannelSetup({ signal: props.signal });
    if (props.signal.aborted) return;
    if (!result.modules.some(module => module.plugin_id === props.module.plugin_id &&
        module.manifest_digest === props.module.manifest_digest && module.runtime_revision === props.module.runtime_revision)) {
      setCatalog(undefined);
      throw new Error("Channel release changed");
    }
    setCatalog(result);
  }

  function showResult(result: ChannelSetupResult, operation: ChannelSetupOperation) {
    if (props.signal.aborted) return;
    if (result.native) {
      if (native()?.settings_json !== result.native.settings_json) { setDestinations(undefined); setDestinationIndex(""); }
      setNative(result.native);
    }
    if (result.destinations) { setDestinations(result.destinations); setDestinationIndex(""); setStep("conversation"); }
    if (result.route) {
      const route = result.route;
      setCatalog(previous => previous ? { ...previous, routes: [...previous.routes.filter(item => item.route_id !== route.route_id), route] } : previous);
      if (operation === "review_pair") setPairing(false);
    }
    if (result.review) {
      window.clearTimeout(expiryTimer);
      setExpired(false);
      setReview({ value: result.review, operation, expiresAt: Date.now() + result.review.expires_seconds * 1000 });
      expiryTimer = window.setTimeout(() => setExpired(true), result.review.expires_seconds * 1000);
    }
    if (result.status === "outcome_unknown") {
      setUncertain({ message: result.message });
      setNotice(undefined);
    } else setNotice({ tone: result.status === "failed" ? "error" : result.status === "ok" ? "success" : "info", text: result.message });
  }

  async function command(operation: ChannelSetupOperation, payload: Record<string, JsonValue> = {}, route?: ChannelRoute) {
    if (busy() || props.signal.aborted) return;
    setBusy(true); setNotice(undefined);
    try {
      const result = await props.operations.channelSetupCommand({ operation, pluginId: props.module.plugin_id,
        ...(route ? { routeId: route.route_id } : {}), payload, signal: props.signal });
      if (props.signal.aborted) return;
      showResult(result, operation);
      if (!result.review) await refreshAfterAction();
      return result;
    } catch {
      if (!props.signal.aborted) {
        if (operation === "revoke") setUncertain({ message: "Pairing removal could not be confirmed. Refresh to inspect its status before pairing again. Removal will not be repeated automatically." });
        else setNotice({ tone: "error", text: "This action is unavailable. Refresh and review the current connection before continuing." });
      }
    } finally { if (!props.signal.aborted) setBusy(false); }
  }

  async function refresh() {
    if (busy() || props.signal.aborted) return;
    setBusy(true); setNotice(undefined);
    try {
      await readCatalog();
      if (props.signal.aborted) return;
      showResult(await props.operations.channelSetupCommand({ operation: "inspect_native", pluginId: props.module.plugin_id,
        payload: {}, signal: props.signal }), "inspect_native");
    } catch {
      if (!props.signal.aborted) setNotice({ tone: "error", text: "Connection status is unavailable. Refresh to try reading it again." });
    } finally { if (!props.signal.aborted) setBusy(false); }
  }

  async function confirm() {
    const pending = review();
    if (!pending || busy() || props.signal.aborted) return;
    if (pending.expiresAt <= Date.now()) { setExpired(true); return; }
    setReview(undefined); window.clearTimeout(expiryTimer); setBusy(true); setNotice(undefined);
    try {
      const result = await props.operations.channelSetupCommand({ operation: "confirm", payload: { review_id: pending.value.review_id }, signal: props.signal });
      showResult(result, pending.operation);
      if (pending.operation === "review_native_action" && result.status === "ok") {
        try {
          const checked = await props.operations.channelSetupCommand({ operation: "inspect_native", pluginId: props.module.plugin_id,
            payload: {}, signal: props.signal });
          if (!props.signal.aborted && checked.native) setNative(checked.native);
        } catch { /* The completed action remains completed; Refresh can inspect readiness later. */ }
      }
      await refreshAfterAction();
    } catch {
      if (!props.signal.aborted) {
        if (pending.operation === "review_inspect") {
          setNotice({ tone: "error", text: "Could not load conversations. Use Back to check the host computer's channel setup, then choose a conversation again. This step does not send messages or pair a conversation." });
        } else {
          setUncertain({ message: "The action's outcome is uncertain. It will not be retried. Check connection status and the destination before starting new work." });
        }
      }
    } finally { if (!props.signal.aborted) setBusy(false); }
  }

  function cancelReview() { window.clearTimeout(expiryTimer); setReview(undefined); setExpired(false); setNotice(undefined); }
  async function refreshAfterAction() {
    try { await readCatalog(); }
    catch {
      if (!props.signal.aborted) setNotice({ tone: "warning", text: "The action result was received, but current connection status could not be read. Refresh to inspect it; the action will not be repeated." });
    }
  }
  function pair() {
    const destination = selectedDestination(), profile = selectedProfile();
    if (!destination || !profile || !native()?.settings_json || !submit() || !reply()) return Promise.resolve();
    return command("review_pair", { destination: { ...destination }, settings_json: native()!.settings_json,
      profile_id: profile.profile_id, profile_revision: profile.revision,
      allow_submit: submit(), allow_reply: reply(), allow_review: approval() });
  }
  function routeCommand(operation: ChannelSetupOperation, route: ChannelRoute) { return command(operation, { expected_revision: route.revision }, route); }
  async function removePairing() {
    const pending = revokeTarget();
    if (!pending || busy() || props.signal.aborted) return;
    if (pending.pairAgain) { setUnverifiedRemoval(true); setPairing(false); }
    setRevokeTarget(undefined);
    const result = await routeCommand("revoke", pending.route);
    if (props.signal.aborted || !pending.pairAgain || !result || result.status !== "ok") return;
    const removed = result.route, previous = pending.route;
    if (!removed || removed.state !== "revoked" || removed.revision !== previous.revision + 1 ||
        !(["route_id", "plugin_id", "profile_id", "profile_revision", "chat_label", "direction", "allow_submit", "allow_reply", "allow_review"] as const)
          .every(key => removed[key] === previous[key])) {
      setUncertain({ message: "Pairing removal could not be verified. Refresh to inspect its status before pairing again. Removal will not be repeated automatically." });
      return;
    }
    setDestinations(undefined); setDestinationIndex("");
    setDirection(previous.direction);
    setProfileId(profiles().some(profile => profile.profile_id === previous.profile_id) ? previous.profile_id : "");
    setSubmit(false); setReply(false); setApproval(false);
    setUnverifiedRemoval(false);
    setPairing(true);
    setStep(native()?.supported && native()?.helper_state === "identified" ? "conversation" : "native");
    queueMicrotask(() => {
      if (props.signal.aborted || !pairing() || !pairingElement?.isConnected) return;
      pairingElement.focus({ preventScroll: true });
      pairingElement.scrollIntoView?.({ block: "start" });
    });
  }

  return <section class="channel-setup" aria-label="Message channel setup">
    <div class="channel-setup__intro">
      <p>Talk with your Agent from your phone. The computer running Branespace hosts the connection.</p>
      <UiAsyncButton variant="secondary" disabled={blocked()} onClick={refresh}>Refresh connection</UiAsyncButton>
    </div>
    <Show when={uncertain()}>{message => <UiAlert severity="warning" title="An earlier action has an uncertain outcome">
      {message().message} Refresh only reads status; it never sends again.
    </UiAlert>}</Show>
    <Show when={!review() && notice()}>{item => <UiAlert severity={item().tone} role="status">{item().text}</UiAlert>}</Show>

    <For each={currentRoutes()}>{route => <section class="channel-setup__section" aria-label={`Connection to ${route.chat_label}`}>
      <div class="channel-setup__heading"><h3>{route.chat_label}</h3><Badge>{route.state}</Badge></div>
      <UiKeyValueTable label="Connection details" compact>
        <tr><th scope="row">Agent</th><td>{profiles().find(profile => profile.profile_id === route.profile_id)?.title ?? "Saved Agent Profile"}</td></tr>
        <tr><th scope="row">Listener</th><td>{route.listener.message || route.listener.state}</td></tr>
        <tr><th scope="row">Remote access</th><td>{[
          route.allow_submit ? "Agent requests" : "No Agent requests", route.allow_reply ? "Replies" : "No replies",
          route.allow_review ? "Phone approvals" : "No approval details",
        ].join(" · ")}</td></tr>
      </UiKeyValueTable>
      <Show when={route.state === "enabled"}>
        <p class="channel-setup__hint">You can close this window. Listening continues while Branespace runs; keep the host computer awake.</p>
        <Show when={route.direction === "self"} fallback={<p>Send <code>Hello</code> from your phone, or <code>/status</code> to check current work.</p>}>
          <p>In self-chat, start every message with <code>!brane </code>. Send <code>!brane Hello</code> from your phone, or <code>!brane /status</code> to check current work.</p>
        </Show>
        <p class="channel-setup__hint">For actions that need approval, reply with the exact command and code shown in the approval message.</p>
      </Show>
      <Show when={route.state !== "revoked"}>
        <Show when={profileChanged(route)}><UiAlert severity="warning">
          Your Agent Profile changed. Pair this conversation again to review its current permissions.
        </UiAlert></Show>
        <Show when={!route.allow_submit || !route.allow_reply}><UiAlert severity="warning">
          Requests and replies are required to connect. Remove this pairing and pair again with those permissions.
        </UiAlert></Show>
        <div class="channel-setup__actions">
          <Show when={route.state !== "enabled"} fallback={<UiAsyncButton variant="secondary" disabled={blocked()}
            onClick={() => routeCommand("pause", route)}>Pause connection</UiAsyncButton>}>
            <Show when={!profileChanged(route)}><UiAsyncButton variant="primary" disabled={blocked() || !route.allow_submit || !route.allow_reply} onClick={() => routeCommand("review_enable", route)}>Review and enable</UiAsyncButton></Show>
          </Show>
          <Show when={profileChanged(route)}><Button variant="primary" disabled={blocked()}
            onClick={() => setRevokeTarget({ route, pairAgain: true })}>Pair again</Button></Show>
          <UiAsyncButton variant="secondary" disabled={blocked() || route.state !== "enabled" || !route.allow_reply || !!uncertain()}
            onClick={() => routeCommand("review_test", route)}>Send test message</UiAsyncButton>
          <Button variant="quiet" disabled={blocked()} onClick={() => setRevokeTarget({ route, pairAgain: false })}>Remove pairing</Button>
        </div>
      </Show>
    </section>}</For>

    <Show when={revokeTarget()}>{pending => <section ref={revokeElement} tabindex="-1" class="channel-setup__section" role="alertdialog" aria-label="Remove pairing">
      <h3>Remove pairing with {pending().route.chat_label}?</h3>
      <Show when={pending().pairAgain} fallback={<p>This ends remote access for this pairing. The local conversation stays available.</p>}>
        <p>This removes the old pairing. Your previous local conversation stays available. Pairing again starts a new local conversation with the Profile and permissions you review next.</p>
      </Show>
      <div class="channel-setup__actions"><Button variant="secondary" disabled={busy()} onClick={() => setRevokeTarget(undefined)}>Keep pairing</Button>
        <UiAsyncButton variant="danger" disabled={busy()} onClick={removePairing}>{pending().pairAgain ? "Remove and pair again" : "Remove pairing"}</UiAsyncButton></div>
    </section>}</Show>

    <Show when={review()}>{pending => <section ref={reviewElement} tabindex="-1" class="channel-setup__review" aria-label="Review channel action">
      <h3>{pending().value.title}</h3>
      <UiKeyValueTable label="Action review"><For each={pending().value.items}>{item => <tr><th scope="row">{item.label}</th><td>{item.value}</td></tr>}</For></UiKeyValueTable>
      <Show when={expired()}><UiAlert severity="warning">This review expired. Go back and review the current details again.</UiAlert></Show>
      <div class="channel-setup__actions"><Button variant="secondary" disabled={busy()} onClick={cancelReview}>Back</Button>
        <UiAsyncButton variant="primary" disabled={busy() || expired()} onClick={confirm}>Confirm and continue</UiAsyncButton></div>
    </section>}</Show>

    <Show when={(!unverifiedRemoval() && !currentRoutes().some(route => route.state !== "revoked")) || pairing()} fallback={
      <Button variant="secondary" disabled={blocked()} onClick={() => { setPairing(true); setStep("native"); }}>Pair another conversation</Button>
    }>
      <Show when={!review()}><section ref={pairingElement} tabindex="-1" class="channel-setup__section" aria-label="Pair a conversation">
        <h3>{step() === "native" ? "1. Prepare the host computer" : "2. Choose your conversation and Agent"}</h3>
        <Show when={step() === "native"} fallback={<>
          <ChannelSelect label="Conversation type" value={direction()} disabled={blocked()}
            options={[{ value: "self", label: "My own account (chat with myself)" }, { value: "incoming", label: "Another account" }]}
            onChange={value => { setDirection(value as "self" | "incoming"); setDestinations(undefined); setDestinationIndex(""); }} />
          <Show when={direction() === "self"}><p class="channel-setup__hint">Self-chat authorizes every device that can send as this account.</p></Show>
          <UiAsyncButton variant="secondary" disabled={blocked() || !native()?.settings_json}
            onClick={() => command("review_inspect", { direction: direction(), settings_json: native()!.settings_json })}>Choose a conversation</UiAsyncButton>
          <p class="channel-setup__hint">Only direct conversations with complete account and participant details are listed.</p>
          <Show when={destinations()}>{items => <Show when={items().length > 0} fallback={<p>No eligible direct conversations were found. Open your messaging app and open or create a direct conversation, then choose a conversation again.</p>}>
            <ChannelSelect label="Conversation" value={destinationIndex()} disabled={blocked()}
              options={items().map((item, index) => ({ value: String(index), label: item.label }))} onChange={setDestinationIndex} />
          </Show>}</Show>
          <ChannelSelect label="Agent Profile" value={profileId()} disabled={blocked()} options={profiles().map(item => ({ value: item.profile_id, label: item.title }))} onChange={setProfileId} />
          <Show when={catalog() && profiles().length === 0}><UiAlert severity="info">Create a working Agent Profile in System → Profiles, then refresh this connection.</UiAlert></Show>
          <fieldset class="channel-setup__consents" disabled={blocked()}><legend>Allow this conversation to</legend>
            <ChannelConsent label="Send requests to my Agent" description="Messages start work with the selected Profile and its model and context permissions." checked={submit()} onChange={setSubmit} disabled={blocked()} />
            <ChannelConsent label="Receive replies and status" description="Final responses and status leave the host computer through the messaging service." checked={reply()} onChange={setReply} disabled={blocked()} />
            <ChannelConsent label="Receive action details and approve" description="Complete action details leave the host computer. Each approval applies once and cannot expand existing permissions." checked={approval()} onChange={setApproval} disabled={blocked()} />
          </fieldset>
          <p class="channel-setup__hint">Requests and replies are required to connect; phone approvals are optional. With phone approvals enabled, computer actions ask each time. The next review shows the exact local limits.</p>
          <div class="channel-setup__actions"><Button variant="secondary" disabled={blocked()} onClick={() => setStep("native")}>Back</Button>
            <UiAsyncButton variant="primary" disabled={blocked() || destinationIndex() === "" || !selectedDestination() || !selectedProfile() || !submit() || !reply()} onClick={pair}>Review pairing</UiAsyncButton></div>
        </>}>
          <Show when={native()} fallback={<p>Checking the host computer…</p>}>{status => <>
            <p>{status().message}</p>
            <UiKeyValueTable label="Host computer readiness" compact><For each={status().checks}>{check => <tr>
              <th scope="row">{check.title}</th><td><span>{check.state.replaceAll("_", " ")}</span><Show when={check.detail}><p class="channel-setup__hint">{check.detail}</p></Show></td>
            </tr>}</For></UiKeyValueTable>
            <For each={status().actions}>{action => <div class="channel-setup__native-action"><UiAsyncButton variant="secondary"
              disabled={blocked() || !action.available} onClick={() => command("review_native_action", { action_id: action.id, settings_json: status().settings_json })}>{action.title}</UiAsyncButton>
              <p class="channel-setup__hint">{action.description}</p></div>}</For>
            <div class="channel-setup__actions"><UiAsyncButton variant="primary" disabled={blocked() || !status().supported || status().helper_state !== "identified"}
              onClick={async () => { setStep("conversation"); }}>Continue</UiAsyncButton></div>
          </>}</Show>
        </Show>
      </section></Show>
    </Show>
  </section>;
}
