import type { OAuthReview } from "../contracts/oauthConnections";
import type { WebShellPresenterSessionMetadata } from "../contracts/shellAuthority";
import { canonicalJsonV1Bytes } from "./canonicalJson";

const SCHEMA = "connection.authorization.oauth.web_shell_presenter_proof.v1";

/** Fixed OAuth signer retained only by the trusted host session. */
export async function signOAuthPresenterProof(
  review: OAuthReview,
  decision: "approve" | "deny",
  parent: { metadata: WebShellPresenterSessionMetadata; generation: string; key: CryptoKey },
): Promise<Record<string, unknown>> {
  const now = Date.now();
  const expires = Math.min(review.expires_at_epoch_ms, Date.parse(parent.metadata.expiresAt));
  if (!["approve", "deny"].includes(decision) || !Number.isSafeInteger(expires) ||
      now < Math.max(review.issued_at_epoch_ms, Date.parse(parent.metadata.issuedAt)) || now >= expires ||
      review.presenter_session_id !== parent.metadata.presenterSessionId) {
    throw new Error("OAuth review presenter expired.");
  }
  const rendering = hex(await crypto.subtle.digest("SHA-256", canonicalJsonV1Bytes({
    protocol: review.rendering_schema_id, value: { display_text: review.display_text },
  })));
  if (review.trusted_rendering_digest !== `sha256:${rendering}` || review.fingerprint !== rendering.slice(0, 16)) {
    throw new Error("OAuth review rendering changed.");
  }
  const { display_text: _display, rendering_schema_id: _schema, ...target } = review;
  const unsigned = {
    ...target, schema_id: SCHEMA, schema_version: 1, decision,
    issued_at_epoch_ms: now, expires_at_epoch_ms: expires,
    host_generation_id: parent.generation, actor_id: parent.metadata.actorId,
    authority_scope: parent.metadata.authorityScope, shell_origin: parent.metadata.shellOrigin,
  };
  const domain = new TextEncoder().encode(`${SCHEMA}\0`);
  const canonical = canonicalJsonV1Bytes(unsigned);
  const preimage = new Uint8Array(domain.length + canonical.length);
  preimage.set(domain); preimage.set(canonical, domain.length);
  return { ...unsigned, mac: `hmac-sha256:${hex(await crypto.subtle.sign("HMAC", parent.key, preimage))}` };
}

function hex(value: ArrayBuffer): string {
  return Array.from(new Uint8Array(value), (b) => b.toString(16).padStart(2, "0")).join("");
}
