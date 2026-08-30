import type { FrontendModuleDescriptor } from "../../composition/contracts";
import { NATIVE_DOM_HOST_ID } from "../../composition/hostRegistry";

export const MEMORY_FRONTEND_MODULE_ID = "ai.branespace.shell.memory";
export const MEMORY_MANAGER_CONTRIBUTION_ID = "manager";
export const MEMORY_BACKEND_PLUGIN_ID = "ai.branespace.memory.local_vector";

export const memoryModuleDescriptor: FrontendModuleDescriptor = Object.freeze({
  id: MEMORY_FRONTEND_MODULE_ID,
  title: "Memory",
  version: "1.0.0",
  apiVersion: 1,
  trust: "bundled-trusted",
  backendPluginDependencies: [MEMORY_BACKEND_PLUGIN_ID],
  views: [
    {
      id: MEMORY_MANAGER_CONTRIBUTION_ID,
      title: "Memory manager",
      description: "Inspect and govern memories retained by the Memory module.",
      category: "Modules",
      hostId: NATIVE_DOM_HOST_ID,
      placement: "system.module",
    },
  ],
} satisfies FrontendModuleDescriptor);
