import { Button } from "@brane-uikit";
import { createEffect, createSignal, For, on, onCleanup, Show } from "solid-js";
import type { RememberedToolConsent, RememberedToolConsentOperations } from "../../contracts/functionTools/functionToolGrants";
import { UiAlert } from "../ui/UiPrimitives";

const UNKNOWN = "Revocation could not be confirmed. Refresh this list and inspect the affected approval before taking another action.";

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
  // A page that omits the affected consent cannot resolve its uncertain outcome.
  const [unconfirmed, setUnconfirmed] = createSignal<ReadonlyMap<string, string>>(new Map());
  const uncertain = () => unconfirmed().has(props.profileId);
  let epoch = 0,
    disposed = false;
  let request: AbortController | undefined;
  let mutation: RememberedToolConsent | undefined;
  function markUnconfirmed(record: RememberedToolConsent) {
    setUnconfirmed((previous) => new Map(previous).set(record.profileId, record.consentId));
  }
  createEffect(on(() => [props.profileId, props.operations], () => {
    epoch++;
    if (mutation) markUnconfirmed(mutation);
    request?.abort();
    request = undefined;
    mutation = undefined;
    setBusy(false);
    props.onBusyChange?.(false);
    setRecords([]);
    setLoaded(false);
    setCursor(null);
    setNotice(uncertain() ? UNKNOWN : "");
  }));
  onCleanup(() => {
    disposed = true;
    epoch++;
    request?.abort();
    request = undefined;
    mutation = undefined;
    props.onBusyChange?.(false);
  });
  async function read(more = false) {
    const operations = props.operations;
    if (!operations || busy() || (more && !cursor())) return;
    const version = epoch,
      profile = props.profileId;
    const active = (request = new AbortController());
    const timeout = window.setTimeout(() => active.abort(), 8_000);
    setBusy(true);
    setNotice(uncertain() ? UNKNOWN : "");
    try {
      const page = await untilAborted(operations.listRememberedToolConsents({
        presetId: profile,
        afterId: more ? cursor() ?? undefined : undefined,
        signal: active.signal
      }), active.signal);
      if (disposed || version !== epoch || request !== active || active.signal.aborted) return;
      setRecords(more ? [...records(), ...page.approvals] : page.approvals);
      setCursor(page.nextCursor);
      setLoaded(true);
      const affected = unconfirmed().get(profile);
      if (affected && page.approvals.some((record) => record.profileId === profile && record.consentId === affected)) {
        setUnconfirmed((previous) => {
          const current = new Map(previous);
          current.delete(profile);
          return current;
        });
      }
      setNotice(uncertain() ? UNKNOWN : "");
    } catch {
      if (!disposed && version === epoch && request === active)
        setNotice(`${uncertain() ? `${UNKNOWN} ` : ""}Remembered approvals could not be loaded. Refresh to inspect their current state.`);
    } finally {
      window.clearTimeout(timeout);
      if (request === active) {
        request = undefined;
        setBusy(false);
      }
    }
  }
  async function revoke(record: RememberedToolConsent) {
    const operations = props.operations;
    if (!operations || busy() || uncertain() || !records().includes(record) || record.state !== "active") return;
    const version = epoch;
    const active = (request = new AbortController());
    const timeout = window.setTimeout(() => active.abort(), 15_000);
    mutation = record;
    setBusy(true);
    setNotice("");
    props.onBusyChange?.(true);
    try {
      const result = await untilAborted(operations.revokeRememberedToolConsent({
        presetId: record.profileId,
        consentId: record.consentId,
        expectedRevision: record.revision,
        signal: active.signal
      }), active.signal);
      if (!disposed && version === epoch && request === active && !active.signal.aborted)
        setRecords(records().map(item => item.consentId === result.consentId ? result : item));
    } catch {
      if (!disposed && version === epoch && request === active) {
        markUnconfirmed(record);
        setNotice(UNKNOWN);
      }
    } finally {
      window.clearTimeout(timeout);
      if (request === active) {
        request = undefined;
        mutation = undefined;
        setBusy(false);
        props.onBusyChange?.(false);
      }
    }
  }
  return <section aria-label="Remembered tool approvals" aria-busy={busy()}>
    <h5>Remembered tool approvals</h5>
    <p class="system-muted">Conversation approvals cover one tool or a group on one connection. Profile approvals cover one tool. Future calls can use different arguments and may make changes or deletions. Revoking a group withdraws that approval for all tools in that group. Revocation does not undo calls already admitted.</p>
    <Button variant="secondary" class="system-action" type="button" disabled={!props.operations || busy()} onClick={() => void read()}>{busy() ? "Updating approvals…" : "Refresh remembered approvals"}</Button>
    <Show when={notice()}><UiAlert severity="warning">{notice()}</UiAlert></Show>
    <Show when={loaded() && records().length === 0}><p>No remembered approvals for this Profile.</p></Show>
    <ul><For each={records()}>{record => <li>
      <strong>{record.toolName}</strong><span> · {record.sourceId} · {record.scope === "profile" ? "This Profile" : `Conversation ${record.conversationId}`} · {record.state}</span>
      <Button variant="secondary" class="system-action" type="button" disabled={!props.operations || busy() || uncertain() || record.state === "revoked"} onClick={() => void revoke(record)}>Revoke {record.toolName}</Button>
    </li>}</For></ul>
    <Show when={cursor()}><Button variant="secondary" class="system-action" type="button" disabled={!props.operations || busy()} onClick={() => void read(true)}>Show more approvals</Button></Show>
  </section>;
}

function untilAborted<T>(pending: Promise<T>, signal: AbortSignal): Promise<T> {
  return new Promise((resolve, reject) => {
    const abort = () => reject(new DOMException("Approval request cancelled.", "AbortError"));
    pending.then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
    if (signal.aborted) abort();
    else signal.addEventListener("abort", abort, { once: true });
  });
}
