import { createWorkspaceDocumentConnection } from "./workspaceDocument";
import type { WorkspaceConversation, WorkspaceDocument } from "../../../contracts/plugins/workspaceDocument";
import type { ScheduledPresentationVault } from "../scheduling/scheduledPresentation";
import type { AgenticViewAttribution } from "../../../contracts/agents/agentic";
import type { RoutingConversationOperations } from "../../../contracts/routing/routingRuns";
import { createRoutingConversationOperations } from "../../routing/routingRunClient";
import { FunctionToolProfileToolsChangedError, type FunctionToolGrantOperations } from "../../../contracts/functionTools/functionToolGrants";
import { FunctionToolPreparationStorageBusyError } from "../../../contracts/functionTools/functionToolRuns";
import type {
  FunctionToolConversationOperations,
  FunctionToolDecisionState,
  FunctionToolRunSelection,
} from "../../../contracts/functionTools/functionToolRuns";
import type { WebShellPresenterSessionMetadata } from "../../../contracts/governance/authority/shellAuthority";
import { canonicalJsonV1Bytes, type CanonicalJsonValue } from "../../../presenter/canonicalJson";
import {
  parseToolPresenterDescriptor,
  signToolOperationProof,
  type ToolPresenterDescriptor,
} from "../../../presenter/functionToolProof";
import type {
  UnsignedWebShellPresenterProof,
  WebShellPresenterProof,
} from "../../../presenter/presenterProof";
import { ApiClientError } from "../../transport/apiClient";
import { isProfileToolsChangedHttp, PROFILE_TOOLS_CHANGED_HTTP } from "../profiles/functionToolProfileErrors";
import { buildAgentSessionAttachmentRequest, parseAgentSessionTurnSubmission } from "../../agents/agentSessionClient";
import {
  requireExactRecord,
  requireRecord,
  requireString,
} from "../../agents/agenticProjectionValidation";
import { createFunctionToolProfileOperations } from "../profiles/functionToolClient";
import { createFunctionToolGrantOperations } from "../authority/functionToolGrantClient";
import {
  parseFunctionToolInitial,
  parseFunctionToolOperation,
  oneOf,
  sequence,
  uuid,
  type FunctionToolOwnedSelection,
  type InitialConsentMaterial,
  type OperationConsentMaterial,
} from "./functionToolRunProjections";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import { createComputerArtifactApprovalOperations, createComputerArtifactApprovalState, type ComputerArtifactApprovalState } from "./computerArtifactApprovalClient";
import { createFunctionToolReceiptOperations } from "./functionToolReceiptClient";
import { readQueuedFunctionToolTurn, waitForSubmissionResponse } from "./queuedFunctionToolTurn";

/** Internal construction seam. None of these operations is exposed to a view. */
export interface FunctionToolRunAuthority {
  signWorkspaceReview?(digest:string):Promise<string>;
  current(): {
    readonly metadata: WebShellPresenterSessionMetadata;
    readonly generation: string;
  };
  signInitial(
    unsigned: UnsignedWebShellPresenterProof,
  ): Promise<WebShellPresenterProof>;
  deriveKey(descriptor: ToolPresenterDescriptor): Promise<CryptoKey>;
}
export interface FunctionToolConversationHost {
  openWorkspaceConversation?(document: WorkspaceDocument): Promise<WorkspaceConversation>;
  workspaceDocumentLifetime?(sessionId: string): AbortSignal | undefined;
  requireStandaloneChat?(sessionId: string): void;
  bindView(
    attribution: AgenticViewAttribution,
  ): FunctionToolConversationOperations;
  bindRoutingView?(attribution: AgenticViewAttribution): {
    readonly functionTools: FunctionToolConversationOperations;
    readonly routing: RoutingConversationOperations;
  };
  clear(): void;
}
interface OwnedTurn {
  owner: object;
  selection: FunctionToolOwnedSelection;
  parentId: string;
  generation: string;
  jobId: string | null;
  runId: string | null;
  initialRevision: number;
  operationRevision: number;
  pendingClick?: { id: string; revision: number };
  initial: InitialConsentMaterial | null;
  operation: OperationConsentMaterial | null;
  artifact: ComputerArtifactApprovalState;
  presenterTask: Promise<void> | null;
  descriptor: ToolPresenterDescriptor | null;
  key: CryptoKey | null;
  terminal: boolean;
  toolReady: boolean;
  toolApprovalsStopped: boolean;
  initialQuery: boolean;
  operationQuery: boolean;
  decisions: Map<string, FunctionToolDecisionState>;
}
interface PendingSubmission {
  readonly sessionId: string;
  readonly selection: FunctionToolRunSelection;
  readonly nonce: string;
  readonly parentId: string;
  readonly generation: string;
  submitting: boolean;
  recovering: boolean;
}

const MAX_TURNS = 16;
function submissionRefusal(error: unknown) {
  if (isProfileToolsChangedHttp(error)) return new FunctionToolProfileToolsChangedError();
  if (error instanceof ApiClientError && error.kind === "http" && error.status === 503 &&
    error.detailCode === "profile_preparation_storage_busy") return new FunctionToolPreparationStorageBusyError();
}

const DEFINITE_REQUEST_REJECTIONS = [400, 401, 403, 404, 409, 413, 422];
const INITIAL_DECISION_STATES = [
  "pending", "rejected", "initialized", "denied", "expired",
  "already_decided", "unavailable", "outcome_unknown",
] as const;
const DECISION_STATES = [
  "pending", "rejected", "initialized", "approved", "denied", "expired",
  "invalidated", "already_decided", "unavailable", "outcome_unknown",
] as const;

export function createFunctionToolConversationHost(
  client: TrustedRouteClient,
  authority: FunctionToolRunAuthority,
  grants: FunctionToolGrantOperations = createFunctionToolGrantOperations(
    client, () => authority.current().metadata.presenterSessionId,
  ),
  scheduled?: ScheduledPresentationVault,
): FunctionToolConversationHost {
  const turns = new Map<string, OwnedTurn>();
  const profiles = createFunctionToolProfileOperations(client);
  const receipts = createFunctionToolReceiptOperations(client);
  const pendingSubmissions = new Map<object, PendingSubmission>();
  let retired = false;

  function current() {
    if (retired) throw unavailable();
    return authority.current();
  }
  function parentFor(turn: OwnedTurn) {
    const parent = current();
    return { ...parent, metadata: scheduled?.metadata(turn.selection.turnId) ?? parent.metadata };
  }
  function headers(mutation = false): Record<string, string> {
    const parent = current().metadata;
    return {
      "Branespace-Presenter-Session-Id": parent.presenterSessionId,
      ...(mutation ? { Origin: parent.shellOrigin } : {}),
    };
  }
  const workspace = createWorkspaceDocumentConnection(client, () => headers(true), authority.signWorkspaceReview);
  function wipe(turn: OwnedTurn) {
    if (turn.terminal) scheduled?.release(turn.selection.turnId);
    turn.initial = null;
    turn.operation = null;
    turn.artifact.material = null;
    turn.key = null;
    turn.descriptor = null;
    turn.toolReady = false;
  }
  function owned(
    owner: object,
    options: { sessionId: string; turnId: string },
  ): OwnedTurn {
    const turn = turns.get(uuid(options.turnId));
    const parent = current();
    if (
      turn === undefined ||
      turn.owner !== owner ||
      turn.selection.sessionId !== uuid(options.sessionId) ||
      turn.parentId !== parent.metadata.presenterSessionId ||
      turn.generation !== parent.generation
    )
      throw unavailable();
    return turn;
  }

  function bindView(_attribution: AgenticViewAttribution) {
      const owner = {};
      let active = true;
      let attaching: { signal?: AbortSignal } | undefined;
      function requireView() {
        if (!active) throw unavailable();
        current();
      }
      function turnFor(options: { sessionId: string; turnId: string }) {
        requireView();
        return owned(owner, options);
      }
      function stillCurrent(turn: OwnedTurn) {
        if (
          turnFor(turn.selection) !== turn ||
          turn.terminal ||
          turn.toolApprovalsStopped
        )
          throw unavailable();
      }
      function currentSubmission(pending: PendingSubmission) {
        requireView();
        const parent = current();
        if (
          pendingSubmissions.get(owner) !== pending ||
          pending.parentId !== parent.metadata.presenterSessionId ||
          pending.generation !== parent.generation
        ) throw unavailable();
      }
      function acceptSubmission(pending: PendingSubmission, value: unknown) {
        currentSubmission(pending);
        const submitted = parseAgentSessionTurnSubmission(value, pending.sessionId);
        const turn = submitted.turn;
        if (
          turn.selection.presetId !== pending.selection.presetId ||
          turn.selection.presetRevision !== pending.selection.presetRevision ||
          submitted.duplicate || turns.has(turn.turnId)
        ) throw unavailable();
        turns.set(turn.turnId, {
          owner,
          parentId: pending.parentId,
          generation: pending.generation,
          selection: { ...pending.selection, sessionId: pending.sessionId, turnId: turn.turnId },
          jobId: null, runId: null, initialRevision: 0, operationRevision: 0,
          initial: null, operation: null, artifact: createComputerArtifactApprovalState(), presenterTask: null, descriptor: null, key: null,
          terminal: false, toolReady: false, toolApprovalsStopped: false,
          initialQuery: false, operationQuery: false, decisions: new Map(),
        });
        pendingSubmissions.delete(owner);
        return submitted;
      }
      const adopt: Parameters<typeof createRoutingConversationOperations>[1]["adopt"] = (submitted, selection) => {
          requireView();
          const parent = current(), turn = submitted.turn, existing = turns.get(turn.turnId);
          if (turn.selection.presetId !== selection.presetId || turn.selection.presetRevision !== selection.presetRevision || pendingSubmissions.has(owner)) throw unavailable();
          if (existing) {
            if (existing.owner !== owner || existing.parentId !== parent.metadata.presenterSessionId || existing.generation !== parent.generation || existing.selection.sessionId !== turn.sessionId || JSON.stringify(existing.selection) !== JSON.stringify({ ...selection, sessionId: turn.sessionId, turnId: turn.turnId })) throw unavailable();
            return;
          }
          for (const [id, previous] of turns) if (previous.terminal) { wipe(previous); turns.delete(id); }
          if (turns.size + pendingSubmissions.size >= MAX_TURNS) throw unavailable();
          turns.set(turn.turnId, {
            owner, parentId: parent.metadata.presenterSessionId, generation: parent.generation,
            selection: structuredClone({ ...selection, sessionId: turn.sessionId, turnId: turn.turnId }),
            jobId: null, runId: null, initialRevision: 0, operationRevision: 0,
            initial: null, operation: null, artifact: createComputerArtifactApprovalState(), presenterTask: null,
            descriptor: null, key: null, terminal: false, toolReady: false, toolApprovalsStopped: false,
            initialQuery: false, operationQuery: false, decisions: new Map(),
          });
      };
      const routing = createRoutingConversationOperations(client, {
        requireStandaloneChat: workspace.requireStandaloneChat,
        current() { requireView(); return current(); }, adopt,
      });
      const recoverQueuedTurn: NonNullable<FunctionToolConversationOperations["recoverQueuedTurn"]> = async options => {
        requireView();
        if (turns.has(uuid(options.turnId))) {
          turnFor(options);
          return "attached";
        }
        const { generation, metadata: { presenterSessionId } } = current();
        const attempt = { signal: options.signal };
        const readSignal = () => {
          const timeout = AbortSignal.timeout(30_000);
          return options.signal ? AbortSignal.any([options.signal, timeout]) : timeout;
        };
        const requireCurrent = () => {
          requireView();
          const next = current();
          if (options.signal?.aborted || next.generation !== generation ||
            next.metadata.presenterSessionId !== presenterSessionId) throw unavailable();
        };
        requireCurrent();
        // A session event can precede the direct submit receipt. Its existing
        // submission owner must finish adoption; do not borrow queue custody.
        const pending = pendingSubmissions.get(owner);
        if (pending?.sessionId === options.sessionId) { currentSubmission(pending); return "pending"; }
        if (pending || (attaching && !attaching.signal?.aborted)) throw unavailable();
        attaching = attempt;
        try {
          const base = `/api/v1/agent-sessions/${uuid(options.sessionId)}`;
          const read = async (path: string, key?: string) => {
            requireCurrent();
            const value = await client.get(base + path, { signal: readSignal(), maxResponseBytes: 4_194_304,
              headers: { ...headers(), ...(key ? { "Idempotency-Key": key } : {}) } });
            requireCurrent();
            return value;
          };
          const scheduledTurn = scheduled && await scheduled.claim(options.sessionId, options.turnId, readSignal());
          requireCurrent();
          const result = scheduledTurn ?? await readQueuedFunctionToolTurn(await read("/inputs"), { ...options,
            readSubmission: (routed, inputId) => read(routed ? "/routing-turns/submission" : "/function-tool-turns/submission",
              `pending-input-${inputId}`),
          });
          requireCurrent();
          if (result === "pending" || result === "unattached") return result;
          adopt(result.submitted, result.selection);
          turnFor(options);
          return "attached";
        } finally { if (attaching === attempt) attaching = undefined; }
      };
      async function ensurePresenter(turn: OwnedTurn, signal?: AbortSignal): Promise<void> {
        stillCurrent(turn);
        if (!turn.toolReady || turn.jobId === null || turn.runId === null) throw unavailable();
        if (turn.descriptor !== null && turn.key !== null) return;
        if (turn.presenterTask !== null) return turn.presenterTask;
        turn.presenterTask = (async () => {
          const delivered = await client.post(
            toolPath(turn) + "/presenter-session",
            {
              signal,
              headers: headers(true),
              maxResponseBytes: 16_384,
              body: {},
            },
          );
          stillCurrent(turn);
          const envelope = requireExactRecord(delivered, [
            "job_id",
            "session",
          ]);
          if (envelope.job_id !== turn.jobId) throw unavailable();
          const parent = parentFor(turn);
          const descriptor = parseToolPresenterDescriptor(
            envelope.session,
            parent.metadata,
            parent.generation,
            uuid(turn.jobId),
          );
          const key = await authority.deriveKey(descriptor);
          stillCurrent(turn);
          turn.key = key;
          turn.descriptor = descriptor;
        })();
        try { await turn.presenterTask; }
        finally { turn.presenterTask = null; }
      }
      const operations: FunctionToolConversationOperations = {
        ...createComputerArtifactApprovalOperations(client, {
          turnFor, headers, ensurePresenter,
          requireCurrent(turn) {
            stillCurrent(turn);
            if (!turn.toolReady || turn.jobId === null || turn.runId === null) throw unavailable();
          },
        }),
        async getTurnReceipts(options) {
          requireView();
          const page = await receipts.getTurnReceipts(options);
          requireView();
          return page;
        },
        listFunctionToolProfiles(options) {
          requireView();
          return profiles.listFunctionToolProfiles(options);
        },
        inspectFunctionToolGrants(options) {
          requireView();
          return grants.inspectFunctionToolGrants(options);
        },
        async refreshFunctionToolCatalogs(options) {
          requireView();
          await grants.refreshFunctionToolCatalogs(options);
          requireView();
        },
        async submit(options) {
          if (pendingSubmissions.has(owner)) throw unavailable();
          let request;
          let pending: PendingSubmission;
          let requestHeaders: Record<string, string>;
          try {
            requireView();
            request = submission(options);
            if (options.signal?.aborted) throw unavailable();
            for (const [id, previous] of turns) {
              if (previous.terminal) {
                wipe(previous);
                turns.delete(id);
              }
            }
            if (turns.size + pendingSubmissions.size >= MAX_TURNS) throw unavailable();
            const parent = current();
            pending = {
              sessionId: request.sessionId,
              selection: request.selection,
              nonce: crypto.randomUUID(),
              parentId: parent.metadata.presenterSessionId,
              generation: parent.generation,
              submitting: true,
              recovering: false,
            };
            requestHeaders = { ...headers(true), "Idempotency-Key": pending.nonce };
          } catch {
            throw new ApiClientError(
              "Function-tool turn request is invalid or unavailable; nothing was submitted.",
              "invalid_request",
            );
          }
          pendingSubmissions.set(owner, pending);
          try {
            const post = (grant?:string) => waitForSubmissionResponse(client.post(
              `/api/v1/agent-sessions/${request.sessionId}/function-tool-turns`,
              {
                signal: options.signal,
                headers: requestHeaders,
                maxResponseBytes: 2_097_152,
                errorDetails: {409:["profile_tools_changed","app_history_review_required"], 503:["profile_preparation_storage_busy"]},
                body: grant ? {...request.body, app_document_grant:grant} : request.body,
              },
            ), options.signal);
            const reviewDocument = (history: boolean) =>
              workspace.prepare(request.sessionId, request.body, history, options.signal);
            const grant = await reviewDocument(false);
            let value;
            try { value = await post(grant); }
            catch (error) {
              if (!(error instanceof ApiClientError && error.status===409 && error.detailCode==="app_history_review_required")) throw error;
              value = await post(await reviewDocument(true));
            }
            try {
              if (options.signal?.aborted) throw unavailable();
              return acceptSubmission(pending, value);
            } catch {
              throw new ApiClientError(
                "Core accepted the turn but its projection could not be confirmed.",
                "invalid_json",
                202,
              );
            }
          } catch (error) {
            const refusal = submissionRefusal(error);
            if (refusal) {
              currentSubmission(pending);
              pendingSubmissions.delete(owner);
              throw refusal;
            }
            if (pendingSubmissions.get(owner) === pending) {
              if (error instanceof ApiClientError && (
                error.kind === "invalid_request" || error.kind === "http" &&
                error.status !== undefined && DEFINITE_REQUEST_REJECTIONS.includes(error.status)
              )) pendingSubmissions.delete(owner);
              else pending.submitting = false;
            }
            // A proxy timeout/cancellation is not a proven request rejection.
            // Preserve uncertainty for callers that otherwise classify all 4xx
            // responses as safe to submit again.
            if (error instanceof ApiClientError && error.kind === "http" &&
              error.status !== undefined && error.status >= 400 && error.status < 500 &&
              !DEFINITE_REQUEST_REJECTIONS.includes(error.status)) {
              throw new ApiClientError("The function-tool submission result is unknown. Check its saved state before continuing.", "network", error.status);
            }
            throw error;
          }
        },
        async recoverSubmission(options) {
          requireView();
          const sessionId = uuid(options.sessionId);
          const pending = pendingSubmissions.get(owner);
          if (pending === undefined) return null;
          currentSubmission(pending);
          if (pending.sessionId !== sessionId || pending.recovering) throw unavailable();
          if (options.signal?.aborted) throw new DOMException("Stopped", "AbortError");
          if (pending.submitting) return null;
          pending.recovering = true;
          try {
            const value = await waitForSubmissionResponse(client.get(
              `/api/v1/agent-sessions/${sessionId}/function-tool-turns/submission`,
              {
                signal: options.signal,
                headers: { ...headers(), "Idempotency-Key": pending.nonce },
                maxResponseBytes: 2_097_152,
                errorDetails: { ...PROFILE_TOOLS_CHANGED_HTTP, 503: ["profile_preparation_storage_busy"] },
              },
            ), options.signal);
            currentSubmission(pending);
            if (options.signal?.aborted) throw new DOMException("Stopped", "AbortError");
            try {
              const response = requireExactRecord(value, ["state", "submission"]);
              if (response.state === "pending" && response.submission === null) return null;
              if (response.state !== "accepted") throw unavailable();
              return acceptSubmission(pending, response.submission);
            } catch {
              throw new ApiClientError("The saved function-tool submission could not be confirmed.", "invalid_json");
            }
          } catch (error) {
            currentSubmission(pending);
            const refusal = submissionRefusal(error);
            if (!options.signal?.aborted && refusal) {
              pendingSubmissions.delete(owner);
              throw refusal;
            }
            throw error;
          } finally {
            pending.recovering = false;
          }
        },
        recoverQueuedTurn,
        async observeInitial(options) {
          const turn = turnFor(options);
          if (turn.initialQuery) throw unavailable();
          turn.initialQuery = true;
          try {
            const value = await client.get(
              initialPath(turn) + waitQuery(options),
              {
                signal: options.signal,
                headers: headers(),
                maxResponseBytes: 8_388_608,
              },
            );
            if (turnFor(options) !== turn) throw unavailable();
            const parent = parentFor(turn);
            const parsed = parseFunctionToolInitial(
              value,
              turn.selection,
              parent.metadata,
              parent.generation,
            );
            const observed = parsed.observation;
            if (
              observed.revision < turn.initialRevision ||
              (turn.jobId !== null && observed.jobId !== turn.jobId) ||
              (turn.runId !== null && observed.runId !== turn.runId)
            )
              throw unavailable();
            turn.initialRevision = observed.revision;
            turn.jobId = observed.jobId;
            turn.runId = observed.runId;
            turn.initial = parsed.material;
            turn.toolReady =
              observed.toolPresenterReady && !turn.toolApprovalsStopped;
            turn.terminal = [
              "finished",
              "unavailable",
              "outcome_unknown",
            ].includes(observed.state);
            if (turn.terminal) wipe(turn);
            if (
              observed.review &&
              turn.decisions.has(observed.review.reviewId)
            ) {
              turn.initial = null;
              // The same prepared read can finish after a decision is queued
              // or acknowledged. Suppress replay without inventing uncertainty.
              return {
                ...observed,
                state: turn.decisions.get(observed.review.reviewId) === "outcome_unknown"
                  ? "outcome_unknown" : observed.state,
                review: null,
              };
            }
            return { ...observed, toolPresenterReady: turn.toolReady };
          } catch (error) {
            turn.initial = null;
            throw error;
          } finally {
            turn.initialQuery = false;
          }
        },
        async decideInitial(options): Promise<FunctionToolDecisionState> {
          const turn = turnFor(options);
          const material = turn.initial;
          const decision = oneOf(options.decision, [
            "approve",
            "deny",
          ] as const);
          if (
            material === null ||
            material.unsigned.target_id !== options.reviewId ||
            Date.parse(material.unsigned.expires_at) <= Date.now()
          )
            throw unavailable();
          const reviewId = material.unsigned.target_id;
          reserveDecision(turn, reviewId);
          turn.initial = null;
          let dispatched = false;
          try {
            const proof = await authority.signInitial({
              ...material.unsigned,
              decision,
            });
            stillCurrent(turn);
            const commandHeaders = {
              ...headers(true),
              "Idempotency-Key": crypto.randomUUID(),
            };
            dispatched = true;
            const value = await client.post(
              `${initialPath(turn)}/${uuid(reviewId)}/${decision}`,
              {
                signal: options.signal,
                headers: commandHeaders,
                maxResponseBytes: 16_384,
                body: {
                  challenge_packet: material.packet,
                  presenter_proof: proof,
                  wait_ms: 30_000,
                },
              },
            );
            const response = requireExactRecord(value, [
              "state",
              "challenge_id",
              "job_id",
              "run_id",
            ]);
            stillCurrent(turn);
            const state = oneOf(response.state, INITIAL_DECISION_STATES);
            if (
              response.challenge_id !== reviewId ||
              (response.job_id === null) !== (response.run_id === null) ||
              (state === "initialized" && response.job_id === null) ||
              (turn.jobId !== null && response.job_id !== null && response.job_id !== turn.jobId) ||
              (turn.runId !== null && response.run_id !== null && response.run_id !== turn.runId)
            )
              throw unavailable();
            if (response.job_id !== null) {
              uuid(response.job_id);
              uuid(response.run_id);
            }
            turn.decisions.set(reviewId, state);
            return state;
          } catch (error) {
            const state = decisionFailure(error, dispatched);
            turn.decisions.set(reviewId, state);
            return state;
          }
        },
        async observeOperation(options) {
          const turn = turnFor(options);
          if (
            turn.terminal ||
            turn.toolApprovalsStopped ||
            !turn.toolReady ||
            turn.jobId === null ||
            turn.runId === null ||
            turn.operationQuery
          )
            throw unavailable();
          turn.operationQuery = true;
          try {
            await ensurePresenter(turn, options.signal);
            if (turn.descriptor === null) throw unavailable();
            const descriptor = turn.descriptor;
            const query =
              waitQuery(options) +
              `&tool_presenter_session_id=${descriptor.presenter_session_id}`;
            const value = await client.get(toolPath(turn) + query, {
              signal: options.signal,
              headers: { ...headers(), Accept: "application/json; profile=request-domain-approval" },
              maxResponseBytes: 524_288,
            });
            stillCurrent(turn);
            const parsed = await parseFunctionToolOperation(value, descriptor, turn.runId);
            stillCurrent(turn);
            if (
              turn.descriptor !== descriptor ||
              parsed.observation.revision < turn.operationRevision
            )
              throw unavailable();
            turn.operationRevision = parsed.observation.revision;
            turn.operation = parsed.material;
            // Only a newer reissued review can supersede a pending or rejected receipt.
            const click = turn.pendingClick;
            if (click && click.id === parsed.observation.review?.reviewId && turn.operationRevision > click.revision) {
              turn.decisions.delete(click.id);
              turn.pendingClick = undefined;
            }
            if (
              parsed.observation.review &&
              turn.decisions.has(parsed.observation.review.reviewId)
            ) {
              turn.operation = null;
              return {
                ...parsed.observation,
                state: turn.decisions.get(parsed.observation.review.reviewId) === "outcome_unknown"
                  ? "outcome_unknown" : "pending",
                review: null,
              };
            }
            return parsed.observation;
          } catch (error) {
            turn.operation = null;
            throw error;
          } finally {
            turn.operationQuery = false;
          }
        },
        async decideOperation(options): Promise<FunctionToolDecisionState> {
          const turn = turnFor(options);
          const { operation: material, key, descriptor } = turn;
          const decision = oneOf(options.decision, ["approve", "deny"] as const);
          const issued = Math.floor(Date.now() / 1000) * 1000;
          if (
            material === null ||
            key === null ||
            descriptor === null ||
            material.unsigned.approval_id !== options.reviewId ||
            (options.rememberScope !== undefined &&
              (decision !== "approve" || !material.rememberScopes.includes(options.rememberScope))) ||
            issued < Date.parse(material.unsigned.issued_at) ||
            issued >= Date.parse(material.unsigned.expires_at)
          )
            throw unavailable();
          reserveDecision(turn, options.reviewId);
          turn.operation = null;
          let dispatched = false;
          try {
            // A review can wait longer than a proof. Sign only on decision.
            const expires = Math.min(issued + 120_000, Date.parse(material.unsigned.expires_at));
            const unsigned = {
              ...material.unsigned, decision,
              issued_at: new Date(issued).toISOString().replace(".000Z", "Z"),
              expires_at: new Date(expires).toISOString().replace(".000Z", "Z"),
            };
            const proof = await signToolOperationProof(
              options.rememberScope === undefined ? unsigned : {
                ...unsigned,
                schema_id: "agent.run.web_shell_tool_operation_presenter_proof.v2",
                remember_scope: oneOf(options.rememberScope, ["request", "request_connection", "conversation", "profile"] as const),
              },
              key,
            );
            stillCurrent(turn);
            if (turn.key !== key || turn.descriptor !== descriptor) throw unavailable();
            if (expires <= Date.now()) {
              turn.decisions.delete(options.reviewId);
              return "rejected";
            }
            const commandHeaders = {
              ...headers(true),
              "Idempotency-Key": crypto.randomUUID(),
            };
            dispatched = true;
            const value = await client.post(
              `${toolPath(turn)}/${uuid(options.reviewId)}/${decision}`,
              {
                signal: options.signal,
                headers: commandHeaders,
                maxResponseBytes: 16_384,
                body: {
                  tool_presenter_session_id: descriptor.presenter_session_id,
                  run_id: material.runId,
                  worker_generation: material.workerGeneration,
                  approval_revision: material.approvalRevision,
                  presenter_proof: proof,
                  wait_ms: 30_000,
                },
              },
            );
            const response = requireExactRecord(value, [
              "state",
              "approval_id",
              "approval_revision",
            ]);
            if (
              response.approval_id !== options.reviewId ||
              sequence(response.approval_revision, 1) <
                material.approvalRevision
            )
              throw unavailable();
            const state = oneOf(response.state, DECISION_STATES);
            if ((state === "pending" || state === "rejected") &&
              material.approvalRevision > (turn.pendingClick?.revision ?? 0))
              turn.pendingClick = { id: options.reviewId, revision: material.approvalRevision };
            turn.decisions.set(options.reviewId, state);
            return state;
          } catch (error) {
            const state = decisionFailure(error, dispatched);
            turn.decisions.set(options.reviewId, state);
            return state;
          }
        },
        async retireToolPresenter(options) {
          const turn = turnFor(options);
          if (turn.toolApprovalsStopped) return "unavailable";
          const descriptor = turn.descriptor;
          const jobId = turn.jobId;
          // Synchronously fence late reads/signatures. This local fence is not
          // a claim that the remote retirement command succeeded.
          turn.toolApprovalsStopped = true;
          wipe(turn);
          if (descriptor === null || jobId === null || turn.terminal)
            return "unavailable";
          let dispatched = false;
          try {
            const commandHeaders = headers(true);
            dispatched = true;
            const value = await client.delete(
              `${toolPath(turn)}/presenter-session/${descriptor.presenter_session_id}`,
              {
                signal: options.signal,
                headers: commandHeaders,
                body: undefined,
                maxResponseBytes: 4096,
              },
            );
            const response = requireExactRecord(value, [
              "job_id",
              "presenter_session_id",
              "retired",
            ]);
            if (
              response.job_id !== jobId ||
              response.presenter_session_id !==
                descriptor.presenter_session_id ||
              typeof response.retired !== "boolean"
            )
              throw unavailable();
            return response.retired ? "retired" : "unavailable";
          } catch (error) {
            return decisionFailure(error, dispatched) === "outcome_unknown"
              ? "outcome_unknown"
              : "unavailable";
          }
        },
        forgetTurn(options) {
          const turn = turnFor(options);
          wipe(turn);
          turns.delete(options.turnId);
        },
        clear() {
          active = false;
          routing.clear();
          pendingSubmissions.delete(owner);
          for (const [id, turn] of turns) {
            if (turn.owner === owner) {
              wipe(turn);
              turns.delete(id);
            }
          }
        },
      };
      return Object.freeze({ functionTools: Object.freeze(operations), routing });
  }
  return {
    openWorkspaceConversation: workspace.open,
    workspaceDocumentLifetime: workspace.lifetime,
    requireStandaloneChat: workspace.requireStandaloneChat,
    bindView(attribution) { return bindView(attribution).functionTools; },
    bindRoutingView: bindView,
    clear() {
      workspace.close();
      retired = true;
      for (const turn of turns.values()) wipe(turn);
      turns.clear();
      pendingSubmissions.clear();
    },
  };
}

function decisionFailure(
  error: unknown,
  dispatched: boolean,
): FunctionToolDecisionState {
  if (!dispatched) return "unavailable";
  if (
    error instanceof ApiClientError &&
    error.status !== undefined &&
    DEFINITE_REQUEST_REJECTIONS.includes(error.status)
  )
    return "rejected";
  return "outcome_unknown";
}

function reserveDecision(turn: OwnedTurn, id: string): void {
  if (turn.terminal || turn.decisions.has(id) || turn.decisions.size >= 128)
    throw unavailable();
  turn.decisions.set(id, "pending");
}
function submission(
  options: Parameters<FunctionToolConversationOperations["submit"]>[0],
) {
  const sessionId = uuid(options.sessionId);
  const presetId = requireString(
    options.presetId,
    39,
    39,
    "Function-tool Profile",
  );
  const revision = requireString(
    options.presetRevision,
    36,
    36,
    "Function-tool Profile revision",
  );
  if (
    !/^preset_[0-9a-f]{32}$/.test(presetId) ||
    !/^rev_[0-9a-f]{32}$/.test(revision)
  )
    throw unavailable();
  const selection: FunctionToolRunSelection = {
    presetId,
    presetRevision: revision,
    computerAllowance: sequence(options.computerAllowance, 1),
    delegationLifetimeSeconds: sequence(
      options.delegationLifetimeSeconds,
      1,
    ),
  };
  if (
    !Array.isArray(options.goalTextBlocks) ||
    options.goalTextBlocks.length < 1 ||
    options.goalTextBlocks.length > 32
  )
    throw unavailable();
  const goal = options.goalTextBlocks.map((text) => {
    if (
      typeof text !== "string" ||
      text.length < 1 ||
      text.length > 16_384 ||
      text.includes("\0")
    )
      throw unavailable();
    return { type: "text", text };
  });
  const body = {
    preset_id: presetId,
    expected_revision: revision,
    goal,
    ...buildAgentSessionAttachmentRequest(options),
    computer_allowance: selection.computerAllowance,
    delegation_lifetime_seconds: selection.delegationLifetimeSeconds,
    ...readRequestSubmission(options, selection),
    ...constructionSubmission(options, selection),
  };
  if (canonicalJsonV1Bytes(body).byteLength > 2_000_000) throw unavailable();
  return { sessionId, selection: Object.freeze(selection), body };
}

function constructionSubmission(options: FunctionToolRunSelection, selection: FunctionToolRunSelection): Record<string, CanonicalJsonValue> {
  if (options.responseOperators === undefined) return {};
  const providers = options.responseOperators;
  if (!Array.isArray(providers) || providers.length > 32 || providers.some((value) =>
    typeof value !== "string" || !/^[A-Za-z0-9_.:-]{1,255}$/.test(value))) throw unavailable();
  const owned = [...providers];
  Object.assign(selection, { responseOperators: Object.freeze(owned) });
  return { response_construction: {
    schema_id: "agent.run.sequential.response_construction_selection.v1",
    schema_version: 1, operator_provider_ids: owned,
  } };
}

function readRequestSubmission(options: FunctionToolRunSelection, selection: FunctionToolRunSelection): Record<string, CanonicalJsonValue> {
  const values = options.readRequests;
  if (values === undefined || Array.isArray(values) && values.length === 0) return {};
  if (!Array.isArray(values) || values.length > 32) throw unavailable();
  const entries = values.map(value => {
    const entry = requireExactRecord(value, ["bindingId", "maximumCallCount", "arguments"]);
    if (!Array.isArray(entry.arguments) || entry.arguments.length < 1 || entry.arguments.length > 32) throw unavailable();
    return {
      bindingId: uuid(entry.bindingId),
      maximumCallCount: sequence(entry.maximumCallCount, 1, 32),
      arguments: entry.arguments.map(args => requireRecord(args, "Exact read arguments"))
    };
  });
  if (new Set(entries.map(entry => entry.bindingId)).size !== entries.length || entries.reduce((sum, entry) => sum + entry.arguments.length, 0) > 32 || entries.reduce((sum, entry) => sum + entry.maximumCallCount, 0) > 32) throw unavailable();
  const read_requests = entries.map(entry => ({
    binding_id: entry.bindingId,
    maximum_call_count: entry.maximumCallCount,
    arguments: entry.arguments
  }));
  const bytes = canonicalJsonV1Bytes(read_requests as CanonicalJsonValue);
  if (bytes.byteLength > 131_072) throw unavailable();
  // Retain an owned copy so view mutations cannot change the submitted selection.
  const owned = JSON.parse(new TextDecoder().decode(bytes));
  Object.assign(selection, {
    readRequests: owned.map((entry: {
      binding_id: string;
      maximum_call_count: number;
      arguments: Record<string, unknown>[];
    }) => ({
      bindingId: entry.binding_id,
      maximumCallCount: entry.maximum_call_count,
      arguments: entry.arguments
    }))
  });
  return {
    read_requests: owned
  };
}

function initialPath(turn: OwnedTurn) {
  return `/api/v1/agent-sessions/${turn.selection.sessionId}/function-tool-turns/${turn.selection.turnId}/initial-consent`;
}
function toolPath(turn: OwnedTurn) {
  return `/api/v1/agent-runs/${uuid(turn.jobId)}/function-tool-operation-approval`;
}
function waitQuery(options: {
  afterRevision?: number;
  waitMilliseconds?: number;
}) {
  const after = sequence(options.afterRevision ?? 0);
  const wait = sequence(options.waitMilliseconds ?? 20_000, 0, 30_000);
  return `?after_revision=${after}&wait_ms=${wait}`;
}
function unavailable(): Error {
  return new Error("Function-tool conversation control is unavailable.");
}
