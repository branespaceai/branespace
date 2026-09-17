import { ApiClientError, fetchJson } from "./apiClient";
import { createSkillOperations } from "./skillsClient";
import type { TrustedRouteClient } from "./trustedRouteClient";
import type {
  AgentRunAuthorityGrantKind,
  AgentSessionComputerOperationApprovalQuery,
  AgentSessionComputerOperationDecisionOutcome,
  AgenticHostOperations,
  AgenticProvider,
  AgenticProviderCatalog,
  AgenticRuntimeOperations,
  AgenticViewAttribution,
  AgenticViewOperations,
  DurableModelOnlyAgentRun,
  DurableModelOnlyAgentRunCatalog,
  ModelOnlyCompositionPresetCatalog,
  ModelOnlyAgentRunIntent,
  ModelOnlyAgentRunResult,
  ModelOnlyAgentRunSubmission,
  ModelOnlyRunAuthority,
  ModelOnlyRunAuthorityInput,
  ModelOptionCatalog,
} from "../contracts/agentic";
import type { WebShellPresenterSessionMetadata } from "../contracts/shellAuthority";
import {
  type UnsignedWebShellPresenterProof,
  type WebShellPresenterProof,
} from "../presenter/presenterProof";
import {
  authorityRequestBody,
  isToolAuthoritySelection,
  parseCompositionPresetCatalog,
  parseModelOnlyRunAuthority,
  validateAuthoritySelection,
} from "./agenticProfileProjections";
import {
  MAX_IDENTITY_LENGTH,
  requireArray,
  requireBoolean,
  requireBoundedText,
  requireExactRecord,
  requireIdentity,
  requireNullableDigest,
  requireNullableIdentity,
  requireNullableSequence,
  requireNullableString,
  requireRecord,
  requireSequence,
  requireString,
} from "./agenticProjectionValidation";
import { listEmbeddingModelOptions } from "./embeddingOptionsClient";
import { importLocalArtifact } from "./artifactImportClient";
import { listProviderAccountModels } from "./providerAccountCatalogClient";
import { queryPagedSpatialSemanticNeighborhood } from "./spatialSemanticNeighborhoodClient";
import {
  archiveAgentSession,
  cancelAgentSessionTurn,
  createAgentSession,
  deleteAgentSessionPermanently,
  getAgentSession,
  getAgentSessionArtifactContent,
  getAgentSessionTurn,
  listAgentSessions,
  renameAgentSession,
  restoreAgentSession,
  streamAgentSession,
  submitAgentSessionTurn,
  waitForAgentSessionCorpusRevision,
} from "./agentSessionClient";
import { getSequentialCompositionPresets } from "./onboardingClient";
import type { FunctionToolConversationHost } from "./functionToolRunClient";

const MAX_GOAL_BYTES = 16_384;
const MAX_OUTPUT_BLOCKS = 64;
const MAX_OUTPUT_BYTES = 1_048_576;
const EVENT_PAGE_LIMIT = 100;
const MAX_EVENT_PAGES = 50;
const MAX_HISTORY_RUNS = 50;
const MODEL_ONLY_PROFILE = "agent.run.single_move.model_only.v1";
const MODEL_ONLY_JOB_TYPE = "agent.run.v1";
const RUNTIME_SOURCE = "kernel.runtime";
const JOB_CREATED_EVENT = "kernel.job.created";
const AGENT_RUN_CAPABILITY = "agent.run";
const MODEL_INFER_CAPABILITY = "model.infer";
const MODEL_EMBED_CAPABILITY = "model.embed";
const MEMORY_RECALL_CAPABILITY = "memory.recall";
const MEMORY_OBSERVE_CAPABILITY = "memory.observe";

interface RetainedAttempt {
  readonly attemptId: string;
  readonly idempotencyKey: string;
  readonly attribution: AgenticViewAttribution;
  state: "dispatching" | "received" | "outcome_unknown";
}

interface RetainedComputerOperationApproval {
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

export interface AgenticPresenterAuthority {
  currentMetadata(): WebShellPresenterSessionMetadata;
  sign(
    unsigned: UnsignedWebShellPresenterProof,
  ): Promise<WebShellPresenterProof>;
}

export interface RevocableAgenticHostOperations {
  readonly operations: AgenticHostOperations;
  clear(): void;
}

export const agenticRuntimeOperations: AgenticRuntimeOperations = Object.freeze({
  async listProviders(options: { signal?: AbortSignal } = {}) {
    const value = await fetchJson<unknown>("/api/v1/plugins/runtime", {
      signal: options.signal,
      maxResponseBytes: 2_097_152,
    });
    return parseProviderCatalog(value);
  },
});

export function createAgenticHostOperations(
  client: TrustedRouteClient,
  presenterAuthority?: AgenticPresenterAuthority,
  functionTools?: FunctionToolConversationHost,
): RevocableAgenticHostOperations {
  const attempts = new Map<string, RetainedAttempt>();
  let modelOnlyPresetCatalogRequest:
    | Promise<ModelOnlyCompositionPresetCatalog>
    | undefined;
  let sequentialPresetCatalogRequest:
    | ReturnType<typeof getSequentialCompositionPresets>
    | undefined;
  const retainedComputerApprovals = new Map<
    string,
    RetainedComputerOperationApproval
  >();
  const listSharedModelOnlyCompositionPresets = (
    signal: AbortSignal | undefined,
  ): Promise<ModelOnlyCompositionPresetCatalog> => {
    if (modelOnlyPresetCatalogRequest !== undefined) {
      return modelOnlyPresetCatalogRequest;
    }
    const request = listModelOnlyCompositionPresets(client, signal);
    modelOnlyPresetCatalogRequest = request;
    void request.then(
      () => {
        if (modelOnlyPresetCatalogRequest === request) {
          modelOnlyPresetCatalogRequest = undefined;
        }
      },
      () => {
        if (modelOnlyPresetCatalogRequest === request) {
          modelOnlyPresetCatalogRequest = undefined;
        }
      },
    );
    return request;
  };
  const listSharedSequentialCompositionPresets = (
    signal: AbortSignal | undefined,
  ): ReturnType<typeof getSequentialCompositionPresets> => {
    if (sequentialPresetCatalogRequest !== undefined) {
      return sequentialPresetCatalogRequest;
    }
    const request = getSequentialCompositionPresets(client, { signal });
    sequentialPresetCatalogRequest = request;
    void request.then(
      () => {
        if (sequentialPresetCatalogRequest === request) {
          sequentialPresetCatalogRequest = undefined;
        }
      },
      () => {
        if (sequentialPresetCatalogRequest === request) {
          sequentialPresetCatalogRequest = undefined;
        }
      },
    );
    return request;
  };
  const sessionWorkspace = Object.freeze({
    waitForAgentSessionCorpusRevision(options) {
      return waitForAgentSessionCorpusRevision(client, options);
    },
    listAgentSessions(options = {}) {
      return listAgentSessions(client, options);
    },
    createAgentSession(options = {}) {
      return createAgentSession(client, options);
    },
    renameAgentSession(options) {
      return renameAgentSession(client, options);
    },
    archiveAgentSession(options) {
      return archiveAgentSession(client, options);
    },
    restoreAgentSession(options) {
      return restoreAgentSession(client, options);
    },
    deleteAgentSessionPermanently(options) {
      return deleteAgentSessionPermanently(client, options);
    },
  } satisfies AgenticHostOperations["sessionWorkspace"]);

  const operations: AgenticHostOperations = Object.freeze({
    sessionWorkspace,
    bindAgenticView(attribution: AgenticViewAttribution): AgenticViewOperations {
      const exactAttribution = validateAttribution(attribution);
      const viewOperations: AgenticViewOperations = {
        skills: Object.freeze({ list: createSkillOperations(client).list }),
        functionTools: functionTools?.bindView(exactAttribution),
        importLocalArtifact(options) {
          return importLocalArtifact(client, options.input, options.signal);
        },
        listModelOnlyCompositionPresets(options = {}) {
          return listSharedModelOnlyCompositionPresets(options.signal);
        },
        listSequentialCompositionPresets(options = {}) {
          return listSharedSequentialCompositionPresets(options.signal);
        },
        inspectModelOnlyRunAuthority(options) {
          return inspectModelOnlyRunAuthority(
            client,
            options.selection,
            options.signal,
          );
        },
        grantModelOnlyRunAuthority(options) {
          return changeModelOnlyRunAuthority(
            client,
            "grant",
            options.selection,
            undefined,
            options.signal,
          );
        },
        revokeModelOnlyRunAuthority(options) {
          return changeModelOnlyRunAuthority(
            client,
            "revoke",
            options.selection,
            options.grantKind,
            options.signal,
          );
        },
        listModelOptions(
          providerId: string,
          options: { signal?: AbortSignal } = {},
        ) {
          return listModelOptions(client, providerId, options.signal);
        },
        listProviderAccountModels(
          providerId: string,
          options: { signal?: AbortSignal } = {},
        ) {
          return listProviderAccountModels(client, providerId, options.signal);
        },
        listEmbeddingModelOptions(
          providerId: string,
          options: { signal?: AbortSignal } = {},
        ) {
          return listEmbeddingModelOptions(client, providerId, options.signal);
        },
        submitModelOnlyRun(options: {
          intent: ModelOnlyAgentRunIntent;
          signal?: AbortSignal;
        }) {
          return submitModelOnlyRun(
            client,
            exactAttribution,
            options.intent,
            attempts,
            options.signal,
          );
        },
        listDurableModelOnlyRuns(options = {}) {
          return listDurableModelOnlyRuns(client, options.signal);
        },
        listAgentSessions(options = {}) {
          return listAgentSessions(client, options);
        },
        createAgentSession(options = {}) {
          return createAgentSession(client, options);
        },
        getAgentSession(options) {
          return getAgentSession(client, options);
        },
        getAgentSessionTurn(options) {
          return getAgentSessionTurn(client, options);
        },
        getAgentSessionArtifactContent(options) {
          return getAgentSessionArtifactContent(client, options);
        },
        submitAgentSessionTurn(options) {
          let presenterSessionId: string | undefined;
          if (options.sequentialPresetId !== undefined) {
            if (presenterAuthority === undefined) {
              throw new TypeError(
                "Agent session turn presentation is unavailable.",
              );
            }
            presenterSessionId =
              presenterAuthority.currentMetadata().presenterSessionId;
          }
          return submitAgentSessionTurn(client, presenterSessionId, options);
        },
        getAgentSessionComputerOperationApproval(options) {
          return getAgentSessionComputerOperationApproval(
            client,
            presenterAuthority,
            retainedComputerApprovals,
            options,
          );
        },
        decideAgentSessionComputerOperation(options) {
          return decideAgentSessionComputerOperation(
            client,
            presenterAuthority,
            retainedComputerApprovals,
            options,
          );
        },
        renameAgentSession(options) {
          return renameAgentSession(client, options);
        },
        archiveAgentSession(options) {
          return archiveAgentSession(client, options);
        },
        restoreAgentSession(options) {
          return restoreAgentSession(client, options);
        },
        deleteAgentSessionPermanently(options) {
          return deleteAgentSessionPermanently(client, options);
        },
        cancelAgentSessionTurn(options) {
          return cancelAgentSessionTurn(client, options);
        },
        streamAgentSession(options) {
          return streamAgentSession(client, options);
        },
        querySpatialSemanticNeighborhood(options) {
          return queryPagedSpatialSemanticNeighborhood(client, options);
        },
      };
      return Object.freeze(viewOperations);
    },
  });

  return {
    operations,
    clear() {
      attempts.clear();
      retainedComputerApprovals.clear();
      functionTools?.clear();
    },
  };
}

async function getAgentSessionComputerOperationApproval(
  client: TrustedRouteClient,
  presenterAuthority: AgenticPresenterAuthority | undefined,
  retained: Map<string, RetainedComputerOperationApproval>,
  options: { sessionId: string; turnId: string; signal?: AbortSignal },
): Promise<AgentSessionComputerOperationApprovalQuery> {
  if (presenterAuthority === undefined) {
    throw new TypeError("Computer-operation approval presentation is unavailable.");
  }
  const sessionId = requireIdentity(options.sessionId, "Agent session identity");
  const turnId = requireIdentity(options.turnId, "Agent session turn identity");
  const challengeRecord = requireExactRecord(
    await client.get(
      `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}` +
        `/turns/${encodeURIComponent(turnId)}/sequential-challenge`,
      { signal: options.signal, maxResponseBytes: 4_096 },
    ),
    ["schema_id", "schema_version", "state", "challenge_id"],
  );
  if (
    challengeRecord.schema_id !== "conversation.turn.sequential_challenge.v1" ||
    challengeRecord.schema_version !== 1
  ) {
    throw new TypeError("Agent session sequential challenge is invalid.");
  }
  const challengeState = requireString(
    challengeRecord.state,
    1,
    16,
    "Sequential challenge state",
  );
  if (challengeState === "none") {
    if (challengeRecord.challenge_id !== null) {
      throw new TypeError("Agent session sequential challenge is inconsistent.");
    }
    clearRetainedComputerApprovals(retained, sessionId, turnId);
    return { state: "none", operation: null };
  }
  if (challengeState !== "active") {
    throw new TypeError("Agent session sequential challenge state is invalid.");
  }
  const challengeId = requireIdentity(
    challengeRecord.challenge_id,
    "Sequential challenge identity",
  );
  const metadata = presenterAuthority.currentMetadata();
  const projection = parseComputerOperationApprovalQuery(
    await client.get(
      `/api/v1/agent-runs/sequential/challenges/${encodeURIComponent(challengeId)}` +
        "/computer-operation-approval",
      {
        signal: options.signal,
        headers: {
          "Branespace-Presenter-Session-Id": metadata.presenterSessionId,
        },
        acceptedStatuses: [503],
        maxResponseBytes: 65_536,
      },
    ),
    { sessionId, turnId, challengeId },
  );
  clearRetainedComputerApprovals(retained, sessionId, turnId);
  if (projection.state !== "pending") {
    return { state: projection.state, operation: null };
  }
  if (projection.material === undefined) {
    throw new TypeError("Pending computer-operation approval material is unavailable.");
  }
  retained.set(projection.material.approvalId, projection.material);
  return {
    state: "pending",
    operation: {
      approvalId: projection.material.approvalId,
      executable: projection.material.executable,
      arguments: projection.material.arguments,
      cwd: projection.material.cwd,
      resourceReference: projection.material.resourceReference,
      principalClass: projection.material.principalClass,
      fingerprint: projection.material.fingerprint,
      expiresAt: projection.material.expiresAt,
    },
  };
}

async function decideAgentSessionComputerOperation(
  client: TrustedRouteClient,
  presenterAuthority: AgenticPresenterAuthority | undefined,
  retained: Map<string, RetainedComputerOperationApproval>,
  options: {
    sessionId: string;
    turnId: string;
    approvalId: string;
    decision: "approve" | "deny";
    signal?: AbortSignal;
  },
): Promise<AgentSessionComputerOperationDecisionOutcome> {
  if (presenterAuthority === undefined) {
    throw new TypeError("Computer-operation approval presentation is unavailable.");
  }
  const sessionId = requireIdentity(options.sessionId, "Agent session identity");
  const turnId = requireIdentity(options.turnId, "Agent session turn identity");
  const approvalId = requireIdentity(options.approvalId, "Computer approval identity");
  if (options.decision !== "approve" && options.decision !== "deny") {
    throw new TypeError("Computer-operation decision is invalid.");
  }
  const material = retained.get(approvalId);
  if (
    material === undefined ||
    material.sessionId !== sessionId ||
    material.turnId !== turnId
  ) {
    throw new TypeError("Computer-operation approval is no longer current.");
  }
  const metadata = presenterAuthority.currentMetadata();
  const presenterProof = await presenterAuthority.sign({
    schema_id: "agent.run.web_shell_presenter_proof.v1",
    schema_version: 1,
    presenter_session_id: metadata.presenterSessionId,
    target_kind: "computer_operation",
    target_id: approvalId,
    decision: options.decision,
    target_commitment: material.approvalPlanCommitment,
    fingerprint: material.fingerprint,
    actor_id: metadata.actorId,
    authority_scope: metadata.authorityScope,
    shell_origin: metadata.shellOrigin,
    presenter_nonce: material.presenterNonce,
    issued_at: material.issuedAt,
    expires_at: material.expiresAt,
  });
  const result = parseComputerOperationDecision(
    await client.post(
      `/api/v1/agent-runs/sequential/challenges/${encodeURIComponent(material.challengeId)}` +
        `/computer-operation-approvals/${encodeURIComponent(approvalId)}/decisions`,
      {
        signal: options.signal,
        acceptedStatuses: [409, 410, 503],
        maxResponseBytes: 16_384,
        body: {
          schema_id: "agent.run.computer_operation_approval_decision.v1",
          schema_version: 1,
          approval_id: approvalId,
          approval_plan_commitment: material.approvalPlanCommitment,
          decision: options.decision,
          presenter_proof: presenterProof,
        },
      },
    ),
    approvalId,
  );
  retained.delete(approvalId);
  return result;
}

function parseComputerOperationApprovalQuery(
  value: unknown,
  owner: { sessionId: string; turnId: string; challengeId: string },
): {
  state: "pending" | "none" | "unavailable" | "outcome_unknown";
  material?: RetainedComputerOperationApproval;
} {
  const record = requireExactRecord(value, [
    "schema_id",
    "schema_version",
    "state",
    "approval_id",
    "packet",
  ]);
  if (
    record.schema_id !== "agent.run.computer_operation_approval_query_result.v1" ||
    record.schema_version !== 1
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
  const material: RetainedComputerOperationApproval = {
    ...owner,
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

function parseComputerOperationDecision(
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

function clearRetainedComputerApprovals(
  retained: Map<string, RetainedComputerOperationApproval>,
  sessionId: string,
  turnId: string,
): void {
  for (const [approvalId, material] of retained) {
    if (material.sessionId === sessionId && material.turnId === turnId) {
      retained.delete(approvalId);
    }
  }
}

async function listModelOnlyCompositionPresets(
  client: TrustedRouteClient,
  signal: AbortSignal | undefined,
): Promise<ModelOnlyCompositionPresetCatalog> {
  return parseCompositionPresetCatalog(
    await client.get("/api/v1/agent-run-composition-presets?limit=100", {
      signal,
      maxResponseBytes: 1_048_576,
    }),
  );
}

async function inspectModelOnlyRunAuthority(
  client: TrustedRouteClient,
  selection: ModelOnlyRunAuthorityInput,
  signal: AbortSignal | undefined,
): Promise<ModelOnlyRunAuthority> {
  const exact = validateAuthoritySelection(selection);
  const query = new URLSearchParams(
    Object.entries(authorityRequestBody(exact)).flatMap(([key, value]) =>
      value === null ? [] : [[key, value]],
    ),
  );
  return parseModelOnlyRunAuthority(
    await client.get(`/api/v1/agent-runs/model-authority?${query.toString()}`, {
      signal,
      maxResponseBytes: 65_536,
    }),
    exact,
    "inspect",
  );
}

async function changeModelOnlyRunAuthority(
  client: TrustedRouteClient,
  operation: "grant" | "revoke",
  selection: ModelOnlyRunAuthorityInput,
  grantKind: AgentRunAuthorityGrantKind | undefined,
  signal: AbortSignal | undefined,
): Promise<ModelOnlyRunAuthority> {
  const exact = validateAuthoritySelection(selection);
  const body = authorityRequestBody(exact);
  if (operation === "revoke" && isToolAuthoritySelection(exact)) {
    if (!isAgentRunAuthorityGrantKind(grantKind)) {
      throw new TypeError("A v2 authorization revoke requires one exact grant kind.");
    }
    body.grant_kind = grantKind;
  } else if (grantKind !== undefined) {
    throw new TypeError("Legacy authorization requests do not accept a grant kind.");
  }
  const request = {
    signal,
    maxResponseBytes: 65_536,
    body,
  };
  const value =
    operation === "grant"
      ? await client.put("/api/v1/agent-runs/model-authority", request)
      : await client.delete("/api/v1/agent-runs/model-authority", request);
  return parseModelOnlyRunAuthority(value, exact, operation);
}

function isAgentRunAuthorityGrantKind(
  value: unknown,
): value is AgentRunAuthorityGrantKind {
  return (
    value === "leaf_model" ||
    value === "conversation_history" ||
    value === "memory_retention" ||
    value === "memory_embedding" ||
    value === "image_generation" ||
    value === "web_search"
  );
}

async function listModelOptions(
  client: TrustedRouteClient,
  providerId: string,
  signal: AbortSignal | undefined,
): Promise<ModelOptionCatalog> {
  const exactProviderId = requireIdentity(providerId, "Model provider identity");
  return parseModelOptions(
    await client.get(
      `/api/v1/model-provider-options/${encodeURIComponent(exactProviderId)}?max_options=256`,
      {
        signal,
        acceptedStatuses: [503],
        maxResponseBytes: 2_097_152,
      },
    ),
    exactProviderId,
  );
}

async function submitModelOnlyRun(
  client: TrustedRouteClient,
  attribution: AgenticViewAttribution,
  intent: ModelOnlyAgentRunIntent,
  attempts: Map<string, RetainedAttempt>,
  signal: AbortSignal | undefined,
): Promise<ModelOnlyAgentRunSubmission> {
  const exactIntent = validateIntent(intent);
  const attemptId = crypto.randomUUID();
  const attempt: RetainedAttempt = {
    attemptId,
    idempotencyKey: crypto.randomUUID(),
    attribution,
    state: "dispatching",
  };
  attempts.set(attemptId, attempt);
  trimAttempts(attempts);

  try {
    const value = await client.post("/api/v1/agent-runs", {
      signal,
      headers: { "Idempotency-Key": attempt.idempotencyKey },
      acceptedStatuses: [409],
      maxResponseBytes: 2_097_152,
      body: {
        agent_provider_id: exactIntent.agentProviderId,
        model_provider_id: exactIntent.modelProviderId,
        model_id: exactIntent.modelId,
        request: {
          schema_version: 1,
          goal: [{ type: "text", text: exactIntent.goal }],
          metadata: {},
        },
      },
    });
    const result = parseAgentRunResult(value, exactIntent);
    if (result.resultState === "outcome_unknown") {
      attempt.state = "outcome_unknown";
      return { state: "outcome_unknown", attemptId, result };
    }
    attempt.state = "received";
    return { state: "received", attemptId, result };
  } catch (error) {
    if (
      error instanceof ApiClientError &&
      error.kind === "http" &&
      error.status !== undefined &&
      error.status < 500
    ) {
      attempts.delete(attemptId);
      throw error;
    }
    attempt.state = "outcome_unknown";
    return { state: "outcome_unknown", attemptId, result: null };
  }
}

async function listDurableModelOnlyRuns(
  client: TrustedRouteClient,
  signal: AbortSignal | undefined,
): Promise<DurableModelOnlyAgentRunCatalog> {
  let afterSequence = 0;
  let historyTruncated = false;
  const jobs = new Map<string, { jobId: string; createdAt: string }>();

  for (let pageIndex = 0; pageIndex < MAX_EVENT_PAGES; pageIndex += 1) {
    const page = parseEventPage(
      await client.get(
        `/api/v1/events?after_sequence=${afterSequence}&limit=${EVENT_PAGE_LIMIT}`,
        { signal, maxResponseBytes: 4_194_304 },
      ),
      afterSequence,
    );
    for (const event of page.events) {
      const job = modelOnlyJobFromEvent(event);
      if (job !== undefined) {
        jobs.set(job.jobId, job);
      }
    }
    const rowCount = page.events.length + page.invalidSequences.length;
    if (rowCount < EVENT_PAGE_LIMIT) {
      afterSequence = page.maximumSequence;
      break;
    }
    if (page.maximumSequence <= afterSequence) {
      throw new TypeError("Core event cursor did not advance.");
    }
    afterSequence = page.maximumSequence;
    if (pageIndex === MAX_EVENT_PAGES - 1) {
      historyTruncated = true;
    }
  }

  const orderedJobs = [...jobs.values()].sort(
    (left, right) =>
      left.createdAt.localeCompare(right.createdAt) ||
      left.jobId.localeCompare(right.jobId),
  );
  if (orderedJobs.length > MAX_HISTORY_RUNS) {
    historyTruncated = true;
  }
  const selected = orderedJobs.slice(-MAX_HISTORY_RUNS).reverse();
  const runs = await Promise.all(
    selected.map(async (job) => {
      try {
        return parseLegacyInspection(
          await client.get(`/api/v1/agent-runs/${encodeURIComponent(job.jobId)}`, {
            signal,
            maxResponseBytes: 2_097_152,
          }),
          job,
        );
      } catch (error) {
        if (error instanceof ApiClientError && error.status === 401) {
          throw error;
        }
        return unavailableInspection(job);
      }
    }),
  );
  return {
    runs,
    scannedThroughSequence: afterSequence,
    historyTruncated,
  };
}

function parseProviderCatalog(value: unknown): AgenticProviderCatalog {
  const record = requireRecord(value, "Plugin runtime");
  const providers = requireArray(record.active_providers, "Active providers").map(
    (value): AgenticProvider | undefined => {
      const item = requireExactRecord(value, [
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "risk_class",
        "handler_registered",
      ]);
      const capabilityName = requireString(
        item.capability_name,
        1,
        MAX_IDENTITY_LENGTH,
        "Provider capability",
      );
      if (
        item.handler_registered !== true ||
        (capabilityName !== AGENT_RUN_CAPABILITY &&
          capabilityName !== MODEL_INFER_CAPABILITY &&
          capabilityName !== MODEL_EMBED_CAPABILITY &&
          capabilityName !== MEMORY_RECALL_CAPABILITY &&
          capabilityName !== MEMORY_OBSERVE_CAPABILITY &&
          capabilityName !== "memory.revectorize")
      ) {
        return undefined;
      }
      return {
        providerId: requireIdentity(item.provider_id, "Provider identity"),
        providerPluginId: requireIdentity(
          item.provider_plugin_id,
          "Provider plugin identity",
        ),
        capabilityName,
        riskClass: requireString(item.risk_class, 1, 64, "Provider risk"),
      };
    },
  );
  const exact = providers.filter(
    (provider): provider is AgenticProvider => provider !== undefined,
  );
  const sort = (left: AgenticProvider, right: AgenticProvider) =>
    left.providerId.localeCompare(right.providerId);
  return {
    runtimeStarted: requireBoolean(record.started, "Runtime started"),
    lifecycleError: requireNullableString(
      record.lifecycle_error,
      1_024,
      "Lifecycle error",
    ),
    activationError: requireNullableString(
      record.activation_error,
      1_024,
      "Activation error",
    ),
    agentProviders: exact
      .filter((provider) => provider.capabilityName === AGENT_RUN_CAPABILITY)
      .sort(sort),
    modelProviders: exact
      .filter((provider) => provider.capabilityName === MODEL_INFER_CAPABILITY)
      .sort(sort),
    embeddingProviders: exact
      .filter((provider) => provider.capabilityName === MODEL_EMBED_CAPABILITY)
      .sort(sort),
    memoryRecallProviders: exact
      .filter((provider) => provider.capabilityName === MEMORY_RECALL_CAPABILITY)
      .sort(sort),
    memoryRevectorizeProviders: exact
      .filter((provider) => provider.capabilityName === "memory.revectorize")
      .sort(sort),
    memoryObserveProviders: exact
      .filter((provider) => provider.capabilityName === MEMORY_OBSERVE_CAPABILITY)
      .sort(sort),
  };
}

function parseModelOptions(
  value: unknown,
  requestedProviderId: string,
): ModelOptionCatalog {
  const record = requireExactRecord(value, [
    "state",
    "reason",
    "requested_provider_id",
    "provider_id",
    "provider_plugin_id",
    "capability_name",
    "provider_class",
    "data_egress_class",
    "connection_type_id",
    "provider_artifact_digest",
    "options",
  ]);
  const state = requireString(record.state, 1, 32, "Model options state");
  if (state !== "ready" && state !== "unavailable") {
    throw new TypeError("Model options state is invalid.");
  }
  if (record.requested_provider_id !== requestedProviderId) {
    throw new TypeError("Model options provider correlation is invalid.");
  }
  const options = requireArray(record.options, "Model options").map((value) => {
    const item = requireExactRecord(value, [
      "model_id",
      "availability",
      "vector_space_digest",
      "vector_space",
    ]);
    if (item.vector_space_digest !== null || item.vector_space !== null) {
      throw new TypeError("Inference model option contains vector data.");
    }
    return {
      modelId: requireString(item.model_id, 1, 255, "Model identity"),
      availability: requireString(
        item.availability,
        1,
        64,
        "Model availability",
      ),
    };
  });
  if (state === "ready" && record.reason !== null) {
    throw new TypeError("Ready model options contain an unavailable reason.");
  }
  if (state === "unavailable" && options.length > 0) {
    throw new TypeError("Unavailable model options contain options.");
  }
  return {
    state,
    reason: requireNullableString(record.reason, 1_024, "Model options reason"),
    requestedProviderId,
    providerId: requireNullableIdentity(record.provider_id, "Provider identity"),
    providerPluginId: requireNullableIdentity(
      record.provider_plugin_id,
      "Provider plugin identity",
    ),
    capabilityName: requireNullableString(
      record.capability_name,
      255,
      "Provider capability",
    ),
    providerClass: requireNullableString(
      record.provider_class,
      255,
      "Provider class",
    ),
    dataEgressClass: requireNullableString(
      record.data_egress_class,
      255,
      "Data egress class",
    ),
    connectionTypeId: requireNullableString(
      record.connection_type_id,
      255,
      "Connection type",
    ),
    providerArtifactDigest: requireNullableDigest(
      record.provider_artifact_digest,
      "Provider artifact digest",
    ),
    options,
  };
}

function parseAgentRunResult(
  value: unknown,
  intent: ModelOnlyAgentRunIntent,
): ModelOnlyAgentRunResult {
  const record = requireExactRecord(value, [
    "command_name",
    "command_origin",
    "initiator_kind",
    "initiator_id",
    "capability_name",
    "requested_agent_provider_id",
    "requested_model_provider_id",
    "selected_model_id",
    "result_state",
    "result_reason",
    "idempotency_state",
    "idempotency_reason",
    "idempotency_record_state",
    "idempotency_failure_category",
    "idempotency_failure_reason",
    "invocation_state",
    "invocation_reason",
    "agent_run_invocation_id",
    "job_id",
    "run_id",
    "move_id",
    "child_model_invocation_id",
    "response",
    "trace_event_id",
    "trace_event_sequence",
  ]);
  if (
    record.command_name !== "kernel.agent_runs.invoke" ||
    record.command_origin !== "local.http" ||
    record.capability_name !== AGENT_RUN_CAPABILITY ||
    record.requested_agent_provider_id !== intent.agentProviderId ||
    record.requested_model_provider_id !== intent.modelProviderId ||
    record.selected_model_id !== intent.modelId
  ) {
    throw new TypeError("Agent Run response correlation is invalid.");
  }
  requireString(record.initiator_kind, 1, 64, "Initiator kind");
  requireString(record.initiator_id, 1, 255, "Initiator identity");
  for (const [value, label] of [
    [record.idempotency_state, "Idempotency state"],
    [record.idempotency_reason, "Idempotency reason"],
    [record.idempotency_record_state, "Idempotency record state"],
    [record.idempotency_failure_category, "Idempotency failure category"],
    [record.idempotency_failure_reason, "Idempotency failure reason"],
  ] as const) {
    requireNullableString(value, 1_024, label);
  }
  let output: readonly string[] | null = null;
  if (record.response !== null) {
    const response = requireExactRecord(record.response, [
      "schema_version",
      "job_id",
      "run_id",
      "move_id",
      "output",
    ]);
    if (response.schema_version !== 1) {
      throw new TypeError("Agent Run response schema is invalid.");
    }
    const responseJobId = requireString(response.job_id, 1, 255, "Response Job identity");
    const responseRunId = requireString(response.run_id, 1, 255, "Response Run identity");
    const responseMoveId = requireString(
      response.move_id,
      1,
      255,
      "Response Move identity",
    );
    if (
      (record.job_id !== null && record.job_id !== responseJobId) ||
      (record.run_id !== null && record.run_id !== responseRunId) ||
      (record.move_id !== null && record.move_id !== responseMoveId)
    ) {
      throw new TypeError("Agent Run response lifecycle correlation is invalid.");
    }
    output = parseOutput(response.output);
  }
  return {
    resultState: requireString(record.result_state, 1, 64, "Result state"),
    resultReason: requireString(record.result_reason, 1, 1_024, "Result reason"),
    invocationState: requireNullableString(
      record.invocation_state,
      64,
      "Invocation state",
    ),
    invocationReason: requireNullableString(
      record.invocation_reason,
      1_024,
      "Invocation reason",
    ),
    agentRunInvocationId: requireNullableString(
      record.agent_run_invocation_id,
      255,
      "Agent Run invocation",
    ),
    jobId: requireNullableString(record.job_id, 255, "Job identity"),
    runId: requireNullableString(record.run_id, 255, "Run identity"),
    moveId: requireNullableString(record.move_id, 255, "Move identity"),
    childModelInvocationId: requireNullableString(
      record.child_model_invocation_id,
      255,
      "Child model invocation",
    ),
    traceEventId: requireNullableString(
      record.trace_event_id,
      255,
      "Trace event",
    ),
    traceEventSequence: requireNullableSequence(record.trace_event_sequence),
    output,
  };
}

function parseOutput(value: unknown): readonly string[] {
  const blocks = requireArray(value, "Agent Run output");
  if (blocks.length > MAX_OUTPUT_BLOCKS) {
    throw new TypeError("Agent Run output exceeds Shell bounds.");
  }
  let bytes = 0;
  return blocks.map((value) => {
    const block = requireExactRecord(value, ["type", "text"]);
    if (block.type !== "text") {
      throw new TypeError("Agent Run output block is invalid.");
    }
    const text = requireBoundedText(block.text, MAX_OUTPUT_BYTES, "Output text");
    bytes += new TextEncoder().encode(text).byteLength;
    if (bytes > MAX_OUTPUT_BYTES) {
      throw new TypeError("Agent Run output exceeds Shell bounds.");
    }
    return text;
  });
}

interface ParsedEvent {
  readonly sequence: number;
  readonly eventType: string;
  readonly source: string;
  readonly payload: Record<string, unknown>;
  readonly createdAt: string;
}

function parseEventPage(value: unknown, afterSequence: number) {
  const record = requireExactRecord(value, [
    "app_home",
    "database_error",
    "after_sequence",
    "limit",
    "returned_count",
    "invalid_event_count",
    "events",
    "invalid_events",
  ]);
  if (
    record.database_error !== null ||
    record.after_sequence !== afterSequence ||
    record.limit !== EVENT_PAGE_LIMIT
  ) {
    throw new TypeError("Core event page is unavailable or uncorrelated.");
  }
  requireBoundedText(record.app_home, 4_096, "Core application home");
  const events = requireArray(record.events, "Events").map((value): ParsedEvent => {
    const event = requireExactRecord(value, [
      "sequence",
      "id",
      "event_type",
      "actor_id",
      "source",
      "payload",
      "created_at",
    ]);
    return {
      sequence: requireSequence(event.sequence, "Event sequence"),
      eventType: requireString(event.event_type, 1, 255, "Event type"),
      source: requireString(event.source, 1, 255, "Event source"),
      payload: requireRecord(event.payload, "Event payload"),
      createdAt: requireString(event.created_at, 1, 64, "Event timestamp"),
    };
  });
  const invalidSequences = requireArray(
    record.invalid_events,
    "Invalid events",
  ).map((value) => {
    const invalid = requireExactRecord(value, [
      "sequence",
      "event_id",
      "event_type",
      "created_at",
      "error",
    ]);
    requireString(invalid.event_id, 1, 255, "Invalid event identity");
    requireString(invalid.event_type, 1, 255, "Invalid event type");
    requireString(invalid.created_at, 1, 64, "Invalid event timestamp");
    requireString(invalid.error, 1, 1_024, "Invalid event diagnostic");
    return requireSequence(invalid.sequence, "Invalid event sequence");
  });
  if (
    record.returned_count !== events.length ||
    record.invalid_event_count !== invalidSequences.length
  ) {
    throw new TypeError("Core event counts are inconsistent.");
  }
  return {
    events,
    invalidSequences,
    maximumSequence: Math.max(
      afterSequence,
      ...events.map((event) => event.sequence),
      ...invalidSequences,
    ),
  };
}

function modelOnlyJobFromEvent(
  event: ParsedEvent,
): { jobId: string; createdAt: string } | undefined {
  if (event.eventType !== JOB_CREATED_EVENT || event.source !== RUNTIME_SOURCE) {
    return undefined;
  }
  const payload = event.payload;
  if (payload.job_type !== MODEL_ONLY_JOB_TYPE) {
    return undefined;
  }
  const metadata = requireRecord(payload.payload, "Agent Run job metadata");
  if (metadata.execution_profile !== MODEL_ONLY_PROFILE) {
    return undefined;
  }
  return {
    jobId: requireString(payload.job_id, 1, 255, "Agent Run Job identity"),
    createdAt: event.createdAt,
  };
}

function parseLegacyInspection(
  value: unknown,
  job: { jobId: string; createdAt: string },
): DurableModelOnlyAgentRun {
  const record = requireExactRecord(value, [
    "app_home",
    "job_id",
    "inspection_state",
    "inspection_reason",
    "agent_run_invocation_id",
    "run_id",
    "move_id",
    "child_model_invocation_id",
    "job_state",
    "run_state",
    "move_state",
    "relation_id",
    "outer_trace_event_id",
    "failure_closure_event_id",
    "errors",
  ]);
  if (record.job_id !== job.jobId) {
    throw new TypeError("Agent Run inspection correlation is invalid.");
  }
  const errors = requireArray(record.errors, "Inspection diagnostics");
  for (const error of errors) {
    requireString(error, 1, 1_024, "Inspection diagnostic");
  }
  return {
    jobId: job.jobId,
    createdAt: job.createdAt,
    inspectionState: requireString(
      record.inspection_state,
      1,
      64,
      "Inspection state",
    ),
    inspectionReason: requireString(
      record.inspection_reason,
      1,
      1_024,
      "Inspection reason",
    ),
    agentRunInvocationId: requireNullableString(
      record.agent_run_invocation_id,
      255,
      "Agent Run invocation",
    ),
    runId: requireNullableString(record.run_id, 255, "Run identity"),
    moveId: requireNullableString(record.move_id, 255, "Move identity"),
    childModelInvocationId: requireNullableString(
      record.child_model_invocation_id,
      255,
      "Child model invocation",
    ),
    jobState: requireNullableString(record.job_state, 64, "Job state"),
    runState: requireNullableString(record.run_state, 64, "Run state"),
    moveState: requireNullableString(record.move_state, 64, "Move state"),
    relationId: requireNullableString(record.relation_id, 255, "Relation"),
    outerTraceEventId: requireNullableString(
      record.outer_trace_event_id,
      255,
      "Outer trace event",
    ),
    failureClosureEventId: requireNullableString(
      record.failure_closure_event_id,
      255,
      "Failure closure event",
    ),
    diagnosticCount: errors.length,
  };
}

function unavailableInspection(job: {
  jobId: string;
  createdAt: string;
}): DurableModelOnlyAgentRun {
  return {
    jobId: job.jobId,
    createdAt: job.createdAt,
    inspectionState: "unavailable",
    inspectionReason: "Agent Run inspection request failed.",
    agentRunInvocationId: null,
    runId: null,
    moveId: null,
    childModelInvocationId: null,
    jobState: null,
    runState: null,
    moveState: null,
    relationId: null,
    outerTraceEventId: null,
    failureClosureEventId: null,
    diagnosticCount: 0,
  };
}

function validateAttribution(
  value: AgenticViewAttribution,
): AgenticViewAttribution {
  return Object.freeze({
    moduleId: requireIdentity(value.moduleId, "Frontend module identity"),
    viewId: requireString(value.viewId, 1, 255, "Frontend view identity"),
  });
}

function validateIntent(intent: ModelOnlyAgentRunIntent): ModelOnlyAgentRunIntent {
  const goal = requireBoundedText(intent.goal, MAX_GOAL_BYTES, "Agent Run goal");
  if (
    goal.trim().length === 0 ||
    goal.includes("\0") ||
    new TextEncoder().encode(goal).byteLength > MAX_GOAL_BYTES
  ) {
    throw new TypeError("Agent Run goal exceeds the Shell bound.");
  }
  return {
    agentProviderId: requireIdentity(
      intent.agentProviderId,
      "Agent provider identity",
    ),
    modelProviderId: requireIdentity(
      intent.modelProviderId,
      "Model provider identity",
    ),
    modelId: requireString(intent.modelId, 1, 255, "Model identity"),
    goal,
  };
}

function trimAttempts(attempts: Map<string, RetainedAttempt>): void {
  while (attempts.size > 100) {
    const oldest = attempts.keys().next().value as string | undefined;
    if (oldest === undefined) {
      return;
    }
    attempts.delete(oldest);
  }
}
