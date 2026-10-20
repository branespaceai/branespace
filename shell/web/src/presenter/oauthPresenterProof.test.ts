// @vitest-environment node
import { createHash, createHmac } from "node:crypto";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { OAuthClientSetupView, OAuthReview } from "../contracts/connections/oauthConnections";
import type { WebShellPresenterSessionMetadata } from "../contracts/governance/authority/shellAuthority";
import { canonicalJsonV1Bytes } from "./canonicalJson";
import { signOAuthPresenterProof } from "./oauthPresenterProof";
import { parseOAuthReview } from "../bridge/connections/oauthSetupResponses";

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
  test("binds client registration consent to the displayed recipient, session, generation and operation", async () => {
    vi.spyOn(Date, "now").mockReturnValue(NOW);
    const key = await crypto.subtle.importKey("raw", BYTES, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
    const display_text = "Register Branespace at https://issuer.example/register.";
    const setup: OAuthClientSetupView = {
      operation_id: OTHER, state: "registration_review", record_digest: "sha256:" + "a".repeat(64),
      display_text, rendering_digest: "sha256:" + createHash("sha256").update(canonicalJsonV1Bytes({
        protocol: "connection.authorization.oauth.client_setup.v1.review", value: { display_text },
      })).digest("hex"), presenter_session_id: ID, host_generation_id: OTHER, nonce: "c".repeat(64),
      issued_at_epoch_ms: NOW - 100, expires_at_epoch_ms: NOW + 60000, reason: null,
    };
    const parent = { metadata, key, generation: OTHER };
    for (const decision of ["approve", "deny"] as const) {
      const { mac, ...unsigned } = await signOAuthPresenterProof(setup, decision, parent);
      expect(mac).toBe("hmac-sha256:" + createHmac("sha256", BYTES)
        .update("connection.authorization.oauth.client_setup.presenter_proof.v1\0")
        .update(canonicalJsonV1Bytes(unsigned as Parameters<typeof canonicalJsonV1Bytes>[0])).digest("hex"));
      expect(unsigned).not.toHaveProperty("display_text");
      expect(unsigned.operation_id).toBe(OTHER);
    }
    for (const changed of [
      { ...setup, display_text: "A different recipient" }, { ...setup, host_generation_id: ID },
      { ...setup, presenter_session_id: OTHER }, { ...setup, expires_at_epoch_ms: NOW },
      { ...setup, state: "ready" as const },
    ]) await expect(signOAuthPresenterProof(changed, "approve", parent)).rejects.toThrow();
  });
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
