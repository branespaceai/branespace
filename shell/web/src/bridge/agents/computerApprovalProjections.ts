import type {
  AgentSessionComputerOperationDecisionOutcome,
} from "../../contracts/agents/agentic";
import {
  requireArray,
  requireExactRecord,
  requireIdentity,
  requireRecord,
  requireSequence,
  requireString,
} from "./agenticProjectionValidation";

export interface RetainedComputerOperationApproval {
  readonly canRememberForRequest?: true;
  readonly folderForRequest?: string;
  readonly sessionId: string;
  readonly turnId: string;
  readonly challengeId: string;
  readonly approvalId: string;
  readonly approvalPlanCommitment: string;
  readonly fingerprint: string;
  readonly presenterNonce: string;
  readonly issuedAt: string;
  readonly expiresAt: string;
  readonly executable: string;
  readonly arguments: readonly string[];
  readonly cwd: string;
  readonly resourceReference: string;
  readonly principalClass: "current_user";
}

export function parseComputerOperationApprovalQuery(
  value: unknown,
  owner: { sessionId: string; turnId: string; challengeId: string },
): {
  state: "pending" | "none" | "unavailable" | "outcome_unknown";
  material?: RetainedComputerOperationApproval;
} {
  const hasScope = Object.hasOwn(requireRecord(value, "Computer approval"), "can_remember_for_request");
  const hasFolder = Object.hasOwn(requireRecord(value, "Computer approval"), "folder_for_request");
  const record = requireExactRecord(value, [
    ...(hasScope ? ["can_remember_for_request"] : []),
    ...(hasFolder ? ["folder_for_request"] : []),
    "schema_id",
    "schema_version",
    "state",
    "approval_id",
    "packet",
  ]);
  if (
    record.schema_id !== "agent.run.computer_operation_approval_query_result.v1" ||
    record.schema_version !== 1 ||
    (hasFolder && !hasScope) ||
    (hasScope && (record.state !== "pending" || record.can_remember_for_request !== true))
  ) {
    throw new TypeError("Computer-operation approval query is invalid.");
  }
  const state = requireString(record.state, 1, 32, "Computer approval state");
  if (state === "none" || state === "unavailable" || state === "outcome_unknown") {
    if (record.approval_id !== null || record.packet !== null) {
      throw new TypeError("Computer-operation approval query is inconsistent.");
    }
    return { state };
  }
  if (state !== "pending") {
    throw new TypeError("Computer-operation approval query state is invalid.");
  }
  const approvalId = requireIdentity(record.approval_id, "Computer approval identity");
  const packet = requireExactRecord(record.packet, [
    "schema_id",
    "schema_version",
    "plan",
    "approval_plan_commitment",
    "fingerprint",
  ]);
  if (
    packet.schema_id !== "agent.run.computer_operation_approval_packet.v1" ||
    packet.schema_version !== 1
  ) {
    throw new TypeError("Computer-operation approval packet is invalid.");
  }
  const plan = requireExactRecord(packet.plan, [
    "schema_id",
    "schema_version",
    "approval_id",
    "invocation_id",
    "job_id",
    "run_id",
    "delegation_id",
    "worker_generation_id",
    "callback_ordinal",
    "predicate_ordinal",
    "approval_requirement",
    "expected_delegation_revision",
    "operation_id",
    "prospective_allowance_ordinal",
    "operation_request_commitment",
    "resource_reference",
    "principal_class",
    "computer_output_flow_id",
    "presenter_session_id",
    "presenter_nonce",
    "issued_at",
    "expires_at",
    "request",
  ]);
  if (
    plan.schema_id !== "agent.run.computer_operation_approval_plan.v1" ||
    plan.schema_version !== 1 ||
    plan.approval_requirement !== "per_operation" ||
    plan.principal_class !== "current_user" ||
    plan.computer_output_flow_id !==
      "computer.output_to_agent_bound_model_and_local_operator.v1"
  ) {
    throw new TypeError("Computer-operation approval plan is invalid.");
  }
  const planApprovalId = requireIdentity(plan.approval_id, "Plan approval identity");
  if (planApprovalId !== approvalId) {
    throw new TypeError("Computer-operation approval identities differ.");
  }
  for (const [label, candidate] of [
    ["Agent invocation identity", plan.invocation_id],
    ["Agent Job identity", plan.job_id],
    ["Agent Run identity", plan.run_id],
    ["Computer delegation identity", plan.delegation_id],
    ["Worker generation identity", plan.worker_generation_id],
    ["Computer operation identity", plan.operation_id],
    ["Computer resource identity", plan.resource_reference],
    ["Presenter session identity", plan.presenter_session_id],
  ] as const) {
    requireIdentity(candidate, label);
  }
  for (const [label, candidate] of [
    ["Computer callback ordinal", plan.callback_ordinal],
    ["Computer predicate ordinal", plan.predicate_ordinal],
    ["Computer delegation revision", plan.expected_delegation_revision],
    ["Computer allowance ordinal", plan.prospective_allowance_ordinal],
  ] as const) {
    if (requireSequence(candidate, label) < 1) {
      throw new TypeError(`${label} is invalid.`);
    }
  }
  requireHmacCommitment(
    plan.operation_request_commitment,
    "Computer request commitment",
  );
  const approvalPlanCommitment = requireHmacCommitment(
    packet.approval_plan_commitment,
    "Computer approval plan commitment",
  );
  const fingerprint = requireString(
    packet.fingerprint,
    16,
    16,
    "Computer approval fingerprint",
  );
  if (
    !/^[0-9a-f]{16}$/.test(fingerprint) ||
    fingerprint !== approvalPlanCommitment.slice("hmac-sha256:".length, 28)
  ) {
    throw new TypeError("Computer approval fingerprint is invalid.");
  }
  const request = requireExactRecord(plan.request, [
    "schema_version",
    "executable",
    "arguments",
    "cwd",
  ]);
  if (request.schema_version !== 1) {
    throw new TypeError("Computer execution request version is invalid.");
  }
  const argumentsValue = requireArray(
    request.arguments,
    "Computer execution arguments",
  );
  if (argumentsValue.length > 128) {
    throw new TypeError("Computer execution argument count is invalid.");
  }
  const folder = hasFolder ? requireComputerRequestText(record.folder_for_request, 1, 4096, "Reviewed folder") : undefined;
  if (folder && (folder !== argumentsValue.at(-1) || !folder.startsWith("/") ||
    folder.slice(1).split("/").some(part => !part || part === "." || part === ".."))) {
    throw new TypeError("The reviewed folder does not match the operation.");
  }
  const material: RetainedComputerOperationApproval = {
    ...(folder ? { folderForRequest: folder } : {}),
    ...owner,
    ...(hasScope ? { canRememberForRequest: true as const } : {}),
    approvalId,
    approvalPlanCommitment,
    fingerprint,
    presenterNonce: requireString(
      plan.presenter_nonce,
      43,
      43,
      "Computer approval presenter nonce",
    ),
    issuedAt: requireString(plan.issued_at, 20, 32, "Computer approval issue time"),
    expiresAt: requireString(
      plan.expires_at,
      20,
      32,
      "Computer approval expiry time",
    ),
    executable: requireComputerRequestText(
      request.executable,
      1,
      8_192,
      "Computer executable",
    ),
    arguments: argumentsValue.map((argument) =>
      requireComputerRequestText(argument, 0, 8_192, "Computer execution argument"),
    ),
    cwd: requireComputerRequestText(
      request.cwd,
      1,
      8_192,
      "Computer working directory",
    ),
    resourceReference: requireIdentity(
      plan.resource_reference,
      "Computer resource identity",
    ),
    principalClass: "current_user",
  };
  return { state: "pending", material };
}

export function parseComputerOperationDecision(
  value: unknown,
  expectedApprovalId: string,
): AgentSessionComputerOperationDecisionOutcome {
  const record = requireExactRecord(value, [
    "schema_id",
    "schema_version",
    "approval_id",
    "state",
  ]);
  if (
    record.schema_id !== "agent.run.computer_operation_approval_decision_result.v1" ||
    record.schema_version !== 1 ||
    requireIdentity(record.approval_id, "Computer approval identity") !==
      expectedApprovalId
  ) {
    throw new TypeError("Computer-operation decision result is invalid.");
  }
  const state = requireString(record.state, 1, 32, "Computer decision state");
  if (
    state !== "approved" &&
    state !== "denied" &&
    state !== "expired" &&
    state !== "already_decided" &&
    state !== "unavailable" &&
    state !== "outcome_unknown"
  ) {
    throw new TypeError("Computer-operation decision state is invalid.");
  }
  return { approvalId: expectedApprovalId, state };
}

function requireHmacCommitment(value: unknown, label: string): string {
  const commitment = requireString(value, 76, 76, label);
  if (!/^hmac-sha256:[0-9a-f]{64}$/.test(commitment)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return commitment;
}

function requireComputerRequestText(
  value: unknown,
  minimum: number,
  maximum: number,
  label: string,
): string {
  if (
    typeof value !== "string" ||
    value.length < minimum ||
    value.length > maximum ||
    value.includes("\0")
  ) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}
