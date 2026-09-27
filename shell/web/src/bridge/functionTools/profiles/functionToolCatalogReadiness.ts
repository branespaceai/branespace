import {
  FunctionToolCatalogReadinessError,
  type FunctionToolGrantOperations,
} from "../../../contracts/functionTools/functionToolGrants";
import {
  RemoteCatalogAccessReviewError, RemoteToolMutationError,
  type RemoteCatalogOperation,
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
  let busy = false;

  return {
    async refreshFunctionToolCatalogs(options: Request) {
      if (busy) throw new FunctionToolCatalogReadinessError("unavailable");
      let presetId: string, expected: string, presenter: string;
      try {
        presetId = functionToolProfileId(options.presetId);
        expected = functionToolRevision(options.expectedRevision);
        presenter = functionToolOpaqueId(currentPresenterId());
      } catch {
        throw new FunctionToolCatalogReadinessError("unavailable");
      }
      const cutoff = performance.now() + PREFLIGHT_MS;
      busy = true;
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
          const latest = await step((signal) => remote.inspectLatestRemoteCatalog({ ...target, signal }));
          if (fresh(latest.operation)) {
            // A NEW readiness check may use independently admitted metadata,
            // without attributing this observation to an earlier lost POST.
            unknown.delete(targetKey);
            freshnessDeadlines.push(latest.operation!.expiresAtEpochMs!);
            continue;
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
        }
        const after = await profile();
        if (after.functionToolBindingSetDigest !== before.functionToolBindingSetDigest)
          throw new FunctionToolCatalogReadinessError("conflict");
        if (freshnessDeadlines.some((deadline) => deadline - Date.now() <= READINESS_MARGIN_MS))
          throw new FunctionToolCatalogReadinessError("unavailable");
      } catch (error) {
        if (error instanceof RemoteCatalogAccessReviewError)
          throw new FunctionToolCatalogReadinessError(error.reason);
        if (error instanceof FunctionToolCatalogReadinessError ||
          error instanceof DOMException && error.name === "AbortError" && options.signal?.aborted) throw error;
        throw new FunctionToolCatalogReadinessError("unavailable");
      } finally {
        busy = false;
      }
    },
  };
}

function fresh(operation: RemoteCatalogOperation | null): boolean {
  return operation?.status === "observed" && operation.dispatchStatus !== "unknown" &&
    operation.expiresAtEpochMs !== null && operation.expiresAtEpochMs - Date.now() > READINESS_MARGIN_MS;
}
