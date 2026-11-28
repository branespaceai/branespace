export interface OperationalAction {
  readonly id: string;
  readonly label: string;
  readonly kind: "command" | "settings" | "plugin";
  readonly available: boolean;
  readonly unavailableReason: string | null;
}

export interface OperationalMemoryCollectionTarget {
  readonly kind: "memory_collection";
  readonly providerId: string;
  readonly scopeId: string;
  readonly jobId: string;
}

export interface OperationalFailure {
  readonly id: string;
  readonly revision: number;
  readonly status: "unresolved" | "recovering" | "outcome_unknown" | "resolved";
  readonly pluginId: string;
  readonly operation: string;
  readonly scopeLabel: string;
  readonly title: string;
  readonly detail: string;
  readonly firstObservedAt: string;
  readonly lastObservedAt: string;
  readonly actions: readonly OperationalAction[];
  readonly pendingRecovery: {
    readonly requestId: string;
    readonly actionId: string;
    readonly expectedRevision: number;
  } | null;
  readonly navigationTarget?: OperationalMemoryCollectionTarget;
}

export interface OperationalStatusSnapshot {
  readonly projection?: { readonly historyId: string; readonly revision: number };
  readonly mode: "normal" | "alternate" | "incomplete";
  readonly unresolvedCount: number;
  readonly observedAt: string;
  readonly failures: readonly OperationalFailure[];
  readonly nextCursor: string | null;
  readonly reportingCoverage?: ReportingCoverage;
}

export interface ReportingCoverage {
  readonly gapId: string;
  readonly historyDigest: string;
  readonly acknowledged: boolean;
  readonly acknowledgedAt: string | null;
  readonly acknowledgementEventId: string | null;
  readonly stage: "unknown" | "capture" | "observation" | "resolution";
  readonly reportDigest: string | null;
  readonly reportReference?: string | null;
  readonly diagnostics: readonly string[];
}

export interface OperationalHistoryPage {
  readonly items: readonly {
    readonly id: string;
    readonly timestamp: string;
    readonly kind: string;
    readonly detail: string;
  }[];
  readonly nextCursor: string | null;
}

export interface OperationalActionResult {
  readonly failure: OperationalFailure;
  readonly resolved: boolean;
  readonly resolutionEventId: string | null;
  readonly detail: string;
}

export interface OperationalFailureOperations {
  readOperationalStatus(after?: string, signal?: AbortSignal): Promise<OperationalStatusSnapshot>;
  acknowledgeReportingGap(gapId: string, historyDigest: string): Promise<OperationalStatusSnapshot>;
  readOperationalFailureHistory(id: string, after?: string, signal?: AbortSignal): Promise<OperationalHistoryPage>;
  requestOperationalRecovery(command: {
    readonly failureId: string;
    readonly actionId: string;
    readonly expectedRevision: number;
    readonly requestId: string;
  }): Promise<OperationalActionResult>;
}
