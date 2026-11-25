import type {
  AgentRunAuthorityGrantKind,
  AgentSessionExecutionProfile,
  ModelOnlyCompositionPreset,
  ModelOnlyCompositionPresetCatalog,
  ModelOnlyRunAuthority,
  ModelOnlyRunAuthorityGrant,
  ModelOnlyRunAuthorityInput,
} from "../../contracts/agents/agentic";
import {
  requireArray,
  requireBoolean,
  requireExactRecord,
  requireRecord,
  requireIdentity,
  requireNullableDigest,
  requireNullableIdentity,
  requireNullableString,
  requirePattern,
  requireString,
} from "./agenticProjectionValidation";

const PRESET_ID = /^preset_[0-9a-f]{32}$/;
const REVISION = /^rev_[0-9a-f]{32}$/;
const MODEL_ONLY_PROFILE = "agent.run.single_move.model_only.v1";
const MODEL_INFER_CAPABILITY = "model.infer";
const MODEL_EMBED_CAPABILITY = "model.embed";
const SESSION_HISTORY_MODEL_ONLY_PROFILE =
  "agent.run.single_move.conversation_history.model_only.v1";
const SESSION_HISTORY_CONTEXTUAL_PROFILE =
  "agent.run.single_move.conversation_history.contextual.v1";
const SEQUENTIAL_TOOLS_PROFILE =
  "agent.run.sequential.conversation_tools_trusted_host.v4";
const SEQUENTIAL_CONTEXTUAL_TOOLS_PROFILE =
  "agent.run.sequential.conversation_contextual_tools_trusted_host.v5";
const MODEL_AUTHORITY_SCOPE_SCHEMA_ID = "model.infer.authority_scope.v1";
const MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID = "model.embed.authority_scope.v1";
const HISTORY_AUTHORITY_SCOPE_SCHEMA_ID =
  "agent.run.conversation_context_egress_authority_scope.v2";
const IMAGE_GENERATION_CAPABILITY = "image.generate";
const WEB_SEARCH_CAPABILITY = "web.search";
const IMAGE_GENERATION_AUTHORITY_SCOPE_SCHEMA_ID_V2 =
  "image.generate.authority_scope.v2";
const WEB_SEARCH_AUTHORITY_SCOPE_SCHEMA_ID = "web.search.authority_scope.v1";

export function parseCompositionPresetCatalog(
  value: unknown,
): ModelOnlyCompositionPresetCatalog {
  const record = requireExactRecord(value, [
    "family",
    "execution_profile",
    "limit",
    "returned_count",
    "next_after_preset_id",
    "default",
    "presets",
  ]);
  if (
    record.family !== "agent.run.composition_preset.model_only.v1" ||
    record.execution_profile !== MODEL_ONLY_PROFILE ||
    record.limit !== 100 ||
    record.next_after_preset_id !== null
  ) {
    throw new TypeError("Composition preset catalog is invalid or truncated.");
  }
  const presets = requireArray(record.presets, "Composition presets").map(
    parseCompositionPreset,
  );
  if (record.returned_count !== presets.length) {
    throw new TypeError("Composition preset count is inconsistent.");
  }
  let defaultPresetId: string | null = null;
  if (record.default !== null) {
    const defaultRecord = requireExactRecord(record.default, [
      "preset_id",
      "preset_revision",
      "set_at",
    ]);
    defaultPresetId = requirePattern(
      defaultRecord.preset_id,
      PRESET_ID,
      "Default composition preset identity",
    );
    const revision = requirePattern(
      defaultRecord.preset_revision,
      REVISION,
      "Default composition preset revision",
    );
    requireString(
      defaultRecord.set_at,
      1,
      64,
      "Default composition preset timestamp",
    );
    const preset = presets.find(
      (candidate) => candidate.presetId === defaultPresetId,
    );
    if (preset === undefined || preset.revision !== revision) {
      // Replacement can leave the saved default pointing at an older revision.
      // Do not preselect a different revision, but keep current explicit choices
      // reviewable. The default is not authority for any destination's grants.
      defaultPresetId = null;
    }
  }
  return { defaultPresetId, presets };
}

export function parseModelOnlyRunAuthority(
  value: unknown,
  selection: ModelOnlyRunAuthorityInput,
  expectedOperation: "inspect" | "grant" | "revoke",
): ModelOnlyRunAuthority {
  const record = requireExactRecord(value, [
    "operation",
    "state",
    "reason",
    "agent_provider_id",
    "agent_provider_plugin_id",
    "model_provider_id",
    "model_provider_plugin_id",
    "model_id",
    "provider_class",
    "data_egress_class",
    "connection_type_id",
    "caller_plugin_id",
    "capability_name",
    "risk_class",
    "execution_profile",
    "binding_digest",
    "required_grants",
    "conjunction_active",
    "already_granted",
    "reactivated",
    "grant_found",
    "already_revoked",
  ]);
  if (
    record.operation !== expectedOperation ||
    record.agent_provider_id !== selection.agentProviderId ||
    record.agent_provider_plugin_id !==
      selection.expectedAgentProviderPluginId ||
    record.model_provider_id !== selection.modelProviderId ||
    record.model_provider_plugin_id !==
      selection.expectedModelProviderPluginId ||
    record.model_id !== selection.modelId ||
    record.caller_plugin_id !== selection.expectedAgentProviderPluginId ||
    record.capability_name !== MODEL_INFER_CAPABILITY ||
    record.risk_class !== "high" ||
    record.execution_profile !== selection.executionProfile
  ) {
    throw new TypeError("Exact model authorization correlation is invalid.");
  }
  const state = requireString(
    record.state,
    1,
    32,
    "Exact model authorization state",
  );
  if (state !== "active" && state !== "missing" && state !== "revoked") {
    throw new TypeError("Exact model authorization state is invalid.");
  }
  const bindingDigest = requireNullableDigest(
    record.binding_digest,
    "Agent Run binding digest",
  );
  if (bindingDigest === null) {
    throw new TypeError("Agent Run binding digest is invalid.");
  }
  const requiredGrantValues = requireArray(
    record.required_grants,
    "Exact model authorization grants",
  );
  const requiredGrants = isToolAuthoritySelection(selection)
    ? parseToolAwareRequiredGrants(requiredGrantValues, selection)
    : parseLegacyRequiredGrants(requiredGrantValues, selection.presetId !== undefined);
  if (selection.expectedCompactionScopeDigest !== undefined &&
      requiredGrants.find(item => item.kind === "context_compaction")?.authorityScopeDigest !== selection.expectedCompactionScopeDigest) {
    throw new TypeError("Compaction authorization review changed.");
  }
  const conjunctionActive = requireBoolean(
    record.conjunction_active,
    "Exact model authorization conjunction",
  );
  if (
    conjunctionActive !== requiredGrants.every((grant) => grant.state === "active") ||
    (state === "active") !== conjunctionActive
  ) {
    throw new TypeError("Exact model authorization conjunction is inconsistent.");
  }
  return {
    operation: expectedOperation,
    state,
    reason: requireString(
      record.reason,
      1,
      1_024,
      "Exact model authorization reason",
    ),
    agentProviderId: selection.agentProviderId,
    agentProviderPluginId: selection.expectedAgentProviderPluginId,
    modelProviderId: selection.modelProviderId,
    modelProviderPluginId: selection.expectedModelProviderPluginId,
    modelId: selection.modelId,
    providerClass: requireString(
      record.provider_class,
      1,
      255,
      "Model provider class",
    ),
    dataEgressClass: requireString(
      record.data_egress_class,
      1,
      255,
      "Model data egress class",
    ),
    connectionTypeId: requireNullableIdentity(
      record.connection_type_id,
      "Model connection type",
    ),
    callerPluginId: selection.expectedAgentProviderPluginId,
    capabilityName: MODEL_INFER_CAPABILITY,
    riskClass: "high",
    executionProfile: selection.executionProfile,
    bindingDigest,
    requiredGrants,
    conjunctionActive,
    alreadyGranted: requireBoolean(record.already_granted, "Already granted flag"),
    reactivated: requireBoolean(record.reactivated, "Reactivated flag"),
    grantFound: requireBoolean(record.grant_found, "Grant found flag"),
    alreadyRevoked: requireBoolean(record.already_revoked, "Already revoked flag"),
  };
}

export function validateAuthoritySelection(
  selection: ModelOnlyRunAuthorityInput,
): ModelOnlyRunAuthorityInput {
  const executionProfile = requireAgentSessionExecutionProfile(
    selection.executionProfile,
  );
  const common = {
    agentProviderId: requireIdentity(
      selection.agentProviderId,
      "Agent provider identity",
    ),
    expectedAgentProviderPluginId: requireIdentity(
      selection.expectedAgentProviderPluginId,
      "Agent provider plugin identity",
    ),
    modelProviderId: requireIdentity(
      selection.modelProviderId,
      "Model provider identity",
    ),
    expectedModelProviderPluginId: requireIdentity(
      selection.expectedModelProviderPluginId,
      "Model provider plugin identity",
    ),
    modelId: requireString(selection.modelId, 1, 255, "Model identity"),
  };
  const sourceSelection = selection as ModelOnlyRunAuthorityInput;
  const saved = sourceSelection.presetId !== undefined || sourceSelection.expectedPresetRevision !== undefined;
  const reviewed = sourceSelection.expectedCompactionScopeDigest !== undefined;
  if (reviewed && !saved) throw new TypeError("Compaction review requires a saved profile.");
  const expectedCompactionScopeDigest = reviewed
    ? requireNullableDigest(sourceSelection.expectedCompactionScopeDigest, "Compaction review digest") : undefined;
  if (reviewed && expectedCompactionScopeDigest === null) throw new TypeError("Compaction review digest is invalid.");
  const profile = {
    ...(saved ? { presetId: requireIdentity(sourceSelection.presetId, "Saved profile"),
      expectedPresetRevision: requireIdentity(sourceSelection.expectedPresetRevision, "Saved profile revision") } : {}),
    ...(expectedCompactionScopeDigest ? { expectedCompactionScopeDigest } : {}),
  };
  const profileKeys = [...(saved ? ["presetId", "expectedPresetRevision"] : []),
    ...(reviewed ? ["expectedCompactionScopeDigest"] : [])];
  if (!isToolExecutionProfile(executionProfile)) {
    requireExactSelectionKeys(selection, [
      "agentProviderId",
      "expectedAgentProviderPluginId",
      "modelProviderId",
      "expectedModelProviderPluginId",
      "modelId",
      "executionProfile",
      ...(saved ? ["presetId", "expectedPresetRevision"] : []),
      ...(reviewed ? ["expectedCompactionScopeDigest"] : []),
    ]);
    return { ...common, ...profile, executionProfile };
  }
  requireExactSelectionKeys(selection, [
    ...profileKeys,
    "agentProviderId",
    "expectedAgentProviderPluginId",
    "modelProviderId",
    "expectedModelProviderPluginId",
    "modelId",
    "executionProfile",
    "conversationAuthorityAgentProviderId",
    "expectedConversationAuthorityAgentProviderPluginId",
    "memoryMode",
    "memoryPluginId",
    "memoryRecallProviderId",
    "memoryObserveProviderId",
    "memoryScopeId",
    "imageGenerationProviderId",
    "imageGenerationProviderPluginId",
    "imageGenerationModelId",
    "webSearchProviderId",
    "webSearchProviderPluginId",
    "webSearchModelId",
  ]);
  const source = selection as unknown as Record<string, unknown>;
  const conversationAuthorityAgentProviderId = requireIdentity(
    source.conversationAuthorityAgentProviderId,
    "Conversation-authority Agent provider identity",
  );
  const expectedConversationAuthorityAgentProviderPluginId = requireIdentity(
    source.expectedConversationAuthorityAgentProviderPluginId,
    "Conversation-authority Agent provider plugin identity",
  );
  const memory = validateMemorySelection(source);
  const imageGeneration = validateNullableProviderTriple(
    source,
    "imageGeneration",
  );
  const webSearch = validateNullableProviderTriple(source, "webSearch");
  return {
    ...common,
    ...profile,
    executionProfile,
    conversationAuthorityAgentProviderId,
    expectedConversationAuthorityAgentProviderPluginId,
    memoryMode: memory.mode,
    memoryPluginId: memory.pluginId,
    memoryRecallProviderId: memory.recallProviderId,
    memoryObserveProviderId: memory.observeProviderId,
    memoryScopeId: memory.scopeId,
    imageGenerationProviderId: imageGeneration.providerId,
    imageGenerationProviderPluginId: imageGeneration.providerPluginId,
    imageGenerationModelId: imageGeneration.modelId,
    webSearchProviderId: webSearch.providerId,
    webSearchProviderPluginId: webSearch.providerPluginId,
    webSearchModelId: webSearch.modelId,
  };
}

export function authorityRequestBody(
  selection: ModelOnlyRunAuthorityInput,
): Record<string, string | null> {
  const common = {
    agent_provider_id: selection.agentProviderId,
    expected_agent_provider_plugin_id: selection.expectedAgentProviderPluginId,
    model_provider_id: selection.modelProviderId,
    expected_model_provider_plugin_id: selection.expectedModelProviderPluginId,
    model_id: selection.modelId,
    execution_profile: selection.executionProfile,
    ...(selection.presetId ? { preset_id: selection.presetId, expected_preset_revision: selection.expectedPresetRevision! } : {}),
    ...(selection.expectedCompactionScopeDigest ? { expected_compaction_scope_digest: selection.expectedCompactionScopeDigest } : {}),
  };
  if (!isToolAuthoritySelection(selection)) return common;
  return {
    ...common,
    conversation_authority_agent_provider_id:
      selection.conversationAuthorityAgentProviderId,
    expected_conversation_authority_agent_provider_plugin_id:
      selection.expectedConversationAuthorityAgentProviderPluginId,
    memory_mode: selection.memoryMode,
    memory_plugin_id: selection.memoryPluginId,
    memory_recall_provider_id: selection.memoryRecallProviderId,
    memory_observe_provider_id: selection.memoryObserveProviderId,
    memory_scope_id: selection.memoryScopeId,
    image_generation_provider_id: selection.imageGenerationProviderId,
    image_generation_provider_plugin_id:
      selection.imageGenerationProviderPluginId,
    image_generation_model_id: selection.imageGenerationModelId,
    web_search_provider_id: selection.webSearchProviderId,
    web_search_provider_plugin_id: selection.webSearchProviderPluginId,
    web_search_model_id: selection.webSearchModelId,
  };
}

function requireAgentSessionExecutionProfile(
  value: unknown,
): ModelOnlyRunAuthorityInput["executionProfile"] {
  if (
    value !== SESSION_HISTORY_MODEL_ONLY_PROFILE &&
    value !== SESSION_HISTORY_CONTEXTUAL_PROFILE &&
    value !== SEQUENTIAL_TOOLS_PROFILE &&
    value !== SEQUENTIAL_CONTEXTUAL_TOOLS_PROFILE
  ) {
    throw new TypeError("Agent Session execution profile is invalid.");
  }
  return value;
}

function parseLegacyRequiredGrants(
  values: readonly unknown[],
  compaction: boolean,
): readonly ModelOnlyRunAuthorityGrant[] {
  if (values.length !== (compaction ? 4 : 2)) {
    throw new TypeError("Exact model authorization grants are incomplete.");
  }
  return [
    parseLegacyRequiredGrant(values[0], "leaf_model"),
    parseLegacyRequiredGrant(values[1], "conversation_history"),
    ...(compaction ? [parseLegacyRequiredGrant(values[2], "context_compaction"),
      parseLegacyRequiredGrant(values[3], "compaction_summary")] : []),
  ];
}

function parseLegacyRequiredGrant(
  value: unknown,
  expectedKind: "leaf_model" | "conversation_history" | "context_compaction" | "compaction_summary",
): ModelOnlyRunAuthorityGrant {
  const record = requireExactRecord(value, [
    "kind",
    "state",
    "authority_scope_schema_id",
    "authority_scope_digest",
  ]);
  const expectedSchemaId =
    expectedKind === "conversation_history" ? HISTORY_AUTHORITY_SCOPE_SCHEMA_ID
      : expectedKind === "context_compaction" ? "context.compact.authority_scope.v1"
        : MODEL_AUTHORITY_SCOPE_SCHEMA_ID;
  const state = requireString(
    record.state,
    1,
    32,
    "Exact required grant state",
  );
  if (
    record.kind !== expectedKind ||
    record.authority_scope_schema_id !== expectedSchemaId ||
    (state !== "active" && state !== "missing" && state !== "revoked")
  ) {
    throw new TypeError("Exact required grant is invalid.");
  }
  const digest = requireNullableDigest(
    record.authority_scope_digest,
    "Exact required grant digest",
  );
  if (digest === null) {
    throw new TypeError("Exact required grant digest is invalid.");
  }
  return {
    kind: expectedKind,
    state,
    authorityScopeSchemaId: expectedSchemaId,
    authorityScopeDigest: digest,
  };
}

function parseToolAwareRequiredGrants(
  values: readonly unknown[],
  selection: Extract<
    ModelOnlyRunAuthorityInput,
    {
      readonly executionProfile:
        | typeof SEQUENTIAL_TOOLS_PROFILE
        | typeof SEQUENTIAL_CONTEXTUAL_TOOLS_PROFILE;
    }
  >,
): readonly ModelOnlyRunAuthorityGrant[] {
  const expected: Array<{
    readonly kind: AgentRunAuthorityGrantKind;
    readonly callerPluginId: string;
    readonly capabilityName:
      | "context.compact"
      | "model.infer"
      | "model.embed"
      | "image.generate"
      | "web.search";
    readonly schemaId: ModelOnlyRunAuthorityGrant["authorityScopeSchemaId"];
    readonly providerId?: string;
    readonly providerPluginId?: string;
    readonly modelId?: string;
  }> = [
    {
      kind: "leaf_model",
      callerPluginId: selection.expectedAgentProviderPluginId,
      capabilityName: MODEL_INFER_CAPABILITY,
      schemaId: MODEL_AUTHORITY_SCOPE_SCHEMA_ID,
      providerId: selection.modelProviderId,
      providerPluginId: selection.expectedModelProviderPluginId,
      modelId: selection.modelId,
    },
    {
      kind: "conversation_history",
      callerPluginId: selection.expectedAgentProviderPluginId,
      capabilityName: MODEL_INFER_CAPABILITY,
      schemaId: HISTORY_AUTHORITY_SCOPE_SCHEMA_ID,
      providerId: selection.modelProviderId,
      providerPluginId: selection.expectedModelProviderPluginId,
      modelId: selection.modelId,
    },
  ];
  if (selection.memoryMode === "bound" && selection.memoryPluginId !== null) {
    expected.push(
      {
        kind: "memory_retention",
        callerPluginId: selection.memoryPluginId,
        capabilityName: MODEL_INFER_CAPABILITY,
        schemaId: MODEL_AUTHORITY_SCOPE_SCHEMA_ID,
      },
      {
        kind: "memory_embedding",
        callerPluginId: selection.memoryPluginId,
        capabilityName: MODEL_EMBED_CAPABILITY,
        schemaId: MODEL_EMBED_AUTHORITY_SCOPE_SCHEMA_ID,
      },
    );
  }
  if (
    selection.imageGenerationProviderId !== null &&
    selection.imageGenerationProviderPluginId !== null &&
    selection.imageGenerationModelId !== null
  ) {
    expected.push({
      kind: "image_generation",
      callerPluginId: selection.expectedAgentProviderPluginId,
      capabilityName: IMAGE_GENERATION_CAPABILITY,
      schemaId:
        IMAGE_GENERATION_AUTHORITY_SCOPE_SCHEMA_ID_V2,
      providerId: selection.imageGenerationProviderId,
      providerPluginId: selection.imageGenerationProviderPluginId,
      modelId: selection.imageGenerationModelId,
    });
  }
  if (
    selection.webSearchProviderId !== null &&
    selection.webSearchProviderPluginId !== null &&
    selection.webSearchModelId !== null
  ) {
    expected.push({
      kind: "web_search",
      callerPluginId: selection.expectedAgentProviderPluginId,
      capabilityName: WEB_SEARCH_CAPABILITY,
      schemaId: WEB_SEARCH_AUTHORITY_SCOPE_SCHEMA_ID,
      providerId: selection.webSearchProviderId,
      providerPluginId: selection.webSearchProviderPluginId,
      modelId: selection.webSearchModelId,
    });
  }
  if (selection.presetId !== undefined) {
    const compact = requireRecord(values[expected.length], "Compaction authority grant");
    const pluginId = requireIdentity(compact.provider_plugin_id, "Compaction provider plugin");
    expected.push({ kind: "context_compaction", callerPluginId: selection.expectedAgentProviderPluginId,
      capabilityName: "context.compact", schemaId: "context.compact.authority_scope.v1",
      modelId: selection.modelId },
    { kind: "compaction_summary", callerPluginId: pluginId, capabilityName: "model.infer",
      schemaId: MODEL_AUTHORITY_SCOPE_SCHEMA_ID, providerId: selection.modelProviderId,
      providerPluginId: selection.expectedModelProviderPluginId, modelId: selection.modelId });
  }
  if (values.length !== expected.length) {
    throw new TypeError("Exact tool-aware authorization grants are incomplete.");
  }
  return expected.map((grant, index) =>
    parseToolAwareRequiredGrant(values[index], grant),
  );
}

function parseToolAwareRequiredGrant(
  value: unknown,
  expected: {
    readonly kind: AgentRunAuthorityGrantKind;
    readonly callerPluginId: string;
    readonly capabilityName:
      | "context.compact"
      | "model.infer"
      | "model.embed"
      | "image.generate"
      | "web.search";
    readonly schemaId: ModelOnlyRunAuthorityGrant["authorityScopeSchemaId"];
    readonly providerId?: string;
    readonly providerPluginId?: string;
    readonly modelId?: string;
  },
): ModelOnlyRunAuthorityGrant {
  const record = requireExactRecord(value, [
    "kind",
    "state",
    "authority_scope_schema_id",
    "authority_scope_digest",
    "caller_plugin_id",
    "capability_name",
    "risk_class",
    "provider_id",
    "provider_plugin_id",
    "model_id",
    "provider_class",
    "data_egress_class",
    "connection_type_id",
  ]);
  const state = requireGrantState(record.state);
  const callerPluginId = requireIdentity(
    record.caller_plugin_id,
    "Required grant caller plugin identity",
  );
  const providerId = requireIdentity(
    record.provider_id,
    "Required grant provider identity",
  );
  const providerPluginId = requireIdentity(
    record.provider_plugin_id,
    "Required grant provider plugin identity",
  );
  const modelId = requireString(
    record.model_id,
    1,
    255,
    "Required grant model identity",
  );
  if (
    record.kind !== expected.kind ||
    record.authority_scope_schema_id !== expected.schemaId ||
    callerPluginId !== expected.callerPluginId ||
    record.capability_name !== expected.capabilityName ||
    record.risk_class !== "high" ||
    (expected.providerId !== undefined && providerId !== expected.providerId) ||
    (expected.providerPluginId !== undefined &&
      providerPluginId !== expected.providerPluginId) ||
    (expected.modelId !== undefined && modelId !== expected.modelId)
  ) {
    throw new TypeError("Exact tool-aware required grant is invalid.");
  }
  const digest = requireNullableDigest(
    record.authority_scope_digest,
    "Exact required grant digest",
  );
  if (digest === null) {
    throw new TypeError("Exact required grant digest is invalid.");
  }
  return {
    kind: expected.kind,
    state,
    authorityScopeSchemaId: expected.schemaId,
    authorityScopeDigest: digest,
    callerPluginId,
    capabilityName: expected.capabilityName,
    riskClass: "high",
    providerId,
    providerPluginId,
    modelId,
    providerClass: requireString(
      record.provider_class,
      1,
      255,
      "Required grant provider class",
    ),
    dataEgressClass: requireString(
      record.data_egress_class,
      1,
      255,
      "Required grant data egress class",
    ),
    connectionTypeId: requireNullableIdentity(
      record.connection_type_id,
      "Required grant connection type",
    ),
  };
}

function requireGrantState(
  value: unknown,
): ModelOnlyRunAuthorityGrant["state"] {
  const state = requireString(value, 1, 32, "Exact required grant state");
  if (state !== "active" && state !== "missing" && state !== "revoked") {
    throw new TypeError("Exact required grant state is invalid.");
  }
  return state;
}

function isToolExecutionProfile(
  profile: AgentSessionExecutionProfile,
): profile is
  | typeof SEQUENTIAL_TOOLS_PROFILE
  | typeof SEQUENTIAL_CONTEXTUAL_TOOLS_PROFILE {
  return (
    profile === SEQUENTIAL_TOOLS_PROFILE ||
    profile === SEQUENTIAL_CONTEXTUAL_TOOLS_PROFILE
  );
}

export function isToolAuthoritySelection(
  selection: ModelOnlyRunAuthorityInput,
): selection is Extract<
  ModelOnlyRunAuthorityInput,
  {
    readonly executionProfile:
      | typeof SEQUENTIAL_TOOLS_PROFILE
      | typeof SEQUENTIAL_CONTEXTUAL_TOOLS_PROFILE;
  }
> {
  return isToolExecutionProfile(selection.executionProfile);
}

function requireExactSelectionKeys(
  selection: ModelOnlyRunAuthorityInput,
  keys: readonly string[],
): void {
  const actual = Object.keys(selection);
  if (
    actual.length !== keys.length ||
    !keys.every((key) => Object.hasOwn(selection, key))
  ) {
    throw new TypeError("Exact model authorization selection shape is invalid.");
  }
}

function validateNullableProviderTriple(
  source: Record<string, unknown>,
  prefix: "imageGeneration" | "webSearch",
): {
  readonly providerId: string | null;
  readonly providerPluginId: string | null;
  readonly modelId: string | null;
} {
  const providerId = requireNullableIdentity(
    source[`${prefix}ProviderId`],
    `${prefix} provider identity`,
  );
  const providerPluginId = requireNullableIdentity(
    source[`${prefix}ProviderPluginId`],
    `${prefix} provider plugin identity`,
  );
  const modelId = requireNullableString(
    source[`${prefix}ModelId`],
    255,
    `${prefix} model identity`,
  );
  const values = [providerId, providerPluginId, modelId];
  if (
    values.some((item) => item === null) &&
    values.some((item) => item !== null)
  ) {
    throw new TypeError(`${prefix} provider binding is incomplete.`);
  }
  return { providerId, providerPluginId, modelId };
}

function validateMemorySelection(source: Record<string, unknown>): {
  readonly mode: "disabled" | "bound";
  readonly pluginId: string | null;
  readonly recallProviderId: string | null;
  readonly observeProviderId: string | null;
  readonly scopeId: string | null;
} {
  const mode = source.memoryMode;
  if (mode !== "disabled" && mode !== "bound") {
    throw new TypeError("Memory mode is invalid.");
  }
  const pluginId = requireNullableIdentity(
    source.memoryPluginId,
    "Memory plugin identity",
  );
  const recallProviderId = requireNullableIdentity(
    source.memoryRecallProviderId,
    "Memory recall provider identity",
  );
  const observeProviderId = requireNullableIdentity(
    source.memoryObserveProviderId,
    "Memory observe provider identity",
  );
  const scopeId = requireNullableIdentity(
    source.memoryScopeId,
    "Memory scope identity",
  );
  const values = [pluginId, recallProviderId, observeProviderId, scopeId];
  if (
    (mode === "disabled" && values.some((value) => value !== null)) ||
    (mode === "bound" && values.some((value) => value === null))
  ) {
    throw new TypeError("Memory binding is inconsistent with its mode.");
  }
  return { mode, pluginId, recallProviderId, observeProviderId, scopeId };
}

function parseCompositionPreset(value: unknown): ModelOnlyCompositionPreset {
  const candidate = requireRecord(value, "Composition preset");
  const record = requireExactRecord(value, [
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
    "revision",
    "status",
    "created_at",
    "updated_at",
    "deleted_at",
    "availability",
    "availability_reason",
    ...("supports_image_input" in candidate ? ["supports_image_input"] : []),
  ]);
  if (
    record.family !== "agent.run.composition_preset.model_only.v1" ||
    record.execution_profile !== MODEL_ONLY_PROFILE ||
    record.status !== "active" ||
    record.deleted_at !== null
  ) {
    throw new TypeError("Composition preset is invalid.");
  }
  const availability = requireString(
    record.availability,
    1,
    32,
    "Composition preset availability",
  );
  if (
    availability !== "available" &&
    availability !== "unavailable" &&
    availability !== "indeterminate"
  ) {
    throw new TypeError("Composition preset availability is invalid.");
  }
  requireString(record.created_at, 1, 64, "Composition preset creation timestamp");
  requireString(record.updated_at, 1, 64, "Composition preset update timestamp");
  return {
    presetId: requirePattern(
      record.preset_id,
      PRESET_ID,
      "Composition preset identity",
    ),
    displayName: requireString(
      record.display_name,
      1,
      128,
      "Composition preset name",
    ),
    agentProviderId: requireIdentity(
      record.agent_provider_id,
      "Agent provider identity",
    ),
    agentProviderPluginId: requireIdentity(
      record.agent_provider_plugin_id,
      "Agent provider plugin identity",
    ),
    modelProviderId: requireIdentity(
      record.model_provider_id,
      "Model provider identity",
    ),
    modelProviderPluginId: requireIdentity(
      record.model_provider_plugin_id,
      "Model provider plugin identity",
    ),
    modelId: requireString(record.model_id, 1, 255, "Model identity"),
    supportsImageInput: record.supports_image_input === undefined ? undefined : requireBoolean(record.supports_image_input, "Image input support"),
    compactionProviderId: requireNullableIdentity(record.compaction_provider_id, "Compaction provider"),
    compactionProviderPluginId: requireNullableIdentity(record.compaction_provider_plugin_id, "Compaction plugin"),
    revision: requirePattern(
      record.revision,
      REVISION,
      "Composition preset revision",
    ),
    availability,
    availabilityReason: requireNullableString(
      record.availability_reason,
      1_024,
      "Composition preset availability reason",
    ),
  };
}
