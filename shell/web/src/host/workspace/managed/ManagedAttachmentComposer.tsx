import { Button } from "@brane-uikit";
import { For, Show, createEffect, createSignal, onCleanup, untrack } from "solid-js";
import type { ManagedContext } from "../../../contracts/onboarding/managedContexts";
import type { ManagedConversationOperations, ManagedConversationPreset } from "../../../contracts/onboarding/managedConversations";
import type { ManagedAttachmentCommand, ManagedInputAttachment, ManagedInputRecipient, ManagedQueueOperations } from "../../../contracts/onboarding/managedQueue";
import { UiAlert } from "../../ui/UiPrimitives";
import { artifactJournal } from "./artifactJournal";

const EGRESS = {
  none: "No external model transmission is declared.",
  external_provider: "These files will be sent to an external model provider.",
  delegated: "This provider delegates model processing; its configured downstream recipients may receive these files.",
  local_process: "Model processing runs in a local process on your enrolled Core.",
  local_network: "These files will be sent to a model on your local network.",
  user_owned_remote: "These files will be sent to your configured remote model runtime.",
};

/** Only newly selected uploads carry their actual display metadata into a turn. */
export function ManagedAttachmentComposer(props: {
  context: ManagedContext; conversationId: string; preset?: ManagedConversationPreset;
  operations: ManagedConversationOperations; queue: ManagedQueueOperations; disabled: boolean;
  resetVersion: number; consentVersion: number;
  onChange(value: ManagedAttachmentCommand | undefined): void; onAuthenticationRequired(): void;
}) {
  const [selected, setSelected] = createSignal<readonly ManagedInputAttachment[]>([]);
  const [recipient, setRecipient] = createSignal<ManagedInputRecipient>();
  const [confirmed, setConfirmed] = createSignal(false);
  const [uploading, setUploading] = createSignal(false), [checking, setChecking] = createSignal(false);
  const [failedSelection, setFailedSelection] = createSignal(false), [error, setError] = createSignal<string>();
  let generation = 0, readSequence = 0, disposed = false;
  let picker: HTMLInputElement | undefined;
  const capture = () => ({ generation, context: props.context, conversation: props.conversationId, operations: props.operations, queue: props.queue });
  const current = (owner: ReturnType<typeof capture>) => !disposed && generation === owner.generation &&
    props.context === owner.context && props.conversationId === owner.conversation && props.operations === owner.operations && props.queue === owner.queue;
  function failure(reason: unknown, message: string) {
    setError(message);
    if (reason && typeof reason === "object" && "code" in reason && reason.code === "authentication_required") props.onAuthenticationRequired();
  }
  createEffect(() => {
    props.context; props.conversationId; props.operations; props.resetVersion;
    untrack(() => { generation++; setSelected([]); setConfirmed(false); setUploading(false); setFailedSelection(false); setError(undefined); if (picker) picker.value = ""; });
  });
  createEffect(() => { props.consentVersion; setConfirmed(false); });
  createEffect(() => {
    props.context; props.conversationId; props.queue; props.preset?.preset_id; props.preset?.revision; props.resetVersion;
    untrack(() => void inspectRecipient());
  });
  createEffect(() => {
    const files = selected(), target = recipient();
    if (uploading() || failedSelection()) props.onChange(undefined);
    else if (!files.length) props.onChange(Object.freeze({}));
    else if (!checking() && target && confirmed()) props.onChange(Object.freeze({
      attachments: files, attachment_egress_confirmed: true, attachment_recipient_digest: target.recipient_digest,
    }));
    else props.onChange(undefined);
  });
  onCleanup(() => { disposed = true; generation++; readSequence++; });

  async function inspectRecipient() {
    const owner = capture(), preset = props.preset, sequence = ++readSequence;
    setRecipient(undefined); setConfirmed(false); setChecking(!!preset);
    if (!preset) return;
    try {
      const result = await owner.queue.recipient(owner.context.context_id, owner.conversation,
        { preset_id: preset.preset_id, preset_revision: preset.revision });
      if (current(owner) && sequence === readSequence) setRecipient(result);
    } catch (reason) {
      if (current(owner) && sequence === readSequence) failure(reason, "The attachment recipient is unavailable. Refresh the recipient before confirming file disclosure.");
    } finally { if (current(owner) && sequence === readSequence) setChecking(false); }
  }
  async function upload(file: File) {
    const owner = capture();
    if (props.disabled || uploading() || failedSelection() || !props.preset || !recipient()) return;
    setConfirmed(false); setError(undefined);
    if (selected().length >= 8 || selected().reduce((sum, item) => sum + item.size_bytes, file.size) > 16 * 1024 * 1024) {
      setFailedSelection(true); setError("Select at most eight files totalling 16 MiB. This file was not uploaded."); return;
    }
    const operation = crypto.randomUUID();
    let journal: ReturnType<typeof artifactJournal>;
    try { journal = artifactJournal(owner.context); journal.retain(operation); }
    catch { setFailedSelection(true); setError("File transfer tracking could not be saved. This file was not uploaded."); return; }
    setUploading(true);
    try {
      const result = await owner.operations.importArtifact(owner.context.context_id, operation, file);
      if (!current(owner)) return;
      journal.confirm(operation, result.artifact);
      const item: ManagedInputAttachment = Object.freeze({ position: selected().length + 1,
        artifact_id: result.artifact.artifact_id, artifact_version_id: result.artifact.version_id,
        content_object_id: result.artifact.content_object_id, display_name: file.name,
        media_type: file.type || "application/octet-stream", size_bytes: result.artifact.content_size_bytes });
      setSelected(prior => Object.freeze([...prior, item]));
    } catch (reason) {
      if (current(owner)) { setFailedSelection(true); failure(reason, "File selection was not confirmed. Inspect its retained import in File transfers before uploading it again."); }
    } finally { if (current(owner)) setUploading(false); }
  }
  function remove(index: number) {
    setConfirmed(false);
    setSelected(prior => Object.freeze(prior.filter((_item, position) => position !== index).map((item, position) => Object.freeze({ ...item, position: position + 1 }))));
  }
  return <fieldset class="managed-workspace__attachments" disabled={props.disabled || uploading()}>
    <legend>Files for this message</legend>
    <p>Selected files are uploaded to your private workspace. Sending or queueing requires confirmation of the model recipient below.</p>
    <input ref={picker} type="file" hidden aria-label="Choose message attachment" onChange={event => {
      const file = event.currentTarget.files?.[0]; event.currentTarget.value = ""; if (file) void upload(file);
    }} />
    <div class="managed-workspace__actions">
      <Button type="button" variant="secondary" disabled={!recipient() || checking() || failedSelection() || selected().length >= 8} onClick={() => picker?.click()}>{uploading() ? "Uploading…" : "Attach file"}</Button>
      <Button type="button" variant="quiet" disabled={!props.preset || checking()} onClick={() => void inspectRecipient()}>Refresh recipient</Button>
    </div>
    <Show when={checking()}><p role="status">Checking the selected model recipient…</p></Show>
    <Show when={recipient()}>{value => <div aria-label="Attachment recipient">
      <p>Profile: {props.preset?.display_name}</p>
      <p>Model: {value().model_authority_scope.model.model_id}</p>
      <p>Provider: {value().model_authority_scope.provider.provider_id} ({value().model_authority_scope.provider.provider_plugin_id})</p>
      <p>{EGRESS[value().model_authority_scope.data_egress.class]}</p>
    </div>}</Show>
    <ul aria-label="Selected message files"><For each={selected()}>{(item, index) => <li>
      {item.display_name} · {item.size_bytes} bytes · {item.media_type}
      <Button type="button" variant="quiet" aria-label={`Remove ${item.display_name}`} onClick={() => remove(index())}>Remove</Button>
    </li>}</For></ul>
    <Show when={selected().length}><label class="br-label"><input type="checkbox" aria-label="Confirm file disclosure" checked={confirmed()} disabled={!recipient() || checking() || failedSelection()} onChange={event => setConfirmed(event.currentTarget.checked)} />
      I confirm sending these exact files to the displayed model for this message.
    </label></Show>
    <Show when={error()}>{message => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
    <Show when={failedSelection()}><Button type="button" variant="quiet" onClick={() => { setFailedSelection(false); setError(undefined); }}>Discard failed file selection</Button></Show>
  </fieldset>;
}
