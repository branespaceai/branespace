import type {
  AgentSessionExecutionProfile,
  ModelOnlyCompositionPreset,
  ModelOnlyCompositionPresetCatalog,
  ModelOnlyRunAuthority,
  ModelOnlyRunAuthorityGrant,
  ModelOnlyRunAuthorityInput,
} from "../contracts/agentic";
import {
  requireArray,
  requireBoolean,
  requireExactRecord,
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
const SESSION_HISTORY_MODEL_ONLY_PROFILE =
  "agent.run.single_move.conversation_history.model_only.v1";
const SESSION_HISTORY_CONTEXTUAL_PROFILE =
  "agent.run.single_move.conversation_history.contextual.v1";
const MODEL_AUTHORITY_SCOPE_SCHEMA_ID = "model.infer.authority_scope.v1";
const HISTORY_AUTHORITY_SCOPE_SCHEMA_ID =
  "agent.run.conversation_history_egress_authority_scope.v1";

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
      throw new TypeError("Default composition preset correlation is invalid.");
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
  if (requiredGrantValues.length !== 2) {
    throw new TypeError("Exact model authorization grants are incomplete.");
  }
  const requiredGrants = [
    parseRequiredGrant(requiredGrantValues[0], "leaf_model"),
    parseRequiredGrant(requiredGrantValues[1], "conversation_history"),
  ] as const;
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
  return {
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
    executionProfile: requireAgentSessionExecutionProfile(
      selection.executionProfile,
    ),
  };
}

export function authorityRequestBody(
  selection: ModelOnlyRunAuthorityInput,
): Record<string, string> {
  return {
    agent_provider_id: selection.agentProviderId,
    expected_agent_provider_plugin_id: selection.expectedAgentProviderPluginId,
    model_provider_id: selection.modelProviderId,
    expected_model_provider_plugin_id: selection.expectedModelProviderPluginId,
    model_id: selection.modelId,
    execution_profile: selection.executionProfile,
  };
}

function requireAgentSessionExecutionProfile(
  value: unknown,
): AgentSessionExecutionProfile {
  if (
    value !== SESSION_HISTORY_MODEL_ONLY_PROFILE &&
    value !== SESSION_HISTORY_CONTEXTUAL_PROFILE
  ) {
    throw new TypeError("Agent Session execution profile is invalid.");
  }
  return value;
}

function parseRequiredGrant(
  value: unknown,
  expectedKind: ModelOnlyRunAuthorityGrant["kind"],
): ModelOnlyRunAuthorityGrant {
  const record = requireExactRecord(value, [
    "kind",
    "state",
    "authority_scope_schema_id",
    "authority_scope_digest",
  ]);
  const expectedSchemaId =
    expectedKind === "leaf_model"
      ? MODEL_AUTHORITY_SCOPE_SCHEMA_ID
      : HISTORY_AUTHORITY_SCOPE_SCHEMA_ID;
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

function parseCompositionPreset(value: unknown): ModelOnlyCompositionPreset {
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
    "revision",
    "status",
    "created_at",
    "updated_at",
    "deleted_at",
    "availability",
    "availability_reason",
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
