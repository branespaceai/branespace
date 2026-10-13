import { createEffect, createSignal, onCleanup, untrack, type Accessor } from "solid-js";
import type { ManagedContext } from "../../../contracts/onboarding/managedContexts";
import type { ManagedConversationOperations, ManagedHumanAttempt } from "../../../contracts/onboarding/managedConversations";
import { humanAttemptJournal } from "./humanAttemptJournal";

const terminal = (attempt: ManagedHumanAttempt) => ["completed", "cancelled", "failed"].includes(attempt.state);

/** One mounted context; an old ceremony result cannot publish into its replacement. */
export function createManagedHumanSession(options: {
  context: Accessor<ManagedContext>;
  operations: Accessor<ManagedConversationOperations | undefined>;
  onClear: () => void;
}) {
  const [state, setState] = createSignal<"checking" | "signed_in" | "signed_out" | "unavailable">("checking");
  const [attempt, setAttempt] = createSignal<ManagedHumanAttempt>();
  const [busy, setBusy] = createSignal(false);
  const [cancelling, setCancelling] = createSignal(false);
  const [uncertain, setUncertain] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [retained, setRetained] = createSignal<readonly string[]>([]);
  let generation = 0;
  let sequence = 0;
  let changeSequence = 0;
  let disposed = false;
  let journal: ReturnType<typeof humanAttemptJournal> | undefined;
  const pending = () => !!attempt() && (!terminal(attempt()!) || uncertain());
  const capture = () => ({ operations: options.operations(), context: options.context(), generation });
  const current = (owner: ReturnType<typeof capture>) => !disposed && owner.generation === generation && owner.operations === options.operations();
  function invalidate() { ++sequence; setState("signed_out"); options.onClear(); }
  function rememberResult(value: ManagedHumanAttempt) {
    setAttempt(value);
    if (terminal(value)) {
      try { journal?.forget(value.attempt_id); setRetained(journal?.read() ?? []); }
      catch { setError("Sign-in tracking could not be updated. Inspect retained attempts before starting another."); }
    }
  }
  function restore(attemptId: string) {
    if (busy() || cancelling() || !retained().includes(attemptId)) return;
    ++sequence; ++changeSequence;
    setAttempt({ attempt_id: attemptId, context_id: options.context().context_id, state: "checking" });
    setUncertain(true); setError("A previous sign-in attempt is retained. Inspect or cancel it; completion is always explicit.");
  }

  async function query() {
    const owner = capture(); if (!owner.operations) return;
    const request = ++sequence;
    try {
      const result = await owner.operations.sessionState(owner.context.context_id);
      if (!current(owner) || request !== sequence) return;
      setState(result.state);
      if (result.state !== "signed_in") options.onClear();
    } catch {
      if (current(owner) && request === sequence) { setState("unavailable"); options.onClear(); }
    }
  }
  async function start() {
    if (busy() || pending()) return;
    const owner = capture(); if (!owner.operations || owner.context.state !== "active") return;
    const id = crypto.randomUUID();
    try {
      if (!journal) throw new Error();
      const old = journal.read();
      if (old.length) { setRetained(old); restore(old[0]!); return; }
      journal.retain(id); setRetained(journal.read());
    } catch { setError("Sign-in tracking could not be saved. No sign-in request was sent."); return; }
    const request = ++changeSequence; ++sequence;
    invalidate(); setError(undefined); setUncertain(false); setBusy(true);
    setAttempt({ attempt_id: id, context_id: owner.context.context_id, state: "checking" });
    try {
      const value = await owner.operations.sessionStart(owner.context.context_id, { attempt_id: id, expected_revision: owner.context.revision });
      if (current(owner) && request === changeSequence) rememberResult(value);
    } catch {
      if (current(owner) && request === changeSequence) { setUncertain(true); setError("Sign-in status is unavailable. Inspect or cancel this attempt before starting another."); }
    } finally { if (current(owner) && request === changeSequence) setBusy(false); }
  }
  async function inspect(signal?: AbortSignal) {
    if (busy() || cancelling()) return;
    const owner = capture(); const active = attempt(); if (!owner.operations || !active) return;
    const request = ++sequence;
    try {
      const value = await owner.operations.sessionInspect(owner.context.context_id, active.attempt_id, { signal });
      if (!current(owner) || signal?.aborted || request !== sequence) return;
      rememberResult(value); setUncertain(false); setError(undefined);
      if (value.state === "completed") await query();
    } catch {
      if (current(owner) && !signal?.aborted && request === sequence) { setUncertain(true); setError("Sign-in status is unavailable. Your Personal workspace remains independent."); }
    }
  }
  async function decision(action: "complete" | "cancel") {
    const owner = capture(); const active = attempt(); if (!owner.operations || !active || cancelling()) return;
    if (action === "complete" && (busy() || uncertain() || active.state !== "ready")) return;
    const request = ++changeSequence; ++sequence;
    action === "cancel" ? setCancelling(true) : setBusy(true);
    setError(undefined);
    try {
      const value = await (action === "cancel" ? owner.operations.sessionCancel : owner.operations.sessionComplete)(owner.context.context_id, active.attempt_id);
      if (!current(owner) || request !== changeSequence) return;
      rememberResult(value); setUncertain(false);
      if (action === "cancel") invalidate(); else await query();
    } catch {
      if (current(owner) && request === changeSequence) { setUncertain(true); setError("The sign-in decision could not be confirmed. Inspect this attempt."); }
    } finally { if (current(owner) && request === changeSequence) { setBusy(false); setCancelling(false); } }
  }
  async function signOut() {
    const owner = capture(); if (!owner.operations) return;
    const ownedJournal = journal;
    let ownedAttempts: readonly string[] = [];
    try { ownedAttempts = ownedJournal?.read() ?? []; } catch { /* Ending the Core session remains available. */ }
    ++sequence; const request = ++changeSequence; invalidate(); setBusy(true);
    try {
      await owner.operations.sessionEnd(owner.context.context_id);
      if (current(owner) && request === changeSequence) {
        setState("signed_out");
        // A different tab can start a later ceremony while this acknowledgement
        // is in flight. Only discard IDs observed before this End request.
        for (const id of ownedAttempts) ownedJournal?.forget(id);
        setRetained(ownedJournal?.read() ?? []); setAttempt(undefined); setUncertain(false); setError(undefined);
      }
    } catch {
      if (current(owner) && request === changeSequence) { setState("unavailable"); setError("Sign-out could not be confirmed. Check sign-in status before continuing."); }
    } finally {
      if (current(owner) && request === changeSequence) {
        setBusy(false);
        if (!attempt() && retained().length) restore(retained()[0]!);
      }
    }
  }
  createEffect(() => {
    options.operations(); options.context(); generation += 1; sequence += 1;
    untrack(() => {
      options.onClear(); setAttempt(undefined); setBusy(false); setCancelling(false); setUncertain(false); setError(undefined); setState("checking");
      try {
        const context = options.context(); journal = humanAttemptJournal(context.local_principal_id, context.context_id);
        const saved = journal.read(); setRetained(saved); if (saved.length) restore(saved[0]!);
      } catch { journal = undefined; setRetained([]); setError("Sign-in tracking is unavailable in this browser."); }
      void query();
    });
  });
  createEffect(() => {
    const value = attempt();
    if (!value || terminal(value) || uncertain() || busy() || cancelling()) return;
    const abort = new AbortController();
    const timer = window.setTimeout(() => void inspect(abort.signal), 1_000);
    onCleanup(() => { clearTimeout(timer); abort.abort(); });
  });
  onCleanup(() => {
    disposed = true; generation += 1; sequence += 1;
    const active = untrack(attempt); const operations = untrack(options.operations);
    // Only this bounded login ceremony is cancelled; an already dispatched turn is not.
    const ownedJournal = journal;
    if (active && !terminal(active)) void operations?.sessionCancel(untrack(options.context).context_id, active.attempt_id)
      .then(value => { if (terminal(value)) ownedJournal?.forget(active.attempt_id); }).catch(() => undefined);
  });
  return { state, attempt, pending, busy, cancelling, uncertain, error, retained, restore, start, inspect, query, signOut, invalidate,
    complete: () => decision("complete"), cancel: () => decision("cancel") };
}
