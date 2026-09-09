// @vitest-environment node

import { createHmac } from "node:crypto";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { WebShellPresenterSessionMetadata } from "../contracts/shellAuthority";
import { canonicalJsonV1Bytes } from "./canonicalJson";
import {
  deriveToolPresenterKey,
  parseToolPresenterDescriptor,
  signToolOperationProof,
  TOOL_KEY_PROTOCOL,
  TOOL_PROOF_SCHEMA,
  TOOL_SESSION_SCHEMA,
  type UnsignedToolOperationProof,
} from "./functionToolProof";

const PARENT_ID = "11111111-1111-4111-8111-111111111111";
const CHILD_ID = "22222222-2222-4222-8222-222222222222";
const GENERATION = "33333333-3333-4333-8333-333333333333";
const JOB = "44444444-4444-4444-8444-444444444444";
const PARENT_BYTES = Buffer.alloc(32, 107);
const parent: WebShellPresenterSessionMetadata = {
  presenterSessionId: PARENT_ID,
  actorId: "local.node.operator",
  authorityScope: "app_home:/tmp/function-tool-presenter-fixture",
  shellOrigin: "http://127.0.0.1:18873",
  issuedAt: "2026-09-08T10:00:00Z",
  expiresAt: "2026-09-08T10:10:00Z",
};
const publicSession = {
  schema_id: TOOL_SESSION_SCHEMA,
  schema_version: 1,
  job_id: JOB,
  parent_presenter_session_id: PARENT_ID,
  presenter_session_id: CHILD_ID,
  host_generation_id: GENERATION,
  actor_id: parent.actorId,
  authority_scope: parent.authorityScope,
  shell_origin: parent.shellOrigin,
  issued_at: "2026-09-08T10:01:00Z",
  expires_at: "2026-09-08T10:05:00Z",
};

function descriptor(value: unknown = publicSession) {
  vi.spyOn(Date, "now").mockReturnValue(Date.parse("2026-09-08T10:02:00Z"));
  return parseToolPresenterDescriptor(value, parent, GENERATION, JOB);
}

afterEach(() => vi.restoreAllMocks());

describe("Job-specific tool presenter", () => {
  test("matches the Core HKDF-Expand preimage and keeps both keys non-extractable", async () => {
    const metadata = descriptor();
    const rootKey = await crypto.subtle.importKey(
      "raw",
      PARENT_BYTES,
      { name: "HMAC", hash: "SHA-256" },
      false,
      ["sign"],
    );
    const childKey = await deriveToolPresenterKey(metadata, rootKey);
    const expectedChild = createHmac("sha256", PARENT_BYTES)
      .update(TOOL_KEY_PROTOCOL + "\0")
      .update(canonicalJsonV1Bytes({ ...publicSession }))
      .update(Buffer.from([1]))
      .digest();
    const unsigned: UnsignedToolOperationProof = {
      schema_id: TOOL_PROOF_SCHEMA,
      schema_version: 1,
      target_kind: "tool_operation",
      presenter_session_id: CHILD_ID,
      approval_id: JOB,
      challenge_id: GENERATION,
      decision: "approve",
      canonical_request_digest: "sha256:" + "a".repeat(64),
      trusted_rendering_digest: "sha256:" + "b".repeat(64),
      fingerprint: "b".repeat(16),
      actor_id: parent.actorId,
      authority_scope: parent.authorityScope,
      shell_origin: parent.shellOrigin,
      issued_at: "2026-09-08T10:02:00Z",
      expires_at: publicSession.expires_at,
      presenter_nonce: PARENT_ID,
    };
    const proof = await signToolOperationProof(unsigned, childKey);
    const expected = createHmac("sha256", expectedChild)
      .update(TOOL_PROOF_SCHEMA + "\0")
      .update(canonicalJsonV1Bytes({ ...unsigned }))
      .digest("hex");
    expect(proof.mac).toBe("hmac-sha256:" + expected);
    expect(childKey.extractable).toBe(false);
    await expect(crypto.subtle.exportKey("raw", rootKey)).rejects.toThrow();
    await expect(crypto.subtle.exportKey("raw", childKey)).rejects.toThrow();
    expect(proof.mac).not.toBe(
      "hmac-sha256:" +
        createHmac("sha256", PARENT_BYTES)
          .update(TOOL_PROOF_SCHEMA + "\0")
          .update(canonicalJsonV1Bytes({ ...unsigned }))
          .digest("hex"),
    );
    const remembered = { ...unsigned, schema_id: "agent.run.web_shell_tool_operation_presenter_proof.v2" as const, remember_scope: "conversation" as const };
    const rememberedProof = await signToolOperationProof(remembered, childKey);
    expect(rememberedProof.mac).toBe("hmac-sha256:" + createHmac("sha256", expectedChild).update(remembered.schema_id + "\0").update(canonicalJsonV1Bytes(remembered)).digest("hex"));
    expect((await signToolOperationProof({ ...remembered, remember_scope: "profile" }, childKey)).mac).not.toBe(rememberedProof.mac);
    expect(proof.mac).not.toBe(
      "hmac-sha256:" +
        createHmac("sha256", expectedChild)
          .update(canonicalJsonV1Bytes({ ...unsigned }))
          .digest("hex"),
    );
  });

  test("rejects foreign provenance, extra signing material and expired descriptors", () => {
    for (const change of [
      { job_id: CHILD_ID },
      { host_generation_id: JOB },
      { parent_presenter_session_id: CHILD_ID },
      { presenter_session_id: PARENT_ID },
      { presenter_session_id: "not-a-uuid" },
      { actor_id: "other.actor" },
      { authority_scope: "app_home:/tmp/other" },
      { shell_origin: "http://127.0.0.1:1" },
      { schema_version: true },
      { schema_id: "agent.run.web_shell_presenter_session.v1" },
      { presenter_session_key: "not permitted" },
      { issued_at: "2026-09-08T09:59:59Z" },
      { issued_at: "2026-09-08T10:02:01Z" },
      { expires_at: "2026-09-08T10:02:00Z" },
      { expires_at: "2026-09-08T10:10:01Z" },
      { issued_at: "2026-09-08T10:01:00.000Z" },
      { expires_at: "2026-02-31T10:05:00Z" },
    ]) {
      expect(() => descriptor({ ...publicSession, ...change })).toThrow(
        "presenter is unavailable",
      );
    }
    const source = { ...publicSession };
    const parsed = descriptor(source);
    source.job_id = CHILD_ID;
    expect(parsed.job_id).toBe(JOB);
    expect(Object.isFrozen(parsed)).toBe(true);
  });
});
