import { webcrypto } from "node:crypto";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { parseFunctionToolInitial } from "./functionToolRunProjections";
import { coordinates, fixture, GENERATION, INITIAL, initialResponse, meta, NOW, selection } from "./functionToolRunClient.test.fixture";

beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date(NOW)); vi.stubGlobal("crypto", webcrypto); });
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

test.each([null, 41, Number.MAX_SAFE_INTEGER])("accepts an exact captured agent policy revision %j and retains Core's review rendering", revision => {
  const response = initialResponse();
  response.prepare_result.plan.agent_run_policy = { revision, policy: { maximum_model_rounds: 80 } };
  response.rendering = "Agent run policy\nModel rounds permitted: 80\n";
  const parsed = parseFunctionToolInitial(response, { ...selection, ...coordinates }, meta, GENERATION);
  expect(parsed.observation.review?.rendering).toBe(response.rendering);
  expect(parsed.material?.unsigned.target_commitment).toBe(response.prepare_result.plan_commitment);
  expect(parsed.material?.packet).toEqual(response.prepare_result.challenge_packet);
  expect(parsed.material?.packet.prepare_request).not.toHaveProperty("agent_run_policy");
});

test("historical plans without a captured agent policy remain valid without a fabricated budget", () => {
  const response = initialResponse();
  const parsed = parseFunctionToolInitial(response, { ...selection, ...coordinates }, meta, GENERATION);
  expect(parsed.observation.review?.rendering).toBe(response.rendering);
  expect(parsed.observation.review?.rendering).not.toContain("33");
  expect(parsed.material?.packet.prepare_request).not.toHaveProperty("agent_run_policy");
});

test.each([
  null, {}, { policy: { maximum_model_rounds: 80 } },
  { revision: 1, policy: { maximum_model_rounds: 80 }, extra: true },
  { revision: 1, policy: { maximum_model_rounds: 80, extra: 1 } },
  ...[0, -1, 0.5, true, "80", Number.MAX_SAFE_INTEGER + 1].flatMap(value => [
    { revision: value, policy: { maximum_model_rounds: 80 } },
    { revision: 1, policy: { maximum_model_rounds: value } },
  ]),
])("rejects malformed captured policy before making a signable review: %j", async captured => {
  const f = await fixture();
  try {
    await f.submit();
    const response = initialResponse(); response.prepare_result.plan.agent_run_policy = captured; f.setInitial(response);
    await expect(f.ops.observeInitial(coordinates)).rejects.toThrow();
    await expect(f.ops.decideInitial({ ...coordinates, reviewId: INITIAL, decision: "approve" })).rejects.toThrow();
    expect(f.requests.some(request => request.url.pathname.includes(`/initial-consent/${INITIAL}/`))).toBe(false);
  } finally { f.session.invalidate(); }
});
