import {
  RemoteCatalogAccessReviewError, RemoteToolMutationError, sameCatalogAccess,
  type RemoteCatalogAccess, type RemoteCatalogOperation, type RemoteTarget, type RemoteToolOperations,
} from "../../../contracts/connections/remoteTools";
import { UpdatePermissionAuthorizationError } from "../../../contracts/plugins/updateSetup";

export type CatalogServices = Pick<RemoteToolOperations, "inspectLatestRemoteCatalog" | "reviewRemoteCatalogAccess" | "loadRemoteCatalog"> &
  Partial<Pick<RemoteToolOperations, "listRemoteClientOptions" | "saveRemoteClientSelection" | "authorizeRemoteCatalog">>;

export interface CatalogReview extends RemoteTarget {
  access: RemoteCatalogAccess;
  operation?: RemoteCatalogOperation;
  gateway?: { name: string; snapshotId: string; optionId: string };
}

export const sameTarget = (a: RemoteTarget, b: RemoteTarget) => a.connectionId === b.connectionId && a.sourceId === b.sourceId;
function changed(): never { throw new UpdatePermissionAuthorizationError("rejected"); }

/** Ask Core whether ONLY the gateway release changed. An option by itself never proves that. */
export async function inspectCatalog(remote: CatalogServices, target: RemoteTarget, signal: AbortSignal,
  previews: readonly CatalogReview[]): Promise<CatalogReview> {
  const latest = await remote.inspectLatestRemoteCatalog({ ...target, signal });
  const operation = latest.operation;
  if (!sameTarget(latest, target) || operation && (!sameTarget(operation, target) ||
    operation.dispatchStatus === "unknown" || !["rejected", "observed"].includes(operation.status) ||
    operation.diagnosticCode === "credential_reflection_blocked")) changed();
  const live = operation?.status === "observed" && operation.catalogAvailable;
  const prior = live && (operation.expiresAtEpochMs ?? 0) > Date.now() ? previews.find(row =>
    sameTarget(row, target) && row.operation?.operationId === operation.operationId &&
    row.operation.expiresAtEpochMs === operation.expiresAtEpochMs) : undefined;
  let access: RemoteCatalogAccess;
  try {
    access = await remote.reviewRemoteCatalogAccess({ ...target, signal, ...(prior && { requirementId: prior.access.requirementId }) });
  } catch (error) {
    if (!(error instanceof RemoteCatalogAccessReviewError) || error.reason !== "client_selection_required" ||
        prior || !remote.listRemoteClientOptions || !remote.saveRemoteClientSelection || !remote.authorizeRemoteCatalog) throw error;
    const options = await remote.listRemoteClientOptions({ ...target, signal, includeGatewayRenewal: true });
    const preview = options.renewal;
    if (!preview || !sameTarget(preview, target) || preview.selectionRevision !== options.selectionRevision + 1 ||
      preview.authenticationClass === "static_bearer" || preview.expiresInSeconds <= 0 || !options.expiresInSeconds) throw error;
    const matches = options.options.filter(item => item.clientId === preview.clientId && item.providerPluginId === preview.providerPluginId);
    if (matches.length !== 1) throw error;
    return { ...target, access: preview, gateway: { name: matches[0].publicName, snapshotId: options.snapshotId, optionId: matches[0].optionId } };
  }
  const usable = live && (operation.expiresAtEpochMs ?? 0) > Date.now();
  if (!sameTarget(access, target) || access.expiresInSeconds <= 0 ||
    prior && (!usable || access.requirementId !== prior.access.requirementId || !sameCatalogAccess(prior.access, access))) changed();
  if (access.grantStatus !== "active") {
    if (access.authenticationClass === "static_bearer" || !remote.authorizeRemoteCatalog) changed();
    return { ...target, access };
  }
  if (access.grantRevision === null) changed();
  return { ...target, access, operation: usable ? operation : undefined };
}

/** Consume only fresh owner handles. A preview is never a grant or an actionable selector. */
export async function renewCatalog(remote: CatalogServices, catalog: CatalogReview, signal: AbortSignal, requireCurrent: () => void) {
  const { sourceId, connectionId, gateway } = catalog;
  const target = { sourceId, connectionId, signal };
  let access = catalog.access;
  try {
    if (gateway) {
      requireCurrent();
      const { selection } = await remote.saveRemoteClientSelection!({ ...target, snapshotId: gateway.snapshotId,
        optionId: gateway.optionId, expectedRevision: access.selectionRevision - 1, idempotencyKey: crypto.randomUUID() });
      if (!sameTarget(selection, target) || selection.revision !== access.selectionRevision || selection.state !== "selected" ||
        selection.clientId !== access.clientId || selection.providerPluginId !== access.providerPluginId) throw new UpdatePermissionAuthorizationError("unknown");
      requireCurrent();
      access = await remote.reviewRemoteCatalogAccess(target);
      if (!sameCatalogAccess(access, catalog.access) || access.expiresInSeconds <= 0 || access.requirementId === catalog.access.requirementId) changed();
    }
    if (access.grantStatus !== "active") {
      requireCurrent();
      const grant = await remote.authorizeRemoteCatalog!({ ...target, requirementId: access.requirementId,
        expectedGrantRevision: access.grantRevision, expectedSelectionRevision: access.selectionRevision, idempotencyKey: crypto.randomUUID() });
      if (!sameTarget(grant, target) || grant.requirementId !== access.requirementId || grant.action !== "authorize")
        throw new UpdatePermissionAuthorizationError("unknown");
      requireCurrent();
      const current = await remote.reviewRemoteCatalogAccess(target);
      if (!sameCatalogAccess(current, { ...access, grantStatus: "active", grantRevision: current.grantRevision }) ||
        current.grantRevision === null || current.expiresInSeconds <= 0) changed();
      access = current;
    }
    return access;
  } catch (error) {
    if (error instanceof UpdatePermissionAuthorizationError) throw error;
    throw new UpdatePermissionAuthorizationError(error instanceof RemoteToolMutationError && error.outcome !== "outcome_unknown" ? "rejected" : "unknown");
  }
}
