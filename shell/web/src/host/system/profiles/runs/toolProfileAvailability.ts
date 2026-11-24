import { createEffect, createSignal, onCleanup } from "solid-js";
import type { RunRequestControlsSnapshot, RunRequestControlsSource } from "../../../../contracts/agents/runRequestControls";
import type { FunctionToolProfile } from "../../../../contracts/functionTools/functionTools";
import { FunctionToolCatalogReadinessError, FunctionToolProfileToolsChangedError, type FunctionToolGrantOperations } from "../../../../contracts/functionTools/functionToolGrants";

export type ToolProfileAccess =
  | { state: "checking" | "available" | "tools_changed" | "catalog_expired" | "reload_shell" | "unknown" }
  | { state: "on_demand"; lastReviewedPending: number | null }
  | { state: "needs_permission"; count?: number };

export function needsToolAccessCheck(profile: FunctionToolProfile) {
  return profile.status === "active" && profile.availability === "indeterminate" &&
    profile.availabilityReason === "function_tool_run_review_required";
}

/** Observe current access one profile at a time. Catalog discovery belongs to explicit review. */
export function createToolProfileAvailability(props: {
  readonly profiles: readonly FunctionToolProfile[];
  readonly operations?: FunctionToolGrantOperations;
  readonly controls?: RunRequestControlsSource;
  readonly paused: boolean;
}) {
  const [results, setResults] = createSignal<ReadonlyMap<string, ToolProfileAccess>>(new Map());
  const key = (profile: FunctionToolProfile) => `${profile.presetId}/${profile.revision}`;
  createEffect(() => {
    const profiles = props.profiles.filter(needsToolAccessCheck);
    const operations = props.operations;
    const inspect = operations?.inspectFunctionToolAccessStatus;
    const source = props.controls;
    if (props.paused) return;
    function reset(state: "checking" | "reload_shell" | "unknown") {
      setResults(new Map(profiles.map(profile => [key(profile), { state }])));
    }
    if (!profiles.length || !operations || !source) { reset("unknown"); return; }
    if (!inspect) { reset("reload_shell"); return; }
    const lifetime = new AbortController();
    let batch: AbortController | undefined;
    let controlsLoaded = false;
    const check = async (snapshot: RunRequestControlsSnapshot | undefined) => {
      batch?.abort();
      const current = new AbortController();
      batch = current;
      if (!snapshot) { reset("unknown"); return; }
      reset("checking");
      const { computerAllowance, delegationLifetimeSeconds } = snapshot.controls;
      for (const profile of profiles) {
        if (current.signal.aborted) return;
        const signal = AbortSignal.any([current.signal, AbortSignal.timeout(60_000)]);
        let access: ToolProfileAccess;
        try {
          const status = await inspect({ presetId: profile.presetId, expectedRevision: profile.revision,
            computerAllowance, delegationLifetimeSeconds, signal });
          signal.throwIfAborted();
          const pending = typeof status === "number" ? status : status.lastReviewedPending;
          if (pending === 0) access = { state: "available" };
          else if (typeof status === "number") access = { state: "needs_permission", count: status };
          else access = { state: "on_demand", lastReviewedPending: status.lastReviewedPending };
        } catch (error) {
          if (error instanceof FunctionToolProfileToolsChangedError) access = { state: "tools_changed" };
          else if (error instanceof FunctionToolCatalogReadinessError && error.state === "expired") access = { state: "catalog_expired" };
          else access = { state: "unknown" };
        }
        if (current.signal.aborted) return;
        setResults(previous => new Map(previous).set(key(profile), access));
      }
    };
    reset("checking");
    const subscription = source.subscribe(() => { if (controlsLoaded) void check(source.getSnapshot()); });
    const signal = AbortSignal.any([lifetime.signal, AbortSignal.timeout(15_000)]);
    void source.refresh({ signal }).then(() => {
      if (lifetime.signal.aborted) return;
      controlsLoaded = true;
      void check(signal.aborted ? undefined : source.getSnapshot());
    }, () => {
      if (!lifetime.signal.aborted) { controlsLoaded = true; reset("unknown"); }
    });
    onCleanup(() => { lifetime.abort(); batch?.abort(); subscription.dispose(); });
  });
  return (profile: FunctionToolProfile) => results().get(key(profile));
}
