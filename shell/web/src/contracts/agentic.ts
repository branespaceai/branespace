export interface AgenticProvider {
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly capabilityName: "agent.run" | "model.infer";
  readonly riskClass: string;
}

export interface AgenticProviderCatalog {
  readonly runtimeStarted: boolean;
  readonly lifecycleError: string | null;
  readonly activationError: string | null;
  readonly agentProviders: readonly AgenticProvider[];
  readonly modelProviders: readonly AgenticProvider[];
}

export interface ModelOption {
  readonly modelId: string;
  readonly availability: string;
}

export interface ModelOptionCatalog {
  readonly state: "ready" | "unavailable";
  readonly reason: string | null;
  readonly requestedProviderId: string;
  readonly providerId: string | null;
  readonly providerPluginId: string | null;
  readonly capabilityName: string | null;
  readonly providerClass: string | null;
  readonly dataEgressClass: string | null;
  readonly connectionTypeId: string | null;
  readonly providerArtifactDigest: string | null;
  readonly options: readonly ModelOption[];
}

export interface ModelOnlyAgentRunIntent {
  readonly agentProviderId: string;
  readonly modelProviderId: string;
  readonly modelId: string;
  readonly goal: string;
}

export interface ModelOnlyAgentRunResult {
  readonly resultState: string;
  readonly resultReason: string;
  readonly invocationState: string | null;
  readonly invocationReason: string | null;
  readonly agentRunInvocationId: string | null;
  readonly jobId: string | null;
  readonly runId: string | null;
  readonly moveId: string | null;
  readonly childModelInvocationId: string | null;
  readonly traceEventId: string | null;
  readonly traceEventSequence: number | null;
  readonly output: readonly string[] | null;
}

export type ModelOnlyAgentRunSubmission =
  | {
      readonly state: "received";
      readonly attemptId: string;
      readonly result: ModelOnlyAgentRunResult;
    }
  | {
      readonly state: "outcome_unknown";
      readonly attemptId: string;
      readonly result: ModelOnlyAgentRunResult | null;
    };

export interface DurableModelOnlyAgentRun {
  readonly jobId: string;
  readonly createdAt: string;
  readonly inspectionState: string;
  readonly inspectionReason: string;
  readonly agentRunInvocationId: string | null;
  readonly runId: string | null;
  readonly moveId: string | null;
  readonly childModelInvocationId: string | null;
  readonly jobState: string | null;
  readonly runState: string | null;
  readonly moveState: string | null;
  readonly relationId: string | null;
  readonly outerTraceEventId: string | null;
  readonly failureClosureEventId: string | null;
  readonly diagnosticCount: number;
}

export interface DurableModelOnlyAgentRunCatalog {
  readonly runs: readonly DurableModelOnlyAgentRun[];
  readonly scannedThroughSequence: number;
  readonly historyTruncated: boolean;
}

export interface AgenticViewAttribution {
  readonly moduleId: string;
  readonly viewId: string;
}

export interface AgenticViewOperations {
  listModelOptions(
    providerId: string,
    options?: { signal?: AbortSignal },
  ): Promise<ModelOptionCatalog>;
  submitModelOnlyRun(options: {
    intent: ModelOnlyAgentRunIntent;
    signal?: AbortSignal;
  }): Promise<ModelOnlyAgentRunSubmission>;
  listDurableModelOnlyRuns(options?: {
    signal?: AbortSignal;
  }): Promise<DurableModelOnlyAgentRunCatalog>;
}

export interface AgenticHostOperations {
  bindAgenticView(attribution: AgenticViewAttribution): AgenticViewOperations;
}

export interface AgenticRuntimeOperations {
  listProviders(options?: {
    signal?: AbortSignal;
  }): Promise<AgenticProviderCatalog>;
}
