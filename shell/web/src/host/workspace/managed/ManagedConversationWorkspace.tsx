import { Button, DialogWindow, DropdownMenu, Icon, Tabs, TextField } from "@brane-uikit";
import { For, Show, batch, createEffect, createSignal, onCleanup, untrack } from "solid-js";
import { Portal } from "solid-js/web";
import type { ManagedContext } from "../../../contracts/onboarding/managedContexts";
import type { ManagedConversation, ManagedConversationHistory, ManagedConversationOperations, ManagedConversationPresetPage, ManagedOperationInspection, ManagedMetadataInspection } from "../../../contracts/onboarding/managedConversations";
import { UiAlert, UiKeyValueTable } from "../../ui/UiPrimitives";
import type { ManagedAttachmentCommand, ManagedQueueOperations } from "../../../contracts/onboarding/managedQueue";
import { ManagedQueuePanel } from "../managed_queue/ManagedQueuePanel";
import { createManagedHumanSession } from "./humanSession";
import { ManagedAttachmentComposer } from "./ManagedAttachmentComposer";
import { ManagedArtifacts } from "./ManagedArtifacts";
import { managedOperationJournal, type ManagedAction, type ManagedOperationRecord } from "./operationJournal";
import "./managedWorkspace.css";

export function ManagedConversationWorkspace(props: {
  context: ManagedContext; operations?: ManagedConversationOperations; queue?: ManagedQueueOperations; tabMount?: HTMLElement;
}) {
  const [conversations, setConversations] = createSignal<readonly ManagedConversation[]>();
  const [selected, setSelected] = createSignal<ManagedConversation>();
  const [history, setHistory] = createSignal<ManagedConversationHistory>();
  const [presets, setPresets] = createSignal<ManagedConversationPresetPage>();
  const [presetId, setPresetId] = createSignal("");
  const [draft, setDraft] = createSignal("");
  const [material, setMaterial] = createSignal<ManagedAttachmentCommand | undefined>({});
  const [materialReset, setMaterialReset] = createSignal(0), [consentReset, setConsentReset] = createSignal(0);
  const [queueBusy, setQueueBusy] = createSignal(false);
  const [archived, setArchived] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [loading, setLoading] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [notice, setNotice] = createSignal<string>();
  const [dialog, setDialog] = createSignal<"rename" | "archive" | "delete">();
  const [title, setTitle] = createSignal("");
  const [records, setRecords] = createSignal<readonly ManagedOperationRecord[]>([]);
  const [trackingUnavailable, setTrackingUnavailable] = createSignal(false);
  const [inspections, setInspections] = createSignal<ReadonlyMap<string, ManagedOperationInspection>>(new Map());
  const [metadataInspections, setMetadataInspections] = createSignal<ReadonlyMap<string, { record: ManagedOperationRecord; result: ManagedMetadataInspection }>>(new Map());
  let generation = 0;
  let selection = 0;
  let disposed = false;
  let journal: ReturnType<typeof managedOperationJournal> | undefined;
  const session = createManagedHumanSession({ context: () => props.context, operations: () => props.operations, onClear: clearPrivate });
  const operational = () => props.context.state === "active" && session.state() === "signed_in" && !!props.operations;
  const blocked = (conversationId: string | null) => trackingUnavailable() || records().some(record =>
    record.conversation_id === conversationId);
  const capture = () => ({ generation, operations: props.operations, contextId: props.context.context_id });
  const current = (owner: ReturnType<typeof capture>) => !disposed && owner.generation === generation && owner.operations === props.operations && owner.contextId === props.context.context_id;
  function clearPrivate() {
    generation += 1; selection += 1; setConversations(undefined); setSelected(undefined); setHistory(undefined);
    setPresets(undefined); setPresetId(""); setDraft(""); setMaterial({}); setQueueBusy(false); setDialog(undefined); setTitle(""); setBusy(false); setLoading(false);
    setMetadataInspections(new Map());
  }
  function readJournal() {
    try { setRecords(journal?.read() ?? []); setTrackingUnavailable(!journal); }
    catch { setTrackingUnavailable(true); }
  }
  createEffect(() => {
    const context = props.context;
    try { journal = managedOperationJournal(context.local_principal_id, context.context_id); }
    catch { journal = undefined; }
    untrack(readJournal);
  });
  createEffect(() => {
    if (session.state() === "signed_in") untrack(() => void refresh());
  });
  const storageChanged = (event: StorageEvent) => { if (journal?.matchesKey(event.key)) readJournal(); };
  window.addEventListener("storage", storageChanged);
  onCleanup(() => { disposed = true; generation += 1; selection += 1; window.removeEventListener("storage", storageChanged); });

  function readFailure(reason: unknown) {
    clearPrivate();
    if (reason && typeof reason === "object" && "code" in reason && reason.code === "authentication_required") {
      session.invalidate(); setError("Sign in again to open this managed workspace.");
    } else setError("This managed workspace is unavailable. Check your connection and workspace access, then refresh.");
  }
  async function refresh() {
    const owner = capture(); if (!operational() || !owner.operations) return;
    const request = ++selection; setLoading(true); setError(undefined);
    try {
      const [rows, page] = await Promise.all([
        owner.operations.list(owner.contextId, { limit: 100, include_archived: true }),
        owner.operations.presets(owner.contextId, { limit: 50 }),
      ]);
      if (!current(owner) || request !== selection) return;
      setConversations(rows); setPresets(page);
      if (!page.presets.some(preset => preset.preset_id === presetId())) setPresetId("");
      const prior = selected();
      if (prior) {
        const row = rows.find(value => value.conversation_id === prior.conversation_id);
        if (row) { setSelected(row); await open(row); }
        else { setSelected(undefined); setHistory(undefined); setDraft(""); }
      }
    } catch (reason) { if (current(owner) && request === selection) readFailure(reason); }
    finally { if (current(owner) && request === selection) setLoading(false); }
  }
  async function open(row: ManagedConversation, before_sequence?: number) {
    const owner = capture(); if (!operational() || !owner.operations) return;
    if (selected()?.conversation_id !== row.conversation_id) setQueueBusy(false);
    const request = ++selection; setSelected(row); setHistory(undefined); setDraft(""); setLoading(true); setError(undefined);
    try {
      const [actual, page] = await Promise.all([owner.operations.get(owner.contextId, row.conversation_id),
        owner.operations.history(owner.contextId, row.conversation_id, { before_sequence })]);
      if (!current(owner) || request !== selection) return;
      setSelected(actual); setHistory(page);
    } catch (reason) { if (current(owner) && request === selection) readFailure(reason); }
    finally { if (current(owner) && request === selection) setLoading(false); }
  }
  async function nextPresets() {
    const owner = capture(); const cursor = presets()?.next_after_preset_id;
    if (!operational() || !owner.operations || !cursor || loading()) return;
    setLoading(true); setPresetId("");
    try {
      const page = await owner.operations.presets(owner.contextId, { limit: 50, after_preset_id: cursor });
      if (current(owner)) setPresets(page);
    } catch (reason) { if (current(owner)) readFailure(reason); }
    finally { if (current(owner)) setLoading(false); }
  }
  async function mutate(action: ManagedAction) {
    const owner = capture(); const row = selected(); const conversationId = action === "create" ? null : row?.conversation_id;
    if (!operational() || !owner.operations || busy() || conversationId === undefined || blocked(conversationId)) return;
    const preset = presets()?.presets.find(value => value.preset_id === presetId());
    const text = draft(), submittedMaterial = material(); const rename = title().trim();
    if (action === "send" && (queueBusy() || !submittedMaterial || !preset || !text.trim() || new TextEncoder().encode(text).length > 32768 || row?.archived)) return;
    if (action === "rename" && (!rename || new TextEncoder().encode(rename).length > 160)) return;
    const record: ManagedOperationRecord = { operation_id: crypto.randomUUID(), context_id: owner.contextId, conversation_id: conversationId, action };
    try { if (!journal) throw new Error(); journal.retain(record); readJournal(); }
    catch { setTrackingUnavailable(true); setError("Operation tracking could not be saved. No request was sent."); return; }
    const ownedJournal = journal;
    setBusy(true); setError(undefined); setNotice(undefined); setDialog(undefined);
    if (action === "send") setDraft("");
    try {
      const operations = owner.operations;
      if (action === "create") {
        const result = await operations.create(owner.contextId, record.operation_id);
        if (current(owner)) { setArchived(false); setSelected(result.conversation); }
      } else if (action === "send") {
        const result = await operations.send(owner.contextId, conversationId!, { operation_id: record.operation_id,
          preset_id: preset!.preset_id, preset_revision: preset!.revision, text_blocks: [text], ...submittedMaterial });
        if (result.turn.state === "outcome_unknown" || result.custody_state === "unresolved") {
          if (current(owner)) setError("This operation remains unresolved. Inspect its retained identifier below; it has not been retried.");
          return;
        }
      } else if (action === "rename") {
        await operations.rename(owner.contextId, conversationId!, { operation_id: record.operation_id, title: rename });
      } else if (action === "delete") {
        const result = await operations.delete(owner.contextId, conversationId!, record.operation_id);
        if (current(owner)) { setSelected(undefined); setHistory(undefined);
          setNotice(result.content_cleanup_pending ? "Conversation deleted. Stored content cleanup is still pending." : "Conversation deleted."); }
      } else await operations[action](owner.contextId, conversationId!, record.operation_id);
      ownedJournal.forget(record.operation_id);
      if (action === "send" && current(owner)) setMaterialReset(value => value + 1);
      if (current(owner)) { readJournal(); await refresh(); }
    } catch (reason) {
      if (action === "send" && current(owner) && reason && typeof reason === "object" &&
        "code" in reason && reason.code === "authentication_required_before_send") {
        // This fresh UUID belongs only to this first dispatch and mounted owner.
        // The response is not evidence about a restored or earlier attempt.
        try { ownedJournal.forgetExact(record); }
        catch { setTrackingUnavailable(true); }
        readJournal(); session.invalidate();
        setError("Sign in again before sending. This request was not sent.");
        return;
      }
      if (reason && typeof reason === "object" && "code" in reason && reason.code === "invalid_request") {
        // The typed client rejects malformed input before its one dispatch.
        try { ownedJournal.forget(record.operation_id); } catch { /* Retain conservatively if browser bookkeeping fails. */ }
        if (current(owner)) { readJournal(); if (action === "send") setDraft(text); setError("The request is invalid. Review its text and selections before sending."); }
        return;
      }
      if (!current(owner)) return;
      readJournal();
      setError("The operation was not confirmed. Its identifier is retained below. Do not repeat it; inspect the current state.");
      if (reason && typeof reason === "object" && "code" in reason && reason.code === "authentication_required") session.invalidate();
    } finally { if (current(owner)) { setBusy(false); if (action === "send") setConsentReset(value => value + 1); } }
  }
  async function inspect(record: ManagedOperationRecord) {
    const owner = capture(); if (!owner.operations) return;
    try {
      const result = await owner.operations.inspectOperation(owner.contextId, record.operation_id);
      if (current(owner)) setInspections(prior => new Map(prior).set(record.operation_id, result));
    } catch { if (current(owner)) setError("Operation status is unavailable. The retained identifier has not been discarded."); }
  }
  function closeTracking(record: ManagedOperationRecord) {
    const custody = inspections().get(record.operation_id)?.custody;
    if (custody?.custody_state !== "settled" && custody?.custody_state !== "disposed") return;
    try { journal?.forget(record.operation_id); readJournal(); }
    catch { setTrackingUnavailable(true); }
  }
  function sameRecord(first: ManagedOperationRecord, second: ManagedOperationRecord) {
    return first.operation_id === second.operation_id && first.context_id === second.context_id &&
      first.action === second.action && first.conversation_id === second.conversation_id;
  }
  function metadataResult(record: ManagedOperationRecord) {
    const found = metadataInspections().get(record.operation_id);
    return found && sameRecord(found.record, record) ? found.result : undefined;
  }
  async function inspectMetadata(record: ManagedOperationRecord) {
    const owner = capture(); const ownedJournal = journal;
    if (!operational() || !owner.operations || !ownedJournal || record.action === "send" || record.context_id !== owner.contextId) return;
    try {
      const result = await owner.operations.inspectMetadataOperation(owner.contextId, record.operation_id,
        { action: record.action, conversation_id: record.conversation_id });
      if (!current(owner) || journal !== ownedJournal || !ownedJournal.read().some(row => sameRecord(row, record))) return;
      setMetadataInspections(prior => new Map(prior).set(record.operation_id, { record, result }));
    } catch (reason) {
      if (!current(owner)) return;
      readFailure(reason);
      setError("Service confirmation is unavailable. The operation identifier is still retained.");
    }
  }
  function closeMetadataTracking(record: ManagedOperationRecord) {
    if (!operational() || metadataResult(record)?.state !== "confirmed") return;
    try {
      journal?.forgetExact(record);
      setMetadataInspections(prior => { const next = new Map(prior); next.delete(record.operation_id); return next; });
      readJournal();
    } catch { setTrackingUnavailable(true); }
  }
  const visibleRows = () => conversations()?.filter(row => row.archived === archived()) ?? [];
  const titleOf = (row: ManagedConversation) => row.title ?? "New conversation";
  const canSend = () => !!selected() && !selected()!.archived && !busy() && !loading() && !blocked(selected()!.conversation_id) &&
    !queueBusy() && !!material() && !!presetId() && !!draft().trim() && new TextEncoder().encode(draft()).length <= 32768;
  function ConversationTabs() {
    return <Tabs class="br-tabs workspace-tabs" value={selected()?.conversation_id ?? ""} onChange={id => {
      const row = visibleRows().find(value => value.conversation_id === id); if (row && id !== selected()?.conversation_id) void open(row);
    }}><Tabs.List class="br-tab-list workspace-tab-list" aria-label="Managed conversations">
      <For each={visibleRows()}>{row => <Tabs.Trigger class="br-tab workspace-tab" value={row.conversation_id}>{titleOf(row)}</Tabs.Trigger>}</For>
    </Tabs.List><Button variant="quiet" disabled={!operational() || busy() || blocked(null)} onClick={() => void mutate("create")}>New conversation</Button></Tabs>;
  }
  return <section class="managed-workspace" aria-label="Managed conversation workspace">
    <Show when={props.tabMount} fallback={<ConversationTabs />}>
      {mount => <Portal mount={mount()}><ConversationTabs /></Portal>}
    </Show>
    <header class="managed-workspace__bar">
      <span>{props.context.configuration.context_id} · {props.context.configuration.service_origin}</span>
      <span class="managed-workspace__actions">
        <Show when={operational()}><ManagedArtifacts context={props.context} operations={props.operations!} onAuthenticationRequired={() => session.invalidate()} /></Show>
        <Button variant="quiet" onClick={() => void session.query()} disabled={session.busy()}>Check sign-in</Button>
        <Show when={session.state() === "signed_in"} fallback={<Button disabled={session.busy() || session.pending() || !props.operations || props.context.state !== "active"} onClick={() => void session.start()}>Sign in</Button>}>
          <Button variant="quiet" onClick={() => void session.signOut()} disabled={session.busy()}>Sign out</Button>
        </Show>
      </span>
    </header>
    <Show when={props.context.state !== "active"}><UiAlert>Rejoin this workspace in Settings before opening its conversations. Retained operation identifiers remain available below.</UiAlert></Show>
    <Show when={session.state() !== "signed_in"}><p role="status">{session.state() === "checking" ? "Checking sign-in…" : session.state() === "unavailable" ? "Sign-in status is unavailable." : "Sign in to access your private conversations in this workspace."}</p></Show>
    <Show when={session.attempt()}>{attempt => <div class="managed-workspace__ceremony" role="status">
      <p>{attempt().state === "ready" ? "Sign-in is ready. Complete to open this workspace." : attempt().state === "failed" ? "Sign-in could not be completed." : attempt().state === "cancelled" ? "Sign-in cancelled." : attempt().state === "completed" ? "Sign-in ceremony completed." : "Finish sign-in in your browser."}</p>
      <Button variant="secondary" onClick={() => void session.inspect()} disabled={session.busy() || session.cancelling()}>Inspect sign-in</Button>
      <Show when={attempt().state === "ready"}><Button onClick={() => void session.complete()} disabled={session.busy() || session.uncertain()}>Complete sign-in</Button></Show>
      <Show when={session.pending()}><Button variant="quiet" onClick={() => void session.cancel()} disabled={session.cancelling()}>Cancel sign-in</Button></Show>
    </div>}</Show>
    <Show when={session.error()}>{message => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
    <Show when={session.retained().length && session.state() !== "signed_in"}>
      <Button variant="secondary" disabled={session.busy() || session.cancelling() || !props.operations} onClick={() => void session.signOut()}>End pending sign-in</Button>
    </Show>
    <Show when={session.retained().length > 1}><details><summary>Retained sign-in attempts</summary>
      <For each={session.retained()}>{id => <Button variant="quiet" disabled={session.busy() || session.cancelling()} onClick={() => session.restore(id)}>Inspect sign-in {id}</Button>}</For>
    </details></Show>
    <Show when={error()}>{message => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
    <Show when={notice()}>{message => <p role="status">{message()}</p>}</Show>
    <Show when={trackingUnavailable()}><UiAlert severity="warning">Operation tracking is unavailable in this browser. Conversation changes are paused.</UiAlert></Show>
    <Show when={operational()}>
      <div class="managed-workspace__bar">
        <Button variant="quiet" disabled={loading()} onClick={() => void refresh()}>Refresh conversations</Button>
        <Button variant="quiet" onClick={() => batch(() => { selection += 1; setSelected(undefined); setHistory(undefined); setDraft(""); setLoading(false); setArchived(value => !value); })}>{archived() ? "Active conversations" : "Archived conversations"}</Button>
        <Show when={selected()}>{row => <DropdownMenu placement="bottom-end">
          <DropdownMenu.Trigger as={Button} variant="quiet" aria-label="Managed conversation options"><Icon name="more" /></DropdownMenu.Trigger>
          <DropdownMenu.Portal><DropdownMenu.Content class="br-popup br-menu">
            <DropdownMenu.Item class="br-menu-item" disabled={busy() || blocked(row().conversation_id)} onSelect={() => { setTitle(row().title ?? ""); setDialog("rename"); }}>Rename</DropdownMenu.Item>
            <Show when={row().archived} fallback={<DropdownMenu.Item class="br-menu-item" disabled={busy() || blocked(row().conversation_id)} onSelect={() => setDialog("archive")}>Archive</DropdownMenu.Item>}>
              <DropdownMenu.Item class="br-menu-item" disabled={busy() || blocked(row().conversation_id)} onSelect={() => void mutate("restore")}>Restore</DropdownMenu.Item>
              <DropdownMenu.Item class="br-menu-item" disabled={busy() || blocked(row().conversation_id)} onSelect={() => setDialog("delete")}>Delete permanently…</DropdownMenu.Item>
            </Show>
          </DropdownMenu.Content></DropdownMenu.Portal>
        </DropdownMenu>}</Show>
      </div>
      <Show when={loading()}><p role="status">Loading conversations…</p></Show>
      <Show when={conversations() && !visibleRows().length && !loading()}><p>No {archived() ? "archived " : ""}conversations in this page.</p></Show>
      <Show when={conversations()?.length === 100}><p>The most recent 100 conversations are shown.</p></Show>
      <Show when={selected()}>{row => <>
        <h2 class="managed-workspace__title">{titleOf(row())}</h2>
        <div class="managed-workspace__history" aria-label="Conversation history">
          <Show when={history()?.truncated}><Button variant="quiet" onClick={() => void open(row(), history()!.next_before_sequence!)}>Earlier messages</Button></Show>
          <Show when={history() && !history()!.turns.length}><p>No completed messages in this page. Pending or uncertain work is shown separately.</p></Show>
          <For each={history()?.turns}>{turn => <article>
            <p class="managed-workspace__speaker">You</p><For each={turn.submitted_text_blocks}>{text => <p class="managed-workspace__text">{text}</p>}</For>
            <Show when={turn.state === "completed"} fallback={<p role="status">This turn failed without a published answer.</p>}>
              <p class="managed-workspace__speaker">Assistant</p><For each={turn.output_text_blocks}>{text => <p class="managed-workspace__text">{text}</p>}</For>
            </Show>
          </article>}</For>
        </div>
        <Show when={!row().archived}>
          <form class="managed-workspace__composer" onSubmit={event => { event.preventDefault(); void mutate("send"); }}>
            <div class="managed-workspace__bar"><DropdownMenu>
              <DropdownMenu.Trigger as={Button} variant="secondary" disabled={busy() || queueBusy() || loading()} aria-label="Managed model profile">{presets()?.presets.find(value => value.preset_id === presetId())?.display_name ?? "Choose a model profile"}</DropdownMenu.Trigger>
              <DropdownMenu.Portal><DropdownMenu.Content class="br-popup br-menu">
                <For each={presets()?.presets}>{preset => <DropdownMenu.Item class="br-menu-item" onSelect={() => setPresetId(preset.preset_id)}>{preset.display_name}</DropdownMenu.Item>}</For>
              </DropdownMenu.Content></DropdownMenu.Portal>
            </DropdownMenu><Show when={presets()?.next_after_preset_id}><Button variant="quiet" disabled={loading()} onClick={() => void nextPresets()}>More profiles</Button></Show></div>
            <Show when={presets() && !presets()!.presets.length}><p>No available profiles in this page. {presets()!.next_after_preset_id ? "Check the next page." : "Ask the workspace administrator about an available model profile."}</p></Show>
            <TextField value={draft()} onChange={setDraft} disabled={busy() || queueBusy() || blocked(row().conversation_id)}>
              <TextField.Label class="br-label">Message</TextField.Label>
              <TextField.TextArea class="br-input" rows={4} maxLength={32768} placeholder="Message this private managed conversation" />
            </TextField>
            <Show when={props.queue && props.operations}>{operations => <ManagedAttachmentComposer context={props.context} conversationId={row().conversation_id}
              preset={presets()?.presets.find(value => value.preset_id === presetId())} operations={operations()} queue={props.queue!}
              disabled={busy() || queueBusy() || loading() || blocked(row().conversation_id)} resetVersion={materialReset()} consentVersion={consentReset()}
              onChange={setMaterial} onAuthenticationRequired={() => session.invalidate()} />}</Show>
            <div class="managed-workspace__bar"><small> Your enrolled Core runs the selected model profile. Drafts are not saved.</small><Button type="submit" disabled={!canSend()}>{busy() ? "Sending…" : "Send"}</Button></div>
          </form>
        </Show>
        <Show when={props.queue}>{queue => <ManagedQueuePanel context={props.context} conversationId={row().conversation_id}
          operations={queue()} conversations={props.operations} draft={draft()} preset={presets()?.presets.find(value => value.preset_id === presetId())}
          material={material()} materialPending={material() === undefined}
          disabled={busy() || loading() || row().archived} onQueued={() => { setDraft(""); setMaterialReset(value => value + 1); }}
          onEnqueueStarted={() => setQueueBusy(true)} onEnqueueSettled={() => { setQueueBusy(false); setConsentReset(value => value + 1); }} onAuthenticationRequired={() => session.invalidate()} />}</Show>
      </>}</Show>
    </Show>
    <Show when={records().length}><section aria-label="Retained operations" class="managed-workspace__operations">
      <h3>Retained operations</h3><p>A disconnected request may still have run. Inspection never resends it.</p>
      <For each={records()}>{record => <div>
        <p>{record.action} · <code>{record.operation_id}</code></p>
        <Show when={record.action === "send"} fallback={<>
          <Button variant="quiet" disabled={!operational()} onClick={() => void inspectMetadata(record)}>Inspect service receipt</Button>
          <Show when={metadataResult(record)}>{result => <Show when={result().state === "confirmed"} fallback={<p>The service could not confirm this exact operation. An absent or expired receipt does not prove that nothing happened. Keep this identifier; do not repeat the request.</p>}>
            <p>The service recorded this operation completed. Later changes may have changed the conversation.</p>
            <Show when={result().conversation_id}><p>Conversation · <code>{result().conversation_id}</code></p></Show>
            <Button variant="quiet" disabled={!operational()} onClick={() => closeMetadataTracking(record)}>Stop tracking this operation</Button>
          </Show>}</Show>
        </>}>
          <Button variant="quiet" disabled={!props.operations} onClick={() => void inspect(record)}>Inspect operation</Button>
          <Show when={inspections().get(record.operation_id)}>{result => <Show when={result().custody} fallback={<p>No local operation record was found. This does not prove that nothing happened.</p>}>{custody => <>
            <UiKeyValueTable label="Operation custody" compact>
              <tr><th>Custody</th><td>{custody().custody_state}</td></tr>
              <tr><th>Engine entered</th><td>{custody().engine_entered ? "Yes" : "Not recorded"}</td></tr>
              <tr><th>Model effect entered</th><td>{custody().model_effect_entered ? "Yes" : "Not recorded"}</td></tr>
              <tr><th>Uncertain phases</th><td>{custody().unknown_phases.join(", ") || "None recorded"}</td></tr>
            </UiKeyValueTable>
            <Show when={custody().custody_state !== "unresolved"}><p>The operation has a recorded disposition. Its history remains authoritative for any published result.</p><Button variant="quiet" onClick={() => closeTracking(record)}>Stop tracking this operation</Button></Show>
          </>}</Show>}</Show>
        </Show>
      </div>}</For>
    </section></Show>
    <Show when={dialog()}>{action => <DialogWindow open title={action() === "rename" ? "Rename conversation" : action() === "archive" ? "Archive conversation?" : "Delete conversation permanently?"}
      onClose={() => setDialog(undefined)} size="small" role={action() === "rename" ? "dialog" : "alertdialog"}>
      <Show when={action() === "rename"} fallback={<p>{action() === "archive" ? "Conversation history is preserved and can be restored from Archived conversations." : "This permanently removes the archived conversation and its content. This cannot be undone."}</p>}>
        <TextField value={title()} onChange={setTitle}><TextField.Label class="br-label">Conversation name</TextField.Label><TextField.Input class="br-input" maxLength={255} /></TextField>
      </Show>
      <Show when={action() === "rename" && new TextEncoder().encode(title().trim()).length > 160}><p role="alert">Use a name within 160 UTF-8 bytes.</p></Show>
      <div class="br-dialog__actions"><Button variant="secondary" autofocus onClick={() => setDialog(undefined)}>Cancel</Button><Button disabled={busy() || (action() === "rename" && (!title().trim() || new TextEncoder().encode(title().trim()).length > 160))} onClick={() => void mutate(action())}>{action() === "rename" ? "Save name" : action() === "archive" ? "Archive conversation" : "Delete permanently"}</Button></div>
    </DialogWindow>}</Show>
  </section>;
}
