import type { BundledSystemModuleRegistration } from "../composition/systemModules";
import { AgenticRunDefaultsMutationError, type AgenticRunDefaultsOperations } from "../contracts/agents/agenticRunDefaults";
import { agenticSettingsModuleDescriptor } from "../modules/agentic/settings/settingsDescriptor";

export function createBundledSystemModules(bindings: {
  readonly agenticRunDefaults?: () => AgenticRunDefaultsOperations | undefined;
}): readonly BundledSystemModuleRegistration[] {
  return [
    ...(bindings.agenticRunDefaults ? [{
      descriptor: agenticSettingsModuleDescriptor,
      authorityAvailable: () => bindings.agenticRunDefaults?.() !== undefined,
      authorityUnavailableReason: () => "Agentic settings are unavailable while the Shell is reconnecting.",
      createLoader: () => async () => {
        const operations: AgenticRunDefaultsOperations = Object.freeze({
          inspectAgenticRunDefaults(options: Parameters<AgenticRunDefaultsOperations["inspectAgenticRunDefaults"]>[0]) {
            const current = bindings.agenticRunDefaults?.();
            if (!current) return Promise.reject(new Error("Agentic settings are unavailable."));
            return current.inspectAgenticRunDefaults(options);
          },
          replaceAgenticRunDefaults(options: Parameters<AgenticRunDefaultsOperations["replaceAgenticRunDefaults"]>[0]) {
            const current = bindings.agenticRunDefaults?.();
            if (!current) return Promise.reject(new AgenticRunDefaultsMutationError("unavailable"));
            return current.replaceAgenticRunDefaults(options);
          },
        });
        const { createAgenticSettingsModule } = await import("../modules/agentic/settings/settingsModule");
        return createAgenticSettingsModule({ operations });
      },
    } satisfies BundledSystemModuleRegistration] : []),
  ];
}
