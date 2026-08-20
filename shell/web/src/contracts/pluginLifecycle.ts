import type { PluginLifecycleProjection } from "./pluginSystem";

export type PluginLifecycleOperation =
  | "install"
  | "enable"
  | "disable"
  | "activate";

export interface PluginLifecycleMutationOptions {
  readonly plugin: PluginLifecycleProjection;
  readonly signal?: AbortSignal;
}

export interface PluginLifecycleMutationResult {
  readonly operation: PluginLifecycleOperation;
  readonly pluginId: string;
  readonly state: string | null;
  readonly activated: boolean | null;
  readonly alreadyApplied: boolean;
  readonly runtimeRestartRequired: boolean;
  readonly failureCode: string | null;
  readonly failureDetail: string | null;
}

export interface PluginLifecycleOperations {
  installPlugin(
    options: PluginLifecycleMutationOptions,
  ): Promise<PluginLifecycleMutationResult>;
  enablePlugin(
    options: PluginLifecycleMutationOptions,
  ): Promise<PluginLifecycleMutationResult>;
  disablePlugin(
    options: PluginLifecycleMutationOptions,
  ): Promise<PluginLifecycleMutationResult>;
  activatePlugin(
    options: PluginLifecycleMutationOptions,
  ): Promise<PluginLifecycleMutationResult>;
}
