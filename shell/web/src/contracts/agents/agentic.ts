import type { WorkspaceConversation, WorkspaceDocument } from "../plugins/workspaceDocument";
import type { SpatialSemanticNeighborhood } from "../relevance/spatial";
import type { NativeToolOption, NativeToolSelection, SequentialCompositionPresetList, WindowsShellProfile } from "../onboarding/onboarding";
import type { FunctionToolConversationOperations } from "../functionTools/functionToolRuns";
import type { RunRequestControls } from "./runRequestControls";

export interface AgenticProvider {
  readonly contractIds?: readonly string[];
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly capabilityName:
    | "agent.run"
    | "model.infer"
    | "model.embed"
    | "memory.recall"
    | "memory.observe"
    | "memory.revectorize"
    | "context.compact";
  readonly riskClass: string;
}

export interface AgenticProviderCatalog {
  readonly runtimeGenerationId?: string;
  readonly runtimeStarted: boolean;
  readonly lifecycleError: string | null;
  readonly activationError: string | null;
  readonly agentProviders: readonly AgenticProvider[];
  readonly modelProviders: readonly AgenticProvider[];
  readonly embeddingProviders: readonly AgenticProvider[];
  readonly memoryRecallProviders: readonly AgenticProvider[];
  readonly memoryObserveProviders: readonly AgenticProvider[];
  readonly memoryRevectorizeProviders?: readonly AgenticProvider[];
  readonly compactionProviders?: readonly AgenticProvider[];
}

export interface ModelContextFacts {
  readonly revision: string;
  readonly modelRevision: string | null;
  readonly contextWindowTokens: number | null;
  readonly runtimeContextTokens: number | null;
  readonly inputTokenLimit: number | null;
  readonly outputTokenLimit: number | null;
  readonly requiresRuntimeAllocation: boolean;
}

export interface ModelAdvice {
  readonly supportsThinking?: boolean;
  readonly parameterCount: number | null;
  readonly memoryFit: "estimated" | "tight" | "unknown" | "loaded" | "accelerated";
}

export interface ModelOption {
  readonly modelId: string;
  readonly availability: string;
  readonly contextFacts?: ModelContextFacts | null;
  readonly modelAdvice?: ModelAdvice;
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

export type ProviderAccountModelClassification =
  | "recommended"
  | "adapter_supported"
  | "account_available";

export interface ProviderAccountModel {
  readonly modelId: string;
  readonly classification: ProviderAccountModelClassification;
  readonly ownedBy: string | null;
  readonly createdAt: number | null;
  readonly contextFacts?: ModelContextFacts | null;
}

export interface ModelProviderAccountCatalog {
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
  readonly models: readonly ProviderAccountModel[];
}

export interface EmbeddingModelOption extends Omit<ModelOption, "modelAdvice"> {
  readonly vectorSpaceDigest: string;
  readonly dimensions: number;
}

export interface EmbeddingModelOptionCatalog
  extends Omit<ModelOptionCatalog, "options"> {
  readonly options: readonly EmbeddingModelOption[];
}

export interface ModelOnlyAgentRunIntent {
  readonly agentProviderId: string;
  readonly modelProviderId: string;
  readonly modelId: string;
  readonly goal: string;
}

export interface LocalArtifactImportInput {
  readonly content: Blob;
  readonly displayName: string;
  readonly mediaType: string;
}

export interface ImportedLocalArtifact {
  readonly artifactId: string;
  readonly versionId: string;
  readonly contentObjectId: string;
  readonly contentSizeBytes: number;
  readonly displayName: string;
  readonly mediaType: string;
}

export interface AgentSessionAttachment extends ImportedLocalArtifact {
  readonly position: number;
  /** Core-proved origin in this conversation; absent/null on unproved projections. */
  readonly isFirstAppearance?: boolean | null;
}

export interface LocalArtifactImportOutcome {
  readonly resultState: string;
  readonly resultReason: string;
  readonly artifactId: string | null;
  readonly artifact: ImportedLocalArtifact | null;
}

export interface ModelOnlyCompositionPreset {
  readonly presetId: string;
  readonly displayName: string;
  readonly agentProviderId: string;
  readonly agentProviderPluginId: string;
  readonly modelProviderId: string;
  readonly modelProviderPluginId: string;
  readonly modelId: string;
  readonly supportsImageInput?: boolean;
  readonly compactionProviderId?: string | null;
  readonly compactionProviderPluginId?: string | null;
  readonly revision: string;
  readonly availability: "available" | "unavailable" | "indeterminate";
  readonly availabilityReason: string | null;
}

export interface ModelOnlyCompositionPresetCatalog {
  readonly defaultPresetId: string | null;
  readonly presets: readonly ModelOnlyCompositionPreset[];
}

export type AgentSessionExecutionProfile =
  | "agent.run.single_move.conversation_history.model_only.v1"
  | "agent.run.single_move.conversation_history.contextual.v1"
  | "agent.run.sequential.conversation_tools_trusted_host.v2"
  | "agent.run.sequential.conversation_contextual_tools_trusted_host.v2"
  | "agent.run.sequential.conversation_tools_trusted_host.v3"
  | "agent.run.sequential.conversation_contextual_tools_trusted_host.v3"
  | "agent.run.sequential.conversation_tools_trusted_host.v4"
  | "agent.run.sequential.conversation_contextual_tools_trusted_host.v4"
  | "agent.run.sequential.conversation_contextual_tools_trusted_host.v5";

interface ModelOnlyRunAuthorityInputBase {
  readonly presetId?: string;
  readonly expectedPresetRevision?: string;
  readonly expectedCompactionScopeDigest?: string;
  readonly agentProviderId: string;
  readonly expectedAgentProviderPluginId: string;
  readonly modelProviderId: string;
  readonly expectedModelProviderPluginId: string;
  readonly modelId: string;
}

export interface LegacyModelOnlyRunAuthorityInput
  extends ModelOnlyRunAuthorityInputBase {
  readonly executionProfile:
    | "agent.run.single_move.conversation_history.model_only.v1"
    | "agent.run.single_move.conversation_history.contextual.v1";
}

export interface ToolAwareRunAuthorityInput
  extends ModelOnlyRunAuthorityInputBase {
  readonly executionProfile:
    | "agent.run.sequential.conversation_tools_trusted_host.v4"
    | "agent.run.sequential.conversation_contextual_tools_trusted_host.v5";
  readonly conversationAuthorityAgentProviderId: string;
  readonly expectedConversationAuthorityAgentProviderPluginId: string;
  readonly memoryMode: "disabled" | "bound";
  readonly memoryPluginId: string | null;
  readonly memoryRecallProviderId: string | null;
  readonly memoryObserveProviderId: string | null;
  readonly memoryScopeId: string | null;
  readonly imageGenerationProviderId: string | null;
  readonly imageGenerationProviderPluginId: string | null;
  readonly imageGenerationModelId: string | null;
  readonly webSearchProviderId: string | null;
  readonly webSearchProviderPluginId: string | null;
  readonly webSearchModelId: string | null;
}

export type ModelOnlyRunAuthorityInput =
  | LegacyModelOnlyRunAuthorityInput
  | ToolAwareRunAuthorityInput;

export type AgentRunAuthorityGrantKind =
  | "leaf_model"
  | "conversation_history"
  | "context_compaction"
  | "compaction_summary"
  | "memory_retention"
  | "memory_embedding"
  | "image_generation"
  | "web_search";

interface ModelOnlyRunAuthorityGrantBase {
  readonly kind: AgentRunAuthorityGrantKind;
  readonly state: "active" | "missing" | "revoked";
  readonly authorityScopeSchemaId:
    | "model.infer.authority_scope.v1"
    | "context.compact.authority_scope.v1"
    | "model.embed.authority_scope.v1"
    | "agent.run.conversation_context_egress_authority_scope.v2"
    | "image.generate.authority_scope.v1"
    | "image.generate.authority_scope.v2"
    | "web.search.authority_scope.v1";
  readonly authorityScopeDigest: string;
}

export interface LegacyModelOnlyRunAuthorityGrant
  extends ModelOnlyRunAuthorityGrantBase {
  readonly kind: "leaf_model" | "conversation_history" | "context_compaction" | "compaction_summary";
}

export interface ToolAwareRunAuthorityGrant
  extends ModelOnlyRunAuthorityGrantBase {
  readonly callerPluginId: string;
  readonly capabilityName:
    | "context.compact"
    | "model.infer"
    | "model.embed"
    | "image.generate"
    | "web.search";
  readonly riskClass: "high";
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly modelId: string;
  readonly providerClass: string;
  readonly dataEgressClass: string;
  readonly connectionTypeId: string | null;
}

export type ModelOnlyRunAuthorityGrant =
  | LegacyModelOnlyRunAuthorityGrant
  | ToolAwareRunAuthorityGrant;

export interface ModelOnlyRunAuthority {
  readonly operation: "inspect" | "grant" | "revoke";
  readonly state: "active" | "missing" | "revoked";
  readonly reason: string;
  readonly agentProviderId: string;
  readonly agentProviderPluginId: string;
  readonly modelProviderId: string;
  readonly modelProviderPluginId: string;
  readonly modelId: string;
  readonly providerClass: string;
  readonly dataEgressClass: string;
  readonly connectionTypeId: string | null;
  readonly callerPluginId: string;
  readonly capabilityName: "model.infer";
  readonly riskClass: "high";
  readonly executionProfile: AgentSessionExecutionProfile;
  readonly bindingDigest: string;
  readonly requiredGrants: readonly ModelOnlyRunAuthorityGrant[];
  readonly conjunctionActive: boolean;
  readonly alreadyGranted: boolean;
  readonly reactivated: boolean;
  readonly grantFound: boolean;
  readonly alreadyRevoked: boolean;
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

export type AgentSessionTurnState =
  | "queued"
  | "running"
  | "cancellation_requested"
  | "cancelled"
  | "completed"
  | "failed"
  | "outcome_unknown";

export type ProviderFailureCode =
  | "authentication_failed"
  | "access_denied"
  | "request_rejected"
  | "resource_unavailable"
  | "rate_or_quota_limited"
  | "provider_unavailable"
  | "timeout"
  | "transport_failed"
  | "provider_failed";

export interface AgentSessionSelection {
  readonly presetId: string;
  readonly presetRevision: string;
  readonly presetDisplayName: string;
  readonly agentProviderId: string;
  readonly agentProviderPluginId: string;
  readonly modelProviderId: string;
  readonly modelProviderPluginId: string;
  readonly modelId: string;
}

export interface AgentSessionSummary {
  readonly sessionId: string;
  readonly title: string;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly turnCount: number;
  readonly latestTurnId: string | null;
  readonly latestTurnState: AgentSessionTurnState | null;
  readonly activeTurnId: string | null;
  readonly activeTurnState:
    | "queued"
    | "running"
    | "cancellation_requested"
    | null;
  readonly archived: boolean;
  readonly revision: number;
}

export interface AgentSessionTokenUsage {
  readonly inputTokens: number | null;
  readonly outputTokens: number | null;
  readonly totalTokens: number | null;
  readonly modelCalls: number;
  readonly reportedCalls: number;
  readonly unreportedCalls: number;
}

export interface AgentSessionTurn {
  readonly turnId: string;
  readonly sessionId: string;
  readonly state: AgentSessionTurnState;
  readonly revision: number;
  /** Canonical accepted execution profile; absent on older Core projections. */
  readonly executionProfile?: string | null;
  readonly selection: AgentSessionSelection;
  readonly submittedMessageId: string;
  readonly submittedTextBlocks: readonly string[];
  readonly submittedContentError: string | null;
  readonly attachments: readonly AgentSessionAttachment[];
  readonly attachmentEgressConfirmed: boolean;
  readonly outputMessageId: string | null;
  readonly outputTextBlocks: readonly string[];
  readonly outputContentError: string | null;
  readonly outputArtifacts: readonly AgentSessionOutputArtifact[];
  readonly outputArtifactsError: string | null;
  /** Acquired inputs retain separate provenance; never implicit next-turn selection. */
  readonly acquiredArtifacts?: readonly AgentSessionAcquiredArtifact[];
  readonly acquiredArtifactsError?: string | null;
  /** Optional on older Core; null means usage could not be read. */
  readonly tokenUsage?: AgentSessionTokenUsage | null;
  readonly contextCompaction?: {
    readonly timestamp: string;
    readonly progress: Readonly<Record<string, unknown>>;
  } | null;
  readonly agentRunInvocationId: string | null;
  readonly jobId: string | null;
  readonly runId: string | null;
  readonly moveId: string | null;
  readonly reasonCode: string;
  readonly reason: string;
  readonly providerFailureCode: ProviderFailureCode | null;
  readonly acceptedEventSequence: number;
  readonly latestEventSequence: number;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly startedAt: string | null;
  readonly terminalAt: string | null;
}

export interface AgentSessionOutputArtifact extends ImportedLocalArtifact {
  readonly position: number;
  readonly sessionId: string;
  readonly turnId: string;
}

export interface AgentSessionAcquiredArtifact extends ImportedLocalArtifact {
  readonly position: number;
  readonly sessionId: string;
  readonly turnId: string;
}

export interface AgentSessionCatalog {
  readonly sessions: readonly AgentSessionSummary[];
  /** Invalidation watermark observed in the same Core read as these summaries. */
  readonly corpusRevision?: number;
}

/**
 * Metadata-only observation of Core's semantic-projection invalidation
 * boundary. The opaque revision covers canonical Agent-session/turn facts,
 * plugin lifecycle, feedback, and host-local relevance projection jobs,
 * without source identifiers, event payloads, or transcript content.
 */
export interface AgentSessionCorpusRevisionObservation {
  readonly revision: number;
  readonly changed: boolean;
  /** True only when every relevant change since the requested cursor is feedback. */
  readonly feedbackOnly?: boolean;
}

export interface AgentSessionView {
  readonly summary: AgentSessionSummary;
  readonly turns: readonly AgentSessionTurn[];
  readonly hasMore: boolean;
  readonly nextCursor: number | null;
}

export interface AgentSessionCreateOutcome {
  readonly session: AgentSessionSummary;
  readonly duplicate: boolean;
}

export interface AgentSessionTurnSubmissionOutcome {
  readonly turn: AgentSessionTurn;
  readonly duplicate: boolean;
}

export interface AgentSessionMutationOutcome {
  readonly session: AgentSessionSummary;
  readonly duplicate: boolean;
}

export interface AgentSessionDeletionOutcome {
  readonly sessionId: string;
  readonly deleted: true;
  readonly duplicate: boolean;
  readonly contentCleanupPending: boolean;
}

export interface AgentSessionTurnCancellationOutcome {
  readonly turn: AgentSessionTurn;
  readonly duplicate: boolean;
}

export interface AgentSessionComputerOperationApproval {
  readonly canRememberForRequest?: true;
  readonly folderForRequest?: string;
  readonly approvalId: string;
  readonly executable: string;
  readonly arguments: readonly string[];
  readonly cwd: string;
  readonly resourceReference: string;
  readonly principalClass: "current_user";
  readonly fingerprint: string;
  readonly expiresAt: string;
}

export type AgentSessionComputerOperationApprovalQuery =
  | {
      readonly state: "pending";
      readonly operation: AgentSessionComputerOperationApproval;
    }
  | {
      readonly state: "none" | "unavailable" | "outcome_unknown";
      readonly operation: null;
    };

export interface AgentSessionComputerOperationDecisionOutcome {
  readonly approvalId: string;
  readonly state:
    | "approved"
    | "denied"
    | "expired"
    | "already_decided"
    | "unavailable"
    | "outcome_unknown";
}

export type AgentSessionActivityKind =
  | "status"
  | "output_text_delta"
  | "output_text_snapshot"
  | "reasoning_summary"
  | "tool_started"
  | "tool_progress"
  | "tool_completed"
  | "tool_failed"
  | "context_compaction";

export type AgentSessionActivitySourceClass =
  | "core"
  | "agent"
  | "model"
  | "tool";

export interface AgentSessionActivity {
  readonly sessionId: string;
  readonly turnId: string;
  readonly sequence: number;
  readonly timestamp: string;
  readonly kind: AgentSessionActivityKind;
  readonly sourceClass: AgentSessionActivitySourceClass;
  readonly payload: Readonly<Record<string, unknown>>;
}

export interface AgentSessionLiveActivityItem {
  readonly contextOperationId?: string;
  readonly contextRevision?: number;
  readonly contextTerminal?: boolean;
  readonly kind: Exclude<AgentSessionActivityKind, "output_text_delta" | "output_text_snapshot">;
  readonly sourceClass: AgentSessionActivitySourceClass;
  readonly text: string;
  readonly toolName: string | null;
  readonly timestamp: string;
}

export interface AgentSessionLiveActivity {
  /** Incremental provider text, or Core's complete provisional answer blocks. */
  readonly outputText: string | readonly string[];
  readonly items: readonly AgentSessionLiveActivityItem[];
}

export interface AgenticViewAttribution {
  readonly moduleId: string;
  readonly viewId: string;
}

/**
 * Core-owned session workspace operations. These are deliberately separate
 * from a rendered Agentic view: the Shell must discover and create durable
 * sessions before it can project one session into one browser tab.
 */
export interface AgentSessionWorkspaceOperations {
  waitForAgentSessionCorpusRevision(options: {
    afterRevision: number;
    waitMilliseconds?: number;
    signal?: AbortSignal;
  }): Promise<AgentSessionCorpusRevisionObservation>;
  listAgentSessions(options?: {
    limit?: number;
    includeArchived?: boolean;
    signal?: AbortSignal;
  }): Promise<AgentSessionCatalog>;
  createAgentSession(options?: {
    idempotencyKey?: string;
    signal?: AbortSignal;
  }): Promise<AgentSessionCreateOutcome>;
  readAgentSessionCreationReceipt(options: {
    idempotencyKey: string;
    signal?: AbortSignal;
  }): Promise<AgentSessionSummary | null>;
  renameAgentSession(options: {
    sessionId: string;
    title: string;
    signal?: AbortSignal;
  }): Promise<AgentSessionMutationOutcome>;
  archiveAgentSession(options: {
    sessionId: string;
    signal?: AbortSignal;
  }): Promise<AgentSessionMutationOutcome>;
  restoreAgentSession(options: {
    sessionId: string;
    signal?: AbortSignal;
  }): Promise<AgentSessionMutationOutcome>;
  deleteAgentSessionPermanently(options: {
    sessionId: string;
    signal?: AbortSignal;
  }): Promise<AgentSessionDeletionOutcome>;
}

export type SpatialSemanticNeighborhoodQueryOptions =
  | {
      readonly focusSessionId: string;
      readonly focusTurnId?: string;
      readonly pageSize?: number;
      readonly cursor?: never;
      readonly signal?: AbortSignal;
    }
  | {
      readonly focusSessionId: string;
      readonly focusTurnId?: string;
      readonly pageSize?: never;
      readonly cursor: string;
      readonly signal?: AbortSignal;
    };

export type ComputerShellReview = "not_required" | "selected" | "disabled" | "review_required";

export interface AgenticViewOperations {
  readComputerShellReview?(profile: WindowsShellProfile, signal: AbortSignal): Promise<ComputerShellReview>;
  readChatOnlyPresetId?(options?: { signal?: AbortSignal }): Promise<string | null>;
  readSavedNativeTools?(selections: readonly NativeToolSelection[], signal: AbortSignal): Promise<readonly NativeToolOption[]>;
  readonly pendingInputs?: import("./pendingInputs").PendingInputOperations;
  readonly routing?: import("../routing/routingRuns").RoutingConversationOperations;
  readonly skills?: Pick<import("./skills").SkillOperations, "list">;
  readonly functionTools?: FunctionToolConversationOperations;
  readonly responseConstruction?: import("./responseConstruction").ResponseConstructionOperations;
  importLocalArtifact(options: {
    input: LocalArtifactImportInput;
    signal?: AbortSignal;
  }): Promise<LocalArtifactImportOutcome>;
  listModelOnlyCompositionPresets(options?: {
    signal?: AbortSignal;
  }): Promise<ModelOnlyCompositionPresetCatalog>;
  listSequentialCompositionPresets?(options?: {
    signal?: AbortSignal;
  }): Promise<SequentialCompositionPresetList>;
  inspectModelOnlyRunAuthority(options: {
    selection: ModelOnlyRunAuthorityInput;
    signal?: AbortSignal;
  }): Promise<ModelOnlyRunAuthority>;
  grantModelOnlyRunAuthority(options: {
    selection: ModelOnlyRunAuthorityInput;
    signal?: AbortSignal;
  }): Promise<ModelOnlyRunAuthority>;
  revokeModelOnlyRunAuthority(options: {
    selection: ModelOnlyRunAuthorityInput;
    grantKind?: AgentRunAuthorityGrantKind;
    signal?: AbortSignal;
  }): Promise<ModelOnlyRunAuthority>;
  listModelOptions(
    providerId: string,
    options?: { signal?: AbortSignal },
  ): Promise<ModelOptionCatalog>;
  listProviderAccountModels(
    providerId: string,
    options?: { signal?: AbortSignal },
  ): Promise<ModelProviderAccountCatalog>;
  listEmbeddingModelOptions(
    providerId: string,
    options?: { signal?: AbortSignal },
  ): Promise<EmbeddingModelOptionCatalog>;
  submitModelOnlyRun(options: {
    intent: ModelOnlyAgentRunIntent;
    signal?: AbortSignal;
  }): Promise<ModelOnlyAgentRunSubmission>;
  listDurableModelOnlyRuns(options?: {
    signal?: AbortSignal;
  }): Promise<DurableModelOnlyAgentRunCatalog>;
  listAgentSessions?(options?: {
    limit?: number;
    includeArchived?: boolean;
    signal?: AbortSignal;
  }): Promise<AgentSessionCatalog>;
  createAgentSession?: AgentSessionWorkspaceOperations["createAgentSession"];
  getAgentSession?(options: {
    sessionId: string;
    limit?: number;
    afterSequence?: number;
    signal?: AbortSignal;
  }): Promise<AgentSessionView>;
  getAgentSessionTurn?(options: {
    sessionId: string;
    turnId: string;
    signal?: AbortSignal;
  }): Promise<AgentSessionTurn>;
  getAgentSessionArtifactContent?(options: {
    sessionId: string;
    turnId: string;
    artifact: ImportedLocalArtifact;
    signal?: AbortSignal;
  }): Promise<Blob>;
  submitAgentSessionTurn?(options: {
    sessionId: string;
    presetId: string;
    presetRevision: string;
    sequentialPresetId?: string;
    sequentialPresetRevision?: string;
    runControls?: RunRequestControls;
    modelId?: string;
    goalTextBlocks: readonly string[];
    attachments?: readonly ImportedLocalArtifact[];
    attachmentEgressConfirmed?: boolean;
    signal?: AbortSignal;
  }): Promise<AgentSessionTurnSubmissionOutcome>;
  recoverAgentSessionTurnSubmission?(options: {
    sessionId: string;
    agentProviderId: string;
    signal?: AbortSignal;
  }): Promise<AgentSessionTurnSubmissionOutcome | null>;
  getAgentSessionComputerOperationApproval?(options: {
    sessionId: string;
    turnId: string;
    signal?: AbortSignal;
  }): Promise<AgentSessionComputerOperationApprovalQuery>;
  decideAgentSessionComputerOperation?(options: {
    sessionId: string;
    turnId: string;
    approvalId: string;
    decision: "approve" | "deny";
    rememberForRequest?: true;
    allowFolderForRequest?: true;
    signal?: AbortSignal;
  }): Promise<AgentSessionComputerOperationDecisionOutcome>;
  renameAgentSession?(options: {
    sessionId: string;
    title: string;
    signal?: AbortSignal;
  }): Promise<AgentSessionMutationOutcome>;
  archiveAgentSession?(options: {
    sessionId: string;
    signal?: AbortSignal;
  }): Promise<AgentSessionMutationOutcome>;
  restoreAgentSession?(options: {
    sessionId: string;
    signal?: AbortSignal;
  }): Promise<AgentSessionMutationOutcome>;
  deleteAgentSessionPermanently?(options: {
    sessionId: string;
    signal?: AbortSignal;
  }): Promise<AgentSessionDeletionOutcome>;
  cancelAgentSessionTurn?(options: {
    sessionId: string;
    turnId: string;
    signal?: AbortSignal;
  }): Promise<AgentSessionTurnCancellationOutcome>;
  streamAgentSession?(options: {
    sessionId: string;
    activityAfterByTurn?: Readonly<Record<string, number>>;
    onSnapshot(snapshot: AgentSessionView): void;
    onActivity?(activity: AgentSessionActivity): void;
    signal?: AbortSignal;
  }): Promise<void>;
  querySpatialSemanticNeighborhood?(
    options: SpatialSemanticNeighborhoodQueryOptions,
  ): Promise<SpatialSemanticNeighborhood>;
}

export interface AgenticHostOperations {
  openWorkspaceConversation?(document: WorkspaceDocument): Promise<WorkspaceConversation>;
  workspaceDocumentLifetime?(sessionId: string): AbortSignal | undefined;
  readonly sessionWorkspace: AgentSessionWorkspaceOperations;
  bindAgenticView(attribution: AgenticViewAttribution): AgenticViewOperations;
}

export interface AgenticRuntimeOperations {
  listProviders(options?: {
    signal?: AbortSignal;
  }): Promise<AgenticProviderCatalog>;
}
