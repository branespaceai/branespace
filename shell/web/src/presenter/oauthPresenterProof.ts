import type { OAuthClientSetupView, OAuthReview } from "../contracts/connections/oauthConnections";
import type { WebShellPresenterSessionMetadata } from "../contracts/governance/authority/shellAuthority";
import { canonicalJsonV1Bytes } from "./canonicalJson";

const SCHEMA = "connection.authorization.oauth.web_shell_presenter_proof.v1";

/** Fixed OAuth signer retained only by the trusted host session. */
export async function signOAuthPresenterProof(
  review: OAuthReview | OAuthClientSetupView,
  decision: "approve" | "deny",
  parent: { metadata: WebShellPresenterSessionMetadata; generation: string; key: CryptoKey },
): Promise<Record<string, unknown>> {
  if ("state" in review) return signClientSetup(review, decision, parent);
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

async function signClientSetup(review: OAuthClientSetupView, decision: "approve" | "deny",
  parent: { metadata: WebShellPresenterSessionMetadata; generation: string; key: CryptoKey }) {
  const now = Date.now(), expires = Math.min(review.expires_at_epoch_ms, Date.parse(parent.metadata.expiresAt));
  if (!["approve", "deny"].includes(decision) || !Number.isSafeInteger(expires) || !["metadata_review", "registration_review"].includes(review.state) ||
      review.presenter_session_id !== parent.metadata.presenterSessionId || review.host_generation_id !== parent.generation ||
      now < Math.max(review.issued_at_epoch_ms, Date.parse(parent.metadata.issuedAt)) || now >= expires) throw new Error("OAuth review expired.");
  const rendering = hex(await crypto.subtle.digest("SHA-256", canonicalJsonV1Bytes({
    protocol: "connection.authorization.oauth.client_setup.v1.review", value: { display_text: review.display_text },
  })));
  if (review.rendering_digest !== `sha256:${rendering}`) throw new Error("OAuth review rendering changed.");
  const unsigned = { schema_id: "connection.authorization.oauth.client_setup.presenter_proof.v1",
    operation_id: review.operation_id, record_digest: review.record_digest, rendering_digest: review.rendering_digest,
    presenter_session_id: review.presenter_session_id, host_generation_id: review.host_generation_id,
    shell_origin: parent.metadata.shellOrigin, decision, nonce: review.nonce, issued_at_epoch_ms: now, expires_at_epoch_ms: expires };
  const domain = new TextEncoder().encode(`${unsigned.schema_id}\0`), canonical = canonicalJsonV1Bytes(unsigned);
  const preimage = new Uint8Array(domain.length + canonical.length);
  preimage.set(domain); preimage.set(canonical, domain.length);
  return { ...unsigned, mac: `hmac-sha256:${hex(await crypto.subtle.sign("HMAC", parent.key, preimage))}` };
}

function hex(value: ArrayBuffer): string {
  return Array.from(new Uint8Array(value), (b) => b.toString(16).padStart(2, "0")).join("");
}
