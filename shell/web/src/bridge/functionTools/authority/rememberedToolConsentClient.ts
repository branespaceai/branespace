import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import { requireExactRecord, requireArray, requireBoundedText } from "../../agents/agenticProjectionValidation";
import { functionToolProfileId, functionToolOpaqueId, functionToolInteger } from "../profiles/functionToolResponses";
import type { RememberedToolConsent, RememberedToolConsentOperations } from "../../../contracts/functionTools/functionToolGrants";
const ROOT = "/api/v1/agent-tools/remembered-approvals";
export function createRememberedToolConsentOperations(client: TrustedRouteClient, currentPresenterId: () => string): RememberedToolConsentOperations {
  const headers = () => ({
    "Branespace-Presenter-Session-Id": functionToolOpaqueId(currentPresenterId())
  });
  return {
    async listRememberedToolConsents(options) {
      const profile = functionToolProfileId(options.presetId);
      const requestHeaders = headers();
      const page = requireExactRecord(await client.get(`${ROOT}?profile_id=${profile}${options.afterId ? `&after_id=${functionToolOpaqueId(options.afterId)}` : ""}`, {
        headers: requestHeaders,
        signal: options.signal,
        maxResponseBytes: 262_144
      }), ["profile_id", "approvals", "next_cursor"]);
      if (headers()["Branespace-Presenter-Session-Id"] !== requestHeaders["Branespace-Presenter-Session-Id"]) throw invalid();
      if (page.profile_id !== profile) throw invalid();
      const approvals = requireArray(page.approvals, "Remembered approvals").map(value => parse(value, profile));
      if (approvals.length > 50 || new Set(approvals.map(item => item.consentId)).size !== approvals.length) throw invalid();
      return {
        approvals,
        nextCursor: page.next_cursor === null ? null : functionToolOpaqueId(page.next_cursor)
      };
    },
    async revokeRememberedToolConsent(options) {
      const profile = functionToolProfileId(options.presetId),
        id = functionToolOpaqueId(options.consentId);
      const requestHeaders = headers();
      const result = parse(await client.post(`${ROOT}/${id}/revoke`, {
        headers: requestHeaders,
        signal: options.signal,
        maxResponseBytes: 16_384,
        body: {
          profile_id: profile,
          expected_revision: functionToolInteger(options.expectedRevision, 1, 2)
        }
      }), profile);
      if (headers()["Branespace-Presenter-Session-Id"] !== requestHeaders["Branespace-Presenter-Session-Id"]) throw invalid();
      if (result.consentId !== id || result.state !== "revoked") throw invalid();
      return result;
    }
  };
}
function parse(value: unknown, profile: string): RememberedToolConsent {
  const row = requireExactRecord(value, ["consent_id", "profile_id", "conversation_id", "revision", "state", "scope", "tool_name", "source_id", "provider_plugin_id", "connection_binding_digest", "issued_at"]);
  if (row.profile_id !== profile || !["active", "revoked"].includes(row.state as string) || !["conversation", "profile"].includes(row.scope as string) || row.conversation_id === null !== (row.scope === "profile") || row.revision !== (row.state === "active" ? 1 : 2)) throw invalid();
  return {
    consentId: functionToolOpaqueId(row.consent_id),
    profileId: profile,
    conversationId: row.conversation_id === null ? null : functionToolOpaqueId(row.conversation_id),
    revision: functionToolInteger(row.revision, 1, 2),
    state: row.state as "active" | "revoked",
    scope: row.scope as "conversation" | "profile",
    toolName: requireBoundedText(row.tool_name, 1024, "Tool name"),
    sourceId: requireBoundedText(row.source_id, 1024, "Source")
  };
}
function invalid() {
  return new Error("Remembered approvals could not be confirmed.");
}
