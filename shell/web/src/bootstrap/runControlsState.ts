import {
  RunControlsMutationError,
  type CapabilityPolicySnapshot,
  type ComputerDelegationPolicySnapshot,
  type ResponseConstructionSelectionSnapshot,
  type RunControlsOperations,
  type RunRequestControlsSnapshot,
  type RunRequestControlsSource,
} from "../contracts/agents/runRequestControls";

type ReadOptions = { readonly signal?: AbortSignal };
type PolicyWrite = Parameters<RunControlsOperations["replacePolicy"]>[0];
type SelectionWrite = Parameters<RunControlsOperations["replaceSelection"]>[0];

/** Disposable projections of independent Core controls; no authority is granted here. */
export function createRunControlsState() {
  let authority: RunControlsOperations | undefined;
  let snapshot: RunRequestControlsSnapshot | undefined;
  let disposed = false;
  let replacingAuthority = false;
  const listeners = new Set<() => void>();
  const policy = createProjectionCell<ComputerDelegationPolicySnapshot, PolicyWrite>(
    ownPolicySnapshot,
    (value) => ({ ...value, policy: Object.freeze({ ...value.policy }) }),
    publish,
  );
  const agentPolicy = createProjectionCell<CapabilityPolicySnapshot, PolicyWrite>(
    ownPolicySnapshot,
    (value) => ({ ...value, policy: Object.freeze({ ...value.policy }) }),
    () => {},
    false,
  );
  const selection = createProjectionCell<ResponseConstructionSelectionSnapshot, SelectionWrite>(
    (value) => Object.freeze({ revision: value.revision, operatorProviderIds: ownOperators(value.operatorProviderIds) }),
    (value) => ({ ...value, operatorProviderIds: ownOperators(value.operatorProviderIds) }),
    publish,
  );

  function publish(): void {
    if (replacingAuthority) return;
    const policySnapshot = policy.getSnapshot();
    const selectionSnapshot = selection.getSnapshot();
    const allowance = policySnapshot?.policy.maximum_computer_allowance;
    const lifetime = policySnapshot?.policy.maximum_delegation_lifetime_seconds;
    // The run-request consumer knows its required semantics; the form does not.
    const next: RunRequestControlsSnapshot | undefined = policySnapshot && selectionSnapshot &&
      typeof allowance === "number" && Number.isSafeInteger(allowance) && allowance > 0 &&
      typeof lifetime === "number" && Number.isSafeInteger(lifetime) && lifetime > 0 ? Object.freeze({
      revision: Math.max(policySnapshot.revision ?? 0, selectionSnapshot.revision ?? 0) || null,
      policyRevision: policySnapshot.revision,
      selectionRevision: selectionSnapshot.revision,
      controls: Object.freeze({
        computerAllowance: allowance,
        delegationLifetimeSeconds: lifetime,
        responseOperators: selectionSnapshot.operatorProviderIds,
      }),
    }) : undefined;
    // Both canonical revisions are retained: changing a value back still invalidates a review.
    if (JSON.stringify(snapshot) === JSON.stringify(next)) return;
    snapshot = next;
    for (const listener of [...listeners]) {
      try { listener(); } catch { /* One disposable view cannot block other subscribers. */ }
    }
  }

  const operations: RunControlsOperations = Object.freeze({
    inspectPolicy: policy.inspect,
    replacePolicy: policy.replace,
    inspectAgentPolicy: agentPolicy.inspect,
    replaceAgentPolicy: agentPolicy.replace,
    inspectSelection: selection.inspect,
    replaceSelection: selection.replace,
  });
  const source: RunRequestControlsSource = Object.freeze({
    getSnapshot: () => snapshot,
    async refresh(options: ReadOptions = {}) {
      if (options.signal?.aborted) throw new DOMException("Run controls check cancelled.", "AbortError");
      const captured = authority;
      if (!captured || disposed) throw new Error("Run controls are unavailable.");
      await Promise.all([policy.inspect(options), selection.inspect(options)]);
      if (disposed || authority !== captured || !snapshot) throw new Error("Run controls authority changed.");
      return snapshot;
    },
    subscribe(listener: () => void) {
      if (!disposed) listeners.add(listener);
      return { dispose: () => { listeners.delete(listener); } };
    },
  });

  return {
    source,
    operations,
    setAuthority(next: RunControlsOperations | undefined) {
      if (disposed || authority === next) return;
      authority = next;
      replacingAuthority = true;
      policy.setAuthority(next ? { inspect: next.inspectPolicy, replace: next.replacePolicy } : undefined);
      agentPolicy.setAuthority(next ? { inspect: next.inspectAgentPolicy, replace: next.replaceAgentPolicy } : undefined);
      selection.setAuthority(next ? { inspect: next.inspectSelection, replace: next.replaceSelection } : undefined);
      replacingAuthority = false;
      publish();
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      authority = undefined;
      replacingAuthority = true;
      policy.dispose();
      agentPolicy.dispose();
      selection.dispose();
      replacingAuthority = false;
      publish();
      listeners.clear();
    },
  };
}

/** Policy and response selection have separate mutation, timeout and reconciliation lifecycles. */
function createProjectionCell<Snapshot, Input extends { readonly signal?: AbortSignal }>(
  ownSnapshot: (value: Snapshot) => Snapshot,
  ownInput: (value: Input) => Input,
  onChange: () => void,
  loadOnAuthorityChange = true,
) {
  type Operations = { inspect(options?: ReadOptions): Promise<Snapshot>; replace(options: Input): Promise<Snapshot> };
  let authority: Operations | undefined;
  let snapshot: Snapshot | undefined;
  let generation = 0;
  let disposed = false;
  let pending: Promise<Snapshot> | undefined;
  let readRequest: ReturnType<typeof boundedRequest> | undefined;
  let writing: ReturnType<typeof boundedRequest> | undefined;
  let refreshAfterWrite = false;
  let needsReconciliation = false;

  function publish(next: Snapshot | undefined): void {
    if (JSON.stringify(snapshot) === JSON.stringify(next)) return;
    snapshot = next;
    onChange();
  }
  function current(captured: Operations, epoch: number): boolean {
    return !disposed && authority === captured && generation === epoch;
  }
  function inspectShared(): Promise<Snapshot> {
    if (writing) return Promise.reject(new Error("Run controls are being saved."));
    if (pending) return pending;
    const captured = authority;
    const epoch = generation;
    if (!captured || disposed) return Promise.reject(new Error("Run controls are unavailable."));
    const request = boundedRequest();
    readRequest = request;
    const task = request.wait(Promise.resolve().then(() => {
      if (!current(captured, epoch) || request.signal.aborted) throw new Error("Run controls authority changed.");
      return captured.inspect({ signal: request.signal });
    })).then((result) => {
      if (!current(captured, epoch) || request.signal.aborted || writing) throw new Error("Run controls authority changed.");
      needsReconciliation = false;
      const owned = ownSnapshot(result);
      publish(owned);
      if (!current(captured, epoch)) throw new Error("Run controls authority changed.");
      return owned;
    }).catch((error: unknown) => {
      if (current(captured, epoch)) publish(undefined);
      throw error;
    }).finally(() => {
      request.dispose();
      if (pending === task) { pending = undefined; readRequest = undefined; }
    });
    pending = task;
    return task;
  }

  return {
    getSnapshot: () => snapshot,
    inspect(options: ReadOptions = {}): Promise<Snapshot> {
      return options.signal?.aborted
        ? Promise.reject(new DOMException("Run controls check cancelled.", "AbortError"))
        : waitForSubscriber(inspectShared(), options.signal);
    },
    async replace(options: Input): Promise<Snapshot> {
      const captured = authority;
      if (!captured || disposed) throw new RunControlsMutationError("unavailable");
      if (needsReconciliation) throw new RunControlsMutationError("outcome_unknown");
      if (writing) throw new RunControlsMutationError("unavailable");
      if (options.signal?.aborted) throw new RunControlsMutationError("refused");
      // A write supersedes an earlier read, even if its transport ignores abort.
      const epoch = ++generation;
      readRequest?.abort();
      readRequest = undefined;
      pending = undefined;
      const request = boundedRequest(options.signal);
      writing = request;
      publish(undefined);
      let entered = false;
      try {
        if (!current(captured, epoch) || request.signal.aborted) throw new RunControlsMutationError("refused");
        const input = { ...ownInput(options), signal: request.signal };
        entered = true;
        const result = await request.wait(captured.replace(input));
        if (!current(captured, epoch) || request.signal.aborted) throw new RunControlsMutationError("outcome_unknown");
        const owned = ownSnapshot(result);
        publish(owned);
        if (!current(captured, epoch)) throw new RunControlsMutationError("outcome_unknown");
        return owned;
      } catch (error) {
        if (current(captured, epoch)) publish(undefined);
        const failure = error instanceof RunControlsMutationError ? error
          : new RunControlsMutationError(entered ? "outcome_unknown" : "refused");
        if (failure.state === "outcome_unknown") needsReconciliation = true;
        throw failure;
      } finally {
        request.dispose();
        if (writing === request) writing = undefined;
        if (refreshAfterWrite && !disposed) {
          refreshAfterWrite = false;
          if (authority) void inspectShared().catch(() => undefined);
        }
      }
    },
    setAuthority(next: Operations | undefined) {
      if (disposed || authority === next) return;
      authority = next;
      generation += 1;
      readRequest?.abort();
      readRequest = undefined;
      pending = undefined;
      writing?.abort();
      publish(undefined);
      refreshAfterWrite = loadOnAuthorityChange && writing !== undefined && next !== undefined;
      if (loadOnAuthorityChange && next && !writing) void inspectShared().catch(() => undefined);
    },
    dispose() {
      disposed = true;
      generation += 1;
      authority = undefined;
      readRequest?.abort();
      readRequest = undefined;
      writing?.abort();
      pending = undefined;
      publish(undefined);
    },
  };
}

function ownPolicySnapshot(value: CapabilityPolicySnapshot): CapabilityPolicySnapshot {
  return Object.freeze({ revision: value.revision, policy: Object.freeze({ ...value.policy }),
    policySchema: Object.freeze({ ...value.policySchema,
      required: Object.freeze([...value.policySchema.required]),
      properties: Object.freeze(Object.fromEntries(Object.entries(value.policySchema.properties)
        .map(([key, field]) => [key, Object.freeze({ ...field })]))),
    }),
  });
}

function ownOperators(value: readonly string[] | null): readonly string[] | null {
  return value === null ? null : Object.freeze([...value]);
}
function waitForSubscriber<T>(pending: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return pending;
  return new Promise((resolve, reject) => {
    const abort = () => reject(new DOMException("Run controls check cancelled.", "AbortError"));
    pending.then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
    if (signal.aborted) abort();
    else signal.addEventListener("abort", abort, { once: true });
  });
}
function boundedRequest(signal?: AbortSignal) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  signal?.addEventListener("abort", abort, { once: true });
  if (signal?.aborted) abort();
  const timeout = setTimeout(abort, 15_000);
  return {
    signal: controller.signal,
    abort,
    wait: <T>(pending: Promise<T>) => waitForSubscriber(pending, controller.signal),
    dispose: () => { clearTimeout(timeout); signal?.removeEventListener("abort", abort); },
  };
}
