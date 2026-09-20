import { Show, createSignal, createUniqueId, onCleanup, onMount } from "solid-js";
import {
  DefaultConnectionCredentialMutationError,
  type DefaultConnectionCredentialOperations,
} from "../../../contracts/connections/defaultConnectionCredential";
import type {
  ActivatedPluginConnectionType,
  ActivatedPluginConnectionSecretRequirement,
} from "../../../contracts/plugins/pluginSystem";
import { UiAlert } from "../../ui/UiPrimitives";
import { moduleDeadline } from "./moduleDeadline";

/** Host-owned secret entry. Only activated declaration identities reach the vault API. */
export function ModuleCredentialForm(props: {
  connection: ActivatedPluginConnectionType;
  requirement: ActivatedPluginConnectionSecretRequirement;
  operations: DefaultConnectionCredentialOperations;
  signal: AbortSignal;
}) {
  const inputId = createUniqueId();
  const [configured, setConfigured] = createSignal<boolean>();
  const [busy, setBusy] = createSignal(false);
  const [notice, setNotice] = createSignal<{
    severity: "success" | "warning" | "error";
    title: string;
    message: string;
  }>();
  let input: HTMLInputElement | undefined;
  const clear = () => { if (input) input.value = ""; };
  const coordinate = () => ({
    connectionTypeId: props.connection.connectionTypeId,
    requirementName: props.requirement.name,
  });

  onMount(() => {
    props.signal.addEventListener("abort", clear, { once: true });
    void inspect();
  });
  onCleanup(() => {
    clear();
    props.signal.removeEventListener("abort", clear);
  });

  async function inspect() {
    if (busy() || props.signal.aborted) return;
    clear();
    setBusy(true);
    setNotice(undefined);
    const execution = moduleDeadline(props.signal);
    try {
      const result = await props.operations.inspectDefaultConnectionCredential({
        ...coordinate(), signal: execution.signal,
      });
      if (!props.signal.aborted) setConfigured(result.configured);
    } catch {
      if (!props.signal.aborted) {
        setConfigured(undefined);
        setNotice({ severity: "error", title: "Status unavailable",
          message: "The default connection could not be inspected. Review its configuration in Connections." });
      }
    } finally {
      execution.dispose();
      if (!props.signal.aborted) setBusy(false);
    }
  }

  async function submit(event: SubmitEvent) {
    event.preventDefault();
    if (busy() || props.signal.aborted) return;
    let value = input?.value ?? "";
    clear();
    setNotice(undefined);
    if (!value.trim() || value !== value.trim()) {
      value = "";
      setNotice({ severity: "error", title: "Check the credential",
        message: "Enter a non-empty value without surrounding whitespace." });
      return;
    }
    setBusy(true);
    const execution = moduleDeadline(props.signal);
    try {
      const result = await props.operations.configureDefaultConnectionCredential({
        ...coordinate(), secretValue: value, signal: execution.signal,
      });
      if (props.signal.aborted) return;
      setConfigured(true);
      setNotice(result.managedProfileReconciliation === "required"
        ? { severity: "warning", title: "Credential saved; profile update required",
          message: "Review the default Agent profile in Profiles before using its tools." }
        : { severity: "success", title: result.operation === "rotated" ? "Credential rotated" : "Credential configured",
          message: "Saved through the protected connection boundary." });
    } catch (error) {
      if (props.signal.aborted) return;
      if (error instanceof DefaultConnectionCredentialMutationError && error.outcome === "refused") {
        setNotice({ severity: "error", title: "Credential not saved",
          message: "The update was refused. Review the default connection and its required fields in Connections." });
      } else {
        setConfigured(undefined);
        setNotice({ severity: "warning", title: "Credential outcome is uncertain",
          message: "The value may have changed. Nothing was retried automatically. Refresh status before deciding whether to submit again." });
      }
    } finally {
      value = "";
      execution.dispose();
      if (!props.signal.aborted) setBusy(false);
    }
  }

  return <section class="module-credential" aria-label={`${props.connection.displayName} credentials`}>
    <header class="module-credential__intro">
      <div><h3>{props.connection.displayName}</h3>
        <p>{configured() === undefined ? "Status unavailable" : configured() ? "Credential configured" : "Credential not configured"}</p></div>
      <button class="ui-action" type="button" disabled={busy()} onClick={() => void inspect()}>Refresh status</button>
    </header>
    <Show when={notice()}>{(item) => <UiAlert severity={item().severity} title={item().title}>{item().message}</UiAlert>}</Show>
    <form class="module-credential__form" onSubmit={submit}>
      <label for={inputId}>{props.requirement.displayName}</label>
      <p>The field is cleared before submission. Credentials are stored in the protected vault.</p>
      <input id={inputId} ref={input} type="password" autocomplete="new-password" spellcheck={false} disabled={busy()} />
      <button class="ui-action ui-action--primary" type="submit" disabled={busy()}>
        {busy() ? "Working…" : configured() ? "Replace credential" : "Save credential"}
      </button>
    </form>
  </section>;
}
