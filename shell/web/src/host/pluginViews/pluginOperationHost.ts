import { isWorkspaceAppVersion } from "../../contracts/plugins/pluginViews";
import type { JsonValue } from "../../contracts/plugins/pluginSettings";
import type { PluginViewOperation, PluginViewOperationResult, PluginViewOperations, PluginViewTypeDescriptor } from "../../contracts/plugins/pluginViews";
import { samePluginViewCoordinate } from "../../bridge/plugins/pluginViewClient";
import { confirmPluginOperation } from "./operationConfirmation";
import { canonicalJsonV1Bytes, type CanonicalJsonValue } from "../../presenter/canonicalJson";

interface MemoryTarget {
  readonly memory_id: string;
  readonly memory_scope_id: string;
  readonly expected_revision: number;
  readonly text: string;
}
export interface PendingMemoryForget {
  readonly key: string;
  readonly text: string;
  readonly operationId: string;
}
export interface ContextualPluginOperation {
  readonly actionId: string;
  readonly operationId: string;
  readonly outcome: "in_progress" | PluginViewOperationResult["outcome"];
}
export interface OutstandingContextualPluginOperation extends ContextualPluginOperation {
  readonly declaringPluginId: string;
  readonly viewTypeId: string;
  readonly title: string;
}
interface ViewState {
  readonly view: PluginViewTypeDescriptor;
  readonly items: Map<string, MemoryTarget>;
  readonly pending: Map<string, { actionId: string; target: MemoryTarget; operationId: string; uncertain: boolean }>;
  readonly contextualActions: Map<string, ContextualPluginOperation>;
}

/** Host custody survives closing a frame, until its exact release or session ends. */
export class PluginOperationHost {
  readonly #states = new Map<string, ViewState>();
  #busy = false;

  constructor(readonly options: {
    authority: () => PluginViewOperations | undefined;
    onPendingChanged: () => void;
    confirm?: typeof confirmPluginOperation;
  }) {}

  forView(view: PluginViewTypeDescriptor, isCurrent?: () => Promise<boolean>) {
    return { invoke: (operationId: string, payload: Readonly<Record<string, JsonValue>>, signal: AbortSignal) =>
      this.invoke(view, operationId, payload, signal, isCurrent) };
  }

  pending(view: PluginViewTypeDescriptor): readonly PendingMemoryForget[] {
    return [...this.state(view).pending].filter(([, item]) => item.uncertain)
      .map(([key, item]) => ({ key, text: item.target.text, operationId: item.operationId }));
  }

  /** Frame lifetime cannot erase a dispatched contextual operation's status. */
  contextualActions(view: PluginViewTypeDescriptor): readonly ContextualPluginOperation[] {
    return [...this.state(view).contextualActions.values()];
  }

  /** Current renderer eligibility cannot retire an already dispatched effect. */
  outstandingContextualActions(): readonly OutstandingContextualPluginOperation[] {
    return [...this.#states.values()].flatMap((state) =>
      [...state.contextualActions.values()].filter(outstanding).map((action) => ({
        ...action, declaringPluginId: state.view.declaringPluginId,
        viewTypeId: state.view.viewTypeId, title: state.view.title,
      })));
  }

  retry(view: PluginViewTypeDescriptor, key: string, signal: AbortSignal): Promise<PluginViewOperationResult> {
    const item = this.state(view).pending.get(key);
    if (!item) return Promise.resolve({ outcome: "refused" });
    const { memory_id, memory_scope_id, expected_revision } = item.target;
    return this.invoke(view, item.operationId, { memory_id, memory_scope_id, expected_revision }, signal);
  }

  reconcile(views: readonly PluginViewTypeDescriptor[]) {
    for (const [key, state] of this.#states) {
      if (!views.some((view) => samePluginViewCoordinate(view, state.view)) &&
          ![...state.contextualActions.values()].some(outstanding)) this.#states.delete(key);
    }
    this.options.onPendingChanged();
  }

  clear() {
    for (const [key, state] of this.#states) {
      if (![...state.contextualActions.values()].some(outstanding)) this.#states.delete(key);
    }
    this.options.onPendingChanged();
  }

  private state(view: PluginViewTypeDescriptor): ViewState {
    const key = JSON.stringify([view.declaringPluginId, view.viewTypeId, view.declarationDigest,
      view.manifestDigest, view.activationLifecycleRevision, view.runtimeArtifactRevision]);
    let state = this.#states.get(key);
    if (!state) {
      state = { view, items: new Map(), pending: new Map(), contextualActions: new Map() };
      this.#states.set(key, state);
    }
    return state;
  }

  private async invoke(view: PluginViewTypeDescriptor, operationId: string, payload: Readonly<Record<string, JsonValue>>, signal: AbortSignal, isCurrent?: () => Promise<boolean>): Promise<PluginViewOperationResult> {
    const authority = this.options.authority();
    const operation = view.operationAccess?.find((item) => item.operationId === operationId);
    if ((view.bridgeVersion !== 2 && view.bridgeVersion !== 3 && !isWorkspaceAppVersion(view.bridgeVersion)) || !authority?.invokePluginViewOperation || !operation || signal.aborted) return { outcome: "refused" };
    if (view.bridgeVersion === 3 && !await currentContext(isCurrent)) return { outcome: "refused" };
    const memoryQuery = memoryContract(operation, "memory.items.query.v1");
    const memoryForget = memoryContract(operation, "memory.item.forget.v1");
    if (!memoryQuery && this.#busy) return { outcome: "refused" };
    const state = this.state(view);
    let contextualKey: string | undefined;
    try {
      if (view.bridgeVersion === 3) contextualKey = new TextDecoder().decode(
        canonicalJsonV1Bytes([operationId, payload] as CanonicalJsonValue));
    } catch { return { outcome: "refused" }; }
    // An unresolved effect is inspected in the trusted host; remounting must
    // never turn the same proposal into an implicit second dispatch.
    if (contextualKey && state.contextualActions.get(contextualKey)?.outcome === "outcome_unknown") {
      return { outcome: "outcome_unknown" };
    }
    if (contextualKey && !state.contextualActions.has(contextualKey) && state.contextualActions.size >= 16) {
      const retired = [...state.contextualActions].find(([, action]) =>
        action.outcome !== "in_progress" && action.outcome !== "outcome_unknown");
      if (retired) state.contextualActions.delete(retired[0]);
      else {
        return { outcome: "refused" };
      }
    }
    if (!memoryQuery) this.#busy = true;
    let actionId: string = crypto.randomUUID();
    let request = payload;
    let pendingKey: string | undefined;
    let pendingTarget: MemoryTarget | undefined;
    let dispatched = false;
    try {
      let detail = JSON.stringify(payload, null, 2);
      if (memoryForget) {
        if (Object.keys(payload).sort().join(",") !== "expected_revision,memory_id,memory_scope_id") return { outcome: "refused" };
        const key = targetKey(payload);
        const target = state.pending.get(key)?.target ?? state.items.get(key);
        if (!target || (!state.pending.has(key) && state.pending.size >= 8)) return { outcome: "refused" };
        pendingKey = key;
        pendingTarget = target;
        actionId = state.pending.get(key)?.actionId ?? actionId;
        detail = target.text;
        request = { schema_version: 1, action_id: actionId, memory_id: target.memory_id,
          memory_scope_id: target.memory_scope_id, expected_revision: target.expected_revision };
      }
      if (!memoryQuery && !await (this.options.confirm ?? confirmPluginOperation)({
        view, operation, detail, signal,
        ...(memoryForget ? { explanation: "Remove this exact revision from active recall. Private historical records may remain; this is not physical erasure. An uncertain action can be explicitly reconciled with the same identity." } : {}),
      })) return { outcome: "cancelled" };
      if (signal.aborted || this.options.authority() !== authority) return { outcome: "refused" };
      const current = await authority.listPluginViewTypes({ signal });
      if (signal.aborted || this.options.authority() !== authority ||
          !current.viewTypes.some((item) => samePluginViewCoordinate(item, view))) return { outcome: "refused" };
      if (view.bridgeVersion === 3 && !await currentContext(isCurrent)) return { outcome: "refused" };
      if (signal.aborted || this.options.authority() !== authority) return { outcome: "refused" };
      if (pendingKey && pendingTarget && !state.pending.has(pendingKey)) {
        state.pending.set(pendingKey, { actionId, operationId, target: pendingTarget, uncertain: false });
      }
      const execution = new AbortController();
      const abort = () => execution.abort();
      if (view.bridgeVersion !== 3) signal.addEventListener("abort", abort, { once: true });
      const timer = window.setTimeout(abort, 15_000);
      let result: PluginViewOperationResult;
      try {
        dispatched = true;
        if (contextualKey) {
          state.contextualActions.set(contextualKey, { actionId, operationId, outcome: "in_progress" });
          this.options.onPendingChanged();
        }
        result = await authority.invokePluginViewOperation({ view, operationId, actionId, payload: request, signal: execution.signal });
      } finally {
        window.clearTimeout(timer);
        signal.removeEventListener("abort", abort);
      }
      if (this.options.authority() !== authority || (view.bridgeVersion !== 3 && signal.aborted)) throw new Error();
      if (view.bridgeVersion === 3 && !await currentContext(isCurrent)) throw new Error();
      if (contextualKey) {
        state.contextualActions.set(contextualKey, { actionId, operationId, outcome: result.outcome });
        this.options.onPendingChanged();
      }
      if (memoryQuery && result.outcome === "completed") {
        const response = object(result.result);
        if (!Array.isArray(response?.items)) throw new TypeError();
        state.items.clear();
        for (const value of response.items) {
          const item = object(value);
          if (!item || typeof item.memory_id !== "string" || typeof item.memory_scope_id !== "string" ||
              typeof item.revision !== "number" || typeof item.text !== "string") throw new TypeError();
          const target = { memory_id: item.memory_id, memory_scope_id: item.memory_scope_id,
            expected_revision: item.revision, text: item.text };
          state.items.set(targetKey(target), target);
        }
      }
      if (pendingKey) {
        const pending = state.pending.get(pendingKey)!;
        if (result.outcome === "outcome_unknown") pending.uncertain = true;
        // A refused retry says nothing about the earlier uncertain effect.
        else if (result.outcome === "completed" || !pending.uncertain) state.pending.delete(pendingKey);
        this.options.onPendingChanged();
      }
      return result;
    } catch {
      if (contextualKey && dispatched) {
        state.contextualActions.set(contextualKey, { actionId, operationId, outcome: "outcome_unknown" });
        this.options.onPendingChanged();
      }
      if (pendingKey && dispatched) {
        const pending = state.pending.get(pendingKey);
        if (pending) pending.uncertain = true;
        this.options.onPendingChanged();
      }
      return { outcome: dispatched && !memoryQuery ? "outcome_unknown" : "refused" };
    } finally {
      if (!memoryQuery) this.#busy = false;
    }
  }
}

function memoryContract(operation: PluginViewOperation, contractId: string): boolean {
  return operation.contractReference.stewardPluginId === "ai.branespace.core.memory" && operation.contractReference.contractId === contractId;
}
function outstanding(action: ContextualPluginOperation): boolean {
  return action.outcome === "in_progress" || action.outcome === "outcome_unknown";
}
async function currentContext(isCurrent: (() => Promise<boolean>) | undefined): Promise<boolean> {
  try { return isCurrent !== undefined && await isCurrent(); }
  catch { return false; }
}
function object(value: JsonValue | undefined): Record<string, JsonValue> | undefined {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, JsonValue> : undefined;
}
function targetKey(value: Readonly<Record<string, JsonValue>> | MemoryTarget): string {
  return JSON.stringify([value.memory_id, value.memory_scope_id, value.expected_revision]);
}
