import type { FrontendModuleDescriptor } from "../../../composition/contracts";
import { NATIVE_DOM_HOST_ID } from "../../../composition/hostRegistry";

export const AGENTIC_FRONTEND_MODULE_ID = "ai.branespace.shell.agentic";
export const AGENTIC_WORKSPACE_CONTRIBUTION_ID = "workspace";

export const agenticModuleDescriptor: FrontendModuleDescriptor = Object.freeze({
  id: AGENTIC_FRONTEND_MODULE_ID,
  title: "Agentic Workspace",
  version: "1.0.0",
  apiVersion: 1,
  trust: "bundled-trusted",
  backendPluginDependencies: [],
  views: [
    {
      id: AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      title: "Agentic Workspace",
      description: "Start a durable conversation with an Agent.",
      category: "Workspaces",
      hostId: NATIVE_DOM_HOST_ID,
    },
  ],
});
