import type {
  AgenticRunDefaultsOperations,
  AgenticRunDefaultsSnapshot,
  AgenticRunDefaultsSource,
} from "../contracts/agents/agenticRunDefaults";
import { AgenticRunDefaultsMutationError } from "../contracts/agents/agenticRunDefaults";

/** A disposable projection of Core settings; never permission or durable truth. */
export function createAgenticRunDefaultsState() {
  let authority: AgenticRunDefaultsOperations | undefined;
  let snapshot: AgenticRunDefaultsSnapshot | undefined;
  let generation = 0;
  let disposed = false;
  let pending: Promise<AgenticRunDefaultsSnapshot> | undefined;
  let readRequest: ReturnType<typeof boundedRequest> | undefined;
  let writing: ReturnType<typeof boundedRequest> | undefined;
  let refreshAfterWrite = false;
  let needsReconciliation = false;
  const listeners = new Set<() => void>();

  function publish(next: AgenticRunDefaultsSnapshot | undefined): void {
    if (JSON.stringify(snapshot) === JSON.stringify(next)) return;
    snapshot = next === undefined ? undefined : ownSnapshot(next);
    for (const listener of [...listeners]) {
      try { listener(); } catch { /* One disposable view cannot block other subscribers. */ }
    }
  }

  function current(captured: AgenticRunDefaultsOperations, epoch: number): boolean {
    return !disposed && authority === captured && generation === epoch;
  }

  function inspect(): Promise<AgenticRunDefaultsSnapshot> {
    if (writing) return Promise.reject(new Error("Agentic settings are being saved."));
    if (pending) return pending;
    const captured = authority;
    const epoch = generation;
    if (!captured || disposed) return Promise.reject(new Error("Agentic settings are unavailable."));
    const request = boundedRequest();
    readRequest = request;
    const task = request.wait(Promise.resolve().then(() => {
      if (!current(captured, epoch) || request.signal.aborted) throw new Error("Agentic settings authority changed.");
      return captured.inspectAgenticRunDefaults({ signal: request.signal });
    }))
      .then((result) => {
        if (!current(captured, epoch) || request.signal.aborted || writing) throw new Error("Agentic settings authority changed.");
        needsReconciliation = false;
        const owned = ownSnapshot(result);
        publish(owned);
        if (!current(captured, epoch)) throw new Error("Agentic settings authority changed.");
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

  const source: AgenticRunDefaultsSource = Object.freeze({
    getSnapshot: () => snapshot,
    refresh: (options: { signal?: AbortSignal } = {}) => options.signal?.aborted
      ? Promise.reject(new DOMException("Settings check cancelled.", "AbortError"))
      : waitForSubscriber(inspect(), options.signal),
    subscribe(listener: () => void) {
      if (!disposed) listeners.add(listener);
      return { dispose: () => { listeners.delete(listener); } };
    },
  });

  const operations: AgenticRunDefaultsOperations = Object.freeze({
    inspectAgenticRunDefaults: (options: { signal?: AbortSignal } = {}) => source.refresh(options),
    async replaceAgenticRunDefaults(options: Parameters<AgenticRunDefaultsOperations["replaceAgenticRunDefaults"]>[0]) {
      const captured = authority;
      if (!captured || disposed) throw new AgenticRunDefaultsMutationError("unavailable");
      if (needsReconciliation) throw new AgenticRunDefaultsMutationError("outcome_unknown");
      if (writing) throw new AgenticRunDefaultsMutationError("unavailable");
      if (options.signal?.aborted) throw new AgenticRunDefaultsMutationError("refused");
      // A settings write supersedes an earlier read, even if its transport ignores abort.
      const epoch = ++generation;
      readRequest?.abort();
      readRequest = undefined;
      pending = undefined;
      const request = boundedRequest(options.signal);
      writing = request;
      publish(undefined);
      let entered = false;
      try {
        if (!current(captured, epoch) || request.signal.aborted) throw new AgenticRunDefaultsMutationError("refused");
        const input = { ...options, defaults: ownSnapshot({ revision: options.expectedRevision, defaults: options.defaults }).defaults,
          signal: request.signal };
        entered = true;
        const result = await request.wait(captured.replaceAgenticRunDefaults(input));
        if (!current(captured, epoch) || request.signal.aborted) throw new AgenticRunDefaultsMutationError("outcome_unknown");
        const owned = ownSnapshot(result);
        publish(owned);
        if (!current(captured, epoch)) throw new AgenticRunDefaultsMutationError("outcome_unknown");
        return owned;
      } catch (error) {
        if (current(captured, epoch)) publish(undefined);
        const failure = error instanceof AgenticRunDefaultsMutationError ? error
          : new AgenticRunDefaultsMutationError(entered ? "outcome_unknown" : "refused");
        if (failure.state === "outcome_unknown") needsReconciliation = true;
        throw failure;
      } finally {
        request.dispose();
        if (writing === request) writing = undefined;
        if (refreshAfterWrite && !disposed) {
          refreshAfterWrite = false;
          if (authority) void inspect().catch(() => undefined);
        }
      }
    },
  });

  return {
    source,
    operations,
    setAuthority(next: AgenticRunDefaultsOperations | undefined) {
      if (disposed || authority === next) return;
      authority = next;
      generation += 1;
      readRequest?.abort();
      readRequest = undefined;
      pending = undefined;
      writing?.abort();
      publish(undefined);
      refreshAfterWrite = writing !== undefined && next !== undefined;
      if (next && !writing) void inspect().catch(() => undefined);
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
      listeners.clear();
    },
  };
}

function waitForSubscriber<T>(pending: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return pending;
  return new Promise((resolve, reject) => {
    const abort = () => reject(new DOMException("Settings check cancelled.", "AbortError"));
    pending.then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
    if (signal.aborted) abort();
    else signal.addEventListener("abort", abort, { once: true });
  });
}

function ownSnapshot(value: AgenticRunDefaultsSnapshot): AgenticRunDefaultsSnapshot {
  return Object.freeze({ revision: value.revision, defaults: Object.freeze({ ...value.defaults,
    responseOperators: value.defaults.responseOperators === null ? null : Object.freeze([...value.defaults.responseOperators]),
  }) });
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
