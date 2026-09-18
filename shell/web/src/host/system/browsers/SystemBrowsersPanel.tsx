import {
  For,
  Show,
  createEffect,
  createSignal,
  onCleanup,
} from "solid-js";

import {
  BrowserBindingClientError,
  type BrowserBindingInventoryItem,
  type BrowserBindingOperations,
  type BrowserPairingTarget,
} from "../../../bridge/authority/browserBindingClient";
import { UiLoadingIndicator } from "../../ui/UiPrimitives";

const PAIRING_TARGETS: readonly {
  readonly id: BrowserPairingTarget;
  readonly label: string;
}[] = [
  { id: "default", label: "Another browser profile" },
  { id: "safari", label: "Safari" },
  { id: "chrome", label: "Chrome" },
  { id: "firefox", label: "Firefox" },
  { id: "edge", label: "Edge" },
];

interface SystemBrowsersPanelProps {
  operations: Partial<BrowserBindingOperations> | undefined;
}

export function SystemBrowsersPanel(props: SystemBrowsersPanelProps) {
  const [bindings, setBindings] =
    createSignal<readonly BrowserBindingInventoryItem[]>();
  const [loading, setLoading] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [target, setTarget] = createSignal<BrowserPairingTarget>("default");
  const [confirmBindingId, setConfirmBindingId] = createSignal<string>();
  const [error, setError] = createSignal<string>();
  const [status, setStatus] = createSignal<string>();
  const [currentBindingId, setCurrentBindingId] = createSignal<string>();
  let sequence = 0;

  createEffect(() => {
    const operations = usableOperations(props.operations);
    if (operations === undefined) {
      sequence += 1;
      setCurrentBindingId(undefined);
      setBindings(undefined);
      setLoading(false);
      setBusy(false);
      setConfirmBindingId(undefined);
      return;
    }
    setCurrentBindingId(undefined);
    void refresh(operations);
  });

  onCleanup(() => {
    sequence += 1;
  });

  async function refresh(
    operations = usableOperations(props.operations),
  ) {
    if (operations === undefined) return;
    const requestSequence = sequence + 1;
    sequence = requestSequence;
    setLoading(true);
    setError(undefined);
    try {
      const bindingId = await operations.currentBrowserBindingId();
      if (bindingId === undefined) {
        if (requestSequence === sequence) {
          setCurrentBindingId(undefined);
          setBindings(undefined);
        }
        return;
      }
      const next = await operations.listBrowserBindings();
      if (requestSequence === sequence) {
        setCurrentBindingId(bindingId);
        setBindings(next);
      }
    } catch (caught) {
      if (requestSequence === sequence) {
        setBindings(undefined);
        setError(bindingErrorMessage(caught));
      }
    } finally {
      if (requestSequence === sequence) setLoading(false);
    }
  }

  async function copyPairingLink() {
    const operations = usableOperations(props.operations);
    const clipboard = navigator.clipboard;
    if (
      operations === undefined || busy()
      || currentBindingId() === undefined
    ) {
      return;
    }
    if (clipboard === undefined || typeof clipboard.writeText !== "function") {
      setError(
        "Secure clipboard access is unavailable. Use the native branespace shell pair command instead.",
      );
      return;
    }
    setBusy(true);
    setError(undefined);
    setStatus(undefined);
    const selectedTarget = target();
    try {
      const result = await operations.pairBrowserProfile(selectedTarget);
      await clipboard.writeText(result.trustedLaunchUrl);
      setStatus(
        `A one-time pairing link was copied for ${pairingTargetLabel(selectedTarget)}. Paste it directly into that browser profile before it expires.`,
      );
    } catch (caught) {
      setError(bindingErrorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  async function revoke(bindingId: string) {
    const operations = usableOperations(props.operations);
    if (
      operations === undefined || busy()
      || currentBindingId() === undefined
    ) {
      return;
    }
    if (confirmBindingId() !== bindingId) {
      setConfirmBindingId(bindingId);
      setError(undefined);
      setStatus(undefined);
      return;
    }
    setBusy(true);
    setConfirmBindingId(undefined);
    setError(undefined);
    setStatus(undefined);
    try {
      const sourceBindingId = currentBindingId();
      const result = await operations.revokeBrowserBinding(
        bindingId,
        "user_requested",
      );
      setStatus(`Browser binding ${shortIdentity(result.bindingId)} was revoked.`);
      if (bindingId !== sourceBindingId) {
        await refresh(operations);
      }
    } catch (caught) {
      setError(bindingErrorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div class="browser-bindings-manager">
      <div class="system-section-heading">
        <div>
          <h3>Paired browsers</h3>
          <p>
            Each browser profile owns an independent, non-exportable local key.
            All paired profiles access the same Core-owned Branespace data.
          </p>
        </div>
        <button
          class="system-action system-action--quiet"
          type="button"
          disabled={loading() || busy()}
          onClick={() => void refresh()}
        >
          Refresh
        </button>
      </div>

      <Show
        when={currentBindingId() !== undefined}
        fallback={
          <Show
            when={!loading()}
            fallback={
              <UiLoadingIndicator
                class="system-empty"
                label="Checking this browser binding with Core…"
                variant="linear"
              />
            }
          >
            <p class="system-note system-note--attention">
              This page has no active browser binding. Pair it through an explicit
              trusted launch before managing browsers.
            </p>
          </Show>
        }
      >
        <div class="browser-bindings-manager__pairing">
          <label>
            Pairing target
            <select
              class="system-agenda__select"
              aria-label="Pairing target"
              value={target()}
              disabled={busy()}
              onChange={(event) =>
                setTarget(event.currentTarget.value as BrowserPairingTarget)
              }
            >
              <For each={PAIRING_TARGETS}>
                {(item) => <option value={item.id}>{item.label}</option>}
              </For>
            </select>
          </label>
          <button
            class="system-action"
            type="button"
            disabled={busy()}
            onClick={() => void copyPairingLink()}
          >
            {busy() ? "Working…" : "Copy one-time pairing link"}
          </button>
          <p>
            The copied link is a short-lived credential. Paste it only into the
            selected local browser profile. This settings page never displays or
            retains it after copying.
          </p>
        </div>

        <Show when={loading()}>
          <UiLoadingIndicator
            class="system-empty"
            label="Loading paired browsers from Core…"
            variant="linear"
          />
        </Show>
        <Show when={error()}>
          {(message) => (
            <p class="system-error" role="alert">
              {message()}
            </p>
          )}
        </Show>
        <Show when={status()}>
          {(message) => (
            <p class="system-success" role="status">
              {message()}
            </p>
          )}
        </Show>

        <Show when={!loading() && bindings() !== undefined}>
          <Show
            when={(bindings()?.length ?? 0) > 0}
            fallback={<p class="system-empty">No browser bindings are registered.</p>}
          >
            <div class="system-inventory__scroll" tabIndex={0}>
              <table class="system-inventory__table browser-binding-inventory__table">
                <thead>
                  <tr>
                    <th scope="col">Binding</th>
                    <th scope="col">State</th>
                    <th scope="col">Registered</th>
                    <th scope="col">Last used</th>
                    <th class="browser-binding-inventory__actions-heading" scope="col">
                      Actions
                    </th>
                  </tr>
                </thead>
                <tbody>
                  <For each={bindings()}>
                    {(binding) => (
                      <tr>
                        <td>
                          <span class="browser-binding-inventory__identity">
                            {binding.bindingId}
                          </span>
                          <Show when={binding.bindingId === currentBindingId()}>
                            <span class="browser-binding-inventory__current">
                              Current profile
                            </span>
                          </Show>
                        </td>
                        <td>
                          <span
                            class="browser-binding-inventory__state"
                            data-status={binding.lifecycleState}
                          >
                            {binding.lifecycleState}
                          </span>
                        </td>
                        <td>{formatTimestamp(binding.registeredAt)}</td>
                        <td>{formatTimestamp(binding.lastUsedAt)}</td>
                        <td>
                          <div class="browser-binding-inventory__row-actions">
                            <Show when={binding.lifecycleState === "active"}>
                              <button
                                class="system-action system-action--quiet system-action--danger"
                                type="button"
                                disabled={busy()}
                                onClick={() => void revoke(binding.bindingId)}
                              >
                                {confirmBindingId() === binding.bindingId
                                  ? "Confirm revoke"
                                  : "Revoke"}
                              </button>
                            </Show>
                          </div>
                        </td>
                      </tr>
                    )}
                  </For>
                </tbody>
              </table>
            </div>
          </Show>
        </Show>
      </Show>
    </div>
  );
}

function pairingTargetLabel(target: BrowserPairingTarget): string {
  return (
    PAIRING_TARGETS.find((item) => item.id === target)?.label ??
    "the selected browser"
  );
}

function shortIdentity(value: string): string {
  return `${value.slice(0, 8)}…${value.slice(-4)}`;
}

function formatTimestamp(value: string | undefined): string {
  if (value === undefined) return "Never";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? "Unavailable" : parsed.toLocaleString();
}

function bindingErrorMessage(error: unknown): string {
  if (error instanceof BrowserBindingClientError) {
    switch (error.code) {
      case "binding_revoked":
      case "not_found":
        return "This browser binding is no longer active. Pair the profile again.";
      case "transport_failure":
      case "coordinator_unavailable":
        return "Browser-binding authority is temporarily unavailable.";
      case "quota_exceeded":
        return "The browser-binding safety limit was reached. Wait before trying again.";
      default:
        return "Core rejected the browser-binding operation.";
    }
  }
  return "The browser-binding operation could not be completed.";
}

function usableOperations(
  operations: Partial<BrowserBindingOperations> | undefined,
): BrowserBindingOperations | undefined {
  if (
    operations === undefined ||
    typeof operations.currentBrowserBindingId !== "function" ||
    typeof operations.pairBrowserProfile !== "function" ||
    typeof operations.listBrowserBindings !== "function" ||
    typeof operations.revokeBrowserBinding !== "function"
  ) {
    return undefined;
  }
  return operations as BrowserBindingOperations;
}
