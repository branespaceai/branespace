import { Button, DialogWindow, TextField } from "@brane-uikit";
import { For, Show, createEffect, createSignal, onCleanup, untrack } from "solid-js";
import type { ManagedContext } from "../../../contracts/onboarding/managedContexts";
import type { ManagedConversationOperations, ManagedOperationInspection } from "../../../contracts/onboarding/managedConversations";
import type { ManagedAttachmentCommand, ManagedInputDetail, ManagedQueueItem, ManagedQueueOperations, ManagedQueuePage } from "../../../contracts/onboarding/managedQueue";
import { UiAlert } from "../../ui/UiPrimitives";
import { queueCustodyJournal, queueJournal } from "./journal";

const size = (text: string) => new TextEncoder().encode(text).length;
function reasonText(reason: string | null): string {
  switch (reason) {
    case "prepared_refused": return "The prepared attempt was refused. Its identifier cannot be reused.";
    case "acceptance_unknown": return "Acceptance is uncertain. Inspect the retained operation before deciding what to do next.";
    case "turn_failed": return "The previous turn failed. Review its history before resuming.";
    case "turn_cancelled": return "The previous turn was cancelled. Review its history before resuming.";
    case "turn_outcome_unknown": return "The previous turn has an uncertain outcome. Inspect its retained operation.";
    default: return "This input is held for review.";
  }
}
export function ManagedQueuePanel(props: {
  context: ManagedContext; conversationId: string; operations: ManagedQueueOperations; conversations?: ManagedConversationOperations;
  material?: ManagedAttachmentCommand; materialPending?: boolean; onEnqueueStarted?(): void; onEnqueueSettled?(): void;
  draft: string; preset?: { preset_id: string; revision: string }; disabled: boolean;
  onQueued: () => void; onAuthenticationRequired: () => void;
}) {
  const [page, setPage] = createSignal<ManagedQueuePage>();
  const [busy, setBusy] = createSignal(false), [loading, setLoading] = createSignal(false);
  const [error, setError] = createSignal<string>(), [needsReview, setNeedsReview] = createSignal(false);
  const [retained, setRetained] = createSignal<readonly string[]>([]), [trackingFailed, setTrackingFailed] = createSignal(false);
  const [retainedCustody, setRetainedCustody] = createSignal<readonly { input_id: string; operation_id: string }[]>([]);
  const [detail, setDetail] = createSignal<ManagedInputDetail>(), [editText, setEditText] = createSignal("");
  const [editing, setEditing] = createSignal(false);
  const [confirmedRemoved, setConfirmedRemoved] = createSignal<ReadonlySet<string>>(new Set());
  const [dismissing, setDismissing] = createSignal<{ input_id: string; operation_id: string }>();
  const [removing, setRemoving] = createSignal<ManagedQueueItem>();
  const [inspections, setInspections] = createSignal<ReadonlyMap<string, ManagedOperationInspection>>(new Map());
  let generation = 0, sequence = 0, disposed = false;
  let journal: ReturnType<typeof queueJournal> | undefined;
  let custodyJournal: ReturnType<typeof queueCustodyJournal> | undefined;
  let request: AbortController | undefined;
  const owner = () => ({ generation, context: props.context.context_id, conversation: props.conversationId, operations: props.operations });
  const current = (value: ReturnType<typeof owner>) => !disposed && generation === value.generation && props.operations === value.operations;
  function readJournal() { try { setRetained(journal?.read() ?? []); setRetainedCustody(custodyJournal?.read() ?? []); setTrackingFailed(!journal || !custodyJournal); } catch { setTrackingFailed(true); } }
  function failure(reason: unknown) {
    if (reason && typeof reason === "object" && "code" in reason && reason.code === "authentication_required") {
      setPage(undefined); setDetail(undefined); setEditText(""); setEditing(false); props.onAuthenticationRequired();
    } else setError("Queue state is unavailable. Refresh to inspect current state; no operation has been retried.");
  }
  async function refresh(manual = false) {
    if (busy() || loading()) return;
    const token = owner(), serial = ++sequence; request?.abort(); request = new AbortController(); setLoading(true);
    try {
      const result = await token.operations.query(token.context, token.conversation, { signal: request.signal });
      if (!current(token) || serial !== sequence) return;
      setPage(result); if (manual) { setNeedsReview(false); setError(undefined); }
    } catch (reason) { if (current(token) && serial === sequence) failure(reason); }
    finally { if (current(token) && serial === sequence) setLoading(false); }
  }
  createEffect(() => {
    props.context.context_id; props.context.local_principal_id; props.conversationId; props.operations;
    untrack(() => {
      generation++; sequence++; request?.abort(); setPage(undefined); setDetail(undefined); setEditText(""); setEditing(false); setRemoving(undefined);
      setInspections(new Map()); setConfirmedRemoved(new Set<string>()); setDismissing(undefined); setBusy(false); setLoading(false); setError(undefined); setNeedsReview(false);
      try { journal = queueJournal(props.context.local_principal_id, props.context.context_id, props.conversationId); custodyJournal = queueCustodyJournal(props.context.local_principal_id, props.context.context_id, props.conversationId); } catch { journal = undefined; custodyJournal = undefined; }
      readJournal(); void refresh();
    });
  });
  const timer = setInterval(() => { if (!needsReview()) void refresh(); }, 2000);
  const storageChanged = (event: StorageEvent) => { if ((journal?.matchesKey(event.key) || custodyJournal?.matchesKey(event.key))) readJournal(); };
  window.addEventListener("storage", storageChanged);
  onCleanup(() => { disposed = true; generation++; sequence++; request?.abort(); clearInterval(timer); window.removeEventListener("storage", storageChanged); });
  const editable = (item: ManagedQueueItem) => item.state === "pending" && item.local_custody === null;
  const removable = (item: ManagedQueueItem) => item.state === "pending" || item.state === "held";
  const armed = () => !!page()?.runtime.armed && page()!.runtime.control_revision === page()!.control.revision && !page()!.control.paused;
  const locked = () => busy() || loading() || needsReview() || !page();
  async function change(action: (token: ReturnType<typeof owner>) => Promise<unknown>) {
    if (locked()) return;
    const token = owner(); setBusy(true); setError(undefined); setDetail(undefined); setEditText(""); setEditing(false);
    try { await action(token); }
    catch (reason) { if (current(token)) { setNeedsReview(true); setError(reason && typeof reason === "object" && "code" in reason && reason.code === "conflict" ? "The queue changed before this action. Refresh current state before making another choice." : "The queue change was not confirmed. Refresh current state before another deliberate action. It has not been retried.");
      if (reason && typeof reason === "object" && "code" in reason && reason.code === "authentication_required") failure(reason); } }
    finally { if (current(token)) { setBusy(false); if (!needsReview()) await refresh(); } }
  }
  async function enqueue() {
    const preset = props.preset, text = props.draft, material = props.material;
    if (locked() || props.disabled || props.materialPending || !preset || !text.trim() || size(text) > 16384 || retained().length || trackingFailed()) return;
    const token = owner(), id = crypto.randomUUID(), ownedJournal = journal;
    try { if (!ownedJournal) throw new Error(); ownedJournal.retain(id); readJournal(); }
    catch { setTrackingFailed(true); setError("Queue tracking could not be saved. No request was sent."); return; }
    props.onEnqueueStarted?.();
    try { await change(async () => {
      await token.operations.enqueue(token.context, token.conversation, { input_id: id, preset_id: preset.preset_id, preset_revision: preset.revision, text_blocks: [text], ...material });
      ownedJournal.forget(id);
      if (current(token)) { readJournal(); if (props.draft === text && props.material === material) props.onQueued(); }
    }); } finally { if (current(token)) props.onEnqueueSettled?.(); }
  }
  async function inspect(id: string, forEdit = false) {
    const token = owner(); if (busy()) return;
    setBusy(true); setError(undefined);
    try {
      const value = await token.operations.inspect(token.context, token.conversation, id);
      if (!current(token)) return;
      setDetail(value); if (value.input.state === "removed") setConfirmedRemoved(prior => new Set(prior).add(id)); setEditing(forEdit); setEditText(forEdit ? value.command.text_blocks.join("\n\n") : "");
      if (retained().includes(id)) { journal?.forget(id); readJournal(); }
    } catch (reason) { if (current(token)) { setError("This input could not be inspected. An absent record does not prove the request had no effect; its identifier remains retained.");
      if (reason && typeof reason === "object" && "code" in reason && reason.code === "authentication_required") failure(reason); } }
    finally { if (current(token)) setBusy(false); }
  }
  async function inspectOperation(item: { input_id: string; operation_id: string }) {
    const token = owner(), operations = props.conversations; if (!operations) return;
    try { const value = await operations.inspectOperation(token.context, item.operation_id); if (current(token)) setInspections(prior => new Map(prior).set(item.input_id, value)); }
    catch { if (current(token)) setError("Retained operation status is unavailable. No work was retried."); }
  }
  async function remove(item: ManagedQueueItem) {
    try { if (!custodyJournal) throw new Error(); custodyJournal.retain(item.input_id, item.operation_id); readJournal(); }
    catch { setTrackingFailed(true); setError("Operation tracking could not be saved. No removal request was sent."); return; }
    setRemoving(undefined);
    await change(async token => {
      await token.operations.remove(token.context, token.conversation, item.input_id, item.revision);
      if (current(token)) setConfirmedRemoved(prior => new Set(prior).add(item.input_id));
    });
  }
  function stopTracking(item: { input_id: string; operation_id: string }) {
    if (!confirmedRemoved().has(item.input_id)) return;
    try { custodyJournal?.forget(item.input_id, item.operation_id); setDismissing(undefined); readJournal(); } catch { setTrackingFailed(true); }
  }
  return <section class="managed-workspace__queue" aria-label="Queued messages">
    <div class="managed-workspace__bar"><h3>Queued messages</h3><div class="managed-workspace__actions">
      <Button variant="quiet" disabled={busy() || loading()} onClick={() => void refresh(true)}>Refresh queue</Button>
      <Button variant="secondary" disabled={locked() || props.disabled || props.materialPending || !props.preset || !props.draft.trim() || size(props.draft) > 16384 || retained().length > 0 || trackingFailed()} onClick={() => void enqueue()}>Queue message</Button>
    </div></div>
    <p>Queue the message above for this enrolled Core. Sign-in alone never starts queued work; choose Resume after reviewing the queue.</p>
    <Show when={size(props.draft) > 16384}><p>Queued messages must fit within 16 KiB of text.</p></Show>
    <Show when={error()}>{message => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
    <Show when={trackingFailed()}><UiAlert severity="warning">Queue identifier tracking is unavailable in this browser.</UiAlert></Show>
    <Show when={page()} fallback={<p role="status">Queue state is unavailable.</p>}>{value => <>
      <p role="status">{armed() ? "Queue resumed on this Core." : "New starts are paused on this Core. Review, then choose Resume."}
        {value().runtime.promotion_in_flight || value().active_turn_id ? " An accepted or starting turn may still finish." : ""}</p>
      <div class="managed-workspace__actions">
        <Button disabled={locked() || props.disabled || armed() || value().inputs.some(item => item.state === "held" || item.state === "dispatching")} onClick={() => void change(token => token.operations.control(token.context, token.conversation, { expected_revision: value().control.revision, paused: false }))}>Resume queue</Button>
        <Button variant="secondary" disabled={locked()} onClick={() => void change(token => token.operations.control(token.context, token.conversation, { expected_revision: value().control.revision, paused: true }))}>Pause queue</Button>
      </div>
      <Show when={!value().inputs.length}><p>No pending inputs.</p></Show>
      <For each={value().inputs}>{item => <article class="managed-workspace__queue-item">
        <p>Position {item.position} · {item.state}</p>
        <Show when={item.state === "held"}><UiAlert severity="warning">{reasonText(item.reason)}</UiAlert></Show>
        <Show when={item.local_custody}><p>This input already has a prepared attempt. Inspect its operation; editing or reordering cannot reuse it.</p></Show>
        <div class="managed-workspace__actions">
          <Button variant="quiet" disabled={busy()} onClick={() => void inspect(item.input_id)}>Inspect input</Button>
          <Button variant="quiet" disabled={locked() || !editable(item)} onClick={() => void inspect(item.input_id, true)}>Edit input</Button>
          <Button variant="quiet" disabled={locked() || !editable(item)} onClick={() => void change(token => token.operations.reorder(token.context, token.conversation, item.input_id, { expected_revision: item.revision, direction: "earlier" }))}>Move earlier</Button>
          <Button variant="quiet" disabled={locked() || !editable(item)} onClick={() => void change(token => token.operations.reorder(token.context, token.conversation, item.input_id, { expected_revision: item.revision, direction: "later" }))}>Move later</Button>
          <Button variant="quiet" disabled={locked() || !removable(item)} onClick={() => setRemoving(item)}>Remove input…</Button>
          <Button variant="quiet" disabled={!props.conversations} onClick={() => void inspectOperation(item)}>Inspect retained operation</Button>
        </div>
        <Show when={inspections().get(item.input_id)}>{inspection => <p>{inspection().custody ? `Recorded operation: ${inspection().custody!.custody_state}. Uncertain phases: ${inspection().custody!.unknown_phases.join(", ") || "none recorded"}.` : "No local operation record was found. This does not prove no effect occurred."}</p>}</Show>
      </article>}</For>
    </>}</Show>
    <Show when={retained().length}><div><h4>Unconfirmed queue requests</h4><p>These identifiers are retained without message text. Inspection never resends them.</p>
      <For each={retained()}>{id => <p><code>{id}</code> <Button variant="quiet" disabled={busy()} onClick={() => void inspect(id)}>Inspect unconfirmed input</Button></p>}</For>
    </div></Show>
    <Show when={retainedCustody().length}><div><h4>Retained queue operations</h4><p>Removing queued intent preserves these operation identifiers. An absent local record is not proof of no effect.</p>
      <For each={retainedCustody()}>{item => <div><code>{item.operation_id}</code> <Button variant="quiet" disabled={busy()} onClick={() => void inspect(item.input_id)}>Inspect removed intent</Button> <Button variant="quiet" disabled={!props.conversations} onClick={() => void inspectOperation(item)}>Inspect removed input operation</Button>
        <Show when={inspections().get(item.input_id)}>{inspection => <p>{inspection().custody ? `Recorded disposition: ${inspection().custody!.custody_state}.` : "No local operation record was found. This does not prove no effect occurred."}

        </p>}</Show>
        <Show when={confirmedRemoved().has(item.input_id)}><Button variant="quiet" onClick={() => setDismissing(item)}>Stop tracking queue operation…</Button></Show>
      </div>}</For>
    </div></Show>
    <Show when={detail()}>{value => <div class="managed-workspace__queue-detail"><h4>Input · {value().input.state}</h4>
      <For each={value().command.text_blocks}>{text => <p class="managed-workspace__text">{text}</p>}</For>
      <Show when={value().command.attachments?.length}>
        <ul aria-label="Queued attachments"><For each={value().command.attachments}>{file => <li>{file.display_name} · {file.media_type} · {file.size_bytes.toLocaleString()} bytes</li>}</For></ul>
        <Show when={editing()}><p>Editing the message keeps these selected file versions.</p></Show>
      </Show>
      <Show when={editing()}><TextField value={editText()} onChange={setEditText}><TextField.Label class="br-label">Queued message</TextField.Label><TextField.TextArea class="br-input" rows={3} /></TextField>
        <Button disabled={locked() || !editText().trim() || size(editText()) > 16384 || !page()?.inputs.some(item => item.input_id === value().input.input_id && editable(item) && item.revision === value().input.revision)}
          onClick={() => { const text = editText(), target = value().input; void change(token => token.operations.edit(token.context, token.conversation, target.input_id, { expected_revision: target.revision, text_blocks: [text] })); }}>Save queued message</Button>
      </Show><Button variant="quiet" onClick={() => { setDetail(undefined); setEditText(""); setEditing(false); }}>Close input</Button>
    </div>}</Show>
    <Show when={dismissing()}>{item => <DialogWindow open title="Stop browser tracking?" role="alertdialog" size="small" onClose={() => setDismissing(undefined)}>
      <p>This removes only this browser’s reminder for an input confirmed removed from the queue. Durable operation history and any uncertain effects remain unchanged. Save this identifier if you need to inspect it later:</p><code>{item().operation_id}</code>
      <div class="br-dialog__actions"><Button variant="secondary" autofocus onClick={() => setDismissing(undefined)}>Keep tracking</Button><Button onClick={() => stopTracking(item())}>Stop browser tracking</Button></div>
    </DialogWindow>}</Show>
    <Show when={removing()}>{item => <DialogWindow open title="Remove queued intent?" role="alertdialog" size="small" onClose={() => setRemoving(undefined)}>
      <p>This removes only the remaining queued intent. Any accepted effect may continue, and its operation record is preserved. Removing an uncertain input does not prove it stopped.</p>
      <div class="br-dialog__actions"><Button variant="secondary" autofocus onClick={() => setRemoving(undefined)}>Cancel</Button><Button disabled={locked()} onClick={() => { void remove(item()); }}>Remove queued intent</Button></div>
    </DialogWindow>}</Show>
  </section>;
}
