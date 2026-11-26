import type { UpdatePermissionEntry, UpdateSetupItem } from "../../../contracts/plugins/updateSetup";
import { indexComplete, indexRunning, rebuildDigest, type IndexEntry, type IndexingController } from "../../indexing/controller";

export type UpdateIndexes = Pick<IndexingController, "entries" | "refreshForReview" | "uncertain" | "start" | "readError" | "authorityRevision" | "isConfirmedRebuild">;
export interface ReviewedRebuild {
  entry: IndexEntry;
  authorityRevision: number;
  label: string;
  selectable: boolean;
  permission?: UpdatePermissionEntry;
}

type IndexOwner = UpdatePermissionEntry | UpdateSetupItem;

function scopedIndexes(indexes: UpdateIndexes, owners: readonly IndexOwner[], updated?: readonly string[]) {
  if (!updated) return indexes.entries();
  const sources = new Set(owners.filter(owner => owner.ownerKind === "semantic_indexing").map(owner => owner.target.sourcePluginId));
  return indexes.entries().filter(entry => !!entry.relevance && sources.has(entry.source) ||
    updated.some(id => id === entry.ownerPluginId || id === entry.embeddingPluginId || id === entry.relevance?.sourcePluginId));
}

export function affectedIndexes(indexes: UpdateIndexes, owners: readonly IndexOwner[], updated?: readonly string[]) {
  return scopedIndexes(indexes, owners, updated).filter(entry => !indexComplete(entry) &&
    (entry.needsReindex || indexRunning(entry) && (!!entry.memory || indexes.isConfirmedRebuild(entry))));
}

export function indexCheckFailed(indexes: UpdateIndexes, owners: readonly IndexOwner[], updated?: readonly string[]): boolean {
  if (indexes.readError()) return true;
  const rows = scopedIndexes(indexes, owners, updated);
  const waiting = new Set(owners.filter(owner => owner.ownerKind === "semantic_indexing" &&
    ("reasonCodes" in owner ? owner.reasonCodes.includes("settings_review_required") : owner.reasonCode === "settings_review_required"))
    .map(owner => owner.target.sourcePluginId));
  return rows.some(row => row.inspectionUnavailable || (row.state === "unavailable" && !(row.relevance && waiting.has(row.source)))) ||
    indexes.entries().some(row => row.inspectionUnavailable && updated?.some(id => row.unverifiedEmbeddingPluginIds?.includes(id))) ||
    owners.some(owner => owner.ownerKind === "semantic_indexing" && !!owner.target.sourcePluginId && !waiting.has(owner.target.sourcePluginId) &&
      !rows.some(row => row.relevance && row.source === owner.target.sourcePluginId));
}

export function reviewRebuilds(indexes: UpdateIndexes, owners: readonly UpdatePermissionEntry[], updated?: readonly string[]): ReviewedRebuild[] {
  return affectedIndexes(indexes, owners, updated).map(entry => {
    const owner = entry.relevance && owners.find(row => row.ownerKind === "semantic_indexing" && row.target.sourcePluginId === entry.source);
    // Granting access to a source with an unfinished job allows it to resume.
    const permission = entry.state === "permission_needed" && !entry.jobId ? owner : undefined;
    const permitted = entry.state === "needs_reindex" && entry.canStart || permission?.state === "eligible";
    const selectable = !!(entry.needsReindex && permitted && entry.targetKey && rebuildDigest(entry)) &&
      !indexes.uncertain().includes(entry.id);
    return { entry, authorityRevision: indexes.authorityRevision(), label: owner?.displayName ?? entry.source, selectable, permission };
  });
}

export function reviewedRebuildStatus(indexes: UpdateIndexes, row: ReviewedRebuild, live = indexes.entries().find(item => item.id === row.entry.id)) {
  const reviewed = row.entry;
  if (indexes.authorityRevision() !== row.authorityRevision || !live || live.inspectionUnavailable || live.state === "unavailable") return "changed";
  if (indexes.uncertain().includes(live.id) || live.state === "outcome_unknown") return "unknown";
  if (!live.needsReindex && (indexComplete(live) || live.state === "not_indexed")) return "current";
  if (live.targetKey !== reviewed.targetKey || live.provider !== reviewed.provider || live.model !== reviewed.model ||
    live.external !== reviewed.external || live.memory?.request.expectedSettingsRevision !== reviewed.memory?.request.expectedSettingsRevision) return "changed";
  if (indexRunning(live)) return live.state === "settling" ? "waiting" : "running";
  if (rebuildDigest(live) !== rebuildDigest(reviewed)) return "changed";
  if (live.needsReindex && live.canStart && live.state === "needs_reindex") return row.selectable ? "ready" : "changed";
  if (row.selectable && live.needsReindex && live.state === "permission_needed" && !live.jobId && row.permission?.state === "eligible") return "after_grant";
  return row.selectable ? "changed" : "waiting";
}

export async function startReviewedRebuild(indexes: UpdateIndexes, row: ReviewedRebuild, current: () => boolean) {
  // Recheck the same facts used to present the checkbox before issuing a command.
  await indexes.refreshForReview();
  const live = indexes.entries().find(item => item.id === row.entry.id);
  if (!current() || !row.selectable || !live) return "changed";
  const status = reviewedRebuildStatus(indexes, row, live);
  if (status === "ready") return indexes.start(live, { waitForProgress: false });
  return status === "waiting" || status === "after_grant" ? "changed" : status;
}
