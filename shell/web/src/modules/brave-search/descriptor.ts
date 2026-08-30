import type { FrontendModuleDescriptor } from "../../composition/contracts";
import { NATIVE_DOM_HOST_ID } from "../../composition/hostRegistry";

export const BRAVE_SEARCH_FRONTEND_MODULE_ID =
  "ai.branespace.shell.brave_search";
export const BRAVE_SEARCH_MANAGER_CONTRIBUTION_ID = "manager";
export const BRAVE_SEARCH_BACKEND_PLUGIN_ID = "ai.branespace.search.brave";

export const braveSearchModuleDescriptor: FrontendModuleDescriptor =
  Object.freeze({
    id: BRAVE_SEARCH_FRONTEND_MODULE_ID,
    title: "Brave Search",
    version: "1.0.0",
    apiVersion: 1,
    trust: "bundled-trusted",
    backendPluginDependencies: [BRAVE_SEARCH_BACKEND_PLUGIN_ID],
    views: [
      {
        id: BRAVE_SEARCH_MANAGER_CONTRIBUTION_ID,
        title: "Brave Search settings",
        description: "Configure the API credential used by Brave Search.",
        category: "Modules",
        hostId: NATIVE_DOM_HOST_ID,
        placement: "system.module",
      },
    ],
  } satisfies FrontendModuleDescriptor);
