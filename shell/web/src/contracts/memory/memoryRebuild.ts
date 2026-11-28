export interface MemoryRebuildRequest {
  readonly memoryProviderId: string;
  readonly memoryScopeId: string;
  readonly expectedSettingsRevision: string;
}

export interface MemoryRebuildPreview {
  readonly resultState: string;
  readonly approvalDigest: string | null;
  readonly sourceModelId: string | null;
  readonly targetProviderId: string | null;
  readonly targetModelId: string | null;
  readonly externalEgress: boolean;
  readonly latestJobId: string | null;
  readonly jobId: string | null;
  readonly jobState: string | null;
}

export type MemoryRebuildPausedReason =
  | "outcome_unconfirmed"
  | "memory_index_unconfirmed"
  | "memory_layout_table_unconfirmed"
  | "memory_layout_grant_unconfirmed";

export type MemoryRebuildVerificationState = "waiting" | "verifying";

export type MemoryRebuildLastCheckStatus =
  | "failed"
  | "inconclusive"
  | "outcome_unknown";

export interface MemoryRebuildPendingRecovery {
  readonly requestId: string;
  readonly actionId: string;
  readonly expectedRevision: number;
}

export interface MemoryRebuildStatus {
  readonly jobId: string;
  readonly jobState: string;
  readonly authorizationState: string;
  readonly pausedReason?: MemoryRebuildPausedReason | null;
  readonly verificationState?: MemoryRebuildVerificationState | null;
  readonly operationalFailureId?: string | null;
  readonly operationalFailureRevision?: number | null;
  readonly operationalRecoveryActionId?: string | null;
  readonly operationalPendingRecovery?: MemoryRebuildPendingRecovery | null;
  readonly operationalLastCheckStatus?: MemoryRebuildLastCheckStatus | null;
}

export interface MemoryCollectionNavigationTarget {
  readonly pluginId: string;
  readonly providerId?: string;
  readonly scopeId?: string;
  readonly jobId?: string;
}

/** Host Settings operations; never exposed through a plugin view facade. */
export interface MemoryRebuildOperations {
  previewMemoryRebuild(
    request: MemoryRebuildRequest,
    options?: { signal?: AbortSignal },
  ): Promise<MemoryRebuildPreview>;
  startMemoryRebuild(
    request: MemoryRebuildRequest & {
      readonly approvalDigest: string;
      readonly actionId: string;
    },
  ): Promise<MemoryRebuildPreview>;
  memoryRebuildStatus(jobId: string, options?: { signal?: AbortSignal }): Promise<MemoryRebuildStatus>;
  cancelMemoryRebuild(jobId: string, actionId: string): Promise<void>;
}
