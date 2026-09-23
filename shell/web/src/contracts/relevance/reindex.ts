export type IndexState = "unavailable" | "permission_needed" | "needs_reindex" | "not_indexed" |
  "ready" | "preparing" | "indexing" | "finalizing" | "settling" | "outcome_unknown";

/** Content-free facts from the registered maintenance owner, not settings guesses. */
export interface RelevanceIndex {
  sourcePluginId: string;
  ownerPluginId: string | null;
  embeddingProviderId: string | null;
  embeddingModelId: string | null;
  externalEgress: boolean;
  state: IndexState;
  needsReindex: boolean;
  targetKey: string | null;
  confirmationDigest: string | null;
  jobId: string | null;
  completedRevisions: number | null;
  totalRevisions: number | null;
  canReindex: boolean;
}

export interface RelevanceIndexOperations {
  inspectRelevanceIndexes(options?: { signal?: AbortSignal }): Promise<readonly RelevanceIndex[]>;
  startRelevanceReindex(request: {
    sourcePluginId: string; confirmationDigest: string; confirmed: true; signal?: AbortSignal;
  }): Promise<RelevanceIndex>;
}
