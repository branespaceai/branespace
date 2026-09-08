import type {
  FunctionToolGrantMutation,
  FunctionToolGrantRequirement,
  FunctionToolGrantReview,
} from "../contracts/functionToolGrants";
import {
  requireBoolean,
  requireExactRecord,
  requirePattern,
} from "./agenticProjectionValidation";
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
} from "./functionToolResponses";

const digest = (value: unknown) =>
  requirePattern(value, /^sha256:[0-9a-f]{64}$/, "Grant scope digest");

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
      "agent_use",
      "leaf_effect",
    ]),
    grant: {
      callerPluginId: string(g.caller_plugin_id),
      capabilityName: oneOf(g.capability_name, [
        "model.infer",
        "agent.run.tool_use",
        "mcp.tool.invoke",
      ]),
      riskClass: oneOf(g.risk_class, ["low", "medium", "high", "critical"]),
      authorityScopeSchemaId: oneOf(g.authority_scope_schema_id, [
        "model.infer.tools.authority_scope.v1",
        "model.infer.contextual_tools.authority_scope.v1",
        "agent.run.conversation_context_egress_authority_scope.v3",
        "agent.run.tool_use.authority_scope.v1",
        "mcp.tool.invoke.authority_scope.v1",
      ]),
      authorityScopeDigest: digest(g.authority_scope_digest),
    },
    grantStatus: oneOf(r.grant_status, ["missing", "active", "revoked"]),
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
        : oneOf(r.operation_approval_class, ["per_operation"]),
    revocationScope: oneOf(r.revocation_scope, ["all_exact_grant_dependents"]),
    authenticationClass:
      r.authentication_class === null
        ? null
        : oneOf(r.authentication_class, ["none", "static_bearer"]),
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
          ]
        : ["agent.run.conversation_context_egress_authority_scope.v3"];
    if (
      item.grant.capabilityName !== "model.infer" ||
      !scopes.includes(scope) ||
      item.toolBindingId !== null ||
      item.operationApprovalClass !== null ||
      item.authenticationClass !== null ||
      item.effectClass !== "model_inference"
    )
      invalid();
  } else {
    const capability =
      item.role === "agent_use" ? "agent.run.tool_use" : "mcp.tool.invoke";
    if (
      item.grant.capabilityName !== capability ||
      scope !== `${capability}.authority_scope.v1` ||
      item.grant.riskClass !== "critical" ||
      item.toolBindingId === null ||
      item.operationApprovalClass !== "per_operation" ||
      item.authenticationClass === null ||
      item.effectClass !== "unclassified_external"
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
  const requirements = array(r.requirements, 66).map(requirement);
  if (requirements.length < 2 || requirements.length % 2 !== 0) invalid();
  unique(requirements.map((item) => item.requirementId));
  const [model, context] = requirements as [
    FunctionToolGrantRequirement,
    FunctionToolGrantRequirement,
  ];
  if (
    model.role !== "model_tools" ||
    context.role !== "conversation_context" ||
    model.destination !== context.destination ||
    model.dataEgressClass !== context.dataEgressClass ||
    model.grant.riskClass !== context.grant.riskClass ||
    requirements.some(
      (item) => item.grant.callerPluginId !== model.grant.callerPluginId,
    )
  )
    invalid();
  const bindings: string[] = [];
  for (let i = 2; i < requirements.length; i += 2) {
    const use = requirements[i]!;
    const leaf = requirements[i + 1]!;
    if (
      use.role !== "agent_use" ||
      leaf.role !== "leaf_effect" ||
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
    computerAllowance: integer(r.computer_allowance, 1, 16),
    delegationLifetimeSeconds: integer(r.delegation_lifetime_seconds, 1, 3600),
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
