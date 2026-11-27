import { vi } from "vitest";

import type { AgenticViewOperations } from "../../../contracts/agents/agentic";
import type {
  FullRestartRecoveryNotice,
  PluginLifecycleMutationOptions,
  PluginLifecycleMutationResult,
} from "../../../contracts/plugins/pluginLifecycle";
import { type ShellAuthorityRecovery } from "./browserBindingRecovery";
import type { TrustedCommandOperations, TrustedShellSession } from "./trustedShellSession";

export const MUTATION_OPTIONS: PluginLifecycleMutationOptions = {
  plugin: {
    pluginId: "ai.branespace.example",
    name: "Example plugin",
    version: "1.0.0",
    sourceDiscovered: true,
    sourceVersion: "1.0.0",
    sourceManifestDigest: `sha256:${"a".repeat(64)}`,
    installed: true,
    lifecycleVersion: "1.0.0",
    lifecycleState: "enabled",
    enabled: true,
    activated: false,
    runtimeLoaded: false,
    preflightState: "eligible",
    preflightBlockers: [],
    runtimeState: "skipped_not_activated",
    runtimeDetail: null,
  },
};

export function mutationResult(
  overrides: Partial<PluginLifecycleMutationResult> = {},
): PluginLifecycleMutationResult {
  return {
    operation: "activate",
    pluginId: "ai.branespace.example",
    version: "1.0.0",
    state: null,
    activated: true,
    alreadyApplied: false,
    manifestDigest: `sha256:${"a".repeat(64)}`,
    runtimeArtifactRevision: `sha256:${"b".repeat(64)}`,
    runtimeReconciliation: "managed_reconnect",
    failureCode: null,
    failureDetail: null,
    ...overrides,
  };
}

export function fakeRecovery(
  renewOperation: () => Promise<
    | TrustedShellSession
    | {
        readonly session: TrustedShellSession;
        readonly recoveryNotice?: FullRestartRecoveryNotice;
      }
  >,
) {
  const renew = vi.fn(async () => {
    const renewed = await renewOperation();
    return "session" in renewed ? renewed : { session: renewed };
  });
  const armManagedRuntimeHold = vi.fn(
    async (
      _supervisorLifetimeId: string,
      _runtimeGenerationId: string,
      _subject: unknown,
    ) => "50000000-0000-4000-8000-000000000005",
  );
  const clearManagedRuntimeHold = vi.fn(
    async (
      _holdId: string,
      _supervisorLifetimeId: string,
      _runtimeGenerationId: string,
    ) => {},
  );
  const acknowledgeRecoveryNotice = vi.fn(async () => {});
  const recoveryNotice: FullRestartRecoveryNotice = Object.freeze({
    resolution: "full_restart_recovered",
    message:
      "Branespace restarted and restored the workspace. The earlier plugin command outcome was not verified. Review the current plugin state before making another change.",
    acknowledge: acknowledgeRecoveryNotice,
  });
  const retireManagedRuntimeHoldAfterSupervisorRestart = vi.fn(
    async (
      _holdId: string,
      _heldSupervisorLifetimeId: string,
      _heldRuntimeGenerationId: string,
      _currentSupervisorLifetimeId: string,
    ) => recoveryNotice,
  );
  const dispose = vi.fn();
  const value: ShellAuthorityRecovery = {
    renew,
    armManagedRuntimeHold,
    clearManagedRuntimeHold,
    retireManagedRuntimeHoldAfterSupervisorRestart,
    dispose,
  };
  return {
    value,
    renew,
    armManagedRuntimeHold,
    clearManagedRuntimeHold,
    retireManagedRuntimeHoldAfterSupervisorRestart,
    recoveryNotice,
    acknowledgeRecoveryNotice,
    dispose,
  };
}

export function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

export function fakeSession(
  label: string,
  options: {
    includeWorkspaceOperations?: boolean;
    supervisorLifetimeId?: string;
    runtimeGenerationId?: string;
    lifecycleMutation?: () => Promise<PluginLifecycleMutationResult>;
    inspectPluginInventory?: TrustedCommandOperations["inspectPluginInventory"];
  } = {},
) {
  let active = true;
  const listeners = new Set<() => void>();
  const subscribed = new Set<() => void>();
  const activatePlugin = vi.fn(
    options.lifecycleMutation ?? (async () => mutationResult()),
  );
  const installPlugin = vi.fn(
    options.lifecycleMutation ?? (async () => mutationResult()),
  );
  const enablePlugin = vi.fn(
    options.lifecycleMutation ?? (async () => mutationResult()),
  );
  const disablePlugin = vi.fn(
    options.lifecycleMutation ?? (async () => mutationResult()),
  );
  const commands = {
    queryMemoryItems: async () => label,
    ...(options.inspectPluginInventory ? { inspectPluginInventory: options.inspectPluginInventory } : {}),
    installPlugin,
    enablePlugin,
    disablePlugin,
    activatePlugin,
    ...(options.includeWorkspaceOperations === false
      ? {}
      : {
          sessionWorkspace: Object.freeze({
            listAgentSessions: async () => label,
          }),
        }),
    bindAgenticView: () =>
      Object.freeze({
        listModelOnlyCompositionPresets: async () => label,
      }) as unknown as AgenticViewOperations,
  } as unknown as TrustedCommandOperations;
  const session: TrustedShellSession = {
    commands,
    supervisorLifetimeId:
      options.supervisorLifetimeId ?? "supervisor-stable",
    runtimeGenerationId: options.runtimeGenerationId ?? `runtime-${label}`,
    isActive: () => active,
    invalidate() {
      if (!active) return;
      active = false;
      for (const listener of [...listeners]) listener();
      listeners.clear();
    },
    subscribeInvalidation(listener) {
      listeners.add(listener);
      subscribed.add(listener);
      return () => listeners.delete(listener);
    },
  };
  return {
    session,
    invalidate: () => session.invalidate(),
    emitStaleInvalidation: () => {
      for (const listener of subscribed) listener();
    },
    isActive: () => active,
    installPlugin,
    enablePlugin,
    disablePlugin,
    activatePlugin,
  };
}
