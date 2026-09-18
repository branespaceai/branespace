import type { FrontendModuleDescriptor } from "../../../composition/contracts";

export const SPATIAL_FRONTEND_MODULE_ID = "ai.branespace.shell.spatial";

export const spatialModuleDescriptor: FrontendModuleDescriptor = Object.freeze({
  id: SPATIAL_FRONTEND_MODULE_ID,
  title: "Spatial presentation",
  version: "1.0.0",
  apiVersion: 1,
  trust: "bundled-trusted",
  backendPluginDependencies: [],
  views: [],
});
