// @vitest-environment node
import { createHash, createHmac } from "node:crypto";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { OAuthReview } from "../contracts/oauthConnections";
import type { WebShellPresenterSessionMetadata } from "../contracts/shellAuthority";
import { canonicalJsonV1Bytes } from "./canonicalJson";
import { signOAuthPresenterProof } from "./oauthPresenterProof";
import { parseOAuthReview } from "../bridge/oauthSetupResponses";

const ID = "11111111-1111-4111-8111-111111111111";
const OTHER = "22222222-2222-4222-8222-222222222222";
const NOW = Date.parse("2026-09-09T10:00:00Z") + 321;
const BYTES = Buffer.alloc(32, 107);
const metadata: WebShellPresenterSessionMetadata = {
  presenterSessionId: ID, actorId: "local.node.operator", authorityScope: "app_home:/tmp/oauth-presenter-fixture",
  shellOrigin: "http://127.0.0.1:8766", issuedAt: "2026-09-09T09:00:00Z", expiresAt: "2026-09-09T11:00:00Z",
};

function review(phase: OAuthReview["phase"] = "metadata_discovery"): OAuthReview {
  const schema = phase === "metadata_discovery" ? "metadata_discovery_terminal" : "ceremony_terminal";
  const rendering_schema_id = `connection.authorization.oauth.${schema}.v1`;
  const display_text = "Exact reviewed issuer: https://issuer.example\nScope: read\n";
  const digest = createHash("sha256").update(canonicalJsonV1Bytes({
    protocol: rendering_schema_id, value: { display_text },
  })).digest("hex");
  return {
    phase, approval_id: ID, operation_id: OTHER, authorization_id: ID, challenge_id: OTHER,
    approval_record_digest: "sha256:" + "a".repeat(64), trusted_rendering_digest: "sha256:" + digest,
    options_snapshot_id: OTHER, options_snapshot_digest: "sha256:" + "b".repeat(64),
    presenter_session_id: ID, nonce: "c".repeat(64), issued_at_epoch_ms: NOW - 100,
    expires_at_epoch_ms: NOW + 60_000, fingerprint: digest.slice(0, 16), rendering_schema_id, display_text,
  };
}

afterEach(() => vi.restoreAllMocks());

describe("OAuth presenter proof", () => {
  test("authenticates each phase and decision with the exact Core domain and a non-exportable key", async () => {
    vi.spyOn(Date, "now").mockReturnValue(NOW);
    const key = await crypto.subtle.importKey("raw", BYTES, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
    for (const phase of ["metadata_discovery", "browser_ceremony"] as const) {
      for (const decision of ["approve", "deny"] as const) {
        const proof = await signOAuthPresenterProof(parseOAuthReview(review(phase)), decision, { metadata, key, generation: OTHER });
        const { mac, ...unsigned } = proof;
        const expected = createHmac("sha256", BYTES)
          .update("connection.authorization.oauth.web_shell_presenter_proof.v1\0")
          .update(canonicalJsonV1Bytes(unsigned as Parameters<typeof canonicalJsonV1Bytes>[0])).digest("hex");
        expect(mac).toBe("hmac-sha256:" + expected);
        expect(proof.phase).toBe(phase); expect(proof.decision).toBe(decision);
        expect(proof.issued_at_epoch_ms).toBe(NOW);
        expect(proof).not.toHaveProperty("display_text");
        expect(proof).not.toHaveProperty("presenter_session_key");
      }
    }
    await expect(crypto.subtle.exportKey("raw", key)).rejects.toThrow();
  });

  test("rejects modified rendering, foreign presenter, expired reviews and extra response fields", async () => {
    vi.spyOn(Date, "now").mockReturnValue(NOW);
    const key = await crypto.subtle.importKey("raw", BYTES, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
    for (const changed of [
      { ...review(), display_text: "Altered issuer" },
      { ...review(), presenter_session_id: OTHER },
      { ...review(), expires_at_epoch_ms: NOW },
    ]) await expect(signOAuthPresenterProof(changed, "approve", { metadata, key, generation: OTHER })).rejects.toThrow();
    expect(() => parseOAuthReview({ ...review(), token: "unexpected" })).toThrow();
    expect(() => parseOAuthReview({ ...review(), phase: "browser_ceremony" })).toThrow();
    expect(() => parseOAuthReview({ ...review(), display_text: "\u001b[31mhidden" })).toThrow();
  });
});
