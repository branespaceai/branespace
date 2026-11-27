import type {
  PluginInventoryOperations,
  PluginLifecycleProjection,
} from "./pluginSystem";
import type { RecordPreparationFailure, RecordPreparationMonitor, RecordPreparationReceipt } from "./recordPreparation";

export type PluginLifecycleOperation =
  | "install"
  | "enable"
  | "disable"
  | "uninstall"
  | "activate";

export type RuntimeReconciliation =
  | "not_required"
  | "managed_reconnect"
  | "manual_development_restart";

export interface PluginLifecycleMutationOptions {
  readonly plugin: PluginLifecycleProjection;
  readonly signal?: AbortSignal;
  /** Private nonce committed alongside the browser's activation hold before dispatch. */
  readonly preparationToken?: string;
}

export interface PluginLifecycleMutationResult {
  readonly operation: PluginLifecycleOperation;
  readonly pluginId: string;
  readonly version: string;
  readonly state: string | null;
  readonly activated: boolean | null;
  /** Native preparation accepted; activation still requires current runtime proof. */
  readonly preparationAccepted?: true;
  readonly preparationReceipt?: RecordPreparationReceipt;
  readonly alreadyApplied: boolean;
  readonly manifestDigest: string | null;
  readonly runtimeArtifactRevision: string | null;
  readonly runtimeReconciliation: RuntimeReconciliation;
  readonly failureCode: string | null;
  readonly failureDetail: string | null;
}

export interface FullRestartRecoveryNotice {
  readonly resolution: "full_restart_recovered";
  readonly message: string;
  acknowledge(): Promise<void>;
}

export type ManagedRuntimeMutationOutcome =
  | {
      readonly result: undefined;
      readonly responseLost: boolean;
      readonly resolution: "preparation_interrupted";
      readonly phase: "stopped" | "failed";
      readonly reason?: RecordPreparationFailure;
      readonly recoveryNotice?: never;
    }
  | {
      readonly result: PluginLifecycleMutationResult | undefined;
      readonly responseLost: boolean;
      readonly resolution: "verified";
      readonly recoveryNotice?: never;
    }
  | {
      readonly result: undefined;
      readonly responseLost: true;
      readonly resolution: "full_restart_recovered";
      readonly recoveryNotice: FullRestartRecoveryNotice;
    };

export type ManagedRuntimeReconciliationRequest =
  | {
      readonly kind: "mutation";
      readonly operation: PluginLifecycleOperation;
      readonly options: PluginLifecycleMutationOptions;
      readonly onPreparationAccepted?: (monitor?: RecordPreparationMonitor) => void;
      readonly onPreparationStop?: () => void;
      readonly verify: (
        inventory: PluginInventoryOperations,
        runtimeGenerationId: string,
        result: PluginLifecycleMutationResult | undefined,
      ) => Promise<boolean>;
    }
  | {
      readonly kind: "verification";
      readonly verify: (
        inventory: PluginInventoryOperations,
        runtimeGenerationId: string,
        result: PluginLifecycleMutationResult | undefined,
      ) => Promise<boolean>;
    };

export type ManagedRuntimeReconciler = (
  request: ManagedRuntimeReconciliationRequest,
) => Promise<ManagedRuntimeMutationOutcome>;

export interface PluginLifecycleOperations {
  readonly skills?: import("../agents/skills").SkillOperations;
  installPlugin(
    options: PluginLifecycleMutationOptions,
  ): Promise<PluginLifecycleMutationResult>;
  enablePlugin(
    options: PluginLifecycleMutationOptions,
  ): Promise<PluginLifecycleMutationResult>;
  disablePlugin(
    options: PluginLifecycleMutationOptions,
  ): Promise<PluginLifecycleMutationResult>;
  uninstallPlugin(
    options: PluginLifecycleMutationOptions,
  ): Promise<PluginLifecycleMutationResult>;
  activatePlugin(
    options: PluginLifecycleMutationOptions,
  ): Promise<PluginLifecycleMutationResult>;
}
