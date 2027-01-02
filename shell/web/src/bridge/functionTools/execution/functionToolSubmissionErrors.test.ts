import { webcrypto } from "node:crypto";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { fixture, NOW, SESSION } from "./functionToolRunClient.test.fixture";

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date(NOW));
  vi.stubGlobal("crypto", webcrypto);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test("only the owner's exact skill refusal settles a lost reply without a second POST", async () => {
  const f = await fixture();
  const refusal = async () => new Response('{"detail":"skill_reference_invalid"}', { status: 422 });
  try {
    f.setSubmitResponse(refusal);
    await expect(f.submit()).rejects.toMatchObject({ status: 422, detailCode: "skill_reference_invalid" });
    expect(await f.ops.recoverSubmission({ sessionId: SESSION })).toBeNull();
    f.setSubmitResponse(async () => new Response("unconfirmed", { status: 504 }));
    await expect(f.submit()).rejects.toMatchObject({ status: 504 });
    f.setReceiptResponse(async () => new Response('{"detail":"skill_reference_invalid"}', { status: 503 }));
    await expect(f.ops.recoverSubmission({ sessionId: SESSION })).rejects.toMatchObject({ status: 503, detailCode: undefined });
    f.setReceiptResponse(refusal);
    await expect(f.ops.recoverSubmission({ sessionId: SESSION })).rejects.toMatchObject({ status: 422, detailCode: "skill_reference_invalid" });
    expect(await f.ops.recoverSubmission({ sessionId: SESSION })).toBeNull();
    expect(f.requests.filter(item => item.method === "POST")).toHaveLength(2);
  } finally { f.session.invalidate(); }
});
