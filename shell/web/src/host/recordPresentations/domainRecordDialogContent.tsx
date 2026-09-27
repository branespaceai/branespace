import { Button } from "@brane-uikit";
import { For, Show, createSignal } from "solid-js";
import { render } from "solid-js/web";
import type { DomainRecord, DomainRecordPresentation, DomainRecordType } from "../../contracts/records/domainRecords";
import { UiAlert, UiKeyValueTable, UiLoadingIndicator, type UiAlertSeverity } from "../ui/UiPrimitives";

export interface RecordDialogStatus {
  set(message: string, severity?: UiAlertSeverity): void;
}

export function renderRecordRead(
  owner: HTMLElement,
  descriptor: DomainRecordPresentation,
  record: DomainRecord,
  actions: { edit?: { label: string; run(): void }; remove?: { label: string; run(): void } },
): () => void {
  return render(() => <>
    <UiKeyValueTable label={descriptor.title} class="domain-record-details">
      <For each={descriptor.fields}>{field => <tr>
        <th scope="row">{field.label}</th><td>{displayValue(record.document?.[field.name])}</td>
      </tr>}</For>
    </UiKeyValueTable>
    <p class="domain-record-dialog__metadata">Revision {record.revision} · Updated {formatTime(record.changedAt)}</p>
    <footer class="domain-record-dialog__actions">
      <Show when={actions.remove}>{action => <Button type="button" variant="danger-quiet" onClick={() => action().run()}>{action().label}</Button>}</Show>
      <Show when={actions.edit}>{action => <Button type="button" variant="primary" data-record-initial-focus onClick={() => action().run()}>{action().label}</Button>}</Show>
    </footer>
  </>, owner);
}

/** The command owner retains mutation state; this adapter owns only its presentation. */
export function renderRecordFormActions(owner: HTMLElement, label: string, cancel: () => void) {
  const [message, setMessage] = createSignal("");
  const [severity, setSeverity] = createSignal<UiAlertSeverity>("warning");
  let submit!: HTMLButtonElement;
  const dispose = render(() => <>
    <Show when={message()}><UiAlert severity={severity()} role="status" class="domain-record-dialog__status">{message()}</UiAlert></Show>
    <footer class="domain-record-dialog__actions">
      <Button type="button" variant="secondary" onClick={cancel}>Cancel</Button>
      <Button ref={submit} type="submit" variant="primary" class="ui-async-button domain-record-action">
        {label}<span class="ui-async-button__spinner" aria-hidden="true" hidden />
      </Button>
    </footer>
  </>, owner);
  const status: RecordDialogStatus = { set(value, tone = "warning") { setSeverity(tone); setMessage(value); } };
  return { submit, status, dispose };
}

export function renderRecordDelete(owner: HTMLElement, options: {
  recordType: DomainRecordType;
  descriptor: DomainRecordPresentation;
  record: DomainRecord;
  cancel(): void;
  confirm(status: RecordDialogStatus, button: HTMLButtonElement): void;
}) {
  const [message, setMessage] = createSignal("");
  const [severity, setSeverity] = createSignal<UiAlertSeverity>("warning");
  const status: RecordDialogStatus = { set(value, tone = "warning") { setSeverity(tone); setMessage(value); } };
  let confirm!: HTMLButtonElement;
  return render(() => <>
    <UiAlert severity="warning" role="alert">
      {options.descriptor.confirmation ?? options.descriptor.description}
    </UiAlert>
    <UiKeyValueTable label="Record to remove" class="domain-record-details">
      <tr><th scope="row">Record type</th><td>{options.recordType.recordTypeId}</td></tr>
      <tr><th scope="row">Record</th><td>{options.record.label}</td></tr>
      <tr><th scope="row">Identity</th><td>{options.record.recordId}</td></tr>
      <tr><th scope="row">Current revision</th><td>{options.record.revision}</td></tr>
    </UiKeyValueTable>
    <p class="domain-record-dialog__metadata">This is a logical removal from active results. It does not claim physical erasure.</p>
    <Show when={message()}><UiAlert severity={severity()} role="status" class="domain-record-dialog__status">{message()}</UiAlert></Show>
    <footer class="domain-record-dialog__actions">
      <Button type="button" variant="secondary" onClick={options.cancel}>Cancel</Button>
      <Button ref={confirm} type="button" variant="danger" class="ui-async-button domain-record-action"
        onClick={() => options.confirm(status, confirm)}>
        {options.descriptor.actionLabel ?? options.descriptor.title}
        <span class="ui-async-button__spinner" aria-hidden="true" hidden />
      </Button>
    </footer>
  </>, owner);
}

export function renderRecordLoading(owner: HTMLElement, label: string): () => void {
  return render(() => <UiLoadingIndicator label={label} />, owner);
}

export function renderRecordFailure(owner: HTMLElement, message: string, close: () => void): () => void {
  return render(() => <>
    <UiAlert severity="error">{message}</UiAlert>
    <footer class="domain-record-dialog__actions"><Button type="button" variant="secondary" onClick={close}>Close</Button></footer>
  </>, owner);
}

export function setRecordActionBusy(button: HTMLButtonElement, busy: boolean): void {
  button.setAttribute("aria-busy", String(busy));
  const spinner = button.querySelector<HTMLElement>(".ui-async-button__spinner");
  if (spinner) spinner.hidden = !busy;
}

function displayValue(value: unknown): string {
  if (typeof value === "string") return value.length === 0 ? "—" : value;
  if (typeof value === "number" && Number.isSafeInteger(value)) return String(value);
  if (Array.isArray(value) && value.every(item => typeof item === "string")) return value.length === 0 ? "—" : value.join(", ");
  return "—";
}

function formatTime(value: string): string {
  const date = new Date(value);
  return Number.isFinite(date.valueOf()) ? date.toLocaleString() : value;
}
