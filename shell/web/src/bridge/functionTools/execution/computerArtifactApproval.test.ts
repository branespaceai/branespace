import { createHash, createHmac, webcrypto } from "node:crypto";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { canonicalJsonV1Bytes } from "../../../presenter/canonicalJson";
import { COMPUTER_ARTIFACT_PROOF_SCHEMA, signComputerArtifactProof } from "../../../presenter/computerArtifactProof";
import { parseToolPresenterDescriptor } from "../../../presenter/functionToolProof";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import { createComputerArtifactApprovalOperations, createComputerArtifactApprovalState } from "./computerArtifactApprovalClient";
import { parseComputerArtifactObservation } from "./computerArtifactApprovalProjections";
import { APPROVAL, CHILD, coordinates, descriptor, EXPIRES, fixture as conversationFixture, GENERATION, id, ISSUED, JOB, meta, NOW, RUN } from "./functionToolRunClient.test.fixture";

beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date(NOW)); vi.stubGlobal("crypto", webcrypto); });
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

function response(stage: "read" | "disclose" = "read", approvalId = APPROVAL, revision = 1) {
  const rendering = stage === "read" ? "Read exact file /tmp/approval-fixture.txt from computer fixture" : "Send immutable version fixture to model destination fixture";
  return {
    schema_id: "agent.run.computer_artifact_approval_inspection.v1", schema_version: 1,
    job_id: JOB, presenter_session_id: CHILD, run_id: RUN, worker_generation: id(20),
    approval_revision: revision, state: "pending", approval_id: approvalId,
    review: { rendering, approval: {
      schema_id: "agent.run.computer_artifact_approval.v1", schema_version: 1,
      approval_id: approvalId, challenge_id: id(21), stage, state: "prepared", revision: 1,
      job_id: JOB, run_id: RUN, worker_generation: id(20), host_generation_id: GENERATION,
      operation_id: id(22), source_binding_digest: "sha256:" + "a".repeat(64),
      canonical_request_digest: "sha256:" + "b".repeat(64),
      trusted_rendering_digest: "sha256:" + createHash("sha256").update(rendering).digest("hex"),
      presenter_session_id: CHILD, presenter_decision_proof_digest: null,
      issued_at: ISSUED, deadline: EXPIRES, nonce: id(23),
    } },
  };
}
const parse = (value: unknown) => parseComputerArtifactObservation(value, parseToolPresenterDescriptor(descriptor, meta, GENERATION, JOB), RUN);

test.each(["read", "disclose"] as const)("%s review is exact, redacted, and signed under the distinct artifact MAC domain", async stage => {
  const parsed = await parse(response(stage));
  expect(parsed.observation.review).toMatchObject({ stage, reviewId: APPROVAL });
  expect(Object.keys(parsed.observation.review!).sort()).toEqual(["expiresAt", "fingerprint", "rendering", "reviewId", "stage"]);
  const raw = Buffer.alloc(32, 4);
  const key = await crypto.subtle.importKey("raw", raw, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const unsigned = { ...parsed.material!.unsigned, decision: "approve" as const };
  const signed = await signComputerArtifactProof(unsigned, key);
  const expected = createHmac("sha256", raw).update(COMPUTER_ARTIFACT_PROOF_SCHEMA + "\0").update(canonicalJsonV1Bytes(unsigned)).digest("hex");
  expect(signed.mac).toBe("hmac-sha256:" + expected);
  expect(signed).not.toHaveProperty("remember_scope");
  expect(signed.target_kind).toBe("computer_artifact");
});

test.each([
  ["stage", "execute"], ["state", "approved"], ["revision", 2], ["job_id", id(91)],
  ["run_id", id(92)], ["worker_generation", id(93)], ["host_generation_id", id(94)],
  ["presenter_session_id", id(95)], ["trusted_rendering_digest", "sha256:" + "0".repeat(64)],
  ["presenter_decision_proof_digest", "sha256:" + "0".repeat(64)], ["deadline", NOW],
  ["issued_at", EXPIRES], ["remember_scope", "profile"], ["nonce", "bad"],
])("rejects changed %s", async (field, changed) => {
  const value = response();
  Object.assign(value.review.approval, { [field]: changed });
  await expect(parse(value)).rejects.toThrow();
});

test("rejects uncommitted rendering and malformed pending cardinality", async () => {
  const value = response(); value.review.rendering += " changed";
  await expect(parse(value)).rejects.toThrow();
  await expect(parse({ ...response(), review: null })).rejects.toThrow();
  await expect(parse({ ...response(), state: "idle" })).rejects.toThrow();
});

async function fixture() {
  let current = true;
  const turn = { jobId: JOB, runId: RUN, artifact: createComputerArtifactApprovalState(),
    descriptor: parseToolPresenterDescriptor(descriptor, meta, GENERATION, JOB),
    key: await crypto.subtle.importKey("raw", Buffer.alloc(32, 7), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]) };
  const get = vi.fn().mockResolvedValue(response());
  const post = vi.fn().mockResolvedValue({ schema_id: "agent.run.computer_artifact_approval_decision.v1", schema_version: 1,
    job_id: JOB, approval_id: APPROVAL, state: "approved", approval_revision: 2 });
  const ops = createComputerArtifactApprovalOperations({ get, post } as unknown as TrustedRouteClient, {
    turnFor: () => turn, requireCurrent() { if (!current) throw new Error("retired"); },
    ensurePresenter: async () => undefined, headers: () => ({ "Branespace-Presenter-Session-Id": meta.presenterSessionId }),
  });
  return { ops, turn, get, post, retire() { current = false; } };
}

test("read decision cannot disclose; fresh disclosure review is separately signed and dispatched once", async () => {
  const f = await fixture();
  await f.ops.observeComputerArtifact(coordinates);
  expect(f.post).not.toHaveBeenCalled();
  expect(await f.ops.decideComputerArtifact({ ...coordinates, reviewId: APPROVAL, decision: "approve" })).toBe("approved");
  await expect(f.ops.decideComputerArtifact({ ...coordinates, reviewId: APPROVAL, decision: "approve" })).rejects.toThrow();
  const request = f.post.mock.calls[0]!;
  expect(request[0]).toBe(`/api/v1/agent-runs/${JOB}/computer-artifact-approvals/${APPROVAL}/decisions`);
  expect(request[1].body).toMatchObject({ wait_ms: 0, tool_presenter_session_id: CHILD, presenter_proof: { stage: "read" } });
  f.get.mockResolvedValue(response("disclose", id(44), 3));
  const review = await f.ops.observeComputerArtifact(coordinates);
  expect(review.review?.stage).toBe("disclose");
  expect(f.post).toHaveBeenCalledTimes(1);
  f.post.mockResolvedValue({ schema_id: "agent.run.computer_artifact_approval_decision.v1", schema_version: 1,
    job_id: JOB, approval_id: id(44), state: "denied", approval_revision: 4 });
  expect(await f.ops.decideComputerArtifact({ ...coordinates, reviewId: id(44), decision: "deny" })).toBe("denied");
  expect(f.post.mock.calls[1]![1].body.presenter_proof).toMatchObject({ stage: "disclose", decision: "deny" });
});

test("unknown decision never replays, and retirement fences late observations and commands", async () => {
  const f = await fixture();
  await f.ops.observeComputerArtifact(coordinates);
  f.post.mockRejectedValue(new Error("lost receipt"));
  expect(await f.ops.decideComputerArtifact({ ...coordinates, reviewId: APPROVAL, decision: "approve" })).toBe("outcome_unknown");
  expect(await f.ops.observeComputerArtifact(coordinates)).toMatchObject({ state: "outcome_unknown", review: null });
  await expect(f.ops.decideComputerArtifact({ ...coordinates, reviewId: APPROVAL, decision: "approve" })).rejects.toThrow();
  expect(f.post).toHaveBeenCalledTimes(1);
  f.retire();
  await expect(f.ops.observeComputerArtifact(coordinates)).rejects.toThrow();
});

test("rejects decreasing revision and drops a response after custody retirement", async () => {
  const f = await fixture();
  f.get.mockResolvedValue(response("read", APPROVAL, 3));
  await f.ops.observeComputerArtifact(coordinates);
  f.get.mockResolvedValue(response());
  await expect(f.ops.observeComputerArtifact(coordinates)).rejects.toThrow();
  expect(f.turn.artifact.material).toBeNull();
  let done!: (value: unknown) => void;
  f.get.mockReturnValue(new Promise(resolve => { done = resolve; }));
  const pending = f.ops.observeComputerArtifact(coordinates);
  await Promise.resolve();
  f.retire(); done(response("disclose", id(44), 4));
  await expect(pending).rejects.toThrow();
  expect(f.turn.artifact.material).toBeNull();
});


test("both live observers share one presenter establishment and other views cannot approve files", async () => {
  const f = await conversationFixture();
  try {
    await f.submit();
    f.running();
    await f.ops.observeInitial(coordinates);
    f.setArtifact(response());
    const results = await Promise.all([f.ops.observeOperation(coordinates), f.ops.observeComputerArtifact!(coordinates)]);
    expect(results[1].review).toMatchObject({ stage: "read" });
    expect(f.requests.filter(item => item.url.pathname.endsWith("/presenter-session"))).toHaveLength(1);
    await expect(f.other.observeComputerArtifact!(coordinates)).rejects.toThrow();
    await expect(f.other.decideComputerArtifact!({ ...coordinates, reviewId: APPROVAL, decision: "approve" })).rejects.toThrow();
    expect(await f.ops.retireToolPresenter(coordinates)).toBe("retired");
    await expect(f.ops.decideComputerArtifact!({ ...coordinates, reviewId: APPROVAL, decision: "approve" })).rejects.toThrow();
  } finally { f.session.invalidate(); }
});


test("same review identity cannot silently change the material awaiting a click", async () => {
  const f = await fixture();
  await f.ops.observeComputerArtifact(coordinates);
  f.get.mockResolvedValue(response("disclose", APPROVAL, 2));
  await expect(f.ops.observeComputerArtifact(coordinates)).rejects.toThrow();
  expect(f.turn.artifact.material).toBeNull();
  await expect(f.ops.decideComputerArtifact({ ...coordinates, reviewId: APPROVAL, decision: "approve" })).rejects.toThrow();
  expect(f.post).not.toHaveBeenCalled();
});


test("proven absence remains a content-free idle observation", async () => {
  const value = { ...response(), state: "idle", approval_revision: 0, approval_id: null, review: null };
  const parsed = await parse(value);
  expect(parsed).toEqual({ observation: { state: "idle", revision: 0, review: null }, material: null });
});
