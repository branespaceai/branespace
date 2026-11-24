import { Accordion, Badge, Button, Icon, Tabs, TextField } from "@brane-uikit";
import { For, Show, createEffect, createSignal, onCleanup, untrack } from "solid-js";
import type { ManagedContext, ManagedContextAttempt, ManagedContextOperations, ManagedContextReview } from "../../../contracts/onboarding/managedContexts";
import { UiAlert, UiAsyncButton, UiKeyValueTable, UiLoadingIndicator, UiTooltip } from "../../ui/UiPrimitives";
import "./managed-workspaces.css";

const MAX_IMPORT_BYTES = 24_576;
const terminal = (value: ManagedContextAttempt) => ["completed", "cancelled", "failed", "outcome_unknown"].includes(value.state);
const LABELS = {
  service_origin: "Workspace service", store_id: "Store identity", history_id: "History identity",
  context_id: "Service context", issuer: "Identity issuer", discovery_url: "Issuer discovery",
  client_id: "Registered client", redirect_uri: "Local sign-in callback", signing_algorithm: "Signing algorithm",
  resource: "Access-token audience", issuer_ca_file: "Issuer certificate authority", service_ca_file: "Service certificate authority",
} as const;
const STATES: Record<ManagedContextAttempt["state"], string> = {
  checking: "Checking the selected workspace…", signing_in: "Finish sign-in in your browser.",
  ready: "Sign-in is ready. Complete to save this workspace on this device.",
  completing: "Saving this workspace…", completed: "Workspace saved on this device.",
  cancelled: "Sign-in cancelled.", failed: "Sign-in could not be completed. Check the workspace configuration and your access with its administrator.",
  outcome_unknown: "The save outcome is uncertain. Inspect saved workspaces before making another change.",
};

export function SystemManagedWorkspacesPanel(props: {
  operations?: ManagedContextOperations; active: boolean; refreshKey?: number; onboarding?: boolean;
  onWorkspaceSelectorMount?: (element: HTMLElement | undefined) => void;
}) {
  const [contexts, setContexts] = createSignal<readonly ManagedContext[]>();
  const [draft, setDraft] = createSignal("");
  const [inputMode, setInputMode] = createSignal("file");
  const [connecting, setConnecting] = createSignal(false);
  let connectButton: HTMLButtonElement | undefined;
  let chooseFileButton: HTMLButtonElement | undefined;
  let fileInput: HTMLInputElement | undefined;
  let reviewHeading: HTMLHeadingElement | undefined;
  const [review, setReview] = createSignal<ManagedContextReview>();
  const [rejoining, setRejoining] = createSignal<ManagedContext>();
  const [attempt, setAttempt] = createSignal<ManagedContextAttempt>();
  const [uncertain, setUncertain] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [cancelling, setCancelling] = createSignal(false);
  const [loading, setLoading] = createSignal(false);
  const [listError, setListError] = createSignal<string>();
  const [error, setError] = createSignal<string>();
  const [notice, setNotice] = createSignal<string>();
  const [leaveTarget, setLeaveTarget] = createSignal<ManagedContext>();
  const [leaveUnknown, setLeaveUnknown] = createSignal(false);
  let generation = 0;
  let readSequence = 0;
  let mutationSequence = 0;
  let query: AbortController | undefined;
  const pending = () => !!attempt() && (!terminal(attempt()!) || uncertain() || attempt()!.state === "outcome_unknown");
  const locked = () => !props.operations || busy() || pending() || leaveUnknown();
  const entering = () => (props.onboarding || connecting()) && !pending() && !review();

  createEffect(() => {
    props.operations;
    generation += 1; readSequence += 1; mutationSequence += 1;
    query?.abort();
    setContexts(undefined); setReview(undefined); setRejoining(undefined); setDraft(""); setInputMode("file");
    setConnecting(false);
    setAttempt(undefined); setUncertain(false); setBusy(false); setCancelling(false);
    setLoading(false); setListError(undefined); setError(undefined); setNotice(undefined); setLeaveTarget(undefined); setLeaveUnknown(false);
  });
  createEffect(() => {
    const operations = props.operations;
    const visible = props.active;
    props.refreshKey;
    if (visible && operations) untrack(() => void refresh(operations));
    onCleanup(() => { query?.abort(); readSequence += 1; setLoading(false); });
  });
  createEffect(() => {
    const current = attempt();
    const operations = props.operations;
    if (!props.active || !operations || !current || terminal(current) || uncertain() || busy() || cancelling()) return;
    const controller = new AbortController();
    const owner = generation;
    const timer = window.setTimeout(async () => {
      try {
        const result = await operations.inspect(current.attempt_id, { signal: controller.signal });
        if (!controller.signal.aborted && owner === generation) applyAttempt(result);
      } catch {
        if (!controller.signal.aborted && owner === generation) {
          setUncertain(true); setError("Sign-in status is unavailable. Inspect the attempt before continuing.");
        }
      }
    }, 1_000);
    onCleanup(() => { clearTimeout(timer); controller.abort(); });
  });
  onCleanup(() => {
    generation += 1; query?.abort();
    const current = untrack(attempt);
    if (props.onboarding && current && !terminal(current)) void props.operations?.cancel(current.attempt_id).catch(() => undefined);
  });

  createEffect(() => {
    if (props.active && review()) queueMicrotask(() => reviewHeading?.focus());
  });

  function applyAttempt(result: ManagedContextAttempt) {
    const previous = attempt();
    if (previous?.attempt_id !== result.attempt_id) return;
    // A delayed status read cannot undo a confirmed terminal result.
    if (terminal(previous) && !terminal(result)) return;
    setAttempt(result); setUncertain(false);
    if (result.context) setContexts(items => [...(items ?? []).filter(item => item.context_id !== result.context!.context_id), result.context!]);
    if (terminal(result)) { setReview(undefined); setRejoining(undefined); }
    if (result.state === "completed") {
      setConnecting(false); setDraft(""); setInputMode("file");
      queueMicrotask(() => { if (props.active) connectButton?.focus(); });
    }
  }

  function openConnect() {
    setError(undefined); setNotice(undefined); setAttempt(undefined); setLeaveTarget(undefined);
    setConnecting(true);
    queueMicrotask(() => chooseFileButton?.focus());
  }

  function closeConnect() {
    setConnecting(false); setDraft(""); setInputMode("file"); setError(undefined);
    queueMicrotask(() => connectButton?.focus());
  }

  async function refresh(operations = props.operations) {
    if (!operations || !props.active) return;
    query?.abort();
    const controller = new AbortController(); query = controller;
    const sequence = ++readSequence;
    const owner = generation;
    setLoading(true); setListError(undefined);
    try {
      const result = await operations.list({ signal: controller.signal });
      if (owner !== generation || sequence !== readSequence || controller.signal.aborted) return;
      setContexts(result);
      const target = leaveTarget();
      if (leaveUnknown() && target) {
        const saved = result.find(item => item.context_id === target.context_id);
        if (saved?.state === "left" && saved.revision > target.revision) {
          setLeaveUnknown(false); setLeaveTarget(undefined); setNotice("Workspace left. Remote data is retained."); setError(undefined);
        } else setNotice("The leave outcome remains uncertain. A current listing does not prove an earlier command has stopped; do not repeat it.");
      }
    } catch (reason) {
      if (owner === generation && sequence === readSequence && !controller.signal.aborted) {
        setContexts(undefined); setListError(reason && typeof reason === "object" && "detailCode" in reason && reason.detailCode === "managed_context.identity_unavailable"
          ? "Managed sign-in is unavailable in this Core installation."
          : "Couldn’t load saved workspaces. Reconnect to Core and refresh the list.");
      }
    } finally { if (owner === generation && sequence === readSequence) setLoading(false); }
  }

  async function prepare(value: unknown, existing?: ManagedContext) {
    const operations = props.operations;
    if (!operations || locked()) return;
    const owner = generation;
    setBusy(true); setReview(undefined); setError(undefined); setNotice(undefined);
    try {
      const result = await operations.review(value);
      if (owner === generation) { setReview(result); setRejoining(existing); setAttempt(undefined); }
    } catch { if (owner === generation) setError("This configuration could not be reviewed. Use a non-secret JSON configuration from your workspace administrator."); }
    finally { if (owner === generation) setBusy(false); }
  }
  async function reviewDraft() {
    try {
      if (new TextEncoder().encode(draft()).byteLength > MAX_IMPORT_BYTES) throw new Error();
      await prepare(JSON.parse(draft()));
    } catch { setReview(undefined); setError("Enter valid JSON no larger than 24 KiB. Credentials do not belong in this configuration."); }
  }
  async function importFile(file: File | undefined) {
    if (!file || locked()) return;
    const owner = generation;
    let configuration: unknown;
    setBusy(true); setReview(undefined); setError(undefined);
    try {
      if (file.size > MAX_IMPORT_BYTES) throw new Error();
      const text = await file.text();
      if (owner !== generation) return;
      setDraft(text); configuration = JSON.parse(text);
    } catch {
      if (owner === generation) setError("Import a valid non-secret JSON file no larger than 24 KiB.");
      return;
    } finally { if (owner === generation) setBusy(false); }
    await prepare(configuration);
  }
  async function start() {
    const operations = props.operations, current = review();
    if (!operations || !current || locked()) return;
    const owner = generation, sequence = ++mutationSequence;
    const attempt_id = crypto.randomUUID();
    const existing = rejoining();
    setAttempt({ attempt_id, state: "checking", reason: null, context: null });
    setBusy(true); setError(undefined); setNotice(undefined);
    try {
      const result = await operations.start(existing
        ? { attempt_id, action: "rejoin", context_id: existing.context_id, expected_revision: existing.revision, configuration_digest: current.configuration_digest }
        : { attempt_id, action: "join", configuration: current.configuration, configuration_digest: current.configuration_digest });
      if (owner === generation && sequence === mutationSequence) applyAttempt(result);
    } catch { if (owner === generation && sequence === mutationSequence) { setUncertain(true); setError("The sign-in request may have started. Inspect this attempt; it has not been retried."); } }
    finally { if (owner === generation && sequence === mutationSequence) setBusy(false); }
  }
  async function decide(action: "complete" | "cancel" | "inspect") {
    const operations = props.operations, current = attempt();
    if (!operations || !current || (action === "complete" && (busy() || uncertain() || current.state !== "ready"))) return;
    const owner = generation, sequence = ++mutationSequence;
    if (action === "cancel") setCancelling(true); else setBusy(true);
    setError(undefined);
    try {
      const result = await operations[action](current.attempt_id);
      if (owner === generation && sequence === mutationSequence) applyAttempt(result);
    } catch {
      if (owner === generation && sequence === mutationSequence) {
        setUncertain(true); setError("The attempt outcome is uncertain. Inspect its status and saved workspaces before another change.");
      }
    } finally {
      if (owner === generation && sequence === mutationSequence) { setCancelling(false); setBusy(false); }
    }
  }
  async function leave() {
    const operations = props.operations, target = leaveTarget();
    if (!operations || !target || locked()) return;
    const owner = generation;
    setBusy(true); setError(undefined);
    try {
      const result = await operations.leave(target.context_id, target.revision);
      if (owner === generation) {
        setContexts(items => items?.map(item => item.context_id === result.context_id ? result : item));
        setLeaveTarget(undefined); setNotice("Workspace left. Remote data is retained.");
      }
    } catch { if (owner === generation) { setLeaveUnknown(true); setError("The leave outcome is uncertain. Inspect saved workspaces; the command has not been retried."); } }
    finally { if (owner === generation) setBusy(false); }
  }

  return <section class="managed-workspaces" aria-label="Managed workspaces">
    <Show when={props.onWorkspaceSelectorMount}>{mount => <div class="managed-workspaces__selector">
      <span>Active workspace</span>
      <div ref={element => { mount()(element); onCleanup(() => mount()(undefined)); }} />
    </div>}</Show>
    <Show when={entering()}><header class="managed-workspaces__heading">
      <h3>Connect a managed workspace</h3>
      <Show when={props.onboarding}>
        <p>Joining does not upload Personal conversations. Personal uses your selected database and needs no braneID account.</p>
        <Accordion class="br-accordion managed-workspaces__details" collapsible>
          <Accordion.Item class="br-accordion__item" value="requirements">
            <Accordion.Header class="br-accordion__heading">
              <Accordion.Trigger class="br-accordion__trigger">Connection requirements<Icon name="plus" /></Accordion.Trigger>
            </Accordion.Header>
            <Accordion.Content class="br-accordion__content">
              <p class="br-caption">Managed workspaces currently support text conversations through a selected model profile. Configure this Core and ask your administrator to enroll it before sending messages. Conversations and other remote data stay at the managed service.</p>
            </Accordion.Content>
          </Accordion.Item>
        </Accordion>
      </Show>
    </header></Show>
    <Show when={!props.operations}><UiAlert severity="warning">Local workspace authority is unavailable. Reconnect to inspect or change managed workspaces. Any earlier sign-in may still be pending on the host.</UiAlert></Show>
    <Show when={error()}>{message => <UiAlert severity="warning" role="alert">{message()}</UiAlert>}</Show>
    <Show when={notice()}>{message => <UiAlert severity="info" role="status">{message()}</UiAlert>}</Show>
    <Show when={entering()}>
      <Tabs class="br-tabs managed-workspaces__source" value={inputMode()} onChange={setInputMode}>
        <Tabs.List class="br-tab-list" aria-label="Configuration source">
          <Tabs.Trigger class="br-tab" value="file" disabled={locked()}><Icon name="folder" />Import file</Tabs.Trigger>
          <Tabs.Trigger class="br-tab" value="paste" disabled={locked()}><Icon name="code" />Paste JSON</Tabs.Trigger>
          <Tabs.Indicator class="br-tab-indicator" />
        </Tabs.List>
        <Tabs.Content class="br-tab-panel managed-workspaces__import" value="file">
          <p>Choose the JSON configuration file from your workspace administrator.</p>
          <input ref={fileInput} hidden type="file" aria-label="Import configuration file" accept="application/json,.json" disabled={locked()}
            onChange={event => { void importFile(event.currentTarget.files?.[0]); event.currentTarget.value = ""; }} />
          <Button ref={chooseFileButton} variant="primary" class="ui-async-button" aria-busy={busy()} disabled={locked()} onClick={() => fileInput?.click()}>
            Choose configuration file…<span class="ui-async-button__spinner" aria-hidden="true" hidden={!busy()} />
          </Button>
          <p class="br-caption">Up to 24 KiB. Exclude passwords and tokens.</p>
        </Tabs.Content>
        <Tabs.Content class="br-tab-panel managed-workspaces__paste" value="paste">
          <TextField class="br-field" value={draft()} onChange={value => { setDraft(value); setReview(undefined); }} disabled={locked()}>
            <TextField.Label class="br-label">Administrator configuration JSON</TextField.Label>
            <TextField.TextArea class="br-input managed-workspaces__json" rows={6} maxLength={MAX_IMPORT_BYTES} spellcheck={false}
              placeholder="Paste the JSON configuration supplied by your administrator." />
            <TextField.Description class="br-caption">Up to 24 KiB. Exclude passwords and tokens.</TextField.Description>
          </TextField>
          <div class="managed-workspaces__actions"><UiAsyncButton variant="primary" disabled={locked() || !draft().trim()} onClick={reviewDraft}>Review configuration</UiAsyncButton></div>
        </Tabs.Content>
      </Tabs>
      <Show when={!props.onboarding}><Button class="managed-workspaces__back" variant="quiet" disabled={busy()} onClick={closeConnect}>Back to workspaces</Button></Show>
    </Show>
    <Show when={attempt()}>{current => <UiAlert role="status" title="Workspace sign-in"
      severity={current().state === "completed" ? "success" : uncertain() || ["failed", "outcome_unknown"].includes(current().state) ? "warning" : "info"}
      actions={<>
        <Show when={pending()}>
          <UiAsyncButton variant="secondary" disabled={busy() || cancelling()} onClick={() => decide("inspect")}>Inspect sign-in</UiAsyncButton>
          <UiAsyncButton variant="secondary" disabled={cancelling()} onClick={() => decide("cancel")}>{cancelling() ? "Cancelling…" : "Cancel sign-in"}</UiAsyncButton>
        </Show>
        <Show when={current().state === "ready"}>
          <UiAsyncButton variant="primary" disabled={busy() || cancelling() || uncertain()} onClick={() => decide("complete")}>Complete workspace join</UiAsyncButton>
        </Show>
      </>}>
      <p>{STATES[current().state]}</p>
      <Show when={pending()}><p class="br-caption">{props.onboarding ? "Leaving setup requests cancellation of unfinished sign-in." : "You can close Settings and return to this sign-in."}</p></Show>
      <Accordion class="br-accordion managed-workspaces__details" collapsible>
        <Accordion.Item class="br-accordion__item" value="sign-in">
          <Accordion.Header class="br-accordion__heading">
            <Accordion.Trigger class="br-accordion__trigger">Sign-in details<Icon name="plus" /></Accordion.Trigger>
          </Accordion.Header>
          <Accordion.Content class="br-accordion__content"><p class="br-caption">Attempt: <code>{current().attempt_id}</code></p></Accordion.Content>
        </Accordion.Item>
      </Accordion>
    </UiAlert>}</Show>
    <Show when={!pending() && review()}>{current => <section class="managed-workspaces__review" aria-label="Workspace trust review">
      <header class="managed-workspaces__heading">
        <h3 ref={reviewHeading} tabindex={-1}>{rejoining() ? "Review workspace rejoin" : "Review workspace trust"}</h3>
        <p>Check the workspace and identity service with your administrator before opening sign-in.</p>
      </header>
      <ConfigurationFacts review={current()} />
      <div class="managed-workspaces__actions">
        <UiAsyncButton variant="primary" disabled={locked()} onClick={start}>Trust and sign in</UiAsyncButton>
        <Button variant="secondary" disabled={busy() || pending()} onClick={() => { setReview(undefined); setRejoining(undefined); }}>Discard review</Button>
      </div>
    </section>}</Show>
    <Show when={props.onboarding || pending() || (!connecting() && !review())}><section class="managed-workspaces__saved" aria-label="Saved workspaces">
      <header class="managed-workspaces__saved-heading">
        <h3>Managed workspaces</h3>
        <div class="managed-workspaces__actions">
          <Show when={!props.onboarding && !pending()}>
            <Button ref={connectButton} variant="primary" disabled={locked()} onClick={openConnect}><Icon name="plus" />Connect workspace</Button>
          </Show>
          <UiTooltip label="Refresh saved workspaces">{id => <UiAsyncButton variant="quiet" class="br-icon-button" aria-label="Refresh saved workspaces"
            aria-describedby={id} disabled={!props.operations || loading()} onClick={() => refresh()}><Icon name="reset" /></UiAsyncButton>}</UiTooltip>
        </div>
      </header>
      <Show when={loading()}><UiLoadingIndicator label="Loading saved workspaces…" /></Show>
      <Show when={listError()}>{message => <UiAlert severity="warning" role="alert">{message()}</UiAlert>}</Show>
      <Show when={contexts()?.length === 0 && !loading()}><p class="managed-workspaces__empty"><Icon name="layers" />No managed workspaces saved.</p></Show>
      <For each={contexts()}>{item => <div class="managed-workspaces__connection">
        <Accordion class="br-accordion" collapsible>
          <Accordion.Item class="br-accordion__item" value="connection">
            <Accordion.Header class="br-accordion__heading">
              <Accordion.Trigger class="br-accordion__trigger">
                <span class="managed-workspaces__name"><strong>{item.configuration.context_id}</strong><span>{item.configuration.service_origin}</span></span>
                <Badge class="br-badge" data-tone={item.state === "active" ? "success" : "neutral"}>{item.state === "active" ? "Joined" : "Left"}</Badge><Icon name="plus" />
              </Accordion.Trigger>
            </Accordion.Header>
            <Accordion.Content class="br-accordion__content">
              <UiKeyValueTable label="Saved workspace">
                <tr><th>Local connection</th><td>{item.context_id}</td></tr>
                <tr><th>Remote principal</th><td>{item.remote_principal_id}</td></tr>
                <tr><th>Private space</th><td>{item.remote_private_space_id}</td></tr>
              </UiKeyValueTable>
              <ConfigurationFacts review={{ configuration: item.configuration }} />
              <Show when={item.state === "active"}>
                <Button variant="danger-quiet" disabled={locked()} onClick={() => { setLeaveTarget(item); setError(undefined); }}>Leave workspace</Button>
              </Show>
            </Accordion.Content>
          </Accordion.Item>
        </Accordion>
        <Show when={item.state === "left"}><UiAsyncButton variant="secondary" disabled={locked()} onClick={() => prepare(item.configuration, item)}>Review rejoin</UiAsyncButton></Show>
      </div>}</For>
      <Show when={leaveTarget()}>{target => <UiAlert severity="warning" title="Leave this workspace?" actions={<>
        <Button variant="secondary" disabled={busy() || leaveUnknown()} onClick={() => setLeaveTarget(undefined)}>Keep workspace</Button>
        <UiAsyncButton variant="primary" disabled={locked()} onClick={leave}>Confirm leave</UiAsyncButton>
      </>}>
        Remove access through this local connection to {target().configuration.service_origin}. Remote data is retained. Personal is unaffected.
      </UiAlert>}</Show>
    </section></Show>
  </section>;
}

function ConfigurationFacts(props: { review: Pick<ManagedContextReview, "configuration"> & Partial<Pick<ManagedContextReview, "configuration_digest">> }) {
  return <UiKeyValueTable label="Workspace trust details">
    <For each={Object.entries(LABELS)}>{([key, label]) => <tr><th>{label}</th><td style={{ "overflow-wrap": "anywhere" }}>{props.review.configuration[key as keyof typeof LABELS] ?? "System certificate authorities"}</td></tr>}</For>
    <Show when={props.review.configuration_digest}><tr><th>Configuration digest</th><td style={{ "overflow-wrap": "anywhere" }}>{props.review.configuration_digest}</td></tr></Show>
  </UiKeyValueTable>;
}
