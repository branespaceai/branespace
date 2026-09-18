import type {
  MemoryManagerOperations,
  MemoryManagerViewOperations,
} from "../contracts/memory/memoryManager";
import type { BraveSearchManagerViewOperations } from "../contracts/connections/braveSearchManager";
import {
  DefaultConnectionCredentialMutationError,
  type DefaultConnectionCredentialOperations,
} from "../contracts/connections/defaultConnectionCredential";
import type { BundledSystemModuleRegistration } from "../composition/systemModules";
import { braveSearchModuleDescriptor } from "../modules/brave-search/descriptor";
import { memoryModuleDescriptor } from "../modules/memory/descriptor";
import { AgenticRunDefaultsMutationError, type AgenticRunDefaultsOperations } from "../contracts/agents/agenticRunDefaults";
import { agenticSettingsModuleDescriptor } from "../modules/agentic/settings/settingsDescriptor";

interface BundledSystemModuleBindings {
  readonly agenticRunDefaults?: () => AgenticRunDefaultsOperations | undefined;
  readonly memoryManager: () => MemoryManagerOperations | undefined;
  readonly defaultConnectionCredentials?: () =>
    | DefaultConnectionCredentialOperations
    | undefined;
}

const FORGET_EXECUTION_DEADLINE_MS = 15_000;
const BRAVE_SEARCH_OPERATION_DEADLINE_MS = 15_000;
const MAX_UNRESOLVED_FORGET_ACTIONS = 8;
const BRAVE_SEARCH_CONNECTION_TYPE_ID =
  "ai.branespace.search.brave.connection.account";
const BRAVE_SEARCH_API_KEY_REQUIREMENT = "api_key";

export function createBundledSystemModules(
  bindings: BundledSystemModuleBindings,
): readonly BundledSystemModuleRegistration[] {
  const unresolvedActions = new Map<
    string,
    {
      readonly actionId: string;
      readonly memoryId: string;
      readonly memoryScopeId: string;
      readonly expectedRevision: number;
      readonly text: string;
    }
  >();
  let retentionGeneration = 0;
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
    {
      descriptor: memoryModuleDescriptor,
      authorityAvailable: () => bindings.memoryManager() !== undefined,
      authorityUnavailableReason: () =>
        bindings.memoryManager() === undefined
          ? "Trusted Shell authority is unavailable. Open Branespace from a fresh trusted launch URL."
          : undefined,
      releaseRetainedState: () => {
        retentionGeneration += 1;
        unresolvedActions.clear();
      },
      createLoader: (hostActions) => {
        return async () => {
          if (bindings.memoryManager() === undefined) {
            throw new Error("Memory manager authority is unavailable.");
          }
          const memoryManager = Object.freeze<MemoryManagerViewOperations>({
            queryMemoryItems(options) {
              const authority = bindings.memoryManager();
              if (authority === undefined) {
                return Promise.reject(
                  new Error("Memory manager authority is unavailable."),
                );
              }
              return authority.queryMemoryItems(options);
            },
            listUnresolvedForgetRequests() {
              return Object.freeze(
                [...unresolvedActions.values()].map((item) =>
                  Object.freeze({
                    memoryId: item.memoryId,
                    memoryScopeId: item.memoryScopeId,
                    expectedRevision: item.expectedRevision,
                    text: item.text,
                  }),
                ),
              );
            },
            requestForgetMemoryItem(options) {
              const key = JSON.stringify([
                options.memoryId,
                options.memoryScopeId,
                options.expectedRevision,
              ]);
              const retryActionId = unresolvedActions.get(key)?.actionId;
              if (
                retryActionId === undefined &&
                unresolvedActions.size >= MAX_UNRESOLVED_FORGET_ACTIONS
              ) {
                return Promise.resolve({
                  kind: "refused" as const,
                  reason: "unresolved_action_capacity" as const,
                });
              }
              return hostActions.requestDestructiveConfirmation({
                title: "Forget this memory?",
                subject: options.text,
                explanation:
                  "This removes the memory from active recall. Its private history may remain for integrity and recovery; this is not forensic erasure.",
                confirmLabel:
                  retryActionId === undefined
                    ? "Forget from active recall"
                    : "Retry the same forget request",
                pendingLabel: "Forgetting…",
                signal: options.signal,
                async perform(freshActionId, signal) {
                  const actionId = retryActionId ?? freshActionId;
                  const effectGeneration = retentionGeneration;
                  const authority = bindings.memoryManager();
                  if (authority === undefined) {
                    throw new Error("Memory manager authority is unavailable.");
                  }
                  const execution = boundedExecution(
                    signal,
                    FORGET_EXECUTION_DEADLINE_MS,
                  );
                  try {
                    const result = await authority.forgetMemoryItem({
                      actionId,
                      memoryId: options.memoryId,
                      memoryScopeId: options.memoryScopeId,
                      expectedRevision: options.expectedRevision,
                      signal: execution.signal,
                    });
                    unresolvedActions.delete(key);
                    return result;
                  } catch (error) {
                    if (effectGeneration === retentionGeneration) {
                      unresolvedActions.set(key, {
                        actionId,
                        memoryId: options.memoryId,
                        memoryScopeId: options.memoryScopeId,
                        expectedRevision: options.expectedRevision,
                        text: options.text,
                      });
                    }
                    throw error;
                  } finally {
                    execution.dispose();
                  }
                },
              });
            },
          });
          const { createMemoryModule } = await import("../modules/memory/module");
          return createMemoryModule({ operations: memoryManager });
        };
      },
    },
    {
      descriptor: braveSearchModuleDescriptor,
      authorityAvailable: () =>
        bindings.defaultConnectionCredentials?.() !== undefined,
      authorityUnavailableReason: () =>
        bindings.defaultConnectionCredentials?.() === undefined
          ? "Trusted Shell authority is unavailable. Open Branespace from a fresh trusted launch URL."
          : undefined,
      createLoader: () => {
        return async () => {
          if (bindings.defaultConnectionCredentials?.() === undefined) {
            throw new Error("Brave Search settings authority is unavailable.");
          }
          const braveSearchManager =
            Object.freeze<BraveSearchManagerViewOperations>({
              async inspectConfiguration(options) {
                const authority = bindings.defaultConnectionCredentials?.();
                if (authority === undefined) {
                  throw new Error(
                    "Brave Search settings authority is unavailable.",
                  );
                }
                const execution = boundedExecution(
                  options?.signal,
                  BRAVE_SEARCH_OPERATION_DEADLINE_MS,
                );
                try {
                  const status =
                    await authority.inspectDefaultConnectionCredential({
                      connectionTypeId: BRAVE_SEARCH_CONNECTION_TYPE_ID,
                      requirementName: BRAVE_SEARCH_API_KEY_REQUIREMENT,
                      signal: execution.signal,
                    });
                  return { configured: status.configured };
                } finally {
                  execution.dispose();
                }
              },
              async configureApiKey(options) {
                const authority = bindings.defaultConnectionCredentials?.();
                if (authority === undefined) {
                  return { outcome: "refused" as const };
                }
                const execution = boundedExecution(
                  options.signal,
                  BRAVE_SEARCH_OPERATION_DEADLINE_MS,
                );
                try {
                  const result =
                    await authority.configureDefaultConnectionCredential({
                      connectionTypeId: BRAVE_SEARCH_CONNECTION_TYPE_ID,
                      requirementName: BRAVE_SEARCH_API_KEY_REQUIREMENT,
                      secretValue: options.apiKey,
                      signal: execution.signal,
                    });
                  return {
                    outcome: "configured" as const,
                    configured: true as const,
                    managedProfileReconciliation:
                      result.managedProfileReconciliation,
                  };
                } catch (error) {
                  const definitelyRefused =
                    error instanceof DefaultConnectionCredentialMutationError &&
                    error.outcome === "refused";
                  return definitelyRefused
                    ? { outcome: "refused" as const }
                    : { outcome: "outcome_unknown" as const };
                } finally {
                  execution.dispose();
                }
              },
            });
          const { createBraveSearchModule } = await import(
            "../modules/brave-search/module"
          );
          return createBraveSearchModule({ operations: braveSearchManager });
        };
      },
    },
  ];
}

function boundedExecution(
  parent: AbortSignal | undefined,
  deadlineMs: number,
) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (parent?.aborted) controller.abort();
  else parent?.addEventListener("abort", abort, { once: true });
  const timeout = window.setTimeout(() => controller.abort(), deadlineMs);
  return {
    signal: controller.signal,
    dispose() {
      window.clearTimeout(timeout);
      parent?.removeEventListener("abort", abort);
    },
  };
}
