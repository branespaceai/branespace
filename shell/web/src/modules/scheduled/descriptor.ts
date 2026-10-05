import type { FrontendModuleDescriptor } from "../../composition/contracts";
import { NATIVE_DOM_HOST_ID } from "../../composition/hostRegistry";

export const scheduledModuleDescriptor: FrontendModuleDescriptor = {
  id: "ai.branespace.shell.scheduled", title: "Scheduled tasks", version: "1.0.0", apiVersion: 1,
  trust: "bundled-trusted", backendPluginDependencies: [],
  views: [{ id: "workspace", title: "Scheduled", description: "Manage recurring tasks and their results.", category: "Workspaces", hostId: NATIVE_DOM_HOST_ID }],
};
