import { createEffect, createSignal, onCleanup, untrack } from "solid-js";
import { RunControlsMutationError } from "../../contracts/agents/runRequestControls";

export function createRunControlEditor<T>(options: {
  available: () => boolean;
  inspect: (signal: AbortSignal) => Promise<T>;
  apply: (snapshot: T) => void;
}) {
  const [saved, setSaved] = createSignal<T>();
  const [busy, setBusy] = createSignal<"loading" | "saving">();
  const [needsReload, setNeedsReload] = createSignal(true);
  const [notice, setNotice] = createSignal<{ severity: "error" | "warning" | "success"; title: string; message: string }>();
  let request: AbortController | undefined;
  let generation = 0;
  function apply(snapshot: T) {
    setSaved(() => snapshot);
    options.apply(snapshot);
    setNeedsReload(false);
  }
  async function reload() {
    if (!options.available() || busy()) return;
    const epoch = ++generation;
    request = new AbortController();
    setBusy("loading"); setNeedsReload(true); setNotice(undefined);
    try {
      const snapshot = await options.inspect(request.signal);
      if (epoch === generation) apply(snapshot);
    } catch {
      if (epoch === generation) setNotice({ severity: "error", title: "Current values unavailable",
        message: "Reload current values before making a change." });
    } finally { if (epoch === generation) setBusy(undefined); }
  }
  async function save(operation: (snapshot: T, signal: AbortSignal) => Promise<T>) {
    const snapshot = saved();
    if (!options.available() || busy() || needsReload() || snapshot === undefined) return;
    const epoch = ++generation;
    request = new AbortController();
    setBusy("saving"); setNotice(undefined);
    try {
      const result = await operation(snapshot, request.signal);
      if (epoch !== generation) return;
      apply(result);
      setNotice({ severity: "success", title: "Changes saved", message: "Your change has been saved." });
    } catch (error) {
      if (epoch !== generation) return;
      setNeedsReload(true);
      const state = error instanceof RunControlsMutationError ? error.state : "outcome_unknown";
      setNotice({ severity: state === "refused" ? "error" : "warning",
        title: state === "outcome_unknown" ? "Save result is unknown" : state === "conflict" ? "Values changed elsewhere" : "Changes were not saved",
        message: state === "outcome_unknown"
          ? "Reload to check what was saved before making another change. The save will not be retried automatically."
          : "Reload current values and review them before saving again." });
    } finally { if (epoch === generation) setBusy(undefined); }
  }
  createEffect(() => {
    const available = options.available();
    generation += 1; request?.abort(); setBusy(undefined); setNeedsReload(true);
    if (available) untrack(() => void reload());
  });
  onCleanup(() => { generation += 1; request?.abort(); });
  return { saved, busy, notice, needsReload, reload, save,
    disabled: () => !options.available() || busy() !== undefined || needsReload(),
    discard: () => { const snapshot = saved(); if (snapshot !== undefined) { apply(snapshot); setNotice(undefined); } },
  };
}
