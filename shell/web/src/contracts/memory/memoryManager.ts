export interface MemoryManagerItem {
  readonly memoryId: string;
  readonly memoryScopeId: string;
  readonly revision: number;
  readonly retainedSequence: number;
  readonly text: string;
}

export interface MemoryManagerPage {
  readonly schemaVersion: 1;
  readonly items: readonly MemoryManagerItem[];
  readonly nextCursor?: string;
}

export interface MemoryManagerQueryOptions {
  readonly limit: number;
  readonly search?: string;
  readonly cursor?: string;
  readonly signal?: AbortSignal;
}

export type MemoryForgetOutcome =
  | "forgotten"
  | "already_forgotten"
  | "not_found"
  | "revision_conflict"
  | "revectorization_in_progress";

export interface MemoryForgetOptions {
  readonly actionId: string;
  readonly memoryId: string;
  readonly memoryScopeId: string;
  readonly expectedRevision: number;
  readonly signal?: AbortSignal;
}

export interface MemoryForgetResult {
  readonly schemaVersion: 1;
  readonly memoryId: string;
  readonly memoryScopeId: string;
  readonly expectedRevision: number;
  readonly outcome: MemoryForgetOutcome;
}

/** Typed Memory local-operator contract; no private store or arbitrary runtime authority. */
export interface MemoryManagerOperations {
  queryMemoryItems(
    options: MemoryManagerQueryOptions,
  ): Promise<MemoryManagerPage>;
  forgetMemoryItem(options: MemoryForgetOptions): Promise<MemoryForgetResult>;
}
