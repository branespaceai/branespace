import { createEffect, createSignal, onCleanup, untrack } from "solid-js";
import { startRequestDeadline } from "../../../../bridge/transport/apiClient";

export function createSavedProfilesController<Operations, Profile, Page>(
  props: {
    readonly operations: Operations | undefined;
    readonly onChanged?: () => void;
  },
  family: {
    list(operations: Operations, after: string | undefined, signal: AbortSignal): Promise<Page>;
    items(page: Page): readonly Profile[];
    next(page: Page): string | null;
    id(profile: Profile): string;
    remove(operations: Operations, profile: Profile, signal: AbortSignal): Promise<unknown>;
    MutationError: new (state: "outcome_unknown") => Error;
    readError: string;
    savedNotice: string;
  },
) {
  const [presets, setPresets] = createSignal<readonly Profile[]>([]);
  const [nextAfter, setNextAfter] = createSignal<string | null>(null);
  const [loading, setLoading] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [notice, setNotice] = createSignal<string>();
  let generation = 0;
  let read: AbortController | undefined;
  let mutation: AbortController | undefined;

  createEffect(() => {
    const operations = props.operations;
    generation += 1;
    read?.abort();
    mutation?.abort();
    setPresets([]);
    setNextAfter(null);
    setError(undefined);
    setNotice(undefined);
    setLoading(false);
    setBusy(false);
    if (operations) untrack(() => void refresh());
  });
  onCleanup(() => {
    generation += 1;
    read?.abort();
    mutation?.abort();
  });

  async function refresh(append = false) {
    const operations = props.operations;
    if (!operations || busy() || (append && !nextAfter())) return;
    const expected = generation;
    read?.abort();
    const active = (read = new AbortController());
    const clearDeadline = startRequestDeadline(active, 20_000);
    setLoading(true);
    setError(undefined);
    try {
      const result = await family.list(operations, append ? nextAfter()! : undefined, active.signal);
      if (expected !== generation || read !== active || active.signal.aborted)
        return;
      setPresets((previous) => {
        if (!append) return family.items(result);
        const combined = [...previous, ...family.items(result)];
        return [...new Map(combined.map((item) => [family.id(item), item])).values()];
      });
      setNextAfter(family.next(result));
    } catch {
      if (expected === generation && read === active)
        setError(family.readError);
    } finally {
      clearDeadline();
      if (read === active) {
        read = undefined;
        setLoading(false);
      }
    }
  }

  function discardPendingRead() {
    read?.abort();
    read = undefined;
    setLoading(false);
  }

  function saved(preset: Profile) {
    discardPendingRead();
    setPresets((previous) => [
      ...previous.filter((item) => family.id(item) !== family.id(preset)),
      preset,
    ]);
    setNotice(family.savedNotice);
    props.onChanged?.();
  }

  async function remove(preset: Profile): Promise<boolean> {
    const operations = props.operations;
    if (!operations || busy()) return false;
    discardPendingRead();
    const expected = generation;
    const active = (mutation = new AbortController());
    const timeout = window.setTimeout(() => active.abort(), 60_000);
    setBusy(true);
    setError(undefined);
    try {
      await family.remove(operations, preset, active.signal);
      if (expected !== generation || mutation !== active) return false;
      if (active.signal.aborted)
        throw new family.MutationError("outcome_unknown");
      setPresets((previous) =>
        previous.filter((item) => family.id(item) !== family.id(preset)),
      );
      props.onChanged?.();
      return true;
    } catch (error) {
      if (expected === generation && mutation === active) {
        setError(
          error instanceof family.MutationError
            ? error.message
            : new family.MutationError("outcome_unknown").message,
        );
      }
      return false;
    } finally {
      window.clearTimeout(timeout);
      if (mutation === active) {
        mutation = undefined;
        setBusy(false);
      }
    }
  }

  function inspectUncertainSave() {
    setNotice(
      "The previous save outcome is unknown. Inspect the saved profiles before creating another; no command was retried.",
    );
    void refresh();
  }
  return {
    presets,
    nextAfter,
    loading,
    busy,
    error,
    notice,
    setError,
    refresh,
    saved,
    remove,
    inspectUncertainSave,
  };
}
