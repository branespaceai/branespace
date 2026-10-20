import type { StaticMcpRecipientReview } from "../contracts/connections/remoteTools";
import type { WebShellPresenterSessionMetadata } from "../contracts/governance/authority/shellAuthority";
import { canonicalJsonV1Bytes, type CanonicalJsonValue } from "./canonicalJson";

const SCHEMA = "agent.tool.web_shell_static_mcp_recipient_proof.v1";

/** This fixed signer remains inside the trusted Shell session's private closure. */
export async function signStaticMcpRecipientProof(
  review: StaticMcpRecipientReview,
  parent: {
    metadata: WebShellPresenterSessionMetadata;
    generation: string;
    key: CryptoKey;
  },
): Promise<Record<string, unknown>> {
  const now = new Date();
  const issued = now.toISOString().replace(/\.\d{3}Z$/, "Z");
  const expiry = new Date(
    Math.min(
      Date.parse(review.expires_at),
      Date.parse(parent.metadata.expiresAt),
    ),
  );
  if (
    !Number.isFinite(expiry.getTime()) ||
    expiry.getTime() <= now.getTime() ||
    issued < review.issued_at ||
    issued < parent.metadata.issuedAt
  ) {
    throw new Error("MCP recipient review expired.");
  }
  const digest = hex(
    await crypto.subtle.digest(
      "SHA-256",
      canonicalJsonV1Bytes({
        protocol: "agent.tool.static_mcp_recipient_rendering.v1",
        value: review.rendering,
      }),
    ),
  );
  if (
    review.trusted_rendering_digest !== `sha256:${digest}` ||
    review.fingerprint !== digest.slice(0, 16)
  ) {
    throw new Error("MCP recipient rendering changed.");
  }
  const unsigned = {
    schema_id: SCHEMA,
    schema_version: 1,
    target_kind: "static_mcp_recipient",
    decision: "accept",
    presenter_session_id: parent.metadata.presenterSessionId,
    host_generation_id: parent.generation,
    authority_requirement_id: review.authority_requirement_id,
    canonical_request_digest: review.canonical_request_digest,
    trusted_rendering_digest: review.trusted_rendering_digest,
    fingerprint: review.fingerprint,
    actor_id: parent.metadata.actorId,
    authority_scope: parent.metadata.authorityScope,
    shell_origin: parent.metadata.shellOrigin,
    issued_at: issued,
    expires_at: expiry.toISOString().replace(/\.\d{3}Z$/, "Z"),
  };
  const domain = new TextEncoder().encode(`${SCHEMA}\0`);
  const canonical = canonicalJsonV1Bytes(unsigned as CanonicalJsonValue);
  const bytes = new Uint8Array(domain.length + canonical.length);
  bytes.set(domain);
  bytes.set(canonical, domain.length);
  return {
    ...unsigned,
    mac: `hmac-sha256:${hex(await crypto.subtle.sign("HMAC", parent.key, bytes))}`,
  };
}

function hex(value: ArrayBuffer): string {
  return Array.from(new Uint8Array(value), (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");
}
