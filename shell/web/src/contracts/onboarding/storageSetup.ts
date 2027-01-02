export type StorageSetupProfile = "personal-core.v1" | "managed-core.model-only.v1";
export type StorageSetupEngine = string;
export type StorageSetupDestination = Readonly<Record<string, string | number>>;
export type StorageSetupField = {
  readonly help?: string;
  readonly section?: "connection" | "accounts" | "security";
  readonly optional?: boolean;
  readonly when?: { readonly key: string; readonly value: string } | null;
} & (
  | { readonly key: string; readonly label: string; readonly kind: "text" | "certificate"; readonly default: string; readonly limit: number }
  | { readonly key: string; readonly label: string; readonly kind: "choice"; readonly default: string; readonly choices: readonly { readonly value: string; readonly label: string }[] }
  | { readonly key: string; readonly label: string; readonly kind: "integer"; readonly default: number; readonly minimum: number; readonly maximum: number });
export interface StorageSetupChoice {
  readonly id: StorageSetupProfile;
  readonly provider_id: string;
  readonly artifact_digest: string;
  readonly label: string;
  readonly engine: StorageSetupEngine;
  readonly destination_kind: "local-path" | "coordinates";
  readonly fields: readonly StorageSetupField[];
  readonly available: boolean;
  readonly unavailable_reason: string | null;
  readonly is_default: boolean;
}
export type BootCredentialState = "unentered" | "write_entered" | "verified" | "delete_entered" | "deleted";
export interface StorageSetupIntent {
  readonly intent_id: string;
  readonly revision: number;
  readonly profile: StorageSetupProfile;
  readonly engine: StorageSetupEngine;
  readonly provider_id: string;
  readonly artifact_digest: string;
  readonly state: "planned" | "writing" | "credentials_verified" | "storage_entered" | "published" | "abandoned";
  readonly credentials: Readonly<Partial<Record<"runtime" | "operator", BootCredentialState>>>;
  readonly destination: StorageSetupDestination | null;
}
export type StorageSetupErrorCode = "setup_busy" | "setup_conflict" | "setup_recovery_required" |
  "credential_unavailable" | "credential_outcome_unknown" | "credential_ownership_conflict" |
  "target_unavailable" | "postgresql_version_unsupported" | "oracle_version_unsupported" | "sqlserver_version_unsupported" | "sqlserver_snapshot_isolation_required" | "operator_permissions_required" | "runtime_permissions_required" | "runtime_permissions_excessive" | "namespace_not_empty" | "storage_outcome_unknown" | "maintenance_required" | "setup_capacity";
export interface StorageSetupNativeIndexFact {
  readonly state: "ready" | "configuration_required" | "unavailable";
  readonly guidance: "oracle_vector_pool";
}
export interface StorageSetupSnapshot {
  readonly schema: "branespace.storage_setup.snapshot.v1";
  readonly generation_id: string;
  readonly state: "blank" | "setup" | "personal_ready" | "managed_storage_ready" | "recovery_required";
  readonly profiles: readonly StorageSetupChoice[];
  readonly intent: StorageSetupIntent | null;
  readonly retained_intents: readonly StorageSetupIntent[];
  readonly recovery: { readonly profile: StorageSetupProfile; readonly engine: StorageSetupEngine; readonly provider_id: string; readonly artifact_digest: string; readonly binding_digest: string } | null;
  readonly operation: { readonly state: "idle" | "running" | "completed" | "unavailable" | "outcome_unknown"; readonly error_code: StorageSetupErrorCode | null; readonly connection_test_id?: string | null; readonly native_index?: StorageSetupNativeIndexFact | null };
}
export interface StorageSetupOperations {
  readonly expiresAt: string;
  readonly renewalExpiresAt: string;
  canRenew(): boolean;
  renew(): Promise<StorageSetupSnapshot>;
  expire(): void;
  inspect(): Promise<StorageSetupSnapshot>;
  prepare(choice: StorageSetupChoice, destination: StorageSetupDestination | null): Promise<StorageSetupSnapshot>;
  testConnection(choice: StorageSetupChoice, destination: StorageSetupDestination, passwords: Readonly<Record<"runtime" | "operator", string>>, testId: string): Promise<StorageSetupSnapshot>;
  create(intent: StorageSetupIntent, passwords: Partial<Record<"runtime" | "operator", string>>): Promise<StorageSetupSnapshot>;
  reconcile(intent: StorageSetupIntent): Promise<StorageSetupSnapshot>;
  cleanup(intent: StorageSetupIntent): Promise<StorageSetupSnapshot>;
  abandon(intent: StorageSetupIntent): Promise<StorageSetupSnapshot>;
  maintain(bindingDigest: string): Promise<StorageSetupSnapshot>;
  continueToCore(target: { readonly intent_id: string; readonly expected_revision: number } | { readonly expected_binding_digest: string }): Promise<void>;
  dispose(): void;
}
