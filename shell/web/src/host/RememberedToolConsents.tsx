import { createEffect, createSignal, For, onCleanup, Show } from "solid-js";
import type { RememberedToolConsent, RememberedToolConsentOperations } from "../contracts/functionToolGrants";
import { UiAlert } from "./UiPrimitives";
export function RememberedToolConsents(props: {
  profileId: string;
  operations: RememberedToolConsentOperations | undefined;
  onBusyChange?: (busy: boolean) => void;
}) {
  const [records, setRecords] = createSignal<readonly RememberedToolConsent[]>([]);
  const [cursor, setCursor] = createSignal<string | null>(null);
  const [busy, setBusy] = createSignal(false);
  const [notice, setNotice] = createSignal("");
  const [loaded, setLoaded] = createSignal(false);
  let epoch = 0,
    disposed = false;
  const abort = new AbortController();
  createEffect(() => {
    props.profileId;
    epoch++;
    setRecords([]);
    setLoaded(false);
    setCursor(null);
    setNotice("");
  });
  onCleanup(() => {
    disposed = true;
    abort.abort();
    props.onBusyChange?.(false);
  });
  async function read(more = false) {
    if (!props.operations || busy()) return;
    const version = epoch,
      profile = props.profileId;
    setBusy(true);
    setNotice("");
    try {
      const page = await props.operations.listRememberedToolConsents({
        presetId: profile,
        afterId: more ? cursor() ?? undefined : undefined,
        signal: abort.signal
      });
      if (disposed || version !== epoch) return;
      setRecords(more ? [...records(), ...page.approvals] : page.approvals);
      setCursor(page.nextCursor);
      setLoaded(true);
    } catch {
      if (!disposed && version === epoch) setNotice("Remembered approvals could not be loaded. Refresh to inspect their current state.");
    } finally {
      if (!disposed) setBusy(false);
    }
  }
  async function revoke(record: RememberedToolConsent) {
    if (!props.operations || busy()) return;
    const version = epoch;
    setBusy(true);
    setNotice("");
    props.onBusyChange?.(true);
    try {
      const result = await props.operations.revokeRememberedToolConsent({
        presetId: record.profileId,
        consentId: record.consentId,
        expectedRevision: record.revision,
        signal: abort.signal
      });
      if (!disposed && version === epoch) setRecords(records().map(item => item.consentId === result.consentId ? result : item));
    } catch {
      if (!disposed && version === epoch) setNotice("Revocation could not be confirmed. Refresh this list before taking another action.");
    } finally {
      if (!disposed) setBusy(false);
      props.onBusyChange?.(false);
    }
  }
  return <section aria-label="Remembered MCP approvals" aria-busy={busy()}>
    <h5>Remembered MCP approvals</h5>
    <p class="system-muted">These choices allow future arguments to an exact tool and connection. Revoking a choice stops its use for later calls; it does not undo calls already admitted.</p>
    <button class="system-action" type="button" disabled={!props.operations || busy()} onClick={() => void read()}>{busy() ? "Updating approvals…" : "Refresh remembered approvals"}</button>
    <Show when={notice()}><UiAlert severity="warning">{notice()}</UiAlert></Show>
    <Show when={loaded() && records().length === 0}><p>No remembered approvals for this Profile.</p></Show>
    <ul><For each={records()}>{record => <li>
      <strong>{record.toolName}</strong><span> · {record.sourceId} · {record.scope === "profile" ? "This Profile" : `Conversation ${record.conversationId}`} · {record.state}</span>
      <button class="system-action" type="button" disabled={busy() || record.state === "revoked"} onClick={() => void revoke(record)}>Revoke {record.toolName}</button>
    </li>}</For></ul>
    <Show when={cursor()}><button class="system-action" type="button" disabled={busy()} onClick={() => void read(true)}>Show more approvals</button></Show>
  </section>;
}
