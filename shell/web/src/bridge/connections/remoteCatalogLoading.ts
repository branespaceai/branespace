import {
  RemoteCatalogAccessReviewError, RemoteCatalogLoadError, RemoteToolMutationError,
  type RemoteCatalogAccess, type RemoteCatalogOperation, type RemoteToolOperations,
} from "../../contracts/connections/remoteTools";

type Commands = Pick<RemoteToolOperations, "inspectLatestRemoteCatalog" | "reviewRemoteCatalogAccess" | "discoverRemoteCatalog">;

/** Compose existing Core commands for an explicit Load/Refresh click. No grants,
 * sign-in, gateway choices, profile writes or background discovery originate here. */
export function createRemoteCatalogLoading(remote: Commands): Pick<RemoteToolOperations, "loadRemoteCatalog"> {
  const pendingConnections = new Set<string>();
  const unknown = new Map<string, string | null>();
  return {
    async loadRemoteCatalog(options) {
      const target = { sourceId: options.sourceId, connectionId: options.connectionId };
      const key = JSON.stringify([target.sourceId, target.connectionId]);
      if (options.signal?.aborted) throw new DOMException("Tool loading cancelled.", "AbortError");
      // Two sources may share the same credential writer. Do not race refreshes.
      if (pendingConnections.has(target.connectionId)) throw new RemoteCatalogLoadError("busy");
      pendingConnections.add(target.connectionId);
      const controller = new AbortController();
      const abort = () => controller.abort();
      options.signal?.addEventListener("abort", abort, { once: true });
      const timer = setTimeout(abort, 120_000);
      async function step<T>(work: () => Promise<T>, reading = true): Promise<T> {
        if (controller.signal.aborted) throw new DOMException("Tool loading cancelled.", "AbortError");
        const readTimer = reading ? setTimeout(abort, 8_000) : undefined;
        let rejectAbort!: () => void;
        const cancelled = new Promise<never>((_, reject) => {
          rejectAbort = () => reject(new DOMException("Tool loading cancelled.", "AbortError"));
          controller.signal.addEventListener("abort", rejectAbort, { once: true });
        });
        try { return await Promise.race([work(), cancelled]); }
        finally { clearTimeout(readTimer); controller.signal.removeEventListener("abort", rejectAbort); }
      }
      try {
        let priorReview: RemoteCatalogAccess | undefined;
        for (let attempt = 0; attempt < 2; attempt += 1) {
          const latest = await step(() => remote.inspectLatestRemoteCatalog({ ...target, signal: controller.signal }));
          const current = latest.operation;
          if (unknown.has(key) && (!current || current.operationId === unknown.get(key) || !currentCatalog(current)))
            throw new RemoteCatalogLoadError("outcome_unknown");
          if (current && currentCatalog(current)) {
            // This is independently admitted metadata, not proof of an older POST.
            unknown.delete(key);
            if (!options.refresh) return current;
          }
          if (unknown.has(key) || current && (
            !["observed", "rejected"].includes(current.status) || current.dispatchStatus === "unknown"
          )) throw new RemoteCatalogLoadError("outcome_unknown");
          if (current?.diagnosticCode === "credential_reflection_blocked")
            throw new RemoteCatalogLoadError("permission_required");
          const access = await step(() => remote.reviewRemoteCatalogAccess({ ...target, signal: controller.signal }));
          if (access.grantStatus !== "active" || access.grantRevision === null)
            throw new RemoteCatalogLoadError("permission_required");
          if (access.expiresInSeconds <= 0) throw new RemoteCatalogLoadError("unavailable");
          if (priorReview && (access.selectionRevision !== priorReview.selectionRevision ||
              access.grantRevision !== priorReview.grantRevision || access.authorityScopeDigest !== priorReview.authorityScopeDigest))
            throw new RemoteCatalogLoadError("conflict");
          let dispatched = false;
          let result: RemoteCatalogOperation;
          try {
            result = await step(() => {
              dispatched = true;
              return remote.discoverRemoteCatalog({ ...target, signal: controller.signal,
                requirementId: access.requirementId, expectedSelectionRevision: access.selectionRevision,
                expectedGrantRevision: access.grantRevision!, idempotencyKey: crypto.randomUUID() });
            }, false);
          } catch (error) {
            if (!dispatched) throw error;
            if (error instanceof RemoteToolMutationError) {
              if (error.reason === "oauth_recovery_required") throw new RemoteCatalogLoadError("oauth_recovery_required");
              if (attempt === 0 && error.outcome === "conflict" && error.reason === "review_expired_after_refresh") {
                // Core proves renewal settled and no catalog was reserved. Only
                // one fresh, unchanged review may precede the first discovery.
                priorReview = access;
                continue;
              }
              if (error.outcome !== "outcome_unknown")
                throw new RemoteCatalogLoadError(error.outcome === "conflict" ? "conflict" : "unavailable");
            }
            unknown.set(key, current?.operationId ?? null);
            throw new RemoteCatalogLoadError("outcome_unknown");
          }
          if (currentCatalog(result)) return result;
          if (result.status === "unavailable" && result.dispatchStatus === "not_started")
            throw new RemoteCatalogLoadError("unavailable");
          if (result.dispatchStatus === "unknown" || !["observed", "rejected"].includes(result.status)) {
            unknown.set(key, current?.operationId ?? null);
            throw new RemoteCatalogLoadError("outcome_unknown");
          }
          throw new RemoteCatalogLoadError(result.diagnosticCode === "authorization_required"
            ? "permission_required" : "unavailable");
        }
        throw new RemoteCatalogLoadError("conflict");
      } catch (error) {
        if (error instanceof RemoteCatalogLoadError) throw error;
        if (error instanceof RemoteCatalogAccessReviewError) throw new RemoteCatalogLoadError(error.reason);
        if (options.signal?.aborted) throw error;
        throw new RemoteCatalogLoadError("unavailable");
      } finally {
        clearTimeout(timer);
        options.signal?.removeEventListener("abort", abort);
        pendingConnections.delete(target.connectionId);
      }
    },
  };
}

function currentCatalog(value: RemoteCatalogOperation): boolean {
  return value.status === "observed" && value.dispatchStatus !== "unknown" && value.catalogAvailable &&
    (value.expiresAtEpochMs ?? 0) > Date.now();
}
