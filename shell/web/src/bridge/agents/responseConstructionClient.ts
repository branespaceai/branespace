import type { ResponseConstructionOperations } from "../../contracts/agents/responseConstruction";
import type { WebShellPresenterSessionMetadata } from "../../contracts/governance/authority/shellAuthority";
import type { UnsignedWebShellPresenterProof } from "../../presenter/presenterProof";
import { presenterTimestampForComparison } from "../../presenter/presenterTimestamp";
import type { AgenticPresenterAuthority } from "./agenticClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { requireExactRecord, requireIdentity, requireRecord, requireString } from "./agenticProjectionValidation";

type Coordinates = { sessionId: string; turnId: string };
type Material = { readonly unsigned: Omit<UnsignedWebShellPresenterProof, "decision">; readonly rendering: string; readonly providers: readonly string[] };
/** Owns exact review material for one view. No signing material escapes to modules. */
export function createResponseConstructionOperations(
  client: TrustedRouteClient, authority: AgenticPresenterAuthority, isCurrent: () => boolean,
): ResponseConstructionOperations {
  const retained = new Map<string, Material>();
  const consumed = new Map<string, string>();
  const deciding = new Set<string>();
  let disposed = false;
  const current = () => {
    if (disposed || !isCurrent()) throw unavailable();
    return authority.currentMetadata();
  };
  const sameAuthority = (expected: WebShellPresenterSessionMetadata) => {
    if (JSON.stringify(current()) !== JSON.stringify(expected)) throw unavailable();
  };
  return {
    async observe(options) {
      const parent = current(), url = path(options);
      const value = await client.get(url, { signal: options.signal, maxResponseBytes: 262_144,
        headers: { "Branespace-Presenter-Session-Id": parent.presenterSessionId } });
      sameAuthority(parent);
      retained.delete(url);
      const parsed = parseObservation(value, options, parent);
      if (parsed.state === "finished") consumed.delete(url);
      if (parsed.material && !deciding.has(url) && consumed.get(url) !== parsed.material.unsigned.target_id) retained.set(url, parsed.material);
      // A still-prepared observation after an uncertain POST is not permission to replay it.
      if (parsed.material && consumed.get(url) === parsed.material.unsigned.target_id) throw unavailable();
      return { state: parsed.state, review: parsed.material === null ? null : {
        reviewId: parsed.material.unsigned.target_id, rendering: parsed.material.rendering, providers: [...parsed.material.providers],
        fingerprint: parsed.material.unsigned.fingerprint, expiresAt: parsed.material.unsigned.expires_at,
      } };
    },
    async decide(options) {
      const parent = current(), url = path(options), material = retained.get(url);
      if (!material || deciding.has(url) || options.signal?.aborted || options.reviewId !== material.unsigned.target_id ||
        !["approve", "deny"].includes(options.decision) || consumed.get(url) === options.reviewId ||
        Date.parse(material.unsigned.expires_at) <= Date.now() || material.unsigned.presenter_session_id !== parent.presenterSessionId) throw unavailable();
      retained.delete(url); deciding.add(url);
      try {
        const proof = await authority.sign({ ...material.unsigned, decision: options.decision,
          issued_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z") });
        sameAuthority(parent);
        if (options.signal?.aborted) throw unavailable();
        consumed.set(url, options.reviewId);
        const value = await client.post(`${url}/decisions`, { signal: options.signal, maxResponseBytes: 262_144,
          headers: { "Branespace-Presenter-Session-Id": parent.presenterSessionId, Origin: parent.shellOrigin },
          body: { presenter_proof: proof } });
        sameAuthority(parent);
        if (parseObservation(value, options, parent).state !== "finished") throw unavailable();
      } finally { deciding.delete(url); }
    },
    clear() { disposed = true; retained.clear(); consumed.clear(); deciding.clear(); },
  };
}

function parseObservation(value: unknown, owner: Coordinates, parent: WebShellPresenterSessionMetadata) {
  const root = requireExactRecord(value, ["schema_id", "schema_version", "state", "session_id", "turn_id", "review"]);
  if (root.schema_id !== "conversation.turn.response_construction_review.v1" || root.schema_version !== 1 ||
    root.session_id !== owner.sessionId || root.turn_id !== owner.turnId ||
    !["waiting", "prepared", "finished"].includes(root.state as string) ||
    (root.state === "prepared") !== (root.review !== null)) throw unavailable();
  const state = root.state as "waiting" | "prepared" | "finished";
  if (root.review === null) return { state, material: null };
  const plan = requireExactRecord(root.review, ["schema_id", "schema_version", "turn_id", "conversation_id", "challenge_id",
    "presenter_session_id", "presenter_nonce", "issued_at", "expires_at", "actor_id", "authority_scope", "shell_origin",
    "run_plan_commitment", "construction_display", "plan_commitment", "fingerprint"]);
  if (plan.schema_id !== "conversation.turn.response_construction_plan.v1" || plan.schema_version !== 1 ||
    plan.turn_id !== owner.turnId || plan.conversation_id !== owner.sessionId ||
    plan.presenter_session_id !== parent.presenterSessionId || plan.actor_id !== parent.actorId ||
    plan.authority_scope !== parent.authorityScope || plan.shell_origin !== parent.shellOrigin) throw unavailable();
  const target = requireIdentity(plan.challenge_id, "Response-filter review identity");
  const commitment = matching(plan.plan_commitment, /^hmac-sha256:[0-9a-f]{64}$/);
  matching(plan.run_plan_commitment, /^hmac-sha256:[0-9a-f]{64}$/);
  const fingerprint = matching(plan.fingerprint, /^[0-9a-f]{16}$/);
  if (fingerprint !== commitment.slice(12, 28)) throw unavailable();
  const issuedAt = requireString(plan.issued_at, 20, 32, "Response-filter issue time");
  const expiresAt = requireString(plan.expires_at, 20, 32, "Response-filter expiry time");
  const issued = presenterTimestampForComparison(issuedAt), expires = presenterTimestampForComparison(expiresAt);
  if (issued >= expires || issued < presenterTimestampForComparison(parent.issuedAt) ||
    expires > presenterTimestampForComparison(parent.expiresAt) || Date.parse(expiresAt) <= Date.now()) throw unavailable();
  const providers = validateDisplay(plan.construction_display);
  const unsigned: Material["unsigned"] = { schema_id: "agent.run.web_shell_presenter_proof.v1", schema_version: 1,
    presenter_session_id: parent.presenterSessionId, target_kind: "run_plan", target_id: target,
    target_commitment: commitment, fingerprint, actor_id: parent.actorId, authority_scope: parent.authorityScope,
    shell_origin: parent.shellOrigin, presenter_nonce: matching(plan.presenter_nonce, /^[A-Za-z0-9_-]{43}$/),
    issued_at: issuedAt, expires_at: expiresAt };
  return { state, material: { unsigned, rendering: JSON.stringify(plan.construction_display, null, 2), providers } };
}
function validateDisplay(value: unknown): readonly string[] {
  const display = requireExactRecord(value, ["schema_id", "schema_version", "selection", "stages", "source_adapter_id",
    "construction_port_id", "gate_id", "sink_adapter_id", "disclosure_schema_id", "host_role_revision"]);
  const expected = { schema_id: "agent.run.conversation.response_construction.v1", source_adapter_id: "agent.run.conversation.response_source.v1",
    construction_port_id: "agent.run.conversation.response.before_conversation.v1", gate_id: "agent.run.conversation.conversation_response_gate.v1",
    sink_adapter_id: "agent.run.conversation.conversation_response_sink.v1", disclosure_schema_id: "agent.run.conversation.conversation_disclosure.v1" };
  if (display.schema_version !== 1 || Object.entries(expected).some(([key, item]) => display[key] !== item)) throw unavailable();
  if (display.host_role_revision !== "sha256:0fca7e1daf781ff5aa85da78033d3fba74172636b05dc5d6b2a1459fc72d3f87") throw unavailable();
  const selection = requireExactRecord(display.selection, ["schema_id", "schema_version", "operator_provider_ids"]);
  const providers = selection.operator_provider_ids;
  if (selection.schema_id !== "agent.run.sequential.response_construction_selection.v1" || selection.schema_version !== 1 ||
    !Array.isArray(providers) || providers.length > 32 || providers.some((provider) => typeof provider !== "string" || !/^[A-Za-z0-9_.:-]{1,255}$/.test(provider)) ||
    !Array.isArray(display.stages) || display.stages.length !== providers.length ||
    display.stages.some((value, index) => { const stage = requireRecord(value, "Response-filter stage");
      return stage.provider_id !== providers[index] || stage.ordinal !== index + 1; })) throw unavailable();
  return [...providers];
}
function path(owner: Coordinates): string {
  return `/api/v1/agent-sessions/${encodeURIComponent(requireIdentity(owner.sessionId, "Conversation identity"))}` +
    `/turns/${encodeURIComponent(requireIdentity(owner.turnId, "Turn identity"))}/response-construction`;
}
function matching(value: unknown, pattern: RegExp): string {
  if (typeof value !== "string" || !pattern.test(value)) throw unavailable();
  return value;
}
function unavailable(): Error { return new Error("Response-filter review is unavailable. Refresh the conversation to inspect its outcome."); }
