import type { FunctionToolConversationOperations, FunctionToolDecisionState } from "../../../contracts/functionTools/functionToolRuns";
import { signComputerArtifactProof } from "../../../presenter/computerArtifactProof";
import type { ToolPresenterDescriptor } from "../../../presenter/functionToolProof";
import { requireExactRecord } from "../../agents/agenticProjectionValidation";
import { ApiClientError } from "../../transport/apiClient";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import { parseComputerArtifactObservation, type ComputerArtifactConsentMaterial } from "./computerArtifactApprovalProjections";
import { oneOf, sequence, uuid } from "./functionToolRunProjections";

export interface ComputerArtifactApprovalState {
  revision: number;
  query: boolean;
  material: ComputerArtifactConsentMaterial | null;
  decisions: Map<string, FunctionToolDecisionState>;
}
export function createComputerArtifactApprovalState(): ComputerArtifactApprovalState {
  return { revision: 0, query: false, material: null, decisions: new Map() };
}
interface Turn {
  jobId: string | null;
  runId: string | null;
  artifact: ComputerArtifactApprovalState;
  descriptor: ToolPresenterDescriptor | null;
  key: CryptoKey | null;
}
interface Coordinates { sessionId: string; turnId: string; signal?: AbortSignal }
interface Owner<T extends Turn> {
  turnFor(options: Coordinates): T;
  requireCurrent(turn: T): void;
  ensurePresenter(turn: T, signal?: AbortSignal): Promise<void>;
  headers(mutation?: boolean): Record<string, string>;
}

/** Owned private custody; views receive only immutable human review text. */
export function createComputerArtifactApprovalOperations<T extends Turn>(
  client: TrustedRouteClient,
  owner: Owner<T>,
): Required<Pick<FunctionToolConversationOperations, "observeComputerArtifact" | "decideComputerArtifact">> {
  return {
    async observeComputerArtifact(options) {
      const turn = owner.turnFor(options);
      owner.requireCurrent(turn);
      const state = turn.artifact;
      if (state.query) throw unavailable();
      state.query = true;
      try {
        await owner.ensurePresenter(turn, options.signal);
        owner.requireCurrent(turn);
        const descriptor = turn.descriptor;
        if (!descriptor || !turn.runId) throw unavailable();
        const query = `?after_revision=${sequence(options.afterRevision ?? 0)}&wait_ms=${sequence(options.waitMilliseconds ?? 20_000, 0, 30_000)}&tool_presenter_session_id=${descriptor.presenter_session_id}`;
        const value = await client.get(path(turn) + query, {
          signal: options.signal, headers: owner.headers(), maxResponseBytes: 524_288,
        });
        owner.requireCurrent(turn);
        if (options.signal?.aborted) throw unavailable();
        const parsed = await parseComputerArtifactObservation(value, descriptor, turn.runId);
        owner.requireCurrent(turn);
        if (options.signal?.aborted || turn.descriptor !== descriptor || parsed.observation.revision < state.revision) throw unavailable();
        const previous = state.material?.unsigned, next = parsed.material?.unsigned;
        if (previous && next && previous.approval_id === next.approval_id &&
          ["stage", "challenge_id", "canonical_request_digest", "trusted_rendering_digest", "fingerprint", "expires_at", "presenter_nonce"]
            .some(field => previous[field as keyof typeof previous] !== next[field as keyof typeof next])) throw unavailable();
        state.revision = parsed.observation.revision;
        state.material = parsed.material;
        if (parsed.observation.review && state.decisions.has(parsed.observation.review.reviewId)) {
          state.material = null;
          return { ...parsed.observation, state: state.decisions.get(parsed.observation.review.reviewId) === "outcome_unknown"
            ? "outcome_unknown" as const : parsed.observation.state, review: null };
        }
        return parsed.observation;
      } catch (error) {
        state.material = null;
        throw error;
      } finally { state.query = false; }
    },
    async decideComputerArtifact(options) {
      const turn = owner.turnFor(options);
      owner.requireCurrent(turn);
      const state = turn.artifact, material = state.material, descriptor = turn.descriptor, key = turn.key;
      const decision = oneOf(options.decision, ["approve", "deny"] as const);
      if (!material || !descriptor || !key || material.unsigned.approval_id !== options.reviewId ||
        Date.parse(material.unsigned.expires_at) <= Date.now() || state.decisions.has(options.reviewId) || state.decisions.size >= 128) throw unavailable();
      state.decisions.set(options.reviewId, "pending");
      state.material = null;
      let dispatched = false;
      try {
        const proof = await signComputerArtifactProof({ ...material.unsigned, decision }, key);
        owner.requireCurrent(turn);
        if (turn.key !== key || turn.descriptor !== descriptor || options.signal?.aborted) throw unavailable();
        const headers = { ...owner.headers(true), "Idempotency-Key": crypto.randomUUID() };
        dispatched = true;
        const value = await client.post(`${path(turn).replace(/approval$/, "approvals")}/${uuid(options.reviewId)}/decisions`, {
          signal: options.signal, headers, maxResponseBytes: 16_384,
          body: { tool_presenter_session_id: descriptor.presenter_session_id, run_id: material.runId, worker_generation: material.workerGeneration,
            approval_revision: material.approvalRevision, presenter_proof: proof, wait_ms: 0 },
        });
        const result = requireExactRecord(value, ["schema_id", "schema_version", "job_id", "approval_id", "state", "approval_revision"]);
        owner.requireCurrent(turn);
        if (result.schema_id !== "agent.run.computer_artifact_approval_decision.v1" || result.schema_version !== 1 ||
          result.job_id !== turn.jobId || result.approval_id !== options.reviewId || sequence(result.approval_revision, 1) < material.approvalRevision) throw unavailable();
        const outcome = oneOf(result.state, ["pending", "approved", "denied", "expired", "invalidated", "rejected", "unavailable", "outcome_unknown"] as const);
        state.decisions.set(options.reviewId, outcome);
        return outcome;
      } catch (error) {
        const definite = error instanceof ApiClientError && error.status !== undefined && [400, 401, 403, 404, 409, 410, 422].includes(error.status);
        const outcome = !dispatched || definite ? "unavailable" : "outcome_unknown";
        state.decisions.set(options.reviewId, outcome);
        return outcome;
      }
    },
  };
}

function path(turn: Turn): string { return `/api/v1/agent-runs/${uuid(turn.jobId)}/computer-artifact-approval`; }
function unavailable(): Error { return new Error("File approval is unavailable."); }
