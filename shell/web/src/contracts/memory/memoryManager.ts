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

export interface MemoryForgetRequestOptions {
  readonly memoryId: string;
  readonly memoryScopeId: string;
  readonly expectedRevision: number;
  readonly text: string;
  readonly signal?: AbortSignal;
}

export interface MemoryUnresolvedForgetRequest {
  readonly memoryId: string;
  readonly memoryScopeId: string;
  readonly expectedRevision: number;
  readonly text: string;
}

export interface MemoryForgetResult {
  readonly schemaVersion: 1;
  readonly memoryId: string;
  readonly memoryScopeId: string;
  readonly expectedRevision: number;
  readonly outcome: MemoryForgetOutcome;
}

export interface MemoryForgetRequestRefusal {
  readonly kind: "refused";
  readonly reason: "unresolved_action_capacity";
}

/**
 * Exact authority exposed to the bundled Memory manager. It cannot discover
 * routes, invoke arbitrary plugin runtimes, or access Memory's private store.
 */
export interface MemoryManagerOperations {
  queryMemoryItems(
    options: MemoryManagerQueryOptions,
  ): Promise<MemoryManagerPage>;
  forgetMemoryItem(options: MemoryForgetOptions): Promise<MemoryForgetResult>;
}

/**
 * Exact non-authoritative facade visible to the bundled Memory view. A request
 * can only reach raw forget authority through host-owned confirmation.
 */
export interface MemoryManagerViewOperations {
  queryMemoryItems(
    options: MemoryManagerQueryOptions,
  ): Promise<MemoryManagerPage>;
  listUnresolvedForgetRequests(): readonly MemoryUnresolvedForgetRequest[];
  requestForgetMemoryItem(
    options: MemoryForgetRequestOptions,
  ): Promise<MemoryForgetResult | MemoryForgetRequestRefusal | undefined>;
}
