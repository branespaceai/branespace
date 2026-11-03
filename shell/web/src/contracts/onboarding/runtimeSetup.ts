export interface RuntimeSetupPlan {
  readonly platform: "macos" | "windows" | "linux" | "unsupported";
  readonly architecture: string;
  readonly host_label: string;
  readonly runtime_state: "ready" | "installed" | "missing" | "needs_attention";
  readonly runtime_version: string;
  readonly runtime_path: string;
  readonly install_path: string;
  readonly asset_name: string;
  readonly asset_url: string;
  readonly asset_sha256: string;
  readonly release_version: string;
  readonly inference_model: string;
  readonly embedding_model: string;
  readonly native_approval_required: boolean;
  readonly inference_ready: boolean;
  readonly embedding_ready: boolean;
  readonly asset_bytes: number;
  readonly inference_bytes: number;
  readonly embedding_bytes: number;
  readonly free_disk_bytes: number;
}

export interface RuntimeSetupStatus {
  readonly schema_version: 1;
  readonly operation_id: string | null;
  readonly state: "idle" | "review" | "review_expired" | "running" | "cancelling" | "ready" | "needs_attention" | "cancelled" | "outcome_unknown";
  readonly plan: RuntimeSetupPlan | null;
  readonly plan_digest: string | null;
  readonly interrupted_previous: boolean;
  readonly progress: { readonly stage: string; readonly completed_bytes: number; readonly total_bytes: number; readonly model: string } | null;
}

export interface RuntimeSetupOperations {
  inspect(options?: { signal?: AbortSignal }): Promise<RuntimeSetupStatus>;
  review(input: { inferenceModel: string; embeddingModel: string; signal?: AbortSignal }): Promise<RuntimeSetupStatus>;
  approve(input: { operationId: string; planDigest: string; acknowledgeInterrupted: boolean; signal?: AbortSignal }): Promise<RuntimeSetupStatus>;
  cancel(input: { operationId: string; signal?: AbortSignal }): Promise<RuntimeSetupStatus>;
}
