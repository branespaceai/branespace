import { Badge, TextField } from "@brane-uikit";
import { Show, createSignal, createUniqueId, onCleanup, onMount } from "solid-js";
import {
  DefaultConnectionCredentialMutationError,
  type DefaultConnectionCredentialOperations,
} from "../../../contracts/connections/defaultConnectionCredential";
import type {
  ActivatedPluginConnectionType,
  ActivatedPluginConnectionSecretRequirement,
} from "../../../contracts/plugins/pluginSystem";
import { UiAlert, UiKeyValueTable } from "../../ui/UiPrimitives";
import { moduleDeadline } from "./moduleDeadline";
import { ModuleFormActions, type ModuleActionTargets } from "./ModuleFormActions";

/** Host-owned secret entry. Only activated declaration identities reach the vault API. */
export function ModuleCredentialForm(props: ModuleActionTargets & {
  connection: ActivatedPluginConnectionType;
  requirement: ActivatedPluginConnectionSecretRequirement;
  operations: DefaultConnectionCredentialOperations;
  signal: AbortSignal;
}) {
  const inputId = createUniqueId();
  const formId = `module-credential-${inputId}`;
  const [configured, setConfigured] = createSignal<boolean>();
  const [busy, setBusy] = createSignal(false);
  const [saving, setSaving] = createSignal(false);
  const [fieldError, setFieldError] = createSignal<string>();
  const [notice, setNotice] = createSignal<{
    severity: "success" | "warning" | "error";
    title: string;
    message: string;
  }>();
  let input: HTMLInputElement | undefined;
  const clear = () => {
    // Reset Kobalte's field state as well as the native input value.
    if (input) { input.form?.reset(); input.value = ""; }
  };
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
    setFieldError(undefined);
    if (!value.trim() || value !== value.trim()) {
      value = "";
      setFieldError("Enter a non-empty value without surrounding whitespace.");
      return;
    }
    setBusy(true);
    setSaving(true);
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
      setSaving(false);
      if (!props.signal.aborted) setBusy(false);
    }
  }

  return <section class="module-credential" aria-label={`${props.connection.displayName} credentials`}>
    <UiKeyValueTable label="Credential details" compact>
      <tr><th scope="row">Connection</th><td>{props.connection.displayName}</td></tr>
      <tr><th scope="row">Status</th><td><Badge class="br-badge"
        data-tone={configured() ? "success" : "warning"}>
        {busy() && !saving() ? "Checking…" : configured() === undefined ? "Status unavailable" : configured() ? "Configured" : "Not configured"}
      </Badge></td></tr>
    </UiKeyValueTable>
    <Show when={notice()}>{(item) => <UiAlert severity={item().severity} title={item().title}>{item().message}</UiAlert>}</Show>
    <form id={formId} class="module-settings__form" onSubmit={submit} noValidate>
      <TextField class="br-field" required disabled={busy()} validationState={fieldError() ? "invalid" : "valid"}>
        <TextField.Label class="br-label">{props.requirement.displayName} *</TextField.Label>
        <TextField.Input class="br-input" id={inputId} ref={input} type="password" autocomplete="new-password"
          spellcheck={false} onInput={() => setFieldError(undefined)} />
        <TextField.Description class="schema-field__description">This value is cleared after submission.</TextField.Description>
        <TextField.ErrorMessage class="br-error">{fieldError()}</TextField.ErrorMessage>
      </TextField>
      <ModuleFormActions header={props.header} footer={props.footer} active={props.active}
        formId={formId} busy={busy()} saving={saving()} refreshLabel="Refresh status" onRefresh={() => void inspect()}
        saveLabel={configured() ? "Replace credential" : "Save credential"} />
    </form>
  </section>;
}
