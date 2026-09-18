import type { FrontendModuleDescriptor } from "../../../composition/contracts";
import { NATIVE_DOM_HOST_ID } from "../../../composition/hostRegistry";

export const AGENTIC_SETTINGS_FRONTEND_MODULE_ID =
  "ai.branespace.shell.agentic-settings";
export const AGENTIC_SETTINGS_CONTRIBUTION_ID = "settings";
export const AGENTIC_SETTINGS_BACKEND_PLUGIN_ID = "ai.branespace.core.agentic_engine";

export const agenticSettingsModuleDescriptor: FrontendModuleDescriptor =
  Object.freeze({
    id: AGENTIC_SETTINGS_FRONTEND_MODULE_ID,
    title: "Agentic Engine",
    version: "1.0.0",
    apiVersion: 1,
    trust: "bundled-trusted",
    backendPluginDependencies: [AGENTIC_SETTINGS_BACKEND_PLUGIN_ID],
    views: [{
      id: AGENTIC_SETTINGS_CONTRIBUTION_ID,
      title: "Agentic Engine",
      description: "Set defaults for future Agent runs.",
      category: "Modules",
      hostId: NATIVE_DOM_HOST_ID,
      placement: "system.module",
    }],
  } satisfies FrontendModuleDescriptor);
