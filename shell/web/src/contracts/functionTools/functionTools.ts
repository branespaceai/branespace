import type {
  SequentialCompositionPresetCreateInput,
  SequentialCompositionPresetV5,
} from "../onboarding/onboarding";

export const FUNCTION_TOOL_FAMILY =
  "agent.run.composition_preset.sequential_function_tools_trusted_host.v1";
export const TEXT_FUNCTION_TOOLS =
  "agent.run.sequential.conversation_function_tools_trusted_host.v1";
export const CONTEXTUAL_FUNCTION_TOOLS =
  "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1";
export const OPTIONAL_CONTEXT_FUNCTION_TOOLS =
  "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2";
export const INSTRUCTION_CONTEXT_FUNCTION_TOOLS =
  "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3";
export const UNIFIED_FUNCTION_TOOLS =
  "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4";
export type FunctionToolExecutionProfile =
  | typeof TEXT_FUNCTION_TOOLS
  | typeof CONTEXTUAL_FUNCTION_TOOLS
  | typeof OPTIONAL_CONTEXT_FUNCTION_TOOLS
  | typeof INSTRUCTION_CONTEXT_FUNCTION_TOOLS
  | typeof UNIFIED_FUNCTION_TOOLS;

export interface FunctionToolOption {
  readonly bindingId: string;
  readonly selectionKey: string;
  readonly reviewDigest: string;
  readonly toolScopeDigest?: string;
  readonly gatewayRenewalDigest?: string;
  readonly sourceClass: "typed_capability" | "remote_mcp";
  readonly sourceId: string;
  readonly providerId: string;
  readonly projectionId: string | null;
  readonly remoteToolId: string | null;
  readonly catalogOperationId: string | null;
  readonly connectionId: string | null;
  readonly publicName: string;
  readonly publicDescription: string;
  readonly riskClass: "low" | "medium" | "high" | "critical";
  readonly effectClass:
    | "read_only"
    | "idempotent_write"
    | "non_idempotent_write"
    | "unclassified_external";
  readonly dataEgressClass:
    | "none"
    | "external_provider"
    | "delegated"
    | "local_process"
    | "local_network"
    | "user_owned_remote";
}

export interface FunctionToolOptions {
  readonly snapshotId: string;
  readonly modelScopeDigest?: string;
  readonly modelProviderId: string;
  readonly modelId: string;
  readonly modelContractId:
    | "model.infer.tools.v1"
    | "model.infer.contextual_tools.v1"
    | "model.infer.contextual_tools.v2"
    | "model.infer.contextual_tools.v3"
    | "model.infer.contextual_tools.v4";
  readonly presetId: string | null;
  readonly presetRevision: string | null;
  readonly options: readonly FunctionToolOption[];
  readonly expiresInSeconds: number;
}

export interface FunctionToolProfile
  extends Omit<SequentialCompositionPresetV5, "family" | "executionProfile"> {
  readonly family: typeof FUNCTION_TOOL_FAMILY;
  readonly executionProfile: FunctionToolExecutionProfile;
  readonly functionToolBindings: readonly (FunctionToolOption & {
    readonly ordinal: number;
  })[];
  readonly functionToolBindingSetDigest: string;
  readonly status: "active" | "deleted";
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly deletedAt: string | null;
}

export interface FunctionToolProfilePage {
  readonly presets: readonly FunctionToolProfile[];
  readonly limit: number;
  readonly returnedCount: number;
  readonly nextAfterPresetId: string | null;
}

export interface FunctionToolLeafDependents {
  readonly presetId: string;
  readonly presetRevision: string;
  readonly presetStatus: "active" | "deleted";
  readonly toolBindingId: string;
  readonly grant: {
    readonly callerPluginId: string;
    readonly capabilityName: "mcp.tool.invoke";
    readonly riskClass: "critical";
    readonly authorityScopeSchemaId: "mcp.tool.invoke.authority_scope.v1";
    readonly authorityScopeDigest: string;
  };
  readonly profiles: readonly {
    readonly presetId: string;
    readonly presetRevision: string;
    readonly displayName: string;
    readonly selections: readonly {
      readonly bindingId: string;
      readonly publicName: string;
    }[];
  }[];
  readonly limit: number;
  readonly examinedProfileCount: number;
  readonly nextAfterPresetId: string | null;
  readonly coverage: "active_saved_function_tool_profiles";
  readonly otherPathsMayDepend: true;
}

export interface FunctionToolAgentChoice {
  readonly providerId: string;
  readonly providerPluginId: string;
}
export interface FunctionToolModelChoice extends FunctionToolAgentChoice {
  readonly modelId: string;
  readonly providerClass: string;
  readonly dataEgressClass: string;
}
export interface FunctionToolComputerChoice {
  readonly resourceReference: string;
  readonly computerSelectionId: string;
  readonly displayLabel: string;
  readonly targetKind: string;
  readonly trustClass: string;
  readonly containment: string;
}
export interface FunctionToolCompositionOptions {
  readonly executionProfile: FunctionToolExecutionProfile;
  readonly hostGenerationId: string;
  readonly agentOptions: readonly FunctionToolAgentChoice[];
  readonly modelOptions: readonly FunctionToolModelChoice[];
  readonly computerOptions: readonly FunctionToolComputerChoice[];
}

export interface FunctionToolProfileWrite
  extends SequentialCompositionPresetCreateInput {
  readonly executionProfile: FunctionToolExecutionProfile;
  readonly snapshotId: string;
  readonly bindingIds: readonly string[];
}
export interface FunctionToolProfileMutation {
  readonly preset: FunctionToolProfile;
  readonly changed: boolean;
}

/** Optional additions to an existing Agent profile; identity remains unchanged. */
export type AgentToolSelection = Pick<
  FunctionToolProfileWrite, "executionProfile" | "snapshotId" | "bindingIds"
>;
export class FunctionToolOptionsReadError extends Error {
  constructor(readonly reason: "connections_changed") {
    super("A selected connection needs a current tool list.");
    this.name = "FunctionToolOptionsReadError";
  }
}
export class FunctionToolProfileMutationError extends Error {
  constructor(readonly outcome: "refused" | "conflict" | "outcome_unknown") {
    super(
      outcome === "outcome_unknown"
        ? "Core may have saved this change. Refresh profiles and inspect the saved state before another command."
        : outcome === "conflict"
          ? "The profile or tool options changed. Refresh before saving."
          : "Core refused this profile change.",
    );
    this.name = "FunctionToolProfileMutationError";
  }
}
type Request = { readonly signal?: AbortSignal };
export interface FunctionToolProfileOperations {
  listFunctionToolLeafDependents(
    options: Request & {
      readonly presetId: string;
      readonly expectedRevision: string;
      readonly toolBindingId: string;
      readonly limit?: number;
      readonly afterPresetId?: string;
    },
  ): Promise<FunctionToolLeafDependents>;

  listFunctionToolProfiles(
    options?: Request & {
      readonly limit?: number;
      readonly afterPresetId?: string;
    },
  ): Promise<FunctionToolProfilePage>;
  inspectFunctionToolProfile(
    options: Request & { readonly presetId: string },
  ): Promise<FunctionToolProfile>;
  createFunctionToolProfile(
    options: FunctionToolProfileWrite,
  ): Promise<FunctionToolProfileMutation>;
  replaceFunctionToolProfile(
    options: FunctionToolProfileWrite & {
      readonly presetId: string;
      readonly expectedRevision: string;
    },
  ): Promise<FunctionToolProfileMutation>;
  deleteFunctionToolProfile(
    options: Request & {
      readonly presetId: string;
      readonly expectedRevision: string;
    },
  ): Promise<FunctionToolProfileMutation>;
  listFunctionToolCompositionOptions(
    options: Request & {
      readonly executionProfile: FunctionToolExecutionProfile;
    },
  ): Promise<FunctionToolCompositionOptions>;
  listFunctionToolOptions(
    options: Request & {
      readonly executionProfile: FunctionToolExecutionProfile;
      readonly modelProviderId: string;
      readonly modelId: string;
      readonly presetId?: string;
      readonly presetRevision?: string;
      readonly remoteCatalogOperationIds?: readonly string[];
      readonly previewOnly?: boolean;
    },
  ): Promise<FunctionToolOptions>;
}
