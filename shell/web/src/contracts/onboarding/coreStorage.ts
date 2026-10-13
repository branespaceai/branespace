/** Read-only facts about the provider retained by this Core process. */
export interface CoreStorageInfo {
  readonly engine: string;
  readonly provider_id: string;
  readonly profile: string;
  readonly available: boolean;
  readonly home: string;
  readonly store_id: string;
  readonly history_id: string;
  readonly selection_revision: number;
  readonly details: readonly { readonly label: string; readonly value: string; readonly help: string }[];
}

export interface CoreStorageOperations {
  inspect(options?: { signal?: AbortSignal }): Promise<CoreStorageInfo>;
}
