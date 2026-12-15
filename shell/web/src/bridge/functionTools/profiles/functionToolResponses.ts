import {
  CONTEXTUAL_FUNCTION_TOOLS,
  OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
  UNIFIED_FUNCTION_TOOLS,
  FUNCTION_TOOL_FAMILY,
  TEXT_FUNCTION_TOOLS,
  type FunctionToolCompositionOptions,
  type FunctionToolLeafDependents,
  type FunctionToolOption,
  type FunctionToolOptions,
  type FunctionToolProfile,
  type FunctionToolProfileMutation,
  type FunctionToolProfilePage,
} from "../../../contracts/functionTools/functionTools";
import {
  requireArray,
  requireBoolean,
  requireBoundedText,
  requireExactRecord,
  requirePattern,
  requireSequence,
  requireString,
} from "../../agents/agenticProjectionValidation";

export const functionToolProfileId = (value: unknown) =>
  requirePattern(value, /^preset_[0-9a-f]{32}$/, "Profile identity");
export const functionToolRevision = (value: unknown) =>
  requirePattern(value, /^rev_[0-9a-f]{32}$/, "Profile revision");
export const functionToolOpaqueId = (value: unknown) =>
  requirePattern(
    value,
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/,
    "Selection identity",
  );
const digest = (value: unknown) =>
  requirePattern(value, /^sha256:[0-9a-f]{64}$/, "Digest");
export const functionToolString = (value: unknown, max = 255) =>
  requireString(value, 1, max, "Profile value");
export function invalidFunctionToolResponse(): never {
  throw new TypeError("Function tool profile response is invalid.");
}
export function functionToolOneOf<const T extends string>(
  value: unknown,
  values: readonly T[],
): T {
  if (typeof value !== "string" || !values.includes(value as T))
    return invalidFunctionToolResponse();
  return value as T;
}
export const functionToolProfileKind = (value: unknown) =>
  functionToolOneOf(value, [TEXT_FUNCTION_TOOLS, CONTEXTUAL_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS, INSTRUCTION_CONTEXT_FUNCTION_TOOLS, UNIFIED_FUNCTION_TOOLS]);
export function functionToolInteger(
  value: unknown,
  minimum: number,
  maximum: number,
): number {
  const number = requireSequence(value, "Profile count");
  if (number < minimum || number > maximum)
    return invalidFunctionToolResponse();
  return number;
}
export function functionToolArray(
  value: unknown,
  maximum: number,
): readonly unknown[] {
  const array = requireArray(value, "Profile collection");
  if (array.length > maximum) return invalidFunctionToolResponse();
  return array;
}
function nullable<T>(value: unknown, parse: (value: unknown) => T): T | null {
  return value === null ? null : parse(value);
}
export function uniqueFunctionToolIds(values: readonly string[]): void {
  if (values.length !== new Set(values).size) invalidFunctionToolResponse();
}
function sorted(values: readonly string[]): void {
  uniqueFunctionToolIds(values);
  if (values.some((value, index) => index > 0 && values[index - 1]! >= value))
    invalidFunctionToolResponse();
}

const TOOL_KEYS = [
  "binding_id",
  "selection_key",
  "review_digest",
  "source_class",
  "source_id",
  "provider_id",
  "projection_id",
  "remote_tool_id",
  "catalog_operation_id",
  "connection_id",
  "public_name",
  "public_description",
  "risk_class",
  "effect_class",
  "data_egress_class",
];
function optionRecord(value: unknown, extra: string[] = []) {
  const optional = ["tool_scope_digest", "gateway_renewal_digest"].filter(key =>
    value !== null && typeof value === "object" && Object.hasOwn(value, key));
  return requireExactRecord(value, [...TOOL_KEYS, ...optional, ...extra]);
}
function optionFields(record: Record<string, unknown>, savedProfile = false): FunctionToolOption {
  const result: FunctionToolOption = {
    bindingId: functionToolOpaqueId(record.binding_id),
    selectionKey: digest(record.selection_key),
    reviewDigest: digest(record.review_digest),
    ...(Object.hasOwn(record, "tool_scope_digest") ? { toolScopeDigest: digest(record.tool_scope_digest) } : {}),
    ...(Object.hasOwn(record, "gateway_renewal_digest") ? { gatewayRenewalDigest: digest(record.gateway_renewal_digest) } : {}),
    sourceClass: functionToolOneOf(record.source_class, [
      "typed_capability",
      "remote_mcp",
    ]),
    sourceId: functionToolString(record.source_id),
    providerId: functionToolString(record.provider_id),
    projectionId: nullable(record.projection_id, functionToolString),
    remoteToolId: nullable(record.remote_tool_id, functionToolString),
    catalogOperationId: nullable(
      record.catalog_operation_id,
      functionToolOpaqueId,
    ),
    connectionId: nullable(record.connection_id, (value) =>
      requirePattern(value, /^conn_[0-9a-f]{32}$/, "Connection identity"),
    ),
    publicName: functionToolString(record.public_name, 128),
    publicDescription: requireBoundedText(
      record.public_description,
      4096,
      "Tool description",
    ),
    riskClass: functionToolOneOf(record.risk_class, [
      "low",
      "medium",
      "high",
      "critical",
    ]),
    effectClass: functionToolOneOf(record.effect_class, [
      "read_only",
      "idempotent_write",
      "non_idempotent_write",
      "unclassified_external",
    ]),
    dataEgressClass: functionToolOneOf(record.data_egress_class, [
      "none",
      "external_provider",
      "delegated",
      "local_process",
      "local_network",
      "user_owned_remote",
    ]),
  };
  const typed = result.sourceClass === "typed_capability";
  if (
    (result.projectionId !== null) !== typed ||
    (result.remoteToolId === null) !== typed ||
    (!typed && !savedProfile &&
      (result.catalogOperationId === null) !== (result.connectionId === null)) ||
    (typed && (result.catalogOperationId !== null || result.gatewayRenewalDigest !== undefined)) ||
    (typed &&
      result.connectionId !== null &&
      result.dataEgressClass !== "external_provider")
  )
    return invalidFunctionToolResponse();
  return result;
}

export function parseFunctionToolOptions(value: unknown): FunctionToolOptions {
  const hasScope = value !== null && typeof value === "object" && Object.hasOwn(value, "model_scope_digest");
  const record = requireExactRecord(value, [
    ...(hasScope ? ["model_scope_digest"] : []),
    "schema_id",
    "tool_options_snapshot_id",
    "model_provider_id",
    "model_id",
    "model_contract_id",
    "preset_id",
    "preset_revision",
    "options",
    "expires_in_seconds",
  ]);
  functionToolOneOf(record.schema_id, ["agent.tool.options_snapshot.v1"]);
  const result: FunctionToolOptions = {
    ...(hasScope ? { modelScopeDigest: digest(record.model_scope_digest) } : {}),
    snapshotId: functionToolOpaqueId(record.tool_options_snapshot_id),
    modelProviderId: functionToolString(record.model_provider_id),
    modelId: functionToolString(record.model_id),
    modelContractId: functionToolOneOf(record.model_contract_id, [
      "model.infer.tools.v1",
      "model.infer.contextual_tools.v1",
      "model.infer.contextual_tools.v2",
      "model.infer.contextual_tools.v3",
      "model.infer.contextual_tools.v4",
    ]),
    presetId: nullable(record.preset_id, functionToolProfileId),
    presetRevision: nullable(record.preset_revision, functionToolRevision),
    options: functionToolArray(record.options, 256).map((item) =>
      optionFields(optionRecord(item)),
    ),
    expiresInSeconds: functionToolInteger(record.expires_in_seconds, 0, 60),
  };
  if ((result.presetId === null) !== (result.presetRevision === null))
    return invalidFunctionToolResponse();
  uniqueFunctionToolIds(result.options.map((item) => item.bindingId));
  uniqueFunctionToolIds(result.options.map((item) => item.selectionKey));
  if (
    result.options.some(
      (item) =>
        item.sourceClass === "remote_mcp" && item.catalogOperationId === null,
    )
  )
    return invalidFunctionToolResponse();
  return result;
}

export function parseFunctionToolLeafDependents(
  value: unknown,
): FunctionToolLeafDependents {
  const record = requireExactRecord(value, [
    "preset_id",
    "preset_revision",
    "preset_status",
    "tool_binding_id",
    "grant",
    "profiles",
    "limit",
    "examined_profile_count",
    "next_after_preset_id",
    "coverage",
    "other_paths_may_depend",
  ]);
  const grant = requireExactRecord(record.grant, [
    "caller_plugin_id",
    "capability_name",
    "risk_class",
    "authority_scope_schema_id",
    "authority_scope_digest",
  ]);
  if (record.other_paths_may_depend !== true)
    return invalidFunctionToolResponse();
  const result: FunctionToolLeafDependents = {
    presetId: functionToolProfileId(record.preset_id),
    presetRevision: functionToolRevision(record.preset_revision),
    presetStatus: functionToolOneOf(record.preset_status, [
      "active",
      "deleted",
    ]),
    toolBindingId: functionToolOpaqueId(record.tool_binding_id),
    grant: {
      callerPluginId: functionToolString(grant.caller_plugin_id),
      capabilityName: functionToolOneOf(grant.capability_name, [
        "mcp.tool.invoke",
      ]),
      riskClass: functionToolOneOf(grant.risk_class, ["critical"]),
      authorityScopeSchemaId: functionToolOneOf(
        grant.authority_scope_schema_id,
        ["mcp.tool.invoke.authority_scope.v1"],
      ),
      authorityScopeDigest: digest(grant.authority_scope_digest),
    },
    profiles: functionToolArray(record.profiles, 100).map((value) => {
      const item = requireExactRecord(value, [
        "preset_id",
        "preset_revision",
        "display_name",
        "selections",
      ]);
      const selections = functionToolArray(item.selections, 32).map((value) => {
        const tool = requireExactRecord(value, ["binding_id", "public_name"]);
        return {
          bindingId: functionToolOpaqueId(tool.binding_id),
          publicName: functionToolString(tool.public_name, 128),
        };
      });
      if (!selections.length) return invalidFunctionToolResponse();
      uniqueFunctionToolIds(selections.map((tool) => tool.bindingId));
      return {
        presetId: functionToolProfileId(item.preset_id),
        presetRevision: functionToolRevision(item.preset_revision),
        displayName: functionToolString(item.display_name),
        selections,
      };
    }),
    limit: functionToolInteger(record.limit, 1, 100),
    examinedProfileCount: functionToolInteger(
      record.examined_profile_count,
      0,
      100,
    ),
    nextAfterPresetId: nullable(
      record.next_after_preset_id,
      functionToolProfileId,
    ),
    coverage: functionToolOneOf(record.coverage, [
      "active_saved_function_tool_profiles",
    ]),
    otherPathsMayDepend: true,
  };
  sorted(result.profiles.map((item) => item.presetId));
  if (
    result.profiles.length > result.examinedProfileCount ||
    result.examinedProfileCount > result.limit ||
    (result.nextAfterPresetId !== null &&
      (result.examinedProfileCount !== result.limit ||
        result.profiles.some(
          (item) => item.presetId > result.nextAfterPresetId!,
        )))
  )
    return invalidFunctionToolResponse();
  return result;
}

const PRESET_KEYS = [
  "family",
  "execution_profile",
  "preset_id",
  "display_name",
  "agent_provider_id",
  "agent_provider_plugin_id",
  "model_provider_id",
  "model_provider_plugin_id",
  "model_id",
  "compaction_provider_id",
  "compaction_provider_plugin_id",
  "memory_mode",
  "memory_plugin_id",
  "memory_recall_provider_id",
  "memory_observe_provider_id",
  "memory_scope_id",
  "computer_selection_id",
  "image_generation_provider_id",
  "image_generation_provider_plugin_id",
  "image_generation_model_id",
  "web_search_provider_id",
  "web_search_provider_plugin_id",
  "web_search_model_id",
  "revision",
  "status",
  "created_at",
  "updated_at",
  "deleted_at",
  "availability",
  "availability_reason",
  "function_tool_bindings",
  "function_tool_binding_set_digest",
];
export function parseFunctionToolProfile(value: unknown): FunctionToolProfile {
  const record = requireExactRecord(value, PRESET_KEYS);
  const result: FunctionToolProfile = {
    family: functionToolOneOf(record.family, [FUNCTION_TOOL_FAMILY]),
    executionProfile: functionToolProfileKind(record.execution_profile),
    presetId: functionToolProfileId(record.preset_id),
    displayName: functionToolString(record.display_name, 128),
    agentProviderId: functionToolString(record.agent_provider_id),
    agentProviderPluginId: functionToolString(record.agent_provider_plugin_id),
    modelProviderId: functionToolString(record.model_provider_id),
    modelProviderPluginId: functionToolString(record.model_provider_plugin_id),
    modelId: functionToolString(record.model_id),
    compactionProviderId: nullable(record.compaction_provider_id, functionToolString),
    compactionProviderPluginId: nullable(record.compaction_provider_plugin_id, functionToolString),
    memoryMode: functionToolOneOf(record.memory_mode, ["disabled", "bound"]),
    memoryPluginId: nullable(record.memory_plugin_id, functionToolString),
    memoryRecallProviderId: nullable(
      record.memory_recall_provider_id,
      functionToolString,
    ),
    memoryObserveProviderId: nullable(
      record.memory_observe_provider_id,
      functionToolString,
    ),
    memoryScopeId: nullable(record.memory_scope_id, functionToolString),
    computerSelectionId: digest(record.computer_selection_id),
    imageGenerationProviderId: nullable(
      record.image_generation_provider_id,
      functionToolString,
    ),
    imageGenerationProviderPluginId: nullable(
      record.image_generation_provider_plugin_id,
      functionToolString,
    ),
    imageGenerationModelId: nullable(
      record.image_generation_model_id,
      functionToolString,
    ),
    webSearchProviderId: nullable(
      record.web_search_provider_id,
      functionToolString,
    ),
    webSearchProviderPluginId: nullable(
      record.web_search_provider_plugin_id,
      functionToolString,
    ),
    webSearchModelId: nullable(record.web_search_model_id, functionToolString),
    revision: functionToolRevision(record.revision),
    status: functionToolOneOf(record.status, ["active", "deleted"]),
    createdAt: timestamp(record.created_at),
    updatedAt: timestamp(record.updated_at),
    deletedAt: nullable(record.deleted_at, timestamp),
    availability: functionToolOneOf(record.availability, [
      "available",
      "unavailable",
      "indeterminate",
    ]),
    availabilityReason: nullable(
      record.availability_reason,
      functionToolString,
    ),
    functionToolBindings: functionToolArray(
      record.function_tool_bindings,
      32,
    ).map((item, index) => {
      const binding = optionRecord(item, ["ordinal"]);
      const ordinal = functionToolInteger(binding.ordinal, 1, 32);
      if (ordinal !== index + 1) return invalidFunctionToolResponse();
      const option = optionFields(binding, true);
      if (option.catalogOperationId !== null)
        return invalidFunctionToolResponse();
      return { ...option, ordinal };
    }),
    functionToolBindingSetDigest: digest(
      record.function_tool_binding_set_digest,
    ),
  };
  const memory = [
    result.memoryPluginId,
    result.memoryRecallProviderId,
    result.memoryObserveProviderId,
    result.memoryScopeId,
  ];
  if (
    memory.some(
      (item) => (item === null) !== (result.memoryMode === "disabled"),
    )
  )
    return invalidFunctionToolResponse();
  for (const group of [
    [
      result.imageGenerationProviderId,
      result.imageGenerationProviderPluginId,
      result.imageGenerationModelId,
    ],
    [
      result.webSearchProviderId,
      result.webSearchProviderPluginId,
      result.webSearchModelId,
    ],
  ])
    if (group.some((item) => (item === null) !== (group[0] === null)))
      return invalidFunctionToolResponse();
  if (
    (result.status === "deleted") !== (result.deletedAt !== null) ||
    (result.availability === "available") !==
      (result.availabilityReason === null)
  )
    return invalidFunctionToolResponse();
  uniqueFunctionToolIds(
    result.functionToolBindings.map((item) => item.bindingId),
  );
  uniqueFunctionToolIds(result.functionToolBindings.map((item) => item.selectionKey));
  return result;
}

function timestamp(value: unknown): string {
  const result = functionToolString(value, 64);
  if (
    !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d/.test(result) ||
    !Number.isFinite(Date.parse(result))
  )
    return invalidFunctionToolResponse();
  return result;
}
export function parseFunctionToolMutation(
  value: unknown,
): FunctionToolProfileMutation {
  const record = requireExactRecord(value, ["preset", "changed"]);
  return {
    preset: parseFunctionToolProfile(record.preset),
    changed: requireBoolean(record.changed, "Profile changed"),
  };
}
export function parseFunctionToolPage(value: unknown): FunctionToolProfilePage {
  const record = requireExactRecord(value, [
    "presets",
    "limit",
    "returned_count",
    "next_after_preset_id",
  ]);
  const result = {
    presets: functionToolArray(record.presets, 100).map(
      parseFunctionToolProfile,
    ),
    limit: functionToolInteger(record.limit, 1, 100),
    returnedCount: functionToolInteger(record.returned_count, 0, 100),
    nextAfterPresetId: nullable(
      record.next_after_preset_id,
      functionToolProfileId,
    ),
  };
  sorted(result.presets.map((item) => item.presetId));
  if (
    result.returnedCount !== result.presets.length ||
    result.returnedCount > result.limit ||
    result.presets.some((item) => item.status !== "active") ||
    (result.nextAfterPresetId !== null &&
      (result.returnedCount !== result.limit ||
        result.nextAfterPresetId !== result.presets.at(-1)?.presetId))
  )
    return invalidFunctionToolResponse();
  return result;
}
export function parseFunctionToolCompositionOptions(
  value: unknown,
): FunctionToolCompositionOptions {
  const record = requireExactRecord(value, [
    "execution_profile",
    "host_generation_id",
    "agent_options",
    "model_options",
    "computer_options",
  ]);
  const result = {
    executionProfile: functionToolProfileKind(record.execution_profile),
    hostGenerationId: functionToolOpaqueId(record.host_generation_id),
    agentOptions: functionToolArray(record.agent_options, 256).map((value) => {
      const item = requireExactRecord(value, [
        "provider_id",
        "provider_plugin_id",
      ]);
      return {
        providerId: functionToolString(item.provider_id),
        providerPluginId: functionToolString(item.provider_plugin_id),
      };
    }),
    modelOptions: functionToolArray(record.model_options, 256).map((value) => {
      const item = requireExactRecord(value, [
        "provider_id",
        "provider_plugin_id",
        "model_id",
        "provider_class",
        "data_egress_class",
      ]);
      return {
        providerId: functionToolString(item.provider_id),
        providerPluginId: functionToolString(item.provider_plugin_id),
        modelId: functionToolString(item.model_id),
        providerClass: functionToolString(item.provider_class),
        dataEgressClass: functionToolString(item.data_egress_class),
      };
    }),
    computerOptions: functionToolArray(record.computer_options, 256).map(
      (value) => {
        const item = requireExactRecord(value, [
          "resource_reference",
          "computer_selection_id",
          "display_label",
          "target_kind",
          "trust_class",
          "containment",
        ]);
        return {
          resourceReference: functionToolOpaqueId(item.resource_reference),
          computerSelectionId: digest(item.computer_selection_id),
          displayLabel: functionToolString(item.display_label),
          targetKind: functionToolString(item.target_kind),
          trustClass: functionToolString(item.trust_class),
          containment: functionToolString(item.containment),
        };
      },
    ),
  };
  sorted(result.agentOptions.map((item) => item.providerId));
  sorted(
    result.modelOptions.map((item) => `${item.providerId}\0${item.modelId}`),
  );
  sorted(result.computerOptions.map((item) => item.computerSelectionId));
  uniqueFunctionToolIds(
    result.computerOptions.map((item) => item.resourceReference),
  );
  return result;
}
