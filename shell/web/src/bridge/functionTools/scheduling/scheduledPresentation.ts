/** Host-private per-occurrence credentials. Views receive neither keys nor an invoker. */
import type { WebShellPresenterSessionMetadata } from "../../../contracts/governance/authority/shellAuthority";
import { deriveToolPresenterKey, parseToolPresenterDescriptor, type ToolPresenterDescriptor } from "../../../presenter/functionToolProof";
import { signWebShellPresenterProof, type UnsignedWebShellPresenterProof } from "../../../presenter/presenterProof";
import { parseWebShellPresenterSession } from "../../governance/authority/shellAuthorityClient";
import { parseAgentSessionTurnSubmission } from "../../agents/agentSessionProjections";
import { requireExactRecord, requireRecord } from "../../agents/agenticProjectionValidation";
import { capturedFunctionToolLimits } from "../execution/queuedFunctionToolTurn";
import { ApiClientError } from "../../transport/apiClient";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import { uuid } from "../../routing/routingValidation";

type Parent = { metadata: WebShellPresenterSessionMetadata; generation: string };
export type ScheduledPresentationVault = ReturnType<typeof createScheduledPresentationVault>;
export function createScheduledPresentationVault(client: TrustedRouteClient, current: () => Parent) {
  const entries = new Map<string, { metadata: WebShellPresenterSessionMetadata; key: CryptoKey; parent: string; generation: string;
    submitted: ReturnType<typeof parseAgentSessionTurnSubmission>; selection: ReturnType<typeof capturedFunctionToolLimits> & { presetId: string; presetRevision: string } }>();
  function exact(turnId: string) {
    const entry = entries.get(turnId), parent = current();
    if (entry && (entry.parent !== parent.metadata.presenterSessionId || entry.generation !== parent.generation || Date.parse(entry.metadata.expiresAt) <= Date.now())) {
      entries.delete(turnId); return undefined;
    }
    return entry;
  }
  function byPresenter(id: string) {
    for (const [turnId] of entries) { const entry = exact(turnId); if (entry?.metadata.presenterSessionId === id) return entry; }
    throw new Error("Scheduled presentation is unavailable.");
  }
  return {
    metadata(turnId: string) { return exact(turnId)?.metadata; },
    hasPresenter(id: string) { return [...entries.keys()].some(turnId => exact(turnId)?.metadata.presenterSessionId === id); },
    async claim(sessionId: string, turnId: string, signal?: AbortSignal) {
      const previous = exact(uuid(turnId));
      if (previous) {
        if (previous.submitted.turn.sessionId !== sessionId) throw new Error("Scheduled conversation mismatch.");
        return previous;
      }
      const parent = current();
      let raw: unknown;
      try {
        raw = await client.get(`/api/v1/scheduled-tasks/presentation/${uuid(sessionId)}/${turnId}`, {
          signal, maxResponseBytes: 131072, headers: { "Branespace-Presenter-Session-Id": parent.metadata.presenterSessionId },
        });
      } catch (error) {
        if (error instanceof ApiClientError && [404, 409].includes(error.status ?? 0)) return null;
        throw error;
      }
      signal?.throwIfAborted();
      if (current().generation !== parent.generation || current().metadata.presenterSessionId !== parent.metadata.presenterSessionId)
        throw new Error("Scheduled presentation authority changed.");
      if (requireRecord(raw, "Scheduled presentation").state === "pending") {
        const value = requireExactRecord(raw, ["state", "occurrence_id", "session_id", "turn_id"]);
        uuid(value.occurrence_id);
        if (value.session_id !== sessionId || value.turn_id !== turnId)
          throw new Error("Scheduled presentation handoff mismatch.");
        return "pending" as const;
      }
      const value = requireExactRecord(raw, ["occurrence_id", "presenter", "submission", "limits"]);
      uuid(value.occurrence_id);
      const presenter = parseWebShellPresenterSession(value.presenter, parent.metadata.shellOrigin);
      if (Date.parse(presenter.expiresAt) <= Date.now() || Date.parse(presenter.issuedAt) > Date.now())
        throw new Error("Scheduled presentation expired.");
      if (presenter.authorityScope !== parent.metadata.authorityScope || presenter.actorId !== parent.metadata.actorId)
        throw new Error("Scheduled presentation scope mismatch.");
      const submitted = parseAgentSessionTurnSubmission(value.submission, sessionId);
      if (submitted.turn.turnId !== turnId) throw new Error("Scheduled presentation turn mismatch.");
      const bytes = Uint8Array.from(atob(presenter.presenterSessionKey.replace(/-/g, "+").replace(/_/g, "/") + "="), c => c.charCodeAt(0));
      let key: CryptoKey;
      try { key = await crypto.subtle.importKey("raw", bytes, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]); }
      finally { bytes.fill(0); presenter.presenterSessionKey = ""; }
      const metadata: WebShellPresenterSessionMetadata = {
        presenterSessionId: presenter.presenterSessionId, shellOrigin: presenter.shellOrigin,
        actorId: presenter.actorId, authorityScope: presenter.authorityScope, issuedAt: presenter.issuedAt, expiresAt: presenter.expiresAt,
      };
      const entry = { metadata, key, parent: parent.metadata.presenterSessionId, generation: parent.generation, submitted,
        selection: { ...capturedFunctionToolLimits(requireRecord(value.limits, "Scheduled run limits")),
          presetId: submitted.turn.selection.presetId, presetRevision: submitted.turn.selection.presetRevision },
      };
      for (const [id] of entries) exact(id);
      if (!entries.has(turnId) && entries.size >= 16) throw new Error("Too many active scheduled presentations.");
      signal?.throwIfAborted();
      if (current().generation !== parent.generation || current().metadata.presenterSessionId !== parent.metadata.presenterSessionId)
        throw new Error("Scheduled presentation authority changed.");
      entries.set(turnId, entry);
      return entry;
    },
    async sign(unsigned: UnsignedWebShellPresenterProof) {
      const entry = byPresenter(unsigned.presenter_session_id);
      if (unsigned.actor_id !== entry.metadata.actorId || unsigned.authority_scope !== entry.metadata.authorityScope || unsigned.shell_origin !== entry.metadata.shellOrigin)
        throw new Error("Scheduled approval scope mismatch.");
      const proof = await signWebShellPresenterProof(unsigned, entry.key);
      if (byPresenter(unsigned.presenter_session_id) !== entry) throw new Error("Scheduled presentation changed.");
      return proof;
    },
    async derive(descriptor: ToolPresenterDescriptor) {
      const entry = byPresenter(descriptor.parent_presenter_session_id);
      const exactDescriptor = parseToolPresenterDescriptor(descriptor, entry.metadata, entry.generation, descriptor.job_id);
      return deriveToolPresenterKey(exactDescriptor, entry.key);
    },
    release(turnId: string) { entries.delete(turnId); },
    clear() { entries.clear(); },
  };
}
