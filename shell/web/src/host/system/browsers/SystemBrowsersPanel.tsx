import { Button, Checkbox, DialogWindow, Icon } from "@brane-uikit";
import { For, Show, createEffect, createMemo, createSignal, onCleanup, untrack } from "solid-js";
import {
  BrowserBindingClientError,
  type BrowserBindingInventoryItem,
  type BrowserBindingOperations,
  type BrowserPairingTarget,
} from "../../../bridge/governance/authority/browserBindingClient";
import { UiAlert, UiAsyncButton } from "../../ui/UiPrimitives";
import {
  BrowserBindingFacts, BrowserBindingStatus, BrowserIconAction, PairingTargetSelect,
  PAIRING_TARGETS, formatTimestamp, shortIdentity,
} from "./BrowserBindingPresentation";

interface SystemBrowsersPanelProps {
  operations: Partial<BrowserBindingOperations> | undefined;
}

export function SystemBrowsersPanel(props: SystemBrowsersPanelProps) {
  const [bindings, setBindings] = createSignal<readonly BrowserBindingInventoryItem[]>();
  const [currentBindingId, setCurrentBindingId] = createSignal<string>();
  const [loading, setLoading] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [actionError, setActionError] = createSignal<string>();
  const [status, setStatus] = createSignal<string>();
  const [showRevoked, setShowRevoked] = createSignal(false);
  const [pairing, setPairing] = createSignal(false);
  const [target, setTarget] = createSignal<BrowserPairingTarget>("default");
  const [detailsId, setDetailsId] = createSignal<string>();
  const [confirmBinding, setConfirmBinding] = createSignal<BrowserBindingInventoryItem>();
  let generation = 0;
  let readSequence = 0;
  const details = createMemo(() => bindings()?.find(item => item.bindingId === detailsId()));
  const visible = createMemo(() => bindings()?.filter(item => showRevoked() || item.lifecycleState === "active") ?? []);
  const canManage = () => currentBindingId() !== undefined && bindings() !== undefined;
  const locked = () => !canManage() || loading() || busy();

  createEffect(() => {
    const operations = usableOperations(props.operations);
    generation += 1;
    readSequence += 1;
    setCurrentBindingId(undefined);
    setBindings(undefined);
    setLoading(false);
    setBusy(false);
    setPairing(false);
    setDetailsId(undefined);
    setConfirmBinding(undefined);
    setError(undefined);
    setActionError(undefined);
    setStatus(undefined);
    if (operations) untrack(() => void refresh(operations));
  });
  onCleanup(() => { generation += 1; readSequence += 1; });

  async function refresh(operations = usableOperations(props.operations)) {
    if (!operations) return;
    const requestSequence = ++readSequence;
    setLoading(true);
    setError(undefined);
    try {
      const bindingId = await operations.currentBrowserBindingId();
      if (requestSequence !== readSequence) return;
      if (bindingId === undefined) {
        setCurrentBindingId(undefined);
        setBindings(undefined);
        return;
      }
      const next = await operations.listBrowserBindings();
      if (requestSequence === readSequence) {
        setCurrentBindingId(bindingId);
        setBindings(next);
      }
    } catch (caught) {
      if (requestSequence === readSequence) {
        setBindings(undefined);
        setError(bindingErrorMessage(caught));
      }
    } finally {
      if (requestSequence === readSequence) setLoading(false);
    }
  }

  async function copyPairingLink() {
    const operations = usableOperations(props.operations);
    if (!operations || locked()) return;
    const clipboard = navigator.clipboard;
    if (!clipboard || typeof clipboard.writeText !== "function") {
      setActionError("Clipboard access is unavailable. Allow clipboard access in this browser, or use the branespace shell pair command in your terminal.");
      return;
    }
    const owner = generation;
    const selectedTarget = target();
    let linkCreated = false;
    setBusy(true);
    setActionError(undefined);
    setStatus(undefined);
    try {
      const result = await operations.pairBrowserProfile(selectedTarget);
      // Never copy a late credential after this panel has lost its authority or owner.
      if (owner !== generation) return;
      linkCreated = true;
      await clipboard.writeText(result.trustedLaunchUrl);
      if (owner !== generation) return;
      const label = PAIRING_TARGETS.find(item => item.value === selectedTarget)!.label;
      setStatus(`A one-time pairing link was copied for ${label}. Paste it into that browser profile before ${formatTimestamp(result.expiresAt)}. Refresh this list after pairing.`);
      setPairing(false);
    } catch (caught) {
      if (owner === generation) setActionError(linkCreated
        ? "The pairing link was created, but could not be copied. Check your browser's clipboard permissions before requesting a new link."
        : bindingErrorMessage(caught));
    } finally {
      if (owner === generation) setBusy(false);
    }
  }

  async function revoke() {
    const operations = usableOperations(props.operations);
    const binding = confirmBinding();
    if (!operations || !binding || locked()) return;
    const owner = generation;
    const sourceBindingId = currentBindingId();
    setBusy(true);
    setActionError(undefined);
    setStatus(undefined);
    try {
      const result = await operations.revokeBrowserBinding(binding.bindingId, "user_requested");
      if (owner !== generation) return;
      setConfirmBinding(undefined);
      setStatus(`Access for browser profile ${shortIdentity(result.bindingId)} was revoked.`);
      if (binding.bindingId === sourceBindingId) {
        setCurrentBindingId(undefined);
        setBindings(undefined);
        setDetailsId(undefined);
      } else await refresh(operations);
    } catch (caught) {
      if (owner === generation) setActionError(bindingErrorMessage(caught));
    } finally {
      if (owner === generation) setBusy(false);
    }
  }

  return <div class="browser-bindings-manager">
    <div class="system-agenda__toolbar">
      <div class="system-agenda__toolbar-primary">
        <Button variant="primary" type="button" disabled={locked()} onClick={() => {
          setTarget("default"); setActionError(undefined); setPairing(true);
        }}><Icon name="plus" />Pair browser</Button>
      </div>
      <div class="system-agenda__toolbar-actions">
        <Checkbox class="br-checkbox" checked={showRevoked()} onChange={setShowRevoked} disabled={!canManage()}>
          <Checkbox.Input />
          <Checkbox.Control class="br-checkbox__control"><Checkbox.Indicator><Icon name="check" /></Checkbox.Indicator></Checkbox.Control>
          <Checkbox.Label>Show revoked</Checkbox.Label>
        </Checkbox>
        <BrowserIconAction label="About paired browsers" icon="info"
          tooltip="Each paired browser profile can open this Branespace workspace using its own local key. Pairing survives restarts. Revoking a profile removes its access without deleting your saved work." />
        <BrowserIconAction label="Refresh paired browsers" icon="reset" tooltip="Reload paired browsers and their access status"
          busy={loading()} disabled={loading() || busy() || !usableOperations(props.operations)} onClick={() => void refresh()} />
      </div>
    </div>

    <Show when={error()}>{message => <UiAlert severity="error" title="Could not load paired browsers">{message()} Refresh the list to check its current state.</UiAlert>}</Show>
    <Show when={status()}>{message => <UiAlert severity="success" role="status" onDismiss={() => setStatus(undefined)}>{message()}</UiAlert>}</Show>
    <Show when={!loading() && !error() && !canManage()}>
      <UiAlert severity="warning" title="Browser access unavailable">
        This page has no active browser binding. Reconnect from the shell, or open a pairing link from an already paired browser. You can also use the branespace shell pair command in your terminal.
      </UiAlert>
    </Show>

    <Show when={bindings() !== undefined}>
      <Show when={visible().length > 0} fallback={<p class="system-empty">
        {showRevoked() ? "No paired browsers." : "No active paired browsers. Enable Show revoked to see previous pairings."}
      </p>}>
        <div class="system-inventory__scroll" tabIndex={0}>
          <table class="system-inventory__table browser-binding-inventory__table" aria-label="Paired browsers" aria-busy={loading()}>
            <thead><tr>
              <th scope="col">Browser profile</th><th scope="col">Status</th>
              <th scope="col">Paired</th><th scope="col">Last used</th>
              <th scope="col" class="browser-binding-inventory__actions-heading">Actions</th>
            </tr></thead>
            <tbody><For each={visible()}>{binding => <tr data-current={binding.bindingId === currentBindingId() ? "" : undefined}>
              <td>
                <span class="browser-binding-inventory__name">{binding.bindingId === currentBindingId() ? "This browser" : "Browser profile"}</span>
                <span class="browser-binding-inventory__identity">{shortIdentity(binding.bindingId)}</span>
              </td>
              <td><BrowserBindingStatus state={binding.lifecycleState} /></td>
              <td>{formatTimestamp(binding.registeredAt)}</td><td>{formatTimestamp(binding.lastUsedAt)}</td>
              <td><div class="browser-binding-inventory__row-actions">
                <BrowserIconAction label="Browser details" icon="info" onClick={() => setDetailsId(binding.bindingId)} />
                <Show when={binding.lifecycleState === "active"}>
                  <BrowserIconAction label="Revoke browser access" icon="lock" danger disabled={locked()} onClick={() => {
                    setActionError(undefined); setConfirmBinding(binding);
                  }} />
                </Show>
              </div></td>
            </tr>}</For></tbody>
          </table>
        </div>
      </Show>
      <p class="browser-bindings-manager__count">Paired browsers: <strong>{visible().length}</strong></p>
    </Show>

    <Show when={pairing()}>
      <DialogWindow title="Pair browser" size="small" closeLabel="Close browser pairing" dismissOnOutside={false}
        closeDisabled={busy()} onClose={() => setPairing(false)} bodyClass="browser-binding-dialog__body"
        footer={<div class="browser-binding-dialog__actions">
          <Button variant="secondary" disabled={busy()} onClick={() => setPairing(false)}>Cancel</Button>
          <UiAsyncButton variant="primary" disabled={locked()} onClick={copyPairingLink}>Copy one-time pairing link</UiAsyncButton>
        </div>}>
        <PairingTargetSelect value={target()} onChange={setTarget} disabled={busy()} />
        <p class="browser-binding-dialog__hint">Copy the link, then paste it into the selected browser profile on this computer.</p>
        <UiAlert severity="info" title="Keep the pairing link private">
          This one-time link grants access to your Branespace workspace. It expires shortly; use it only in the browser profile you want to pair.
        </UiAlert>
        <Show when={actionError()}>{message => <UiAlert severity="error" title="Could not copy pairing link">{message()}</UiAlert>}</Show>
      </DialogWindow>
    </Show>

    <Show when={details()}>{binding => <DialogWindow title="Browser details" size="medium" closeLabel="Close browser details" onClose={() => setDetailsId(undefined)}>
      <BrowserBindingFacts binding={binding()} current={binding().bindingId === currentBindingId()} />
    </DialogWindow>}</Show>

    <Show when={confirmBinding()}>{binding => <DialogWindow title="Revoke browser access?" role="alertdialog" size="small"
      closeLabel="Cancel browser revocation" dismissOnOutside={false} closeDisabled={busy()}
      onClose={() => setConfirmBinding(undefined)} bodyClass="browser-binding-dialog__body"
      footer={<div class="browser-binding-dialog__actions">
        <Button variant="secondary" disabled={busy()} onClick={() => setConfirmBinding(undefined)}>Cancel</Button>
        <UiAsyncButton variant="quiet" class="browser-binding-action--danger" disabled={locked()} onClick={revoke}>Revoke access</UiAsyncButton>
      </div>}>
      <p>Browser profile <span class="browser-binding-details__identifier">{shortIdentity(binding().bindingId)}</span> will need to be paired again to regain access. Your saved conversations and settings will remain.</p>
      <Show when={binding().bindingId === currentBindingId()}>
        <UiAlert severity="warning" title="This is your current browser">
          You will be disconnected in this browser. To reconnect, use a new pairing link from another paired browser or the branespace shell pair command in your terminal.
        </UiAlert>
      </Show>
      <Show when={actionError()}>{message => <UiAlert severity="error" title="Could not confirm revocation">{message()} Close this dialog and refresh the list to check whether access was revoked.</UiAlert>}</Show>
    </DialogWindow>}</Show>
  </div>;
}

function bindingErrorMessage(error: unknown): string {
  if (error instanceof BrowserBindingClientError) {
    switch (error.code) {
      case "binding_revoked":
      case "not_found":
        return "This browser pairing is no longer active. Pair the profile again.";
      case "authority_required":
        return "Reconnect this browser to Branespace before managing paired browsers.";
      case "transport_failure":
      case "coordinator_unavailable":
        return "Branespace could not confirm the request. Check that it is running on this computer.";
      case "quota_exceeded":
        return "Branespace is temporarily limiting browser-pairing requests. Wait before trying again.";
      default:
        return "Branespace rejected the request. Refresh the list and check this browser's connection.";
    }
  }
  return "The browser request could not be confirmed. Check your connection to Branespace.";
}

function usableOperations(operations: Partial<BrowserBindingOperations> | undefined): BrowserBindingOperations | undefined {
  if (!operations || typeof operations.currentBrowserBindingId !== "function"
    || typeof operations.pairBrowserProfile !== "function" || typeof operations.listBrowserBindings !== "function"
    || typeof operations.revokeBrowserBinding !== "function") return undefined;
  return operations as BrowserBindingOperations;
}
