import { createEffect, createSignal, onCleanup, untrack } from "solid-js";
import { startRequestDeadline } from "../../../../bridge/transport/apiClient";
import {
  RoutingProfileMutationError,
  type RoutingProfile,
  type RoutingProfileOperations,
} from "../../../../contracts/routing/routingProfiles";
export function createRoutingProfilesController(props: {
  readonly operations: RoutingProfileOperations | undefined;
  readonly onChanged?: () => void;
}) {
  const [presets, setPresets] = createSignal<readonly RoutingProfile[]>(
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
      const result = await operations.listProfiles({
        limit: 50,
        afterProfileId: append ? nextAfter()! : undefined,
        signal: active.signal,
      });
      if (expected !== generation || read !== active || active.signal.aborted)
        return;
      setPresets((previous) =>
        append
          ? [
              ...new Map(
                [...previous, ...result.profiles].map((item) => [
                  item.profileId,
                  item,
                ]),
              ).values(),
            ]
          : result.profiles,
      );
      setNextAfter(result.nextAfterProfileId);
    } catch {
      if (expected === generation && read === active)
        setError(
          "Router profiles could not be read. Refresh to inspect their saved state.",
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

  function saved(preset: RoutingProfile) {
    discardPendingRead();
    setPresets((previous) => [
      ...previous.filter((item) => item.profileId !== preset.profileId),
      preset,
    ]);
    setNotice(
      "Profile saved. Review routing access and the destination profiles before sending.",
    );
    props.onChanged?.();
  }

  async function remove(preset: RoutingProfile): Promise<boolean> {
    const operations = props.operations;
    if (!operations || busy()) return false;
    discardPendingRead();
    const expected = generation;
    const active = (mutation = new AbortController());
    const timeout = window.setTimeout(() => active.abort(), 60_000);
    setBusy(true);
    setError(undefined);
    try {
      await operations.deleteProfile({
        profileId: preset.profileId,
        expectedRevision: preset.revision,
        signal: active.signal,
      });
      if (expected !== generation || mutation !== active) return false;
      if (active.signal.aborted)
        throw new RoutingProfileMutationError("outcome_unknown");
      setPresets((previous) =>
        previous.filter((item) => item.profileId !== preset.profileId),
      );
      props.onChanged?.();
      return true;
    } catch (error) {
      if (expected === generation && mutation === active) {
        setError(
          error instanceof RoutingProfileMutationError
            ? error.message
            : new RoutingProfileMutationError("outcome_unknown").message,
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
export type RoutingProfilesController = ReturnType<
  typeof createRoutingProfilesController
>;
