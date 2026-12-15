import type {
  FunctionToolInitialObservation,
  FunctionToolOperationObservation,
  FunctionToolRunSelection,
} from "../../../contracts/functionTools/functionToolRuns";
import {
  TEXT_FUNCTION_TOOLS,
  CONTEXTUAL_FUNCTION_TOOLS,
  OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
  UNIFIED_FUNCTION_TOOLS,
} from "../../../contracts/functionTools/functionTools";
import type { WebShellPresenterSessionMetadata } from "../../../contracts/governance/authority/shellAuthority";
import {
  canonicalJsonV1Bytes,
  type CanonicalJsonValue,
} from "../../../presenter/canonicalJson";
import {
  TOOL_PROOF_SCHEMA,
  type ToolPresenterDescriptor,
  type UnsignedToolOperationProof,
} from "../../../presenter/functionToolProof";
import type { UnsignedWebShellPresenterProof } from "../../../presenter/presenterProof";
import { presenterTimestampForComparison } from "../../../presenter/presenterTimestamp";
import {
  requireBoolean,
  requireExactRecord,
  requireRecord,
} from "../../agents/agenticProjectionValidation";

export interface InitialConsentMaterial {
  readonly packet: Record<string, unknown>;
  readonly unsigned: Omit<UnsignedWebShellPresenterProof, "decision">;
}
export interface OperationConsentMaterial {
  readonly approvalRevision: number;
  readonly rememberScopes: readonly ("request" | "request_connection" | "conversation" | "profile")[];
  readonly runId: string;
  readonly workerGeneration: string;
  readonly unsigned: Omit<UnsignedToolOperationProof, "decision">;
}
export interface FunctionToolOwnedSelection extends FunctionToolRunSelection {
  readonly sessionId: string;
  readonly turnId: string;
}

export function parseFunctionToolInitial(
  value: unknown,
  selection: FunctionToolOwnedSelection,
  parent: WebShellPresenterSessionMetadata,
  generation: string,
): {
  observation: FunctionToolInitialObservation;
  material: InitialConsentMaterial | null;
} {
  const root = requireExactRecord(copy(value, 8_388_608), [
    "revision",
    "state",
    "session_id",
    "turn_id",
    "job_id",
    "run_id",
    "tool_presenter_ready",
    "prepare_result",
    "rendering",
  ]);
  const state = oneOf(root.state, [
    "preparing",
    "prepared",
    "running",
    "finished",
    "unavailable",
    "outcome_unknown",
  ] as const);
  const observation: FunctionToolInitialObservation = {
    revision: sequence(root.revision, 1),
    state,
    jobId: root.job_id === null ? null : uuid(root.job_id),
    runId: root.run_id === null ? null : uuid(root.run_id),
    toolPresenterReady: requireBoolean(
      root.tool_presenter_ready,
      "Tool presenter readiness",
    ),
    review: null,
  };
  if (
    root.session_id !== selection.sessionId ||
    root.turn_id !== selection.turnId ||
    (observation.jobId === null) !== (observation.runId === null) ||
    (state === "prepared") !== (root.prepare_result !== null) ||
    (root.prepare_result === null) !== (root.rendering === null) ||
    (observation.toolPresenterReady &&
      (state !== "running" || observation.jobId === null))
  )
    throw invalid();
  if (root.prepare_result === null) return { observation, material: null };

  const prepared = requireExactRecord(root.prepare_result, [
    "schema_id",
    "schema_version",
    "challenge_packet",
    "plan",
    "plan_commitment",
    "fingerprint",
  ]);
  const packet = requireExactRecord(prepared.challenge_packet, [
    "schema_id",
    "schema_version",
    "challenge_id",
    "challenge_token",
    "safe_computer_resource_descriptor",
    "prepare_request",
  ]);
  const plan = requireRecord(prepared.plan, "Initial Run plan");
  if (Object.hasOwn(plan, "agent_run_policy")) {
    const captured = requireExactRecord(plan.agent_run_policy, ["revision", "policy"]);
    const policy = requireExactRecord(captured.policy, ["maximum_model_rounds"]);
    if (captured.revision !== null) sequence(captured.revision, 1);
    sequence(policy.maximum_model_rounds, 1);
  }
  const request = requireRecord(plan.request, "Initial Run request");
  const metadata = requireRecord(request.metadata, "Initial Run metadata");
  const turn = requireRecord(
    metadata["branespace.conversation_turn.v1"],
    "Initial Run turn",
  );
  const commitment = matching(
    prepared.plan_commitment,
    /^hmac-sha256:[0-9a-f]{64}$/,
  );
  const fingerprint = matching(prepared.fingerprint, /^[0-9a-f]{16}$/);
  const challenge = uuid(packet.challenge_id);
  const variant = `sequential_function_tools${selection.readRequests?.length ? "_delegated" : ""}${selection.responseOperators !== undefined ? "_constructed" : ""}_trusted_host.v1`;
  if (
    prepared.schema_id !==
      `agent.run.prepare_result.${variant}` ||
    prepared.schema_version !== 1 ||
    packet.schema_id !==
      `agent.run.challenge_packet.${variant}` ||
    packet.schema_version !== 1 ||
    plan.schema_id !==
      `agent.run.plan.${variant}` ||
    plan.schema_version !== 1 ||
    plan.command_origin !== "local.http" ||
    plan.challenge_id !== challenge ||
    plan.presenter_session_id !== parent.presenterSessionId ||
    plan.host_generation_id !== generation ||
    plan.actor_id !== parent.actorId ||
    plan.authority_scope !== parent.authorityScope ||
    plan.saved_profile_id !== selection.presetId ||
    plan.saved_profile_revision !== selection.presetRevision ||
    plan.computer_allowance !== selection.computerAllowance ||
    plan.delegation_lifetime_seconds !== selection.delegationLifetimeSeconds ||
    turn.turn_id !== selection.turnId ||
    turn.conversation_id !== selection.sessionId ||
    turn.preset_id !== selection.presetId ||
    turn.preset_revision !== selection.presetRevision ||
    !["disabled", "bound"].includes(plan.memory_mode as string) ||
    ![TEXT_FUNCTION_TOOLS, CONTEXTUAL_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS, INSTRUCTION_CONTEXT_FUNCTION_TOOLS, UNIFIED_FUNCTION_TOOLS].includes(
      plan.execution_profile as never,
    ) ||
    fingerprint !==
      commitment.slice("hmac-sha256:".length, "hmac-sha256:".length + 16)
  )
    throw invalid();
  if (selection.readRequests?.length) {
    const entries = plan.function_tool_delegations;
    if (!Array.isArray(entries) || entries.length !== selection.readRequests.length || entries.some((value, index) => {
      const entry = requireRecord(value, "Approved read set");
      const selected = selection.readRequests![index]!;
      return entry.binding_id !== selected.bindingId || entry.maximum_call_count !== selected.maximumCallCount || !Array.isArray(entry.requests) || entry.requests.length !== selected.arguments.length;
    })) throw invalid();
  }
  const issuedAt = timestamp(plan.issued_at);
  if (selection.responseOperators !== undefined) {
    const display = requireRecord(plan.response_construction, "Response filters");
    const selected = requireRecord(display.selection, "Response-filter selection");
    if (display.schema_id !== "agent.run.function_tools.response_construction.v1" || display.schema_version !== 1 ||
      display.source_adapter_id !== "agent.run.function_tools.response_source.v1" ||
      display.construction_port_id !== "agent.run.function_tools.response.before_conversation.v1" ||
      display.gate_id !== "agent.run.function_tools.conversation_response_gate.v1" ||
      display.sink_adapter_id !== "agent.run.function_tools.conversation_response_sink.v1" ||
      display.disclosure_schema_id !== "agent.run.function_tools.conversation_disclosure.v1" ||
      selected.schema_id !== "agent.run.sequential.response_construction_selection.v1" || selected.schema_version !== 1 ||
      JSON.stringify(selected.operator_provider_ids) !== JSON.stringify(selection.responseOperators) ||
      !Array.isArray(display.stages) || display.stages.length !== selection.responseOperators.length ||
      display.stages.some((item, index) => { const stage = requireRecord(item, "Response filter");
        return stage.provider_id !== selection.responseOperators![index] || stage.ordinal !== index + 1;
      })) throw invalid();
    matching(display.host_role_revision, /^sha256:[0-9a-f]{64}$/);
  }
  const expiresAt = timestamp(plan.challenge_expires_at);
  requireLiveInterval(issuedAt, expiresAt, parent.issuedAt, parent.expiresAt);
  const rendering = trustedRendering(root.rendering, 8_388_608);
  if (rendering.includes("challenge_token")) throw invalid();
  const review = Object.freeze({
    reviewId: challenge,
    fingerprint,
    rendering,
    expiresAt,
  });
  return {
    observation: { ...observation, review },
    material: {
      packet,
      unsigned: {
        schema_id: "agent.run.web_shell_presenter_proof.v1",
        schema_version: 1,
        target_kind: "run_plan",
        target_id: challenge,
        target_commitment: commitment,
        fingerprint,
        presenter_session_id: parent.presenterSessionId,
        actor_id: parent.actorId,
        authority_scope: parent.authorityScope,
        shell_origin: parent.shellOrigin,
        presenter_nonce: matching(plan.presenter_nonce, /^[A-Za-z0-9_-]{43}$/),
        issued_at: issuedAt,
        expires_at: expiresAt,
      },
    },
  };
}

export async function parseFunctionToolOperation(
  value: unknown,
  descriptor: ToolPresenterDescriptor,
  runId: string,
): Promise<{
  observation: FunctionToolOperationObservation;
  material: OperationConsentMaterial | null;
}> {
  const copied = copy(value, 524_288);
  const root = requireExactRecord(copied, [
    "job_id",
    "presenter_session_id",
    "state",
    "approval_revision",
    "approval_id",
    "approval",
    "rendering",
    ...(Object.prototype.hasOwnProperty.call(copied, "remember_scopes") ? ["remember_scopes"] : []),
  ]);
  const state = oneOf(root.state, [
    "idle",
    "pending",
    "approved",
    "denied",
    "expired",
    "invalidated",
    "unavailable",
    "outcome_unknown",
    "closed",
  ] as const);
  const revision = sequence(root.approval_revision);
  if (
    root.job_id !== descriptor.job_id ||
    root.presenter_session_id !== descriptor.presenter_session_id ||
    (state === "pending") !== (root.approval !== null) ||
    (root.approval === null) !== (root.rendering === null)
  )
    throw invalid();
  if (root.approval_id !== null) uuid(root.approval_id);
  if (root.approval === null)
    return { observation: { state, revision, review: null }, material: null };
  const approval = requireRecord(root.approval, "Tool approval");
  const rememberScopes = root.remember_scopes ?? [];
  const typedConversation = approval.source_class === "typed_capability" &&
    approval.authentication_class === "none" &&
    approval.leaf_scope_schema_id === "agent.tool.execution.authority_scope.v1";
  if (!Array.isArray(rememberScopes) || rememberScopes.length > 4 ||
      new Set(rememberScopes).size !== rememberScopes.length ||
      rememberScopes.some((scope) => !["request", "request_connection", "conversation", "profile"].includes(scope)) ||
      (rememberScopes.length > 0 && approval.source_class !== "remote_mcp" &&
        (!typedConversation || rememberScopes.includes("profile") || rememberScopes.includes("request_connection")))) throw invalid();
  const admittedScopes = Object.freeze(rememberScopes) as readonly ("request" | "request_connection" | "conversation" | "profile")[];
  const approvalId = uuid(approval.approval_id);
  const rendering = trustedRendering(root.rendering, 393_216);
  const renderingDigest = await sha256(new TextEncoder().encode(rendering));
  if (
    approval.schema_id !== "agent.run.tool_operation_approval.v1" ||
    approval.schema_version !== 1 ||
    approval.state !== "prepared" ||
    approval.revision !== 1 ||
    revision < 1 ||
    approvalId !== root.approval_id ||
    approval.job_id !== descriptor.job_id ||
    approval.run_id !== runId ||
    approval.presenter_session_id !== descriptor.presenter_session_id ||
    approval.presenter_origin !== "local.http" ||
    approval.trusted_rendering_digest !== renderingDigest
  )
    throw invalid();
  const issuedAt = timestamp(
    new Date(Math.floor(Date.now() / 1000) * 1000)
      .toISOString()
      .replace(".000Z", "Z"),
  );
  const prepared = timestamp(approval.issued_at), deadline = timestamp(approval.deadline);
  const expiresAt = deadline < descriptor.expires_at ? deadline : descriptor.expires_at;
  const workerGeneration = uuid(approval.worker_generation), challengeId = uuid(approval.challenge_id);
  const nonce = uuid(approval.nonce), requestDigest = matching(approval.canonical_request_digest, /^sha256:[0-9a-f]{64}$/);
  if (issuedAt < prepared || deadline <= prepared) throw invalid();
  // A pending snapshot may cross the operation deadline in transit. Observe
  // the next revision without disclosing stale arguments or retaining a proof.
  if (deadline <= issuedAt && Date.parse(descriptor.expires_at) > Date.now()) {
    return { observation: { state, revision, review: null }, material: null };
  }
  requireLiveInterval(issuedAt, expiresAt, descriptor.issued_at, descriptor.expires_at);
  const fingerprint = renderingDigest.slice(
    "sha256:".length,
    "sha256:".length + 16,
  );
  return {
    observation: {
      state,
      revision,
      review: Object.freeze({
        reviewId: approvalId,
        rememberScopes: admittedScopes,
        fingerprint,
        rendering,
        expiresAt,
      }),
    },
    material: {
      approvalRevision: revision,
      rememberScopes: admittedScopes,
      runId,
      workerGeneration,
      unsigned: {
        schema_id: TOOL_PROOF_SCHEMA,
        schema_version: 1,
        target_kind: "tool_operation",
        presenter_session_id: descriptor.presenter_session_id,
        approval_id: approvalId,
        challenge_id: challengeId,
        canonical_request_digest: requestDigest,
        trusted_rendering_digest: renderingDigest,
        fingerprint,
        actor_id: descriptor.actor_id,
        authority_scope: descriptor.authority_scope,
        shell_origin: descriptor.shell_origin,
        presenter_nonce: nonce,
        issued_at: issuedAt,
        expires_at: expiresAt,
      },
    },
  };
}

export function uuid(value: unknown): string {
  return matching(
    value,
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/,
  );
}
export function sequence(
  value: unknown,
  minimum = 0,
  maximum = Number.MAX_SAFE_INTEGER,
): number {
  if (
    typeof value !== "number" ||
    !Number.isSafeInteger(value) ||
    value < minimum ||
    value > maximum
  )
    throw invalid();
  return value;
}
export function oneOf<const T extends readonly string[]>(
  value: unknown,
  choices: T,
): T[number] {
  if (typeof value !== "string" || !choices.includes(value)) throw invalid();
  return value;
}
function matching(value: unknown, pattern: RegExp): string {
  if (typeof value !== "string" || !pattern.test(value)) throw invalid();
  return value;
}
export function timestamp(value: unknown): string {
  const result = matching(value, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/);
  const time = Date.parse(result);
  if (
    !Number.isFinite(time) ||
    new Date(time).toISOString() !== result.replace("Z", ".000Z")
  )
    throw invalid();
  return result;
}
function requireLiveInterval(
  issued: string,
  expires: string,
  parentIssued: string,
  parentExpiry: string,
): void {
  if (
    presenterTimestampForComparison(issued) < presenterTimestampForComparison(parentIssued) ||
    Date.parse(issued) > Date.now() ||
    Date.parse(expires) <= Date.now() ||
    expires <= issued ||
    presenterTimestampForComparison(expires) > presenterTimestampForComparison(parentExpiry)
  )
    throw invalid();
}
function trustedRendering(value: unknown, maximum: number): string {
  if (
    typeof value !== "string" ||
    value.length < 1 ||
    value.length > maximum ||
    /[^\x09\x0a\x0d\x20-\x7e]/.test(value)
  )
    throw invalid();
  return value;
}
function copy(value: unknown, maximum: number): unknown {
  const bytes = canonicalJsonV1Bytes(value as CanonicalJsonValue);
  if (bytes.byteLength > maximum) throw invalid();
  return JSON.parse(new TextDecoder().decode(bytes));
}
async function sha256(bytes: Uint8Array<ArrayBuffer>): Promise<string> {
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return (
    "sha256:" +
    Array.from(digest, (value) => value.toString(16).padStart(2, "0")).join("")
  );
}
function invalid(): TypeError {
  return new TypeError("Function-tool consent projection is unavailable.");
}
