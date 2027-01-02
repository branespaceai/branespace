import type {
  FunctionToolGrantMutation,
  FunctionToolGrantRequirement,
  FunctionToolGrantReview,
} from "../../../contracts/functionTools/functionToolGrants";
import {
  requireBoolean,
  requireExactRecord,
  requirePattern,
} from "../../agents/agenticProjectionValidation";
import {
  functionToolArray as array,
  functionToolInteger as integer,
  functionToolOneOf as oneOf,
  functionToolOpaqueId as opaque,
  functionToolProfileId as profileId,
  functionToolRevision as revision,
  functionToolString as string,
  invalidFunctionToolResponse as invalid,
  uniqueFunctionToolIds as unique,
} from "../profiles/functionToolResponses";

const digest = (value: unknown) =>
  requirePattern(value, /^sha256:[0-9a-f]{64}$/, "Grant scope digest");

export function modelEffectMismatch(item: { readonly effectClass: string | null }) {
  return item.effectClass !== "model_inference";
}

function requirement(value: unknown): FunctionToolGrantRequirement {
  const r = requireExactRecord(value, [
    "requirement_id",
    "role",
    "grant",
    "grant_status",
    "grant_revision",
    "tool_binding_id",
    "destination",
    "effect_class",
    "data_egress_class",
    "operation_approval_class",
    "revocation_scope",
    "authentication_class",
  ]);
  const g = requireExactRecord(r.grant, [
    "caller_plugin_id",
    "capability_name",
    "risk_class",
    "authority_scope_schema_id",
    "authority_scope_digest",
  ]);
  const item: FunctionToolGrantRequirement = {
    requirementId: opaque(r.requirement_id),
    role: oneOf(r.role, [
      "model_tools",
      "conversation_context",
      "context_compaction",
      "compaction_summary",
      "agent_use",
      "leaf_effect",
      "native_image_generation",
      "native_web_search",
      "memory_retention",
      "memory_embedding",
    ]),
    grant: {
      callerPluginId: string(g.caller_plugin_id),
      capabilityName: requirePattern(g.capability_name, /^[a-z][a-z0-9_.-]{0,254}$/, "Capability name"),
      riskClass: oneOf(g.risk_class, ["low", "medium", "high", "critical"]),
      authorityScopeSchemaId: oneOf(g.authority_scope_schema_id, [
        "model.infer.tools.authority_scope.v1",
        "model.infer.contextual_tools.authority_scope.v1",
        "model.infer.contextual_tools.authority_scope.v2",
        "model.infer.contextual_tools.authority_scope.v3",
        "model.infer.contextual_tools.authority_scope.v4",
        "agent.run.conversation_context_egress_authority_scope.v4",
        "agent.run.conversation_context_egress_authority_scope.v5",
        "agent.run.tool_use.authority_scope.v1",
        "mcp.tool.invoke.authority_scope.v1",
        "agent.tool.read.authority_scope.v1",
        "agent.tool.execution.authority_scope.v1",
        "image.generate.authority_scope.v2",
        "web.search.authority_scope.v1",
        "model.infer.authority_scope.v1",
        "context.compact.authority_scope.v1",
        "model.embed.authority_scope.v1",
      ]),
      authorityScopeDigest: digest(g.authority_scope_digest),
    },
    grantStatus: oneOf(r.grant_status, ["missing", "active", "revoked", "historical"]),
    grantRevision:
      r.grant_revision === null
        ? null
        : integer(r.grant_revision, 1, Number.MAX_SAFE_INTEGER),
    toolBindingId:
      r.tool_binding_id === null ? null : opaque(r.tool_binding_id),
    destination: string(r.destination, 4096),
    effectClass: string(r.effect_class, 128),
    dataEgressClass: string(r.data_egress_class, 128),
    operationApprovalClass:
      r.operation_approval_class === null
        ? null
        : oneOf(r.operation_approval_class, ["per_operation", "run_delegated"]),
    revocationScope: oneOf(r.revocation_scope, ["all_exact_grant_dependents"]),
    authenticationClass:
      r.authentication_class === null
        ? null
        : oneOf(r.authentication_class, ["none", "static_bearer", "oauth_bearer"]),
  };
  if ((item.grantStatus === "missing") !== (item.grantRevision === null))
    invalid();
  const scope = item.grant.authorityScopeSchemaId;
  if (item.role === "model_tools" || item.role === "conversation_context") {
    const scopes =
      item.role === "model_tools"
        ? [
            "model.infer.tools.authority_scope.v1",
            "model.infer.contextual_tools.authority_scope.v1",
            "model.infer.contextual_tools.authority_scope.v2",
            "model.infer.contextual_tools.authority_scope.v3",
            "model.infer.contextual_tools.authority_scope.v4",
          ]
        : ["agent.run.conversation_context_egress_authority_scope.v4", "agent.run.conversation_context_egress_authority_scope.v5"];
    if (
      item.grant.capabilityName !== "model.infer" ||
      !scopes.includes(scope) ||
      item.toolBindingId !== null ||
      item.operationApprovalClass !== null ||
      item.authenticationClass !== null ||
      modelEffectMismatch(item)
    )
      invalid();
  } else if (item.role === "context_compaction" || item.role === "compaction_summary") {
    const retention = item.role === "context_compaction";
    if (item.grant.capabilityName !== (retention ? "context.compact" : "model.infer") ||
        scope !== (retention ? "context.compact.authority_scope.v1" : "model.infer.authority_scope.v1") ||
        item.grant.riskClass !== "high" || item.toolBindingId !== null ||
        item.operationApprovalClass !== null || item.authenticationClass !== null ||
        (retention && item.effectClass !== "private_context_retention") ||
        (!retention && modelEffectMismatch(item)) ||
        (retention && item.dataEgressClass !== "none")) invalid();
  } else if (item.role === "native_image_generation" || item.role === "native_web_search") {
    const image = item.role === "native_image_generation";
    if (item.grant.capabilityName !== (image ? "image.generate" : "web.search") ||
        scope !== (image ? "image.generate.authority_scope.v2" : "web.search.authority_scope.v1") ||
        item.grant.riskClass !== "high" || item.toolBindingId !== null ||
        item.operationApprovalClass !== null || item.authenticationClass !== null ||
        item.effectClass !== (image ? "image_generation" : "web_search")) invalid();
  } else if (item.role === "memory_retention" || item.role === "memory_embedding") {
    const capability = item.role === "memory_retention" ? "model.infer" : "model.embed";
    if (item.grant.capabilityName !== capability || scope !== `${capability}.authority_scope.v1` ||
        item.grant.riskClass !== "high" || item.toolBindingId !== null ||
        item.operationApprovalClass !== null || item.authenticationClass !== null ||
        item.effectClass !== item.role) invalid();
  } else {
    const use = item.role === "agent_use";
    const typedRead = !use && scope === "agent.tool.read.authority_scope.v1";
    const typedExecution = !use && scope === "agent.tool.execution.authority_scope.v1";
    const mcp = !use && scope === "mcp.tool.invoke.authority_scope.v1";
    if (
      (!use && !typedRead && !typedExecution && !mcp) ||
      (use && (scope !== "agent.run.tool_use.authority_scope.v1" ||
        item.grant.capabilityName !== "agent.run.tool_use" || item.grant.riskClass !== "critical")) ||
      item.toolBindingId === null ||
      !(item.effectClass === "read_only" ? ["per_operation", "run_delegated"] : ["per_operation"])
        .includes(item.operationApprovalClass ?? "") ||
      item.authenticationClass === null ||
      !["read_only", "idempotent_write", "non_idempotent_write", "unclassified_external"].includes(item.effectClass) ||
      !["none", "external_provider"].includes(item.dataEgressClass) ||
      (typedRead && (item.effectClass !== "read_only" || item.authenticationClass === "static_bearer" ||
        item.dataEgressClass !== (item.authenticationClass === "none" ? "none" : "external_provider"))) ||
      (typedExecution && item.authenticationClass !== "none") ||
      (mcp && (item.grant.capabilityName !== "mcp.tool.invoke" || item.grant.riskClass !== "critical" ||
        item.effectClass !== "unclassified_external" || item.dataEgressClass !== "external_provider"))
    )
      invalid();
  }
  return item;
}

export function parseFunctionToolGrantReview(
  value: unknown,
): FunctionToolGrantReview {
  const r = requireExactRecord(value, [
    "grant_requirements_snapshot_id",
    "preset_id",
    "preset_revision",
    "binding_digest",
    "requirements",
    "expires_in_seconds",
    "presenter_session_id",
    "computer_selection_id",
    "computer_resource_reference",
    "computer_display_label",
    "computer_allowance",
    "delegation_lifetime_seconds",
    "predicate_count",
    "computer_approval_class",
  ]);
  const requirements = array(r.requirements, 72).map(requirement);
  if (requirements.length < 2) invalid();
  unique(requirements.map((item) => item.requirementId));
  const [model, context] = requirements as [
    FunctionToolGrantRequirement,
    FunctionToolGrantRequirement,
  ];
  const memoryRoles = ["memory_retention", "memory_embedding"];
  const memories = requirements.filter((item) => memoryRoles.includes(item.role));
  if (memories.length && (memories.length !== 2 ||
      memories[0]!.grant.callerPluginId !== memories[1]!.grant.callerPluginId ||
      memories[0]!.grant.callerPluginId === model.grant.callerPluginId)) invalid();
  if (
    model.role !== "model_tools" ||
    context.role !== "conversation_context" ||
    model.destination !== context.destination ||
    model.dataEgressClass !== context.dataEgressClass ||
    model.grant.riskClass !== context.grant.riskClass ||
    requirements.some(
      (item) => !memoryRoles.includes(item.role) && item.role !== "compaction_summary" && item.grant.callerPluginId !== model.grant.callerPluginId,
    )
  )
    invalid();
  const compaction = requirements.filter(item => item.role === "context_compaction" || item.role === "compaction_summary");
  if (compaction.length && (compaction.length !== 2 ||
      compaction[0] !== requirements[2] || compaction[1] !== requirements[3] ||
      compaction[0]!.role !== "context_compaction" || compaction[1]!.role !== "compaction_summary" ||
      compaction[1]!.destination !== model.destination || compaction[1]!.dataEgressClass !== model.dataEgressClass)) invalid();
  const roleOffset = 2 + compaction.length;
  const bindings: string[] = [];
  const tools = requirements.slice(roleOffset).filter((item) => item.role === "agent_use" || item.role === "leaf_effect");
  const natives = requirements.slice(roleOffset + tools.length);
  const nativeOrder = ["native_image_generation", "native_web_search", "memory_retention", "memory_embedding"];
  const nativeRoles = natives.map((item) => item.role);
  if (tools.length % 2 !== 0 ||
      [...tools, ...natives].some((item, index) => item !== requirements[index + roleOffset]) ||
      JSON.stringify(nativeRoles) !== JSON.stringify(nativeOrder.filter((role) => nativeRoles.includes(role as FunctionToolGrantRequirement["role"])))) invalid();
  for (let i = 0; i < tools.length; i += 2) {
    const use = tools[i]!;
    const leaf = tools[i + 1]!;
    if (
      use.role !== "agent_use" ||
      leaf.role !== "leaf_effect" ||
      use.effectClass !== leaf.effectClass ||
      use.operationApprovalClass !== leaf.operationApprovalClass ||
      use.toolBindingId !== leaf.toolBindingId ||
      use.destination !== leaf.destination ||
      use.authenticationClass !== leaf.authenticationClass ||
      use.dataEgressClass !== leaf.dataEgressClass
    )
      invalid();
    bindings.push(use.toolBindingId!);
  }
  unique(bindings);
  if (r.predicate_count !== 1) invalid();
  return {
    grantRequirementsSnapshotId: opaque(r.grant_requirements_snapshot_id),
    presetId: profileId(r.preset_id),
    presetRevision: revision(r.preset_revision),
    bindingDigest: digest(r.binding_digest),
    requirements,
    expiresInSeconds: integer(r.expires_in_seconds, 0, 60),
    presenterSessionId: opaque(r.presenter_session_id),
    computerSelectionId: digest(r.computer_selection_id),
    computerResourceReference: opaque(r.computer_resource_reference),
    computerDisplayLabel: string(r.computer_display_label),
    computerAllowance: integer(r.computer_allowance, 1, Number.MAX_SAFE_INTEGER),
    delegationLifetimeSeconds: integer(r.delegation_lifetime_seconds, 1, Number.MAX_SAFE_INTEGER),
    predicateCount: 1,
    computerApprovalClass: oneOf(r.computer_approval_class, ["per_operation"]),
  };
}

export function parseFunctionToolGrantMutation(
  value: unknown,
): FunctionToolGrantMutation {
  const r = requireExactRecord(value, [
    "preset_id",
    "preset_revision",
    "operation",
    "duplicate",
  ]);
  return {
    presetId: profileId(r.preset_id),
    presetRevision: revision(r.preset_revision),
    operation: oneOf(r.operation, ["authorize_all", "revoke"]),
    duplicate: requireBoolean(r.duplicate, "Grant command replay"),
  };
}
