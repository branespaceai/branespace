import { createHmac, webcrypto } from "node:crypto";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { ToolPresenterDescriptor } from "../../../presenter/functionToolProof";
import { createScheduledPresentationVault } from "./scheduledPresentation";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import { acceptedSubmission, coordinates, descriptor, fixture as bridgeFixture, id, meta, GENERATION, NOW, SESSION, TURN, ROOT_BYTES } from "../execution/functionToolRunClient.test.fixture";
import { createAgenticHostOperations } from "../../agents/agenticClient";
import { ApiClientError } from "../../transport/apiClient";
import { createTrustedShellSession } from "../../governance/authority/trustedShellSession";
import { canonicalJsonV1 } from "../../../presenter/canonicalJson";
import { APPROVAL_ID, CHALLENGE_ID, SESSION_ID, TURN_ID, computerOperationApprovalResponse, currentPresenterAuthority, jsonResponse, routeClient } from "../../agents/agenticClient.test.fixture";

beforeEach(() => { vi.stubGlobal("crypto", webcrypto); vi.useFakeTimers(); vi.setSystemTime(new Date(NOW)); });
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });
function response() {
  return { occurrence_id: id(50), presenter: { schema_id: "agent.run.web_shell_presenter_session.v1", schema_version: 1,
    presenter_session_id: id(51), presenter_session_key: ROOT_BYTES.toString("base64url"), shell_origin: meta.shellOrigin,
    actor_id: meta.actorId, authority_scope: meta.authorityScope, issued_at: meta.issuedAt, expires_at: "2026-09-08T18:00:00Z" },
    submission: acceptedSubmission(), limits: { computer_allowance: 1, delegation_lifetime_seconds: 600 } };
}
function fixture(value: unknown = response()) {
  let current = { metadata: meta, generation: GENERATION };
  const get = vi.fn(async () => value);
  const vault = createScheduledPresentationVault({ get } as unknown as TrustedRouteClient, () => current);
  return { get, vault, replace: () => { current = { ...current, generation: id(90) }; } };
}

describe.each(["browser", "scheduled"] as const)("%s presenter", custody => {
  test.each([
    { target: "computer_operation", choice: {} },
    { target: "computer_operation_for_request", choice: { rememberForRequest: true } },
    { target: "computer_folder_for_request", choice: { allowFolderForRequest: true } },
  ] as const)("sends a single signed $target decision", async ({ target, choice }) => {
    const scheduled = custody === "scheduled";
    const handoff = response();
    const occurrenceBytes = Buffer.alloc(32, 83);
    handoff.presenter.presenter_session_key = occurrenceBytes.toString("base64url");
    const presenterId = scheduled ? handoff.presenter.presenter_session_id : meta.presenterSessionId;
    const key = await crypto.subtle.importKey("raw", ROOT_BYTES, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
    const review = computerOperationApprovalResponse();
    const folder = "/example/Desktop";
    review.packet.plan.presenter_session_id = presenterId;
    review.packet.plan.request.arguments = ["/bin/ls", "-1A", "-B", folder];
    let settled = false;
    const offerFolder = "allowFolderForRequest" in choice;
    const targets: string[] = [];
    const fetchImpl: typeof fetch = async (input, options) => {
      const path = new URL(String(input)).pathname;
      if (path === `/api/v1/agent-sessions/${SESSION}/turns/${TURN}/sequential-challenge`) {
        return jsonResponse({ schema_id: "conversation.turn.sequential_challenge.v1", schema_version: 1,
          state: "active", challenge_id: CHALLENGE_ID });
      }
      if (path === `/api/v1/scheduled-tasks/presentation/${SESSION}/${TURN}` && scheduled) return jsonResponse(handoff);
      if (path === `/api/v1/agent-runs/sequential/challenges/${CHALLENGE_ID}/computer-operation-approval`) {
        const current = new Headers(options?.headers).get("Branespace-Presenter-Session-Id") === presenterId;
        return jsonResponse(current && !settled
          ? { ...review, can_remember_for_request: true, ...(offerFolder ? { folder_for_request: folder } : {}) }
          : { schema_id: review.schema_id, schema_version: 1, state: current ? "none" : "unavailable", approval_id: null, packet: null });
      }
      expect(options?.method).toBe("POST");
      expect(path).toBe(`/api/v1/agent-runs/sequential/challenges/${CHALLENGE_ID}/computer-operation-approvals/${APPROVAL_ID}/decisions`);
      const { mac, ...proof } = JSON.parse(String(options?.body)).presenter_proof;
      expect(proof).toMatchObject({ presenter_session_id: presenterId, target_id: APPROVAL_ID,
        decision: "approve", target_commitment: review.packet.approval_plan_commitment });
      const digest = createHmac("sha256", scheduled ? occurrenceBytes : ROOT_BYTES).update(canonicalJsonV1(proof)).digest("hex");
      expect(mac).toBe(`hmac-sha256:${digest}`);
      targets.push(proof.target_kind);
      settled = true;
      return jsonResponse({ schema_id: "agent.run.computer_operation_approval_decision_result.v1", schema_version: 1,
        approval_id: APPROVAL_ID, state: "approved" });
    };
    const session = createTrustedShellSession("synthetic-bearer", meta, key, {
      apiBase: "http://127.0.0.1:18874", fetchImpl, runtimeGenerationId: GENERATION,
    });
    try {
      const view = session.commands.bindAgenticView({ moduleId: "agentic", viewId: "approval" });
      expect((await view.getAgentSessionComputerOperationApproval!(coordinates)).state).toBe("pending");
      const decision = { ...coordinates, approvalId: APPROVAL_ID, decision: "approve" as const, ...choice };
      expect((await view.decideAgentSessionComputerOperation!(decision)).state).toBe("approved");
      expect((await view.getAgentSessionComputerOperationApproval!(coordinates)).state).toBe("none");
      await expect(view.decideAgentSessionComputerOperation!(decision)).rejects.toMatchObject({ kind: "invalid_request" });
      expect(targets).toEqual([target]);
    } finally { session.invalidate(); }
  });
});

test("claim uses the actual browser, but keeps the exact turn's separate approval key private", async () => {
  const f = fixture();
  const claim = await f.vault.claim(SESSION, TURN);
  if (!claim || claim === "pending") throw new Error("Expected the exact scheduled presentation.");
  expect(claim?.submitted.turn.turnId).toBe(TURN);
  expect(f.get.mock.calls[0]).toEqual([`/api/v1/scheduled-tasks/presentation/${SESSION}/${TURN}`, expect.objectContaining({ headers: { "Branespace-Presenter-Session-Id": meta.presenterSessionId } })]);
  expect(f.vault.metadata(TURN)?.presenterSessionId).toBe(id(51));
  const key = await f.vault.derive({ ...descriptor, parent_presenter_session_id: id(51) } as ToolPresenterDescriptor);
  expect(key.extractable).toBe(false);
  await expect(f.vault.claim(id(99), TURN)).rejects.toThrow("mismatch");
  f.replace();
  expect(f.vault.metadata(TURN)).toBeUndefined();
  await expect(f.vault.derive({ ...descriptor, parent_presenter_session_id: id(51) } as ToolPresenterDescriptor)).rejects.toThrow("unavailable");
});
test.each(["turn", "scope", "origin", "expired"])("rejects a foreign or stale %s credential before retaining custody", async kind => {
  const value = response();
  if (kind === "turn") value.submission.turn.turn_id = id(90);
  if (kind === "scope") value.presenter.authority_scope = "app_home:/other";
  if (kind === "origin") value.presenter.shell_origin = "http://127.0.0.1:1";
  if (kind === "expired") value.presenter.expires_at = "2026-09-08T10:00:01Z";
  const f = fixture(value);
  await expect(f.vault.claim(SESSION, TURN)).rejects.toThrow();
  expect(f.vault.metadata(TURN)).toBeUndefined();
});
test("a browser change while the response is in flight cannot acquire the key", async () => {
  const f = fixture();
  let deliver!: (value: ReturnType<typeof response>) => void;
  f.get.mockImplementation(() => new Promise(resolve => { deliver = resolve; }));
  const pending = f.vault.claim(SESSION, TURN);
  f.replace(); deliver(response());
  await expect(pending).rejects.toThrow("changed");
  expect(f.vault.metadata(TURN)).toBeUndefined();
});

const pending = () => ({ state: "pending", occurrence_id: id(50), session_id: SESSION, turn_id: TURN });
test("a pending scheduled publication waits without queue adoption, submission or approval authority", async () => {
  const f = await bridgeFixture();
  try {
    f.setScheduledResponse(async () => pending());
    expect(await f.ops.recoverQueuedTurn!(coordinates)).toBe("pending");
    await expect(f.ops.observeInitial(coordinates)).rejects.toThrow("unavailable");
    expect(f.requests).toHaveLength(1);
    expect(f.requests[0]!.method).toBe("GET");
    expect(f.requests[0]!.url.pathname).toContain("/scheduled-tasks/presentation/");
    f.setScheduledResponse(async () => response());
    expect(await f.ops.recoverQueuedTurn!(coordinates)).toBe("attached");
    expect(f.requests).toHaveLength(2);
    expect(f.requests.every(request => request.method === "GET")).toBe(true);
  } finally { f.session.invalidate(); }
});

test.each(["session", "turn", "extra credential", "browser change", "abort"])("rejects a %s during pending publication without retaining custody", async kind => {
  const value: Record<string, unknown> = pending();
  if (kind === "session") value.session_id = id(98);
  if (kind === "turn") value.turn_id = id(98);
  if (kind === "extra credential") value.presenter = response().presenter;
  const f = fixture(value), abort = new AbortController();
  f.get.mockImplementation(async () => {
    if (kind === "browser change") f.replace();
    if (kind === "abort") abort.abort();
    return value;
  });
  await expect(f.vault.claim(SESSION, TURN, abort.signal)).rejects.toThrow();
  expect(f.vault.metadata(TURN)).toBeUndefined();
});

test("a retired scheduled handoff leaves the view unattached", async () => {
  const f = await bridgeFixture();
  try {
    f.setScheduledResponse(async () => pending());
    expect(await f.ops.recoverQueuedTurn!(coordinates)).toBe("pending");
    f.setScheduledResponse(async () => new Response("unavailable", { status: 409 }));
    expect(await f.ops.recoverQueuedTurn!(coordinates)).toBe("unattached");
    await expect(f.ops.observeInitial(coordinates)).rejects.toThrow("unavailable");
    expect(f.requests.every(request => request.method === "GET")).toBe(true);
  } finally { f.session.invalidate(); }
});

function computerFixture(state: "none" | "pending" | "unavailable" | "outcome_unknown") {
  const authority = currentPresenterAuthority();
  let metadata = authority.currentMetadata();
  const query = () => state === "pending" ? computerOperationApprovalResponse() : {
    schema_id: "agent.run.computer_operation_approval_query_result.v1", schema_version: 1,
    state, approval_id: null, packet: null,
  };
  const get = vi.fn<TrustedRouteClient["get"]>(async path => path.endsWith("/sequential-challenge") ? {
    schema_id: "conversation.turn.sequential_challenge.v1", schema_version: 1,
    state: "active", challenge_id: CHALLENGE_ID,
  } : query());
  const prepare = vi.fn(async () => {}), post = vi.fn();
  const host = createAgenticHostOperations(routeClient(get, post), {
    ...authority, currentMetadata: () => metadata, prepareTurnPresentation: prepare,
  });
  const ops = host.operations.bindAgenticView({ moduleId: "agentic", viewId: "computer" });
  return { host, get, post, prepare, ops, query,
    request: { sessionId: SESSION_ID, turnId: TURN_ID },
    claim() { metadata = { ...metadata, presenterSessionId: id(51) }; state = "pending"; },
  };
}

test.each(["none", "pending", "outcome_unknown"] as const)("computer approval %s uses current custody without scheduled discovery", async state => {
  const f = computerFixture(state);
  try {
    expect((await f.ops.getAgentSessionComputerOperationApproval!(f.request)).state).toBe(state);
    expect(f.prepare).not.toHaveBeenCalled();
    expect(f.get).toHaveBeenCalledTimes(2);
    expect(f.post).not.toHaveBeenCalled();
  } finally { f.host.clear(); }
});

test("computer polling reuses only the turn locator and reads every approval with current custody", async () => {
  const f = computerFixture("none");
  try {
    expect((await f.ops.getAgentSessionComputerOperationApproval!(f.request)).state).toBe("none");
    f.claim();
    expect((await f.ops.getAgentSessionComputerOperationApproval!(f.request)).state).toBe("pending");
    expect(f.get.mock.calls.filter(([path]) => path.endsWith("/sequential-challenge"))).toHaveLength(1);
    const reads = f.get.mock.calls.filter(([path]) => path.endsWith("/computer-operation-approval"));
    expect(reads).toHaveLength(2);
    expect(reads[1]![1]!.headers!["Branespace-Presenter-Session-Id"]).toBe(id(51));
    expect(f.prepare).not.toHaveBeenCalled();
    expect(f.post).not.toHaveBeenCalled();
    f.host.clear();
    await expect(f.ops.getAgentSessionComputerOperationApproval!(f.request)).rejects.toThrow();
    expect(f.get).toHaveBeenCalledTimes(3);
  } finally { f.host.clear(); }
});

test("an unavailable retained locator rechecks the turn before resolving terminal absence", async () => {
  const f = computerFixture("pending");
  try {
    await f.ops.getAgentSessionComputerOperationApproval!(f.request);
    f.get.mockResolvedValueOnce({ schema_id: "agent.run.computer_operation_approval_query_result.v1",
      schema_version: 1, state: "unavailable", approval_id: null, packet: null })
      .mockResolvedValueOnce({ schema_id: "conversation.turn.sequential_challenge.v1",
        schema_version: 1, state: "none", challenge_id: null });
    expect(await f.ops.getAgentSessionComputerOperationApproval!(f.request)).toEqual({ state: "none", operation: null });
    expect(f.prepare).not.toHaveBeenCalled();
    expect(f.post).not.toHaveBeenCalled();
    // Absence is never retained: a later read discovers the current turn again.
    await f.ops.getAgentSessionComputerOperationApproval!(f.request);
    expect(f.get.mock.calls.filter(([path]) => path.endsWith("/sequential-challenge"))).toHaveLength(3);
  } finally { f.host.clear(); }
});

test("challenge locators stay bounded and are isolated by exact session and turn", async () => {
  const f = computerFixture("none");
  const locations = () => f.get.mock.calls.filter(([path]) => path.endsWith("/sequential-challenge")).length;
  try {
    for (let index = 0; index < 65; index++)
      await f.ops.getAgentSessionComputerOperationApproval!({ sessionId: SESSION_ID, turnId: id(100 + index) });
    expect(locations()).toBe(65);
    await f.ops.getAgentSessionComputerOperationApproval!({ sessionId: SESSION_ID, turnId: id(164) });
    expect(locations()).toBe(65);
    await f.ops.getAgentSessionComputerOperationApproval!({ sessionId: SESSION_ID, turnId: id(100) });
    expect(locations()).toBe(66);
    await f.ops.getAgentSessionComputerOperationApproval!({ sessionId: id(201), turnId: id(164) });
    expect(locations()).toBe(67);
    expect(f.post).not.toHaveBeenCalled();
  } finally { f.host.clear(); }
});

test("a changed challenge cannot recover or approve the preceding owner", async () => {
  const f = computerFixture("pending");
  try {
    await f.ops.getAgentSessionComputerOperationApproval!(f.request);
    f.get.mockResolvedValueOnce({ schema_id: "agent.run.computer_operation_approval_query_result.v1",
      schema_version: 1, state: "unavailable", approval_id: null, packet: null })
      .mockResolvedValueOnce({ schema_id: "conversation.turn.sequential_challenge.v1",
        schema_version: 1, state: "active", challenge_id: id(202) });
    expect(await f.ops.getAgentSessionComputerOperationApproval!(f.request)).toEqual({ state: "unavailable", operation: null });
    expect(f.get).toHaveBeenCalledTimes(4);
    expect(f.prepare).not.toHaveBeenCalled();
    expect(f.post).not.toHaveBeenCalled();
  } finally { f.host.clear(); }
});

test("host retirement during an approval read cannot repopulate locator or decision custody", async () => {
  const f = computerFixture("pending");
  try {
    await f.ops.getAgentSessionComputerOperationApproval!(f.request);
    let finish!: (value: unknown) => void;
    f.get.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    const pending = f.ops.getAgentSessionComputerOperationApproval!(f.request);
    f.host.clear();
    finish(f.query());
    await expect(pending).rejects.toThrow("unavailable");
    await expect(f.ops.getAgentSessionComputerOperationApproval!(f.request)).rejects.toThrow("unavailable");
    expect(f.get).toHaveBeenCalledTimes(3);
    expect(f.prepare).not.toHaveBeenCalled();
    expect(f.post).not.toHaveBeenCalled();
  } finally { f.host.clear(); }
});

test("an unavailable computer approval can recover exact scheduled custody without submission", async () => {
  const f = computerFixture("unavailable");
  try {
    f.prepare.mockImplementation(async () => f.claim());
    expect((await f.ops.getAgentSessionComputerOperationApproval!(f.request)).state).toBe("pending");
    expect(f.get.mock.calls[1]![1]!.headers!["Branespace-Presenter-Session-Id"]).not.toBe(id(51));
    expect(f.get.mock.calls[3]![1]!.headers!["Branespace-Presenter-Session-Id"]).toBe(id(51));
    expect(f.prepare).toHaveBeenCalledOnce();
    await f.ops.getAgentSessionComputerOperationApproval!(f.request);
    expect(f.prepare).toHaveBeenCalledOnce();
    expect(f.post).not.toHaveBeenCalled();
  } finally { f.host.clear(); }
});

test("a pending scheduled handoff preserves unavailable computer custody until its exact publication", async () => {
  const f = computerFixture("unavailable");
  try {
    expect(await f.ops.getAgentSessionComputerOperationApproval!(f.request)).toEqual({ state: "unavailable", operation: null });
    expect(f.get).toHaveBeenCalledTimes(3);
    f.prepare.mockImplementation(async () => f.claim());
    expect((await f.ops.getAgentSessionComputerOperationApproval!(f.request)).state).toBe("pending");
    expect(f.post).not.toHaveBeenCalled();
  } finally { f.host.clear(); }
});

test("a terminal computer owner clears observation before attempting scheduled recovery", async () => {
  const f = computerFixture("unavailable");
  try {
    f.get.mockResolvedValueOnce({ schema_id: "conversation.turn.sequential_challenge.v1", schema_version: 1,
      state: "active", challenge_id: CHALLENGE_ID }).mockResolvedValueOnce(f.query())
      .mockResolvedValueOnce({ schema_id: "conversation.turn.sequential_challenge.v1", schema_version: 1,
        state: "none", challenge_id: null });
    expect(await f.ops.getAgentSessionComputerOperationApproval!(f.request)).toEqual({ state: "none", operation: null });
    expect(f.prepare).not.toHaveBeenCalled();
    expect(f.post).not.toHaveBeenCalled();
  } finally { f.host.clear(); }
});

test("failed computer reads and aborted scheduled claims cannot acquire approval custody", async () => {
  const f = computerFixture("unavailable");
  try {
    f.get.mockRejectedValueOnce(new ApiClientError("Unavailable", "network"));
    await expect(f.ops.getAgentSessionComputerOperationApproval!(f.request)).rejects.toThrow("Unavailable");
    expect(f.prepare).not.toHaveBeenCalled();
    const abort = new AbortController();
    f.prepare.mockImplementation(async () => { f.claim(); abort.abort(); });
    await expect(f.ops.getAgentSessionComputerOperationApproval!({ ...f.request, signal: abort.signal })).rejects.toThrow();
    expect(f.get).toHaveBeenCalledTimes(4);
    expect(f.post).not.toHaveBeenCalled();
  } finally { f.host.clear(); }
});
