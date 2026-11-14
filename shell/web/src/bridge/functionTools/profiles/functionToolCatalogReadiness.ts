import {
  FunctionToolCatalogReadinessError,
  type FunctionToolGrantOperations,
} from "../../../contracts/functionTools/functionToolGrants";
import {
  RemoteCatalogAccessReviewError, RemoteToolMutationError,
  type RemoteCatalogAccess, type RemoteCatalogOperation,
  type RemoteTarget,
} from "../../../contracts/connections/remoteTools";
import { createFunctionToolProfileOperations } from "./functionToolClient";
import {
  functionToolOpaqueId,
  functionToolProfileId,
  functionToolRevision,
} from "./functionToolResponses";
import { createRemoteToolOperations } from "../../connections/remoteToolClient";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";

const STEP_MS = 120_000;
const PREFLIGHT_MS = 300_000;
const READINESS_MARGIN_MS = 60_000;
const SEND_HINT_MS = 60_000;
type Request = Parameters<FunctionToolGrantOperations["refreshFunctionToolCatalogs"]>[0];

/** Explicit host action only. Ordinary grant inspection never calls this owner. */
export function createFunctionToolCatalogReadiness(
  client: TrustedRouteClient,
  currentPresenterId: () => string,
): Pick<FunctionToolGrantOperations, "refreshFunctionToolCatalogs"> {
  const profiles = createFunctionToolProfileOperations(client);
  const remote = createRemoteToolOperations(client);
  // A lost response has no attributable operation id. Keep its request key;
  // an arbitrary later target operation cannot prove this call settled.
  const unknown = new Map<string, string>();
  const preparations = new Map<string, {
    promise: Promise<void>;
    request: AbortController;
    subscribers: number;
    settled: boolean;
    started: boolean;
  }>();
  let preparationTail = Promise.resolve();
  let pendingCount = 0;
  // One bounded UI hint, never a permission or catalog witness for Core. Its
  // original wall and monotonic deadlines cannot be renewed by another Send.
  let recent: { key: string; observedAt: number; expiresAt: number; until: number } | undefined;

  return {
    async refreshFunctionToolCatalogs(options: Request) {
      if (options.signal?.aborted) throw new DOMException("Tool refresh cancelled.", "AbortError");
      let presetId: string, expected: string, presenter: string;
      try {
        presetId = functionToolProfileId(options.presetId);
        expected = functionToolRevision(options.expectedRevision);
        presenter = functionToolOpaqueId(currentPresenterId());
      } catch {
        throw new FunctionToolCatalogReadinessError("unavailable");
      }
      const key = JSON.stringify([presenter, presetId, expected]);
      if (options.reuseRecentReadiness === true && pendingCount === 0 && unknown.size === 0 &&
          recent?.key === key && performance.now() < recent.until &&
          Date.now() >= recent.observedAt && Date.now() + READINESS_MARGIN_MS < recent.expiresAt) return;
      let preparation = preparations.get(key);
      if (!preparation) {
        recent = undefined;
        if (pendingCount >= 16) throw new FunctionToolCatalogReadinessError("unavailable");
        pendingCount += 1;
        const cutoff = performance.now() + PREFLIGHT_MS;
        const pending = { promise: undefined! as Promise<void>, request: new AbortController(),
          subscribers: 0, settled: false, started: false };
        // Only in-flight preparations for one exact presenter/profile revision
        // coalesce. Different profiles serialize because their remote targets
        // may overlap; each reads current metadata before any new dispatch.
        pending.promise = preparationTail.then(() => {
          pending.started = true;
          return prepare({ presetId, expectedRevision: expected, signal: pending.request.signal }, presenter, cutoff)
            .then((hint) => { recent = { key, ...hint }; });
        }).catch((error) => {
          recent = undefined;
          throw error;
        }).finally(() => {
          pendingCount -= 1;
          pending.settled = true;
          if (preparations.get(key) === pending) preparations.delete(key);
        });
        preparationTail = pending.promise.catch(() => undefined);
        preparations.set(key, pending);
        preparation = pending;
      }
      preparation.subscribers += 1;
      let subscribed = true;
      const release = () => {
        if (!subscribed) return;
        subscribed = false;
        preparation.subscribers -= 1;
        if (!preparation.subscribers && !preparation.settled) {
          preparation.request.abort();
          // A cancelled queued check did not dispatch. A later explicit Send
          // needs its own check; the abandoned queue slot stays counted until
          // settlement so cancellation cannot grow the bounded queue.
          if (!preparation.started && preparations.get(key) === preparation) preparations.delete(key);
        }
      };
      try {
        await waitForPreparation(preparation.promise, options.signal, () => {
          release();
          // The last waiter retains the dispatch outcome when cancellation
          // interrupts a POST. A queued action has not performed any effect.
          return !preparation.subscribers && preparation.started ? preparation.promise : undefined;
        });
      } finally {
        release();
      }
    },
  };

  async function prepare(options: Request, presenter: string, cutoff: number) {
    const presetId = options.presetId, expected = options.expectedRevision;
    const observedAt = Date.now(), startedAt = performance.now();
    let recoveryTarget: RemoteTarget | undefined;
    function fence() {
      if (options.signal?.aborted)
        throw new DOMException("Tool refresh cancelled.", "AbortError");
      if (currentPresenterId() !== presenter || performance.now() >= cutoff)
        throw new FunctionToolCatalogReadinessError("unavailable");
    }
    async function step<T>(work: (signal: AbortSignal) => Promise<T>): Promise<T> {
      fence();
      const controller = new AbortController();
      const abort = () => controller.abort();
      options.signal?.addEventListener("abort", abort, { once: true });
      const timeout = setTimeout(abort, Math.min(STEP_MS, cutoff - performance.now()));
      let rejectAbort!: () => void;
      const stopped = new Promise<never>((_, reject) => {
        rejectAbort = () => reject(new DOMException("Tool refresh interrupted.", "AbortError"));
        controller.signal.addEventListener("abort", rejectAbort, { once: true });
      });
      try {
        const result = await Promise.race([work(controller.signal), stopped]);
        fence();
        return result;
      } finally {
        clearTimeout(timeout);
        options.signal?.removeEventListener("abort", abort);
        controller.signal.removeEventListener("abort", rejectAbort);
      }
    }
    async function profile() {
      const result = await step((signal) => profiles.inspectFunctionToolProfile({ presetId, signal }));
      if (result.presetId !== presetId || result.revision !== expected || result.status !== "active")
        throw new FunctionToolCatalogReadinessError("conflict");
      return result;
    }
    try {
      const before = await profile();
      const targets = new Map<string, RemoteTarget>();
      const freshnessDeadlines: number[] = [];
      for (const binding of before.functionToolBindings) {
        if (binding.sourceClass !== "remote_mcp") continue;
        if (binding.connectionId === null)
          throw new FunctionToolCatalogReadinessError("unavailable");
        const target = { sourceId: binding.sourceId, connectionId: binding.connectionId };
        targets.set(JSON.stringify(target), target);
      }
      for (const [targetKey, target] of targets) {
        recoveryTarget = target;
        let priorReview: RemoteCatalogAccess | undefined;
        for (let reviewAttempt = 0; reviewAttempt < 2; reviewAttempt += 1) {
          const latest = await step((signal) => remote.inspectLatestRemoteCatalog({ ...target, signal }));
          if (fresh(latest.operation)) {
            // A NEW readiness check may use independently admitted metadata,
            // without attributing this observation to an earlier lost POST.
            unknown.delete(targetKey);
            freshnessDeadlines.push(latest.operation!.expiresAtEpochMs!);
            break;
          }
          if (unknown.has(targetKey) || (latest.operation !== null &&
            (!["observed", "rejected"].includes(latest.operation.status) ||
              latest.operation.dispatchStatus === "unknown")))
            throw new FunctionToolCatalogReadinessError("outcome_unknown", unknown.get(targetKey));
          if (latest.operation?.diagnosticCode === "credential_reflection_blocked")
            throw new FunctionToolCatalogReadinessError("unavailable");
          const access = await step((signal) => remote.reviewRemoteCatalogAccess({ ...target, signal }));
          if (access.grantStatus !== "active" || access.grantRevision === null)
            throw new FunctionToolCatalogReadinessError("authorization_required");
          if (access.expiresInSeconds <= 0)
            throw new FunctionToolCatalogReadinessError("unavailable");
          if (priorReview !== undefined && (
            access.selectionRevision !== priorReview.selectionRevision ||
            access.grantRevision !== priorReview.grantRevision ||
            access.authorityScopeDigest !== priorReview.authorityScopeDigest
          )) throw new FunctionToolCatalogReadinessError("conflict");
          await profile();
          fence();
          if (unknown.size >= 32)
            throw new FunctionToolCatalogReadinessError("unavailable");
          const idempotencyKey = crypto.randomUUID();
          let result: RemoteCatalogOperation;
          let dispatched = false;
          try {
            result = await step((signal) => {
              dispatched = true;
              return remote.discoverRemoteCatalog({
                ...target, signal, idempotencyKey,
                requirementId: access.requirementId,
                expectedSelectionRevision: access.selectionRevision,
                expectedGrantRevision: access.grantRevision!,
              });
            });
          } catch (error) {
            if (!dispatched) throw error;
            if (error instanceof RemoteToolMutationError && error.reason === "oauth_recovery_required") {
              // Core proved no catalog operation was issued. Preserve the
              // credential uncertainty with its owner, without latching a
              // fictitious unknown catalog dispatch after sign-in recovery.
              throw new FunctionToolCatalogReadinessError("oauth_recovery_required");
            }
            if (reviewAttempt === 0 && error instanceof RemoteToolMutationError &&
              error.outcome === "conflict" && error.reason === "review_expired_after_refresh") {
              // Core proved OAuth renewal settled and no catalog operation was
              // issued. Read a fresh review for the SAME authority; never retry a
              // lost response or enlarge the original preparation budget.
              priorReview = access;
              continue;
            }
            if (error instanceof RemoteToolMutationError && error.outcome !== "outcome_unknown")
              throw new FunctionToolCatalogReadinessError(error.outcome === "conflict" ? "conflict" : "unavailable");
            unknown.set(targetKey, idempotencyKey);
            throw new FunctionToolCatalogReadinessError("outcome_unknown", idempotencyKey);
          }
          if (!fresh(result)) {
            // This exact command's confirmed rollback proves it never started.
            // Pending latest-operation metadata and lost responses cannot do so.
            if (result.status === "unavailable" && result.dispatchStatus === "not_started")
              throw new FunctionToolCatalogReadinessError("unavailable");
            if (result.dispatchStatus === "unknown" ||
              (result.status !== "rejected" && result.status !== "observed")) {
              unknown.set(targetKey, idempotencyKey);
              throw new FunctionToolCatalogReadinessError("outcome_unknown", idempotencyKey);
            }
            throw new FunctionToolCatalogReadinessError("unavailable");
          }
          freshnessDeadlines.push(result.expiresAtEpochMs!);
          break;
        }
      }
      recoveryTarget = undefined;
      const after = await profile();
      if (after.functionToolBindingSetDigest !== before.functionToolBindingSetDigest)
        throw new FunctionToolCatalogReadinessError("conflict");
      if (freshnessDeadlines.some((deadline) => deadline - Date.now() <= READINESS_MARGIN_MS))
        throw new FunctionToolCatalogReadinessError("unavailable");
      const expiresAt = Math.min(observedAt + SEND_HINT_MS + READINESS_MARGIN_MS, ...freshnessDeadlines);
      return { observedAt, expiresAt,
        until: startedAt + Math.min(SEND_HINT_MS, expiresAt - observedAt - READINESS_MARGIN_MS) };
    } catch (error) {
      if (error instanceof RemoteCatalogAccessReviewError)
        throw new FunctionToolCatalogReadinessError(error.reason, undefined, recoveryTarget);
      if (error instanceof FunctionToolCatalogReadinessError)
        throw new FunctionToolCatalogReadinessError(error.state, error.idempotencyKey, error.target ?? recoveryTarget);
      if (error instanceof DOMException && error.name === "AbortError" && options.signal?.aborted) throw error;
      throw new FunctionToolCatalogReadinessError("unavailable", undefined, recoveryTarget);
    }
  }
}

function waitForPreparation(pending: Promise<void>, signal: AbortSignal | undefined,
  cancel: () => Promise<void> | undefined): Promise<void> {
  if (!signal) return pending;
  return new Promise((resolve, reject) => {
    const abort = () => {
      const settlement = cancel();
      if (settlement) settlement.then(resolve, reject);
      else reject(new DOMException("Tool refresh cancelled.", "AbortError"));
    };
    pending.then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
    if (signal.aborted) abort();
    else signal.addEventListener("abort", abort, { once: true });
  });
}

function fresh(operation: RemoteCatalogOperation | null): boolean {
  return operation?.status === "observed" && operation.dispatchStatus !== "unknown" &&
    operation.expiresAtEpochMs !== null && operation.expiresAtEpochMs - Date.now() > READINESS_MARGIN_MS;
}
