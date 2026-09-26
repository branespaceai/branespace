import type { ComputerArtifactObservation } from "../../../contracts/functionTools/functionToolRuns";
import { canonicalJsonV1Bytes, type CanonicalJsonValue } from "../../../presenter/canonicalJson";
import { COMPUTER_ARTIFACT_PROOF_SCHEMA, type UnsignedComputerArtifactProof } from "../../../presenter/computerArtifactProof";
import type { ToolPresenterDescriptor } from "../../../presenter/functionToolProof";
import { requireExactRecord } from "../../agents/agenticProjectionValidation";
import { oneOf, sequence, timestamp, uuid } from "./functionToolRunProjections";

export interface ComputerArtifactConsentMaterial {
  readonly approvalRevision: number;
  readonly runId: string;
  readonly workerGeneration: string;
  readonly unsigned: Omit<UnsignedComputerArtifactProof, "decision">;
}

export async function parseComputerArtifactObservation(
  value: unknown,
  descriptor: ToolPresenterDescriptor,
  runId: string,
): Promise<{ observation: ComputerArtifactObservation; material: ComputerArtifactConsentMaterial | null }> {
  const bytes = canonicalJsonV1Bytes(value as CanonicalJsonValue);
  if (bytes.length > 524_288) throw invalid();
  const root = requireExactRecord(JSON.parse(new TextDecoder().decode(bytes)), [
    "schema_id", "schema_version", "job_id", "presenter_session_id", "run_id", "worker_generation",
    "approval_revision", "state", "approval_id", "review",
  ]);
  const state = oneOf(root.state, ["idle", "pending", "approved", "denied", "expired", "invalidated", "outcome_unknown", "unavailable", "closed"] as const);
  const revision = sequence(root.approval_revision);
  if (root.schema_id !== "agent.run.computer_artifact_approval_inspection.v1" || root.schema_version !== 1 ||
    root.job_id !== descriptor.job_id || root.presenter_session_id !== descriptor.presenter_session_id ||
    root.run_id !== runId || (state === "pending") !== (root.review !== null)) throw invalid();
  const workerGeneration = uuid(root.worker_generation);
  if (root.approval_id !== null) uuid(root.approval_id);
  if (root.review === null) return { observation: { state, revision, review: null }, material: null };
  const review = requireExactRecord(root.review, ["approval", "rendering"]);
  const approval = requireExactRecord(review.approval, [
    "schema_id", "schema_version", "approval_id", "challenge_id", "stage", "state", "revision",
    "job_id", "run_id", "worker_generation", "host_generation_id", "operation_id", "source_binding_digest",
    "canonical_request_digest", "trusted_rendering_digest", "presenter_session_id", "presenter_decision_proof_digest",
    "issued_at", "deadline", "nonce",
  ]);
  const stage = oneOf(approval.stage, ["read", "disclose"] as const);
  const approvalId = uuid(approval.approval_id);
  if (typeof review.rendering !== "string" || review.rendering.length === 0 || review.rendering.includes("\0")) throw invalid();
  const rendering = review.rendering;
  const renderingBytes = new TextEncoder().encode(rendering);
  if (renderingBytes.length > 24_576) throw invalid();
  const hash = await crypto.subtle.digest("SHA-256", renderingBytes);
  const renderingDigest = "sha256:" + Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, "0")).join("");
  if (approval.schema_id !== "agent.run.computer_artifact_approval.v1" || approval.schema_version !== 1 ||
    approval.state !== "prepared" || approval.revision !== 1 || revision < 1 || approvalId !== root.approval_id ||
    approval.job_id !== descriptor.job_id || approval.run_id !== runId || approval.worker_generation !== workerGeneration ||
    approval.host_generation_id !== descriptor.host_generation_id || approval.presenter_session_id !== descriptor.presenter_session_id ||
    approval.presenter_decision_proof_digest !== null || approval.trusted_rendering_digest !== renderingDigest) throw invalid();
  uuid(approval.operation_id);
  digest(approval.source_binding_digest);
  const preparedAt = timestamp(approval.issued_at);
  const deadline = timestamp(approval.deadline);
  const issuedAt = new Date(Math.floor(Date.now() / 1000) * 1000).toISOString().replace(".000Z", "Z");
  const expiresAt = deadline < descriptor.expires_at ? deadline : descriptor.expires_at;
  if (preparedAt > issuedAt || issuedAt < descriptor.issued_at || expiresAt <= issuedAt ||
    Date.parse(deadline) - Date.parse(preparedAt) <= 0 || Date.parse(deadline) - Date.parse(preparedAt) > 300_000) throw invalid();
  const fingerprint = renderingDigest.slice(7, 23);
  return {
    observation: { state, revision, review: Object.freeze({ reviewId: approvalId, stage, fingerprint, rendering, expiresAt }) },
    material: {
      approvalRevision: revision, runId, workerGeneration,
      unsigned: {
        schema_id: COMPUTER_ARTIFACT_PROOF_SCHEMA, schema_version: 1, target_kind: "computer_artifact", stage,
        presenter_session_id: descriptor.presenter_session_id, approval_id: approvalId, challenge_id: uuid(approval.challenge_id),
        canonical_request_digest: digest(approval.canonical_request_digest), trusted_rendering_digest: renderingDigest, fingerprint,
        actor_id: descriptor.actor_id, authority_scope: descriptor.authority_scope, shell_origin: descriptor.shell_origin,
        presenter_nonce: uuid(approval.nonce), issued_at: issuedAt, expires_at: expiresAt,
      },
    },
  };
}

function digest(value: unknown): string {
  if (typeof value !== "string" || !/^sha256:[0-9a-f]{64}$/.test(value)) throw invalid();
  return value;
}
function invalid(): Error { return new Error("File approval could not be verified."); }
