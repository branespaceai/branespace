import { Button, DialogWindow } from "@brane-uikit";
import { For, Show, createEffect, createSignal, onCleanup, untrack } from "solid-js";
import type { ManagedContext } from "../../../contracts/onboarding/managedContexts";
import type { ManagedArtifactMaterial, ManagedConversationOperations } from "../../../contracts/onboarding/managedConversations";
import { downloadArtifactContent } from "../../../modules/agentic/artifacts/content/browserActions";
import { UiAlert } from "../../ui/UiPrimitives";
import { artifactJournal } from "./artifactJournal";

export function ManagedArtifacts(props: {
  context: ManagedContext; operations: ManagedConversationOperations; onAuthenticationRequired(): void;
}) {
  const [open, setOpen] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [records, setRecords] = createSignal<readonly string[]>([]);
  const [confirmed, setConfirmed] = createSignal<ReadonlyMap<string, ManagedArtifactMaterial>>(new Map());
  const [error, setError] = createSignal<string>();
  const [unavailable, setUnavailable] = createSignal(false);
  let journal: ReturnType<typeof artifactJournal> | undefined;
  let generation = 0;
  let disposed = false;
  let picker: HTMLInputElement | undefined;
  function read() {
    try { setRecords(journal?.read() ?? []); setUnavailable(!journal); }
    catch { setUnavailable(true); }
  }
  createEffect(() => {
    const context = props.context; props.operations;
    generation += 1; setConfirmed(new Map()); setBusy(false); setError(undefined); setOpen(false);
    if (picker) picker.value = "";
    try { journal = artifactJournal(context); } catch { journal = undefined; }
    untrack(read);
  });
  const changed = (event: StorageEvent) => { if (journal?.matchesKey(event.key)) { setConfirmed(new Map()); read(); } };
  window.addEventListener("storage", changed);
  onCleanup(() => { disposed = true; generation += 1; window.removeEventListener("storage", changed); });
  const capture = () => ({ generation, context: props.context, operations: props.operations, journal });
  const current = (owner: ReturnType<typeof capture>) => !disposed && owner.generation === generation &&
    owner.context === props.context && owner.operations === props.operations && owner.journal === journal;
  function failure(reason: unknown, message: string) {
    setError(message);
    if (reason && typeof reason === "object" && "code" in reason && reason.code === "authentication_required") props.onAuthenticationRequired();
  }
  function reference(id: string) {
    const material = confirmed().get(id); if (material) return material;
    try { return journal?.reference(id) ?? null; } catch { return null; }
  }
  function confirm(id: string, material: ManagedArtifactMaterial) {
    try { journal?.confirm(id, material); }
    catch { setUnavailable(true); setError("The upload is confirmed, but its file reference could not be saved. Keep its import reference for recovery."); }
    setConfirmed(prior => new Map(prior).set(id, material));
  }
  async function upload(file: File) {
    const owner = capture();
    if (busy() || unavailable() || !owner.journal || owner.context.state !== "active") return;
    if (file.size > 16 * 1024 * 1024) { setError("Choose a file no larger than 16 MiB."); return; }
    const id = crypto.randomUUID();
    try { owner.journal.retain(id); read(); }
    catch { setUnavailable(true); setError("File transfer tracking could not be saved. Nothing was uploaded."); return; }
    setBusy(true); setError(undefined);
    try {
      const value = await owner.operations.importArtifact(owner.context.context_id, id, file);
      if (current(owner)) confirm(id, value.artifact);
    } catch (reason) {
      if (current(owner)) failure(reason, "Upload was not confirmed. Check this import before sending the file again.");
    } finally { if (current(owner)) setBusy(false); }
  }
  async function inspect(id: string) {
    const owner = capture(); if (busy()) return;
    setBusy(true); setError(undefined);
    try {
      const result = await owner.operations.inspectArtifactImport(owner.context.context_id, id);
      if (!current(owner)) return;
      if (result.state === "confirmed" && result.artifact) confirm(id, result.artifact);
      else { setConfirmed(prior => { const next = new Map(prior); next.delete(id); return next; });
        setError("This import remains unresolved. Its reference is retained; it has not been repeated."); }
    } catch (reason) { if (current(owner)) { setConfirmed(new Map()); failure(reason, "Import status is unavailable. Sign in and check again."); } }
    finally { if (current(owner)) setBusy(false); }
  }
  async function download(id: string) {
    const owner = capture(), material = reference(id); if (!material || busy()) return;
    setBusy(true); setError(undefined);
    try {
      const bytes = await owner.operations.artifactContent(owner.context.context_id, material.artifact_id, material.version_id);
      const active = current(owner) ? reference(id) : null;
      if (active?.artifact_id === material.artifact_id && active.version_id === material.version_id) downloadArtifactContent(bytes, `artifact-${material.artifact_id}.bin`);
    } catch (reason) { if (current(owner)) { setConfirmed(new Map()); failure(reason, "Download is unavailable. Check sign-in and inspect the import again."); } }
    finally { if (current(owner)) setBusy(false); }
  }
  function forget(id: string) {
    if (!reference(id) || busy()) return;
    try { journal?.forget(id); setConfirmed(prior => { const next = new Map(prior); next.delete(id); return next; }); read(); }
    catch { setUnavailable(true); }
  }
  return <>
    <Button variant="quiet" onClick={() => { read(); setOpen(true); }}>File transfers</Button>
    <Show when={open()}><DialogWindow open title="Private file transfers" size="medium" onClose={() => setOpen(false)}>
      <p>Upload a file to your private space in this workspace. Use Attach file in a conversation to select a new upload and confirm its model recipient.</p>
      <input ref={picker} type="file" hidden aria-label="Choose private file" onChange={event => {
        const file = event.currentTarget.files?.[0]; event.currentTarget.value = ""; if (file) void upload(file);
      }} />
      <Button disabled={busy() || unavailable() || records().length >= 32} onClick={() => picker?.click()}>{busy() ? "Working…" : "Upload file"}</Button>
      <Show when={error()}>{message => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
      <Show when={unavailable()}><UiAlert severity="warning">File transfer tracking is unavailable in this browser.</UiAlert></Show>
      <Show when={records().length >= 32}><p>Remove confirmed transfers from this list before uploading another file.</p></Show>
      <p>This list tracks this browser's imports. Removing a confirmed transfer from the list keeps its file in the workspace.</p>
      <For each={records()}>{id => <div class="managed-workspace__operation">
        <p>{confirmed().has(id) ? `Confirmed · ${confirmed().get(id)!.content_size_bytes.toLocaleString()} bytes` : reference(id) ? "Saved file reference" : "Confirmation required"}</p>
        <details><summary>Import reference</summary><code>{id}</code></details>
        <Button variant="secondary" disabled={busy()} onClick={() => void inspect(id)}>Check import</Button>
        <Show when={reference(id)}>
          <Button variant="quiet" disabled={busy()} onClick={() => void download(id)}>Download file</Button>
          <Button variant="quiet" disabled={busy()} onClick={() => forget(id)}>Remove from this list</Button>
        </Show>
      </div>}</For>
    </DialogWindow></Show>
  </>;
}
