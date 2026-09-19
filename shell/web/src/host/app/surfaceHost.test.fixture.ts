import { NATIVE_DOM_HOST_ID } from "../../composition/hostRegistry";
import type { BundledSystemModuleRegistration } from "../../composition/systemModules";
import type { PluginInventory } from "../../contracts/plugins/pluginSystem";

export function systemModuleRegistration(
  runtimeDisposed: () => void,
): BundledSystemModuleRegistration {
  return {
    authorityAvailable: () => true,
    descriptor: {
      id: "ai.branespace.shell.memory",
      title: "Memory",
      version: "1.0.0",
      apiVersion: 1,
      trust: "bundled-trusted",
      backendPluginDependencies: ["ai.branespace.memory.local_vector"],
      views: [
        {
          id: "manager",
          title: "Memory manager",
          description: "Manage retained memories.",
          hostId: NATIVE_DOM_HOST_ID,
          placement: "system.module",
        },
      ],
    },
    createLoader: () => async () => ({
      apiVersion: 1,
      activate: () => ({
        createView: () => ({
          kind: "dom",
          mount(container: HTMLElement) {
            container.textContent = "Memory manager content";
            return { dispose: () => container.replaceChildren() };
          },
          dispose() {},
        }),
        dispose: runtimeDisposed,
      }),
    }),
  };
}

export function memoryInventory(): PluginInventory {
  return {
    runtimeGenerationId: "10000000-0000-4000-8000-000000000001",
    sourceDiscoveredCount: 1,
    sourceErrorCount: 0,
    sourceConflictCount: 0,
    lifecycleRecordCount: 1,
    lifecycleError: null,
    activationError: null,
    runtimeSourceErrorCount: 0,
    runtimeSourceConflictCount: 0,
    runtimeLifecycleError: null,
    runtimeActivationError: null,
    runtimeStarted: true,
    activatedRuntimeIdentityOmittedCount: 0,
    activatedRuntimeIdentities: [],
    entries: [
      {
        pluginId: "ai.branespace.memory.local_vector",
        name: "Memory",
        version: "0.2.2",
        sourceDiscovered: true,
        sourceVersion: "0.2.2",
        sourceManifestDigest: `sha256:${"1".repeat(64)}`,
        installed: true,
        lifecycleVersion: "0.2.2",
        lifecycleState: "enabled",
        enabled: true,
        activated: true,
        runtimeLoaded: true,
        preflightState: "eligible",
        preflightBlockers: [],
        runtimeState: "loaded",
        runtimeDetail: "Runtime provider registered.",
      },
    ],
  };
}

export function localReleaseDifferenceInventory(): PluginInventory {
  const current = memoryInventory();
  const plugin = current.entries[0];
  if (plugin === undefined) {
    throw new Error("Expected the memory inventory fixture to contain a plugin.");
  }
  return {
    ...current,
    entries: [
      {
        ...plugin,
        version: "0.2.4",
        sourceVersion: "0.2.4",
        lifecycleVersion: "0.2.3",
      },
    ],
  };
}
