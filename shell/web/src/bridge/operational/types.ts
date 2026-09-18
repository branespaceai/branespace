export interface OperationalAction {
  readonly id: string;
  readonly label: string;
  readonly kind: "command" | "settings" | "plugin";
  readonly available: boolean;
  readonly unavailableReason: string | null;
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
}

export interface OperationalStatusSnapshot {
  readonly mode: "normal" | "alternate";
  readonly unresolvedCount: number;
  readonly observedAt: string;
  readonly failures: readonly OperationalFailure[];
  readonly nextCursor: string | null;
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
  readOperationalFailureHistory(id: string, after?: string, signal?: AbortSignal): Promise<OperationalHistoryPage>;
  requestOperationalRecovery(command: {
    readonly failureId: string;
    readonly actionId: string;
    readonly expectedRevision: number;
    readonly requestId: string;
  }): Promise<OperationalActionResult>;
}
