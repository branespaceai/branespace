import { ApiClientError, fetchJson } from "../transport/apiClient";
import { createSkillOperations } from "./skillsClient";
import { createResponseConstructionOperations } from "./responseConstructionClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import type {
  AgentRunAuthorityGrantKind,
  AgentSessionComputerOperationApprovalQuery,
  AgentSessionComputerOperationDecisionOutcome,
  AgenticHostOperations,
  AgenticRuntimeOperations,
  AgenticViewAttribution,
  AgenticViewOperations,
  DurableModelOnlyAgentRunCatalog,
  ModelOnlyCompositionPresetCatalog,
  ModelOnlyAgentRunIntent,
  ModelOnlyAgentRunSubmission,
  ModelOnlyRunAuthority,
  ModelOnlyRunAuthorityInput,
  ModelOptionCatalog,
} from "../../contracts/agents/agentic";
import type { WebShellPresenterSessionMetadata } from "../../contracts/governance/authority/shellAuthority";
import {
  type UnsignedWebShellPresenterProof,
  type WebShellPresenterProof,
} from "../../presenter/presenterProof";
import {
  authorityRequestBody,
  isToolAuthoritySelection,
  parseCompositionPresetCatalog,
  parseModelOnlyRunAuthority,
  validateAuthoritySelection,
} from "./agenticProfileProjections";
import {
  requireBoundedText,
  requireExactRecord,
  requireIdentity,
  requireString,
} from "./agenticProjectionValidation";
import { listEmbeddingModelOptions } from "../models/embeddingOptionsClient";
import { MODEL_ADVICE_ACCEPT } from "../models/modelAdvice";
import { importLocalArtifact } from "./artifactImportClient";
import { listProviderAccountModels } from "../models/providerAccountCatalogClient";
import {
  queryPagedSpatialSemanticNeighborhood,
} from "../relevance/spatialSemanticNeighborhoodClient";
import {
  createPendingInputOperations,
  archiveAgentSession,
  cancelAgentSessionTurn,
  createAgentSession,
  deleteAgentSessionPermanently,
  getAgentSession,
  getAgentSessionArtifactContent,
  getAgentSessionTurn,
  readAgentSessionCreationReceipt,
  recoverAgentSessionTurnSubmission,
  listAgentSessions,
  renameAgentSession,
  restoreAgentSession,
  streamAgentSession,
  submitAgentSessionTurn,
  waitForAgentSessionCorpusRevision,
} from "./agentSessionClient";
import { createOnboardingOperations, getSequentialCompositionPresets } from "../onboarding/onboardingClient";
import type {
  FunctionToolConversationHost,
} from "../functionTools/execution/functionToolRunClient";

import {
  type RetainedComputerOperationApproval,
  parseComputerOperationApprovalQuery,
  parseComputerOperationDecision,
} from "./computerApprovalProjections";
import {
  EVENT_PAGE_LIMIT,
  parseProviderCatalog,
  parseModelOptions,
  parseAgentRunResult,
  parseEventPage,
  modelOnlyJobFromEvent,
  parseLegacyInspection,
  unavailableInspection,
} from "./agentRunProjections";

const MAX_GOAL_BYTES = 16_384;

const MAX_EVENT_PAGES = 50;

const MAX_HISTORY_RUNS = 50;

function sharedCatalogRead<T>(load: (signal: AbortSignal) => Promise<T>) {
  let pending: { controller: AbortController; promise: Promise<T>; readers: number } | undefined;
  const inFlight = new Set<AbortController>();
  let closed = false;
  return {
    read(signal?: AbortSignal): Promise<T> {
      if (closed || signal?.aborted) return Promise.reject(new DOMException("Catalog read cancelled.", "AbortError"));
      if (pending === undefined) {
        const controller = new AbortController();
        inFlight.add(controller);
        // Match the profile loader's bounded catalog budget, including browser
        // connection queuing. A hidden 8s cutoff defeated its 20s deadline.
        // Individual readers may still cancel earlier without cancelling peers.
        const timeout = setTimeout(() => controller.abort(), 20_000);
        controller.signal.addEventListener("abort", () => {
          clearTimeout(timeout);
          inFlight.delete(controller);
        }, { once: true });
        const current = { controller, readers: 0, promise: undefined! as Promise<T> };
        current.promise = load(controller.signal).finally(() => {
          clearTimeout(timeout);
          inFlight.delete(controller);
          if (pending === current) pending = undefined;
        });
        pending = current;
      }
      const current = pending;
      current.readers += 1;
      return new Promise<T>((resolve, reject) => {
        let settled = false;
        const finish = (deliver: () => void) => {
          if (settled) return;
          settled = true;
          signal?.removeEventListener("abort", abort);
          current.controller.signal.removeEventListener("abort", abort);
          current.readers -= 1;
          if (current.readers === 0) {
            if (pending === current) pending = undefined;
            current.controller.abort();
          }
          deliver();
        };
        const abort = () => finish(() => reject(new DOMException("Catalog read cancelled.", "AbortError")));
        signal?.addEventListener("abort", abort, { once: true });
        current.controller.signal.addEventListener("abort", abort, { once: true });
        current.promise.then(value => finish(() => resolve(value)), error => finish(() => reject(error)));
        if (signal?.aborted || current.controller.signal.aborted) abort();
      });
    },
    // Existing readers retain their observation; later readers start fresh.
    invalidate() { pending = undefined; },
    clear() {
      closed = true;
      pending = undefined;
      for (const controller of inFlight) controller.abort();
    },
  };
}

interface RetainedAttempt {
  readonly attemptId: string;
  readonly idempotencyKey: string;
  readonly attribution: AgenticViewAttribution;
  state: "dispatching" | "received" | "outcome_unknown";
}

export interface AgenticPresenterAuthority {
  currentMetadata(turnId?: string): WebShellPresenterSessionMetadata;
  prepareTurnPresentation?(sessionId: string, turnId: string, signal?: AbortSignal): Promise<void>;
  sign(
    unsigned: UnsignedWebShellPresenterProof,
  ): Promise<WebShellPresenterProof>;
}

/** Read-only receipt custody follows one stable view, never presenter authority. */
export interface AgenticViewReceiptCustody {
  pendingSubmission?: { sessionId: string; idempotencyKey: string; authorityScope: string | undefined };
}

/** Host-private binding extension; modules receive only AgenticViewOperations. */
export type AgenticViewReceiptBinding = (
  attribution: AgenticViewAttribution,
  receipts?: AgenticViewReceiptCustody,
) => AgenticViewOperations;

export interface RevocableAgenticHostOperations {
  readonly operations: AgenticHostOperations;
  readonly listSequentialCompositionPresets: NonNullable<AgenticViewOperations["listSequentialCompositionPresets"]>;
  invalidateCatalogs(): void;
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
  let active = true;
  const modelCatalog = sharedCatalogRead(signal => listModelOnlyCompositionPresets(client, signal));
  const sequentialCatalog = sharedCatalogRead(signal => getSequentialCompositionPresets(client, { signal }));
  const onboarding = createOnboardingOperations(client);
  const nativeOptions = onboarding.listNativeToolOptions!;
  const listSequentialCompositionPresets: RevocableAgenticHostOperations["listSequentialCompositionPresets"] =
    (options = {}) => sequentialCatalog.read(options.signal);
  const retainedComputerApprovals = new Map<
    string,
    RetainedComputerOperationApproval
  >();
  // Locators are inert. Approval state and presenter authority are always read
  // afresh; a missing/retired owner forces canonical turn discovery again.
  const computerChallenges = { locations: new Map<string, string>(), closed: false };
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
    readAgentSessionCreationReceipt(options) {
      return readAgentSessionCreationReceipt(client, options);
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
    ...(functionTools?.openWorkspaceConversation ? { openWorkspaceConversation: functionTools.openWorkspaceConversation } : {}),
    ...(functionTools?.workspaceDocumentLifetime ? { workspaceDocumentLifetime: functionTools.workspaceDocumentLifetime } : {}),
    bindAgenticView(attribution: AgenticViewAttribution, receipts: AgenticViewReceiptCustody = {}): AgenticViewOperations {
      const exactAttribution = validateAttribution(attribution);
      const routed = functionTools?.bindRoutingView?.(exactAttribution);
      const viewOperations: AgenticViewOperations = {
        async readComputerShellReview(profile, signal) {
          if (!active || signal.aborted) throw new Error("Computer review is unavailable.");
          const result = await onboarding.windowsPowerShell!.reviewProfile(profile, signal);
          if (!active || signal.aborted) throw new Error("Computer review is unavailable.");
          if (!result.required) return "not_required";
          const state = result.selection?.state;
          return state === "selected" || state === "disabled" ? state : "review_required";
        },
        async readChatOnlyPresetId(options = {}) {
          if (!active) throw new Error("Onboarding status is unavailable.");
          const status = await onboarding.inspectOnboarding(options);
          if (!active || options.signal?.aborted) throw new Error("Onboarding status is unavailable.");
          return status.chatOnlyState === "profile_configured" ? status.defaultInference?.presetId ?? null : null;
        },
        async readSavedNativeTools(selections, signal) {
          if (!active || signal.aborted) throw new Error("Saved tool support could not be read.");
          if (!Array.isArray(selections) || selections.length < 1 || selections.length > 2) throw new TypeError("Select exact saved tools.");
          const page = await nativeOptions({ selections, signal });
          if (!active || signal.aborted || page.nextCursor !== null) throw new Error("Saved tool support could not be confirmed.");
          return page.options;
        },
        pendingInputs: presenterAuthority ? createPendingInputOperations(client, () => {
          if (!active) throw new Error("Conversation authority is unavailable.");
          return presenterAuthority.currentMetadata();
        }, functionTools?.workspaceDocumentLifetime) : undefined,
        skills: Object.freeze({ list: createSkillOperations(client).list }),
        functionTools: routed?.functionTools ?? functionTools?.bindView(exactAttribution),
        ...(routed ? { routing: routed.routing } : {}),
        responseConstruction: presenterAuthority ? createResponseConstructionOperations(client, presenterAuthority, () => active) : undefined,
        importLocalArtifact(options) {
          return importLocalArtifact(client, options.input, options.signal);
        },
        listModelOnlyCompositionPresets(options = {}) {
          return modelCatalog.read(options.signal);
        },
        listSequentialCompositionPresets,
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
          functionTools?.requireStandaloneChat?.(options.sessionId);
          if (!active) throw new Error("Agent session turn submission is unavailable.");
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
          const pending = { sessionId: options.sessionId, idempotencyKey: crypto.randomUUID(),
            authorityScope: presenterAuthority?.currentMetadata().authorityScope };
          receipts.pendingSubmission = pending;
          return submitAgentSessionTurn(client, presenterSessionId, options, pending.idempotencyKey);
        },
        recoverAgentSessionTurnSubmission(options) {
          if (!active) throw new Error("Agent session turn recovery is unavailable.");
          const pending = receipts.pendingSubmission;
          if (pending?.sessionId !== options.sessionId ||
            pending.authorityScope !== presenterAuthority?.currentMetadata().authorityScope) return Promise.resolve(null);
          return recoverAgentSessionTurnSubmission(client, { ...options, idempotencyKey: pending.idempotencyKey });
        },
        getAgentSessionComputerOperationApproval(options) {
          return getAgentSessionComputerOperationApproval(
            client,
            presenterAuthority,
            retainedComputerApprovals,
            computerChallenges,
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
    listSequentialCompositionPresets,
    invalidateCatalogs() {
      modelCatalog.invalidate();
      sequentialCatalog.invalidate();
    },
    clear() {
      active = false;
      modelCatalog.clear();
      sequentialCatalog.clear();
      attempts.clear();
      retainedComputerApprovals.clear();
      computerChallenges.closed = true;
      computerChallenges.locations.clear();
      functionTools?.clear();
    },
  };
}

async function readSessionChallenge(
  client: TrustedRouteClient,
  sessionId: string,
  turnId: string,
  signal?: AbortSignal,
): Promise<string | null> {
  const challengeRecord = requireExactRecord(
    await client.get(
      `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}` +
        `/turns/${encodeURIComponent(turnId)}/sequential-challenge`,
      { signal, maxResponseBytes: 4_096 },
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
    return null;
  }
  if (challengeState !== "active") {
    throw new TypeError("Agent session sequential challenge state is invalid.");
  }
  return requireIdentity(challengeRecord.challenge_id, "Sequential challenge identity");
}

async function getAgentSessionComputerOperationApproval(
  client: TrustedRouteClient,
  presenterAuthority: AgenticPresenterAuthority | undefined,
  retained: Map<string, RetainedComputerOperationApproval>,
  challenges: { locations: Map<string, string>; closed: boolean },
  options: { sessionId: string; turnId: string; signal?: AbortSignal },
): Promise<AgentSessionComputerOperationApprovalQuery> {
  if (presenterAuthority === undefined || challenges.closed) {
    throw new TypeError("Computer-operation approval presentation is unavailable.");
  }
  const sessionId = requireIdentity(options.sessionId, "Agent session identity");
  const turnId = requireIdentity(options.turnId, "Agent session turn identity");
  const locatorKey = `${sessionId}/${turnId}`;
  const challengeId = challenges.locations.get(locatorKey) ??
    await readSessionChallenge(client, sessionId, turnId, options.signal);
  options.signal?.throwIfAborted();
  if (challenges.closed) throw new TypeError("Computer-operation approval presentation is unavailable.");
  if (challengeId === null) {
    clearRetainedComputerApprovals(retained, sessionId, turnId);
    return { state: "none", operation: null };
  }
  const readApproval = (metadata: WebShellPresenterSessionMetadata) => client.get(
    `/api/v1/agent-runs/sequential/challenges/${encodeURIComponent(challengeId)}` +
      "/computer-operation-approval",
    {
      signal: options.signal,
      headers: {
        "Branespace-Presenter-Session-Id": metadata.presenterSessionId,
        Accept: "application/json; profile=request-domain-approval",
      },
      acceptedStatuses: [503],
      maxResponseBytes: 65_536,
    },
  );
  const metadata = presenterAuthority.currentMetadata(turnId);
  const owner = { sessionId, turnId, challengeId };
  let projection = parseComputerOperationApprovalQuery(await readApproval(metadata), owner);
  options.signal?.throwIfAborted();
  if (challenges.closed) throw new TypeError("Computer-operation approval presentation is unavailable.");
  // Run custody can close between the session lookup and the approval lookup.
  // Only a fresh, authoritative absence resolves that read race. An uncertain
  // operation outcome remains uncertain, even if the Run subsequently ends.
  if (projection.state === "unavailable") {
    challenges.locations.delete(locatorKey);
    const currentChallenge = await readSessionChallenge(client, sessionId, turnId, options.signal);
    options.signal?.throwIfAborted();
    if (challenges.closed) throw new TypeError("Computer-operation approval presentation is unavailable.");
    if (currentChallenge === null) {
      clearRetainedComputerApprovals(retained, sessionId, turnId);
      return { state: "none", operation: null };
    }
    if (currentChallenge !== challengeId) {
      clearRetainedComputerApprovals(retained, sessionId, turnId);
      return { state: "unavailable", operation: null };
    }
    // Ordinary turns already have browser custody. Only an unavailable live
    // owner may need scheduled custody; absence and uncertainty never do.
    if (presenterAuthority.prepareTurnPresentation) {
      await presenterAuthority.prepareTurnPresentation(sessionId, turnId, options.signal);
      options.signal?.throwIfAborted();
      const recovered = presenterAuthority.currentMetadata(turnId);
      if (recovered.presenterSessionId !== metadata.presenterSessionId)
        projection = parseComputerOperationApprovalQuery(await readApproval(recovered), owner);
    }
  }
  options.signal?.throwIfAborted();
  if (challenges.closed) throw new TypeError("Computer-operation approval presentation is unavailable.");
  if (projection.state !== "unavailable") {
    if (!challenges.locations.has(locatorKey) && challenges.locations.size >= 64) {
      challenges.locations.delete(challenges.locations.keys().next().value!);
    }
    challenges.locations.set(locatorKey, challengeId);
  }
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
      ...(projection.material.canRememberForRequest ? { canRememberForRequest: true } : {}),
      ...(projection.material.folderForRequest ? { folderForRequest: projection.material.folderForRequest } : {}),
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
    rememberForRequest?: true;
    allowFolderForRequest?: true;
    signal?: AbortSignal;
  },
): Promise<AgentSessionComputerOperationDecisionOutcome> {
  if (presenterAuthority === undefined) {
    throw new ApiClientError("Computer-operation approval presentation is unavailable.", "invalid_request");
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
    material.turnId !== turnId ||
    (options.allowFolderForRequest !== undefined && (options.allowFolderForRequest !== true ||
      options.decision !== "approve" || options.rememberForRequest !== undefined || !material.folderForRequest)) ||
    (options.rememberForRequest !== undefined && (options.rememberForRequest !== true ||
      options.decision !== "approve" || material.canRememberForRequest !== true))
  ) {
    throw new ApiClientError("Computer-operation approval is no longer current.", "invalid_request");
  }
  let presenterProof: WebShellPresenterProof;
  try {
    const metadata = presenterAuthority.currentMetadata(turnId);
    presenterProof = await presenterAuthority.sign({
      schema_id: "agent.run.web_shell_presenter_proof.v1",
      schema_version: 1,
      presenter_session_id: metadata.presenterSessionId,
      target_kind: options.allowFolderForRequest ? "computer_folder_for_request" :
        options.rememberForRequest ? "computer_operation_for_request" : "computer_operation",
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
  } catch {
    throw new ApiClientError("The Shell could not sign the computer approval.", "invalid_request");
  }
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
      headers: { Accept: "application/json; profile=model-input-support" },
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
  let basicTarget: AgentRunAuthorityGrantKind | undefined;
  if (operation === "revoke" && isToolAuthoritySelection(exact)) {
    if (!isAgentRunAuthorityGrantKind(grantKind)) {
      throw new TypeError("A v2 authorization revoke requires one exact grant kind.");
    }
    body.grant_kind = grantKind;
  } else if (operation === "revoke" && exact.presetId !== undefined) {
    // The Basic composer’s existing revoke action targets conversation context only.
    basicTarget = grantKind === undefined ? "conversation_history" : grantKind;
    if (exact.expectedCompactionScopeDigest === undefined ||
        (basicTarget !== "leaf_model" && basicTarget !== "conversation_history" &&
         basicTarget !== "context_compaction" && basicTarget !== "compaction_summary")) {
      throw new TypeError("Review the exact Basic profile permission before revoking it.");
    }
    body.grant_kind = basicTarget;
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
  const authority = parseModelOnlyRunAuthority(value, exact, operation);
  if (basicTarget && authority.requiredGrants.find(grant => grant.kind === basicTarget)?.state !==
      (authority.grantFound ? "revoked" : "missing")) {
    throw new TypeError("Basic profile permission revocation was not confirmed.");
  }
  return authority;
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
        headers: { Accept: MODEL_ADVICE_ACCEPT },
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
