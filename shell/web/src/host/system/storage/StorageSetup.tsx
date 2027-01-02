import { Accordion, BraneMark, Button, DialogWindow, Icon } from "@brane-uikit";
import { For, Show, createEffect, createSignal, createUniqueId, on, onCleanup, onMount, createMemo } from "solid-js";
import type { StorageSetupChoice, StorageSetupDestination, StorageSetupErrorCode, StorageSetupIntent, StorageSetupOperations, StorageSetupSnapshot, StorageSetupProfile } from "../../../contracts/onboarding/storageSetup";
import { parseSetupDestination } from "../../../bridge/onboarding/storageSetupClient";
import { UiAlert, UiKeyValueTable, UiLoadingIndicator, UiTooltip } from "../../ui/UiPrimitives";
import { StorageChoices } from "./StorageChoices";
import { StorageFields } from "./StorageFields";
import { StorageHandoff } from "./StorageHandoff";
import { StoragePasswords } from "./StoragePasswords";
import { StorageSetupHelp } from "./StorageSetupHelp";
import "./storage-setup.css";

const ERROR_TEXT: Record<StorageSetupErrorCode, string> = {
  setup_busy: "Another setup operation is still running. Check its status before continuing.",
  setup_conflict: "Setup changed. Check its current status before continuing.",
  setup_recovery_required: "This setup needs recovery. Check its status and reconcile the saved attempt.",
  credential_unavailable: "The OS vault is unavailable. Unlock it, then reconcile this attempt.",
  credential_outcome_unknown: "A password save or cleanup was not confirmed. Reconcile the saved attempt; do not repeat the write.",
  credential_ownership_conflict: "The saved credential does not match this setup attempt. It has not been replaced or removed.",
  target_unavailable: "The database could not be verified. Check its address, TLS trust, accounts and permissions.",
  postgresql_version_unsupported: "Branespace requires PostgreSQL 17. Choose a database on that version and test the connection again.",
  oracle_version_unsupported: "Branespace requires Oracle Database major version 23 (23ai or 26ai). Choose a database on that version and test the connection again.",
  sqlserver_version_unsupported: "Branespace requires SQL Server 2025 (major version 17). Select a database on that version, then test the connection again.",
  sqlserver_snapshot_isolation_required: "Snapshot isolation must be ON for this database. Ask your database administrator to enable ALLOW_SNAPSHOT_ISOLATION and wait for the state to reach ON, then test again.",
  operator_permissions_required: "The migration account is missing required setup permissions. Ask your database administrator to check its schema and database-lock permissions.",
  runtime_permissions_required: "The runtime account is missing required access. Ask your database administrator to check its login and database-lock permissions.",
  runtime_permissions_excessive: "The runtime account has administrator or schema-changing permissions. Use a separate account with only the required everyday access.",
  namespace_not_empty: "The selected schema already contains objects. Choose an empty, dedicated schema for this new Branespace instance.",
  storage_outcome_unknown: "Database initialization was not confirmed. Reconcile this exact setup attempt before continuing.",
  maintenance_required: "This selected database needs an administrator's maintenance operation.",
  setup_capacity: "Too many unresolved setup attempts are retained. Review their credential cleanup before preparing another.",
};
const ADOPTED = ["storage_entered", "published"];

export function StorageSetup(props: { operations?: StorageSetupOperations; onHandoffConfirmed?: () => void }) {
  const formId = `storage-setup-${createUniqueId()}`;
  const [open, setOpen] = createSignal(true);
  const [snapshot, setSnapshot] = createSignal<StorageSetupSnapshot>();
  const [step, setStep] = createSignal(0);
  const [mode, setMode] = createSignal<StorageSetupProfile>("personal-core.v1");
  const [selected, setSelected] = createSignal<StorageSetupChoice>();
  const [destination, setDestination] = createSignal<StorageSetupDestination>({});
  const [runtimePassword, setRuntimePassword] = createSignal("");
  const [operatorPassword, setOperatorPassword] = createSignal("");
  const [busy, setBusy] = createSignal(false);
  const [expired, setExpired] = createSignal(false);
  const [sessionExpiresAt, setSessionExpiresAt] = createSignal(props.operations?.expiresAt);
  const [renewalAllowed, setRenewalAllowed] = createSignal(props.operations?.canRenew() ?? false);
  const [error, setError] = createSignal<string>();
  const [unconfirmed, setUnconfirmed] = createSignal(false);
  const [handoffRequested, setHandoffRequested] = createSignal(false);
  const [requestingOpen, setRequestingOpen] = createSignal(false);
  const [maintenanceDigest, setMaintenanceDigest] = createSignal<string>();
  const [decision, setDecision] = createSignal<{ action: "cleanup" | "abandon"; intent: StorageSetupIntent }>();
  const [testId, setTestId] = createSignal<string>();
  let disposed = false;
  let sequence = 0;
  const disabled = () => !props.operations || expired() || busy() || unconfirmed() || handoffRequested() || snapshot()?.operation.state === "running";
  const intent = () => snapshot()?.intent;
  const planned = () => intent() && !ADOPTED.includes(intent()!.state) && intent()!.state !== "abandoned";
  const credentialCleanup = () => snapshot()?.retained_intents.filter(target =>
    Object.values(target.credentials).some(value => value !== "unentered" && value !== "deleted")) ?? [];
  const canCreate = () => planned() && Object.values(intent()!.credentials).every(value => value === "unentered" || value === "verified");
  const testMatches = () => !!testId() && snapshot()?.operation.connection_test_id === testId();
  const nativeIndex = () => {
    const operation = snapshot()?.operation;
    return operation?.state === "completed" && operation.error_code === null &&
      (!operation.connection_test_id || testMatches()) ? operation.native_index : undefined;
  };
  const testing = () => !!testId() && (busy() || (testMatches() && snapshot()?.operation.state === "running"));
  createEffect(on([selected, destination, step], () => { setTestId(undefined); }));
  const clearPasswords = () => { setRuntimePassword(""); setOperatorPassword(""); };
  function choose(option: StorageSetupChoice) {
    if (!option.available) return;
    setSelected(option); setMode(option.id);
    setDestination(Object.fromEntries(option.fields.map(field => [field.key, field.default])));
    clearPasswords();
  }
  createEffect(() => {
    if (!selected() && mode() === "personal-core.v1") { const initial = snapshot()?.profiles.find(option => option.is_default); if (initial) choose(initial); }
  });
  const selectedCurrent = () => {
    const target = selected();
    return !!target && !!snapshot()?.profiles.some(option => option.id === target.id && option.provider_id === target.provider_id &&
      option.artifact_digest === target.artifact_digest && option.available);
  };
  async function perform(work: () => Promise<StorageSetupSnapshot>, mutation = false) {
    if (!props.operations || expired() || busy()) return;
    const request = ++sequence; const requestExpiry = props.operations.expiresAt;
    setBusy(true); setError(undefined);
    try {
      const value = await work();
      if (!disposed && request === sequence) {
        setSnapshot(value); setUnconfirmed(false);
        const currentExpiry = props.operations?.expiresAt;
        if (currentExpiry && currentExpiry !== sessionExpiresAt() && Date.parse(currentExpiry) > Date.now()) {
          setSessionExpiresAt(currentExpiry); setExpired(false); setRenewalAllowed(props.operations?.canRenew() ?? false);
        }
      }
    } catch {
      if (!disposed && request === sequence) {
        const currentExpiry = props.operations.expiresAt;
        if (currentExpiry !== requestExpiry && Date.parse(currentExpiry) > Date.now() && props.operations.canRenew()) {
          setSessionExpiresAt(currentExpiry); setExpired(false); setRenewalAllowed(true); setUnconfirmed(true);
          setError("Setup access was renewed, but its status could not be read. Check setup status before continuing. No database action has been repeated.");
        } else {
          if (mutation) setUnconfirmed(true);
          setError("The result could not be confirmed. Check setup status before taking another action. No request has been retried.");
        }
      }
    } finally { if (!disposed && request === sequence) setBusy(false); }
  }
  const inspect = () => perform(() => props.operations!.inspect());
  onMount(() => {
    if (!props.operations) return;
    void inspect();
    const timer = window.setTimeout(() => {
      if (handoffRequested()) return;
      clearPasswords(); setExpired(true); setRenewalAllowed(false); props.operations?.dispose();
    }, Math.max(0, Date.parse(props.operations.renewalExpiresAt) - Date.now()));
    onCleanup(() => window.clearTimeout(timer));
  });
  createEffect(() => {
    const expiresAt = sessionExpiresAt();
    if (!props.operations || !expiresAt) return;
    const timer = window.setTimeout(() => {
      if (handoffRequested()) return;
      const currentExpiry = props.operations?.expiresAt;
      // A shared renewal can settle after this view captured its old deadline.
      // Retire only the credential belonging to that deadline, not its replacement.
      if (currentExpiry && currentExpiry !== expiresAt && Date.parse(currentExpiry) > Date.now()) {
        setSessionExpiresAt(currentExpiry); return;
      }
      clearPasswords(); setExpired(true); props.operations?.expire();
      setRenewalAllowed(props.operations?.canRenew() ?? false);
    }, Math.max(0, Date.parse(expiresAt) - Date.now()));
    onCleanup(() => window.clearTimeout(timer));
  });
  async function resumeSetup() {
    if (!props.operations || busy() || !expired() || !renewalAllowed() || !props.operations.canRenew()) return;
    clearPasswords(); setBusy(true); setError(undefined);
    const previousExpiry = props.operations.expiresAt;
    const request = ++sequence;
    try {
      const value = await props.operations.renew();
      if (!disposed && request === sequence) {
        setSnapshot(value); setUnconfirmed(false); setExpired(false);
        setSessionExpiresAt(props.operations.expiresAt); setRenewalAllowed(props.operations.canRenew());
      }
    } catch {
      if (!disposed && request === sequence) {
        const renewed = props.operations.expiresAt !== previousExpiry && Date.parse(props.operations.expiresAt) > Date.now();
        if (renewed && props.operations.canRenew()) {
          setExpired(false); setSessionExpiresAt(props.operations.expiresAt); setUnconfirmed(true);
          setError("Setup access was renewed, but its status could not be read. Check setup status before continuing. No database action has been repeated.");
        } else {
          setError("Setup access could not be renewed. Reopen Branespace to get a new setup link. No database action has been repeated.");
        }
        setRenewalAllowed(props.operations.canRenew());
      }
    } finally { if (!disposed && request === sequence) setBusy(false); }
  }
  createEffect(() => {
    if (snapshot()?.operation.state !== "running" || busy() || expired()) return;
    const timer = window.setTimeout(() => void inspect(), 1_000);
    onCleanup(() => window.clearTimeout(timer));
  });
  onCleanup(() => { disposed = true; ++sequence; clearPasswords(); });
  function prepare() {
    if (disabled()) return;
    const target = selected(); if (!target || !selectedCurrent()) return;
    let coordinates: StorageSetupDestination | null = null;
    try { if (target.destination_kind === "coordinates") coordinates = parseSetupDestination(destination(), target.fields); }
    catch { setError("Check the database fields before preparing setup."); return; }
    void perform(() => props.operations!.prepare(target, coordinates), true);
  }
  function create() {
    const target = intent(); if (!target || !canCreate() || disabled()) return;
    const passwords: Partial<Record<"runtime" | "operator", string>> = {};
    if (target.credentials.runtime === "unentered") passwords.runtime = runtimePassword();
    if (target.credentials.operator === "unentered") passwords.operator = operatorPassword();
    if (Object.values(passwords).some(value => !value)) { setError("Enter the required database passwords."); return; }
    // Values are held only by this one request; never persist or restore them.
    const pending = perform(() => props.operations!.create(target, passwords), true);
    clearPasswords(); void pending;
  }
  function confirmDecision() {
    const selected = decision(); if (!selected || disabled()) return;
    setDecision(undefined); clearPasswords();
    void perform(() => props.operations![selected.action](selected.intent), true);
  }
  async function continueToCore() {
    if (disabled() || snapshot()?.state !== "personal_ready") return;
    const current = intent(); const recovery = snapshot()?.recovery;
    const target = current?.profile === "personal-core.v1" && current.state === "published"
      ? { intent_id: current.intent_id, expected_revision: current.revision }
      : recovery?.profile === "personal-core.v1" ? { expected_binding_digest: recovery.binding_digest } : undefined;
    if (!target) return;
    setRequestingOpen(true); setBusy(true); setError(undefined);
    try {
      await props.operations!.continueToCore(target);
      if (!disposed) {
        setHandoffRequested(true); props.operations!.dispose();
        props.onHandoffConfirmed?.();
      }
    } catch { if (!disposed) { setUnconfirmed(true); setError("The handoff was not confirmed. Branespace may already be opening. Open Branespace from this computer to check; do not repeat database creation."); } }
    finally { if (!disposed) { setRequestingOpen(false); setBusy(false); } }
  }
  const activeStep = createMemo(() => intent() ? 2 : step());
  const stepCount = () => (intent() ? intent()!.destination !== null : selected()?.destination_kind === "coordinates") ? 3 : 2;
  const stepNumber = () => activeStep() === 2 ? stepCount() : activeStep() + 1;
  const stepLabel = () => ["Database", "Connection", "Review & create"][activeStep()];
  const editing = createMemo(() => snapshot()?.state === "blank" || snapshot()?.state === "setup");
  const canEditPrepared = () => intent()?.state === "planned" &&
    Object.values(intent()!.credentials).every(state => state === "unentered") && providerFor(intent()!)?.available;
  let stepTitle: HTMLHeadingElement | undefined;
  let connectionForm: HTMLFormElement | undefined;
  createEffect(() => {
    activeStep(); editing(); open(); expired();
    queueMicrotask(() => {
      if (disposed || !open() || !stepTitle?.isConnected) return;
      const viewport = stepTitle?.closest<HTMLElement>(".br-dialog-window__body");
      if (viewport) viewport.scrollTop = 0;
      stepTitle?.focus({ preventScroll: true });
    });
  });
  function changeMode(value: StorageSetupProfile) {
    setMode(value); setError(undefined);
    const option = snapshot()?.profiles.find(option => option.id === value && option.available);
    if (option) choose(option); else setSelected(undefined);
  }
  function advance() {
    if (disabled() || !selectedCurrent()) return;
    setError(undefined);
    if (step() === 0 && selected()?.destination_kind === "coordinates") setStep(1);
    else prepare();
  }
  function requestTest() {
    if (disabled() || !selectedCurrent() || selected()?.destination_kind !== "coordinates") return;
    try { parseSetupDestination(destination(), selected()!.fields); }
    catch { setError("Check the database connection details."); return; }
    if (!runtimePassword() || !operatorPassword()) { setError("Enter both database passwords."); return; }
    const input = { runtime: runtimePassword(), operator: operatorPassword() };
    const id = crypto.randomUUID(); setTestId(id);
    void perform(() => props.operations!.testConnection(selected()!, destination(), input, id), true);
  }
  function changeDestination(key: string, value: string | number) {
    const next = { ...destination(), [key]: value };
    for (const field of selected()?.fields ?? []) if (field.when && next[field.when.key] !== field.when.value) next[field.key] = field.default;
    setDestination(next); clearPasswords();
  }
  const passwords = (runtimeRequired = true, operatorRequired = true) => <StoragePasswords
    runtime={runtimePassword()} operator={operatorPassword()} onRuntime={value => { setRuntimePassword(value); setTestId(undefined); }}
    onOperator={value => { setOperatorPassword(value); setTestId(undefined); }} disabled={disabled()} runtimeRequired={runtimeRequired} operatorRequired={operatorRequired} />;
  function editPrepared(target: StorageSetupIntent) {
    const provider = providerFor(target);
    if (disabled() || !provider?.available || target.state !== "planned" || Object.values(target.credentials).some(state => state !== "unentered")) return;
    choose(provider); setDestination(target.destination ?? {}); clearPasswords();
    setStep(provider.destination_kind === "coordinates" ? 1 : 0);
    void perform(() => props.operations!.abandon(target), true);
  }
  const providerFor = (target: StorageSetupIntent) => snapshot()?.profiles.find(option => option.id === target.profile && option.provider_id === target.provider_id && option.artifact_digest === target.artifact_digest);
  const fieldLabel = (target: StorageSetupIntent, key: string) => providerFor(target)?.fields.find(field => field.key === key)?.label ?? key.replaceAll("_", " ");
  const reviewFields = (target: StorageSetupIntent) => Object.entries(target.destination ?? {}).filter(([key]) => {
    const field = providerFor(target)?.fields.find(item => item.key === key);
    return !field?.when || target.destination?.[field.when.key] === field.when.value;
  });
  const reviewValue = (target: StorageSetupIntent, key: string, value: string | number) => {
    const field = providerFor(target)?.fields.find(item => item.key === key);
    if (field?.kind === "certificate") return value ? "Imported public CA certificate" : "Default trust";
    if (field?.kind === "choice") return field.choices.find(item => item.value === value)?.label ?? value;
    return value || "Default";
  };
  return <>
    <Show when={!open()}><main class="storage-setup-launcher">
      <BraneMark class="storage-setup__mark" /><h1>Set up Branespace storage</h1>
      <p>Your setup stays here while this link is active. Entered passwords are cleared when you close the wizard. Any operation already started continues.</p>
      <Button variant="primary" onClick={() => setOpen(true)}>Resume storage setup</Button>
    </main></Show>
    <DialogWindow class="storage-setup" open={open()} size="wide" fill title="Branespace storage setup"
      closeLabel="Close storage setup" closeDisabled={busy()} dismissOnOutside={false} initialFocus={() => stepTitle}
      onClose={() => { clearPasswords(); setOpen(false); }}
      headerActions={<Show when={props.operations && !expired()}><UiTooltip label="Check setup status">
        {descriptionId => <Button class="br-icon-button" variant="quiet" aria-label="Check setup status" aria-describedby={descriptionId} disabled={busy() || handoffRequested()} onClick={() => void inspect()}><Icon name="reset" /></Button>}
      </UiTooltip></Show>}
      footer={<div class="storage-setup__footer-stack">
        <Show when={error()}>{message => <UiAlert class="storage-setup__notice" severity="warning" role="alert">{message()}</UiAlert>}</Show>
        <Show when={props.operations && !expired()}>
          <Show when={snapshot()?.state === "blank" && selected() && !selectedCurrent()}><UiAlert class="storage-setup__notice" severity="warning">This adapter changed or became unavailable. Select an available adapter again before reviewing setup.</UiAlert></Show>
          <Show when={snapshot()?.operation.state === "running"}><p class="storage-setup__notice">{testing() ? "Testing the database connection…" : "Setup is running. You can close this wizard; the operation keeps running."}</p></Show>
          <Show when={testMatches() && snapshot()?.operation.state === "completed"}><UiAlert class="storage-setup__notice" severity="success" title="Connection test passed">Connection and account checks passed. Nothing was created or saved. These checks run again when you create storage.</UiAlert></Show>
          <Show when={nativeIndex()}>{fact => <UiAlert class="storage-setup__notice" severity={fact().state === "ready" ? "success" : "warning"}
            title={fact().state === "ready" ? "Indexing memory configuration checked" : fact().state === "configuration_required" ? "Indexing needs memory configuration" : "Indexing memory configuration could not be checked"}>
            <Show when={fact().state === "ready"} fallback={fact().state === "configuration_required"
              ? "Storage can be created and used. Related-item indexing needs Oracle vector memory configuration. Ask your database administrator to configure a Vector Pool or supported automatic-growth SGA target, then retry indexing in Branespace."
              : "Storage can be created and used. Ask your database administrator to check Oracle vector memory configuration and the migration account’s access to it. Related-item indexing may remain unavailable."}>
              Oracle vector memory configuration was available during this check. Indexing checks it again before building an index; this does not reserve capacity.
            </Show>
          </UiAlert>}</Show>
          <Show when={(!snapshot()?.operation.connection_test_id || testMatches()) && snapshot()?.operation.error_code}>{code => <UiAlert class="storage-setup__notice" severity="warning" title={testMatches() ? "Connection test failed" : "Setup needs attention"}>{ERROR_TEXT[code()]}</UiAlert>}</Show>
          <Show when={editing() || canCreate()}><div class="storage-setup__footer">
            <span><Show when={editing()} fallback="Storage recovery">Step {stepNumber()} of {stepCount()}<small>{stepLabel()}</small></Show></span>
            <div>
              <Button variant="secondary" disabled={disabled() || (intent() ? !canEditPrepared() : step() === 0)} onClick={() => {
                const target = intent();
                if (target) editPrepared(target); else { clearPasswords(); setStep(0); setError(undefined); }
              }}>Back</Button>
              <Show when={step() === 1 && !intent()}><Button variant="secondary" type="button" class="ui-async-button"
                aria-busy={testing()} disabled={disabled() || !selectedCurrent()} onClick={() => { if (connectionForm?.reportValidity()) requestTest(); }}>
                Test connection<span class="ui-async-button__spinner" aria-hidden="true" hidden={!testing()} />
              </Button></Show>
              <Show when={!intent() || canCreate()}><Button type="submit" form={intent() ? `${formId}-create` : formId} variant="primary"
                class="ui-async-button" aria-busy={!testing() && (busy() || snapshot()?.operation.state === "running")} disabled={disabled() || (!intent() && !selectedCurrent())}>
                {intent() ? "Create database storage" : step() === 0 && selected()?.destination_kind === "coordinates" ? "Next: Connection" : "Next: Review"}
                <span class="ui-async-button__spinner" aria-hidden="true" hidden={testing() || (!busy() && snapshot()?.operation.state !== "running")} />
              </Button></Show>
            </div>
          </div></Show>
        </Show>
      </div>}>
    <div class="storage-setup__content" aria-busy={busy() && !requestingOpen()}>
    <Show when={props.operations && (!expired() || handoffRequested() || requestingOpen())} fallback={
      <UiAlert severity="warning" title={props.operations && expired() ? "Setup session expired" : "Open a new setup link"}>
        <Show when={props.operations && expired() && renewalAllowed()} fallback={<>
          <p>Close and reopen Branespace on this computer to get a new setup link. If you started Core in a terminal, stop and rerun that same launch command.</p>
          <p>Any operation already started keeps its saved recovery state. Inspect it after reopening; do not repeat database creation.</p>
        </>}>
          <p>Continue in this tab to renew setup access and check the current status. Your connection details stay here; enter passwords again when needed.</p>
          <Button variant="primary" class="ui-async-button" aria-busy={busy()} disabled={busy()} onClick={() => void resumeSetup()}>
            Continue setup<span class="ui-async-button__spinner" aria-hidden="true" hidden={!busy()} />
          </Button>
        </Show>
      </UiAlert>
    }>
      <Show when={snapshot()} fallback={<Show when={busy()} fallback={<p>Storage status is unavailable. Check setup status to continue.</p>}><UiLoadingIndicator label="Checking installed database components. The first check can take a few minutes." /></Show>}>
        {state => <>
          <Show when={state().state === "blank" || state().state === "setup"}>
            <header class="storage-setup__intro">
              <p>Step {stepNumber()} of {stepCount()}</p>
              <h3 tabindex={-1} ref={stepTitle}>{activeStep() === 0 ? "Choose your database" : activeStep() === 1 ? "Connect your database" : "Review your storage setup"}</h3>
              <span>{activeStep() === 0 ? "A home for your conversations, work and memories." : activeStep() === 1
                ? "Enter your connection details and passwords. Test the connection, then review before creating storage."
                : "Confirm the destination and create storage for this Core."}</span>
            </header>
          </Show>
          <Show when={state().state === "blank" && !intent()}>
            <form id={formId} ref={connectionForm} onSubmit={event => { event.preventDefault(); advance(); }}>
              <Show when={step() === 0} fallback={<>
                <div class="storage-setup__selected"><Icon name="layers" /><strong>{selected()?.label}</strong></div>
                <Show when={selected()}>{choice => <StorageSetupHelp choice={choice()} />}</Show>
                <StorageFields fields={selected()?.fields ?? []} destination={destination()} disabled={disabled()}
                  onChange={changeDestination} />
                {passwords()}
                <p>Passwords stay in memory until you create storage. Testing does not save them.</p>
              </>}>
                <StorageChoices profiles={state().profiles} selected={selected()} mode={mode()} disabled={disabled()} onMode={changeMode} onSelect={choose} />
              </Show>
            </form>
          </Show>
          <Show when={intent()}>{target => <section aria-label="Prepared storage setup">
            <Show when={canCreate()}><p>Confirm this destination. Creating storage initializes Core tables in the selected location.</p></Show>
            <Show when={canCreate() && !target().destination && providerFor(target())}>{choice => <StorageSetupHelp choice={choice()} />}</Show>
            <UiKeyValueTable label="Prepared storage destination">
              <tr><th>Storage</th><td>{providerFor(target())?.label ?? target().provider_id}</td></tr>
              <tr><th>Setup state</th><td>{target().state === "planned" ? "Ready to create"
                : target().state === "published" ? "Configuration saved" : target().state.replaceAll("_", " ")}</td></tr>
              <Show when={target().destination}><For each={reviewFields(target())}>{([key, value]) =>
                <tr><th>{fieldLabel(target(), key)}</th><td>{reviewValue(target(), key, value)}</td></tr>
              }</For></Show>
            </UiKeyValueTable>
            <Show when={canCreate()}>
              <form id={`${formId}-create`} onSubmit={event => { event.preventDefault(); create(); }}>
                {passwords(target().credentials.runtime === "unentered", target().credentials.operator === "unentered")}
                <Show when={target().destination}><p>Passwords are saved in this computer’s OS vault. Core records only their references.</p></Show>
                <p>{target().destination ? "Database accounts must already exist." : "Local storage · no account required"}</p>
              </form>
            </Show>
            <Show when={state().state === "managed_storage_ready"}><UiAlert severity="success" title="Managed storage is ready">Configure the service’s TLS listener and trusted identity provider before inviting teammates. This home runs the managed service.</UiAlert></Show>
              <Show when={!["planned", "published", "abandoned"].includes(target().state)}><Button variant="secondary" disabled={disabled()} onClick={() => void perform(() => props.operations!.reconcile(target()), true)}>Reconcile setup</Button></Show>
            <Show when={planned()}><Accordion class="br-accordion" collapsible>
              <Accordion.Item class="br-accordion__item" value="recovery">
                <Accordion.Header class="br-accordion__heading">
                  <Accordion.Trigger class="br-accordion__trigger">Recovery options<Icon name="plus" /></Accordion.Trigger>
                </Accordion.Header>
                <Accordion.Content class="br-accordion__content"><div class="storage-setup__actions">
                  <Show when={planned()}>
                    <Show when={target().destination}><Button variant="secondary" disabled={disabled()} onClick={() => setDecision({ action: "cleanup", intent: target() })}>Clean up unused credentials…</Button></Show>
                    <Button variant="secondary" disabled={disabled()} onClick={() => setDecision({ action: "abandon", intent: target() })}>Abandon this setup…</Button>
                  </Show>
                </div></Accordion.Content>
              </Accordion.Item>
            </Accordion></Show>
          </section>}</Show>
          <Show when={state().state === "personal_ready"}><UiAlert severity="success" title="Personal storage is ready">
            <Show when={handoffRequested()} fallback={<>
              <p role="status">{requestingOpen() ? "Opening your workspace…" : "Your database is ready. Open Branespace to continue."}</p>
              <Button variant="primary" class="ui-async-button" aria-busy={requestingOpen()} disabled={disabled()} onClick={() => void continueToCore()}>
                {requestingOpen() ? "Opening Branespace…" : "Open Branespace"}<span class="ui-async-button__spinner" aria-hidden="true" hidden={!requestingOpen()} />
              </Button>
            </>}><StorageHandoff /></Show>
          </UiAlert></Show>
          <Show when={state().state === "recovery_required" && !intent()}><UiAlert severity="warning" title="Storage recovery required">The existing selection could not be opened. No replacement database has been created.</UiAlert></Show>
          <Show when={state().recovery && state().state !== "personal_ready" && state().state !== "managed_storage_ready"}>
            <p>Apply the installed storage update to this exact saved database. A managed service must be drained before its migration can begin.</p>
            <Button variant="secondary" disabled={disabled()} onClick={() => setMaintenanceDigest(state().recovery!.binding_digest)}>Review storage maintenance…</Button>
          </Show>
          <Show when={credentialCleanup().length}><section aria-label="Retained credential cleanup"><h2>Unresolved earlier setup</h2><p>These abandoned attempts remain tracked until their owned credentials can be safely cleaned up.</p>
            <For each={credentialCleanup()}>{target => <div class="storage-setup__retained"><code>{target.intent_id}</code><Button variant="quiet" disabled={disabled()} onClick={() => setDecision({ action: "cleanup", intent: target })}>Review cleanup…</Button></div>}</For>
          </section></Show>
        </>}
      </Show>
    </Show>
    </div>
    </DialogWindow>
    <Show when={decision()}>{selected => <DialogWindow open size="small" title={selected().action === "cleanup" ? "Clean up unused credentials?" : "Abandon this setup?"}
      onClose={() => setDecision(undefined)} footer={<><Button variant="secondary" onClick={() => setDecision(undefined)}>Cancel</Button><Button disabled={disabled()} onClick={confirmDecision}>Confirm {selected().action === "cleanup" ? "cleanup" : "abandonment"}</Button></>}>
      <p>{selected().action === "cleanup" ? "Only unused credentials owned by this exact setup attempt may be removed. Unconfirmed changes remain tracked." : "This attempt will not be used to initialize storage. Any unresolved credentials remain tracked; a new attempt uses new references."}</p>
    </DialogWindow>}</Show>
    <Show when={maintenanceDigest()}>{selected => <DialogWindow open size="small" title="Apply storage maintenance?" onClose={() => setMaintenanceDigest(undefined)}
      footer={<><Button variant="secondary" onClick={() => setMaintenanceDigest(undefined)}>Cancel</Button><Button disabled={disabled()} onClick={() => {
        const digest = selected(); setMaintenanceDigest(undefined); void perform(() => props.operations!.maintain(digest), true);
      }}>Apply storage update</Button></>}>
      <p>This runs the installed adapter’s verified update for the saved database. It keeps the current destination and requires exclusive maintenance access.</p>
    </DialogWindow>}</Show>
  </>;
}
