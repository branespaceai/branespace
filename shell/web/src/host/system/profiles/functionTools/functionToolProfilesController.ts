import { createEffect, createSignal, onCleanup, untrack } from "solid-js";
import { startRequestDeadline } from "../../../../bridge/transport/apiClient";
import {
  FunctionToolProfileMutationError,
  type FunctionToolProfile,
  type FunctionToolProfileOperations,
} from "../../../../contracts/functionTools/functionTools";
import type { ConnectionOperations } from "../../../../contracts/connections/connections";
import type { RemoteToolOperations } from "../../../../contracts/connections/remoteTools";
import type { FunctionToolGrantOperations } from "../../../../contracts/functionTools/functionToolGrants";

export interface FunctionToolProfileServices {
  readonly profiles: FunctionToolProfileOperations | undefined;
  readonly remoteTools: RemoteToolOperations | undefined;
  readonly connections: ConnectionOperations | undefined;
  readonly grants?: FunctionToolGrantOperations;
}

export function createFunctionToolProfilesController(props: {
  readonly operations: FunctionToolProfileOperations | undefined;
  readonly onChanged?: () => void;
}) {
  const [presets, setPresets] = createSignal<readonly FunctionToolProfile[]>(
    [],
  );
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
      const result = await operations.listFunctionToolProfiles({
        limit: 50,
        afterPresetId: append ? nextAfter()! : undefined,
        signal: active.signal,
      });
      if (expected !== generation || read !== active || active.signal.aborted)
        return;
      setPresets((previous) =>
        append
          ? [
              ...new Map(
                [...previous, ...result.presets].map((item) => [
                  item.presetId,
                  item,
                ]),
              ).values(),
            ]
          : result.presets,
      );
      setNextAfter(result.nextAfterPresetId);
    } catch {
      if (expected === generation && read === active)
        setError(
          "Function-tool profiles could not be read. Refresh to inspect their saved state.",
        );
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

  function saved(preset: FunctionToolProfile) {
    discardPendingRead();
    setPresets((previous) => [
      ...previous.filter((item) => item.presetId !== preset.presetId),
      preset,
    ]);
    setNotice(
      "Profile saved. Core will check its bindings and permissions before a Run.",
    );
    props.onChanged?.();
  }

  async function remove(preset: FunctionToolProfile): Promise<boolean> {
    const operations = props.operations;
    if (!operations || busy()) return false;
    discardPendingRead();
    const expected = generation;
    const active = (mutation = new AbortController());
    const timeout = window.setTimeout(() => active.abort(), 60_000);
    setBusy(true);
    setError(undefined);
    try {
      await operations.deleteFunctionToolProfile({
        presetId: preset.presetId,
        expectedRevision: preset.revision,
        signal: active.signal,
      });
      if (expected !== generation || mutation !== active) return false;
      if (active.signal.aborted)
        throw new FunctionToolProfileMutationError("outcome_unknown");
      setPresets((previous) =>
        previous.filter((item) => item.presetId !== preset.presetId),
      );
      props.onChanged?.();
      return true;
    } catch (error) {
      if (expected === generation && mutation === active) {
        setError(
          error instanceof FunctionToolProfileMutationError
            ? error.message
            : new FunctionToolProfileMutationError("outcome_unknown").message,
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
export type FunctionToolProfilesController = ReturnType<
  typeof createFunctionToolProfilesController
>;
