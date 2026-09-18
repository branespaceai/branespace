import { createHash, createHmac, webcrypto } from "node:crypto";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { CONTEXTUAL_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS, TEXT_FUNCTION_TOOLS } from "../../../contracts/functionTools/functionTools";
import { canonicalJsonV1Bytes } from "../../../presenter/canonicalJson";
import {
  TOOL_KEY_PROTOCOL,
  TOOL_PROOF_SCHEMA,
  TOOL_SESSION_SCHEMA,
} from "../../../presenter/functionToolProof";
import { createTrustedShellSession } from "../../authority/trustedShellSession";
import { receiptPageResponse } from "../../../../test-support/functionToolReceipts";
import { ApiClientError } from "../../transport/apiClient";
import { FunctionToolProfileToolsChangedError } from "../../../contracts/functionTools/functionToolGrants";
import { createFunctionToolConversationHost } from "./functionToolRunClient";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";

const id = (n: number) =>
  `${String(n).padStart(8, "0")}-1111-4111-8111-111111111111`;
const ROOT = id(1),
  SESSION = id(2),
  TURN = id(3),
  JOB = id(4),
  RUN = id(5),
  CHILD = id(6),
  GENERATION = id(7),
  INITIAL = id(8),
  APPROVAL = id(9);
const PRESET = "preset_" + "1".repeat(32),
  REVISION = "rev_" + "2".repeat(32);
const ISSUED = "2026-09-08T10:00:00Z",
  NOW = "2026-09-08T10:01:00Z",
  EXPIRES = "2026-09-08T10:05:00Z";
const ROOT_BYTES = Buffer.alloc(32, 107);
const origin = "http://127.0.0.1:18873",
  scope = "app_home:/tmp/shell-tools-fixture";
const selection = {
  presetId: PRESET,
  presetRevision: REVISION,
  computerAllowance: 1,
  delegationLifetimeSeconds: 600,
};
const coordinates = { sessionId: SESSION, turnId: TURN };
const meta = {
  presenterSessionId: ROOT,
  actorId: "local.node.operator" as const,
  authorityScope: scope,
  shellOrigin: origin,
  issuedAt: ISSUED,
  expiresAt: "2026-09-08T10:10:00Z",
};
const descriptor = {
  schema_id: TOOL_SESSION_SCHEMA,
  schema_version: 1,
  job_id: JOB,
  presenter_session_id: CHILD,
  parent_presenter_session_id: ROOT,
  host_generation_id: GENERATION,
  actor_id: meta.actorId,
  authority_scope: scope,
  shell_origin: origin,
  issued_at: ISSUED,
  expires_at: EXPIRES,
};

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

async function fixture(parentMetadata = meta) {
  let initial = initialResponse();
  let operation = operationResponse();
  let delivered: unknown = { job_id: JOB, session: descriptor };
  let loseDecision = false;
  let submitResponse: ((body: Record<string, any>) => Promise<unknown>) | undefined;
  let receiptResponse: () => Promise<unknown> = async () => ({ state: "pending", submission: null });
  let initialReadResponse: (() => Promise<unknown>) | undefined;
  let initialDecisionResponse: (() => Promise<unknown>) | undefined;
  let retirement: unknown = {
    job_id: JOB,
    presenter_session_id: CHILD,
    retired: true,
  };
  const requests: {
    url: URL;
    method: string;
    body: Record<string, any>;
    headers: Headers;
    hasBody: boolean;
  }[] = [];
  const fetchImpl = vi.fn<typeof fetch>(async (input, options) => {
    const url = new URL(String(input));
    const method = options?.method ?? "GET";
    const body =
      options?.body === undefined ? {} : JSON.parse(String(options.body));
    requests.push({
      url,
      method,
      body,
      headers: new Headers(options?.headers),
      hasBody: options?.body !== undefined,
    });
    let value: unknown;
    if (method === "DELETE") {
      if (loseDecision) return new Response("unknown", { status: 503 });
      value = retirement;
    } else if (url.pathname.endsWith("/function-tool-turns"))
      value = submitResponse ? await submitResponse(body) : { turn: {
        ...turnResponse(), attachments: body.attachments ?? [],
        attachment_egress_confirmed: body.attachment_egress_confirmed ?? false,
        execution_profile: body.attachments?.length ? CONTEXTUAL_FUNCTION_TOOLS : TEXT_FUNCTION_TOOLS,
      }, duplicate: false };
    else if (url.pathname.endsWith("/function-tool-turns/submission")) value = await receiptResponse();
    else if (url.pathname.endsWith("/initial-consent")) value = initialReadResponse ? await initialReadResponse() : initial;
    else if (url.pathname.includes("/initial-consent/")) {
      if (loseDecision) throw new Error("synthetic lost acknowledgement");
      value = initialDecisionResponse ? await initialDecisionResponse() : {
        state: "initialized",
        challenge_id: INITIAL,
        job_id: JOB,
        run_id: RUN,
      };
    } else if (url.pathname.endsWith("/tool-receipts"))
      value = receiptPageResponse();
    else if (url.pathname.endsWith("/presenter-session")) value = delivered;
    else if (method === "GET") value = operation;
    else {
      if (loseDecision) return new Response("unknown", { status: 503 });
      value = {
        state: "approved",
        approval_id: APPROVAL,
        approval_revision: 2,
      };
    }
    if (value instanceof Response) return value;
    return new Response(JSON.stringify(value), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });
  const key = await crypto.subtle.importKey(
    "raw",
    ROOT_BYTES,
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const session = createTrustedShellSession(
    "synthetic-development-bearer",
    parentMetadata,
    key,
    {
      fetchImpl,
      apiBase: "http://127.0.0.1:18874",
      runtimeGenerationId: GENERATION,
    },
  );
  const ops = session.commands.bindAgenticView({
    moduleId: "agentic",
    viewId: "owner",
  }).functionTools!;
  const other = session.commands.bindAgenticView({
    moduleId: "agentic",
    viewId: "other",
  }).functionTools!;
  return {
    session,
    ops,
    other,
    requests,
    setSubmitResponse(handler: NonNullable<typeof submitResponse>) { submitResponse = handler; },
    setReceiptResponse(handler: typeof receiptResponse) { receiptResponse = handler; },
    setInitialReadResponse(handler: typeof initialReadResponse) { initialReadResponse = handler; },
    setInitialDecisionResponse(handler: typeof initialDecisionResponse) { initialDecisionResponse = handler; },
    async submit() {
      return ops.submit({
        ...selection,
        sessionId: SESSION,
        goalTextBlocks: ["Use the selected tool."],
      });
    },
    running() {
      initial = {
        ...initial,
        revision: 2,
        state: "running",
        job_id: JOB,
        run_id: RUN,
        tool_presenter_ready: true,
        prepare_result: null,
        rendering: null,
      };
    },
    finished() {
      initial = {
        ...initial,
        revision: 3,
        state: "finished",
        tool_presenter_ready: false,
        prepare_result: null,
        rendering: null,
      };
    },
    setInitial(value: typeof initial) {
      initial = value;
    },
    setOperation(value: typeof operation) {
      operation = value;
    },
    setDescriptor(value: unknown) {
      delivered = value;
    },
    setRetirement(value: unknown) {
      retirement = value;
    },
    loseDecision() {
      loseDecision = true;
    },
  };
}

describe("conversation-bound function-tool bridge", () => {
  test("known tool change is a proven rejection before submission and after retained receipt recovery", async () => {
    const f = await fixture();
    try {
      f.setSubmitResponse(async () => new Response('{"detail":"profile_tools_changed"}', { status: 409 }));
      await expect(f.submit()).rejects.toBeInstanceOf(FunctionToolProfileToolsChangedError);
      expect(await f.ops.recoverSubmission({ sessionId: SESSION })).toBeNull();
      f.setSubmitResponse(async () => new Response("unconfirmed", { status: 504 }));
      await expect(f.submit()).rejects.toMatchObject({ kind: "http", status: 504 });
      f.setReceiptResponse(async () => new Response('{"detail":"another_conflict"}', { status: 409 }));
      await expect(f.ops.recoverSubmission({ sessionId: SESSION })).rejects.toMatchObject({ status: 409, detailCode: undefined });
      f.setReceiptResponse(async () => new Response('{"detail":"profile_tools_changed"}', { status: 409 }));
      await expect(f.ops.recoverSubmission({ sessionId: SESSION })).rejects.toBeInstanceOf(FunctionToolProfileToolsChangedError);
      expect(await f.ops.recoverSubmission({ sessionId: SESSION })).toBeNull();
      expect(f.requests.filter((item) => item.method === "POST")).toHaveLength(2);
      expect(f.requests.filter((item) => item.url.pathname.endsWith("/submission"))).toHaveLength(2);
      await expect(f.ops.observeInitial(coordinates)).rejects.toThrow("unavailable");
    } finally { f.session.invalidate(); }
  });
  test.each(["pending", "initialized", "denied", "rejected"] as const)("a stale prepared observation after an initial %s receipt keeps observation open without replay or false uncertainty", async state => {
    const f = await fixture();
    try {
      await f.submit();
      await f.ops.observeInitial(coordinates);
      const gate = deferred<unknown>();
      f.setInitialReadResponse(() => gate.promise);
      const observing = f.ops.observeInitial(coordinates);
      f.setInitialDecisionResponse(async () => ({ state, challenge_id: INITIAL,
        job_id: state === "initialized" ? JOB : null, run_id: state === "initialized" ? RUN : null }));
      expect(await f.ops.decideInitial({ ...coordinates, reviewId: INITIAL, decision: state === "denied" ? "deny" : "approve" })).toBe(state);
      gate.resolve(initialResponse());
      expect(await observing).toMatchObject({ state: "prepared", review: null, jobId: null, runId: null, toolPresenterReady: false });
      const before = f.requests.length;
      await expect(f.ops.decideInitial({ ...coordinates, reviewId: INITIAL, decision: "approve" })).rejects.toThrow("unavailable");
      expect(f.requests).toHaveLength(before);
      f.setInitialReadResponse(undefined);
      f.running();
      expect(await f.ops.observeInitial(coordinates)).toMatchObject({ state: "running", jobId: JOB, runId: RUN });
    } finally { f.session.invalidate(); }
  });

  test("a repeated prepared review while its initial decision is in flight is suppressed without inventing uncertainty", async () => {
    const f = await fixture();
    try {
      await f.submit(); await f.ops.observeInitial(coordinates);
      const gate = deferred<unknown>();
      f.setInitialDecisionResponse(() => gate.promise);
      const deciding = f.ops.decideInitial({ ...coordinates, reviewId: INITIAL, decision: "approve" });
      expect(await f.ops.observeInitial(coordinates)).toMatchObject({ state: "prepared", review: null });
      const settled = expect(deciding).resolves.toBe("initialized");
      gate.resolve({ state: "initialized", challenge_id: INITIAL, job_id: JOB, run_id: RUN });
      await settled;
      expect(f.requests.filter(request => request.url.pathname.endsWith(`/${INITIAL}/approve`))).toHaveLength(1);
    } finally { f.session.invalidate(); }
  });

  test.each([
    ["unknown receipt", () => ({ state: "outcome_unknown", challenge_id: INITIAL, job_id: null, run_id: null })],
    ["missing initialized identities", () => ({ state: "initialized", challenge_id: INITIAL, job_id: null, run_id: null })],
    ["wrong challenge", () => ({ state: "initialized", challenge_id: id(40), job_id: JOB, run_id: RUN })],
    ["operation-only state", () => ({ state: "approved", challenge_id: INITIAL, job_id: JOB, run_id: RUN })],
    ["lost response", () => new Response("Unknown", { status: 503 })],
  ] as const)("%s keeps the initial decision uncertain and prevents replay", async (_label, value) => {
    const f = await fixture();
    try {
      await f.submit(); await f.ops.observeInitial(coordinates);
      f.setInitialDecisionResponse(async () => value());
      expect(await f.ops.decideInitial({ ...coordinates, reviewId: INITIAL, decision: "approve" })).toBe("outcome_unknown");
      expect(await f.ops.observeInitial(coordinates)).toMatchObject({ state: "outcome_unknown", review: null });
      await expect(f.ops.decideInitial({ ...coordinates, reviewId: INITIAL, decision: "approve" })).rejects.toThrow("unavailable");
      expect(f.requests.filter(request => request.url.pathname.endsWith(`/${INITIAL}/approve`))).toHaveLength(1);
    } finally { f.session.invalidate(); }
  });

  test("an initial receipt cannot replace an already observed Job and Run", async () => {
    const f = await fixture();
    try {
      await f.submit(); await f.ops.observeInitial(coordinates);
      const receipt = deferred<unknown>();
      f.setInitialDecisionResponse(() => receipt.promise);
      const deciding = f.ops.decideInitial({ ...coordinates, reviewId: INITIAL, decision: "approve" });
      f.running(); await f.ops.observeInitial(coordinates);
      receipt.resolve({ state: "initialized", challenge_id: INITIAL, job_id: id(40), run_id: RUN });
      expect(await deciding).toBe("outcome_unknown");
      expect(await f.ops.observeInitial(coordinates)).toMatchObject({ state: "running", jobId: JOB, runId: RUN });
    } finally { f.session.invalidate(); }
  });

  test("a received initial receipt cannot restore a cleared view's decision custody", async () => {
    const f = await fixture();
    try {
      await f.submit(); await f.ops.observeInitial(coordinates);
      f.setInitialDecisionResponse(async () => {
        f.ops.clear();
        return { state: "initialized", challenge_id: INITIAL, job_id: JOB, run_id: RUN };
      });
      expect(await f.ops.decideInitial({ ...coordinates, reviewId: INITIAL, decision: "approve" })).toBe("outcome_unknown");
      const before = f.requests.length;
      await expect(f.ops.observeInitial(coordinates)).rejects.toThrow("unavailable");
      expect(f.requests).toHaveLength(before);
    } finally { f.session.invalidate(); }
  });

  test("owns the explicit filter selection and rejects a changed stack before initial approval", async () => {
    const f = await fixture();
    try {
      const providers = ["example.response_filter"];
      await f.ops.submit({ ...selection, sessionId: SESSION, goalTextBlocks: ["Filter the response"], responseOperators: providers });
      expect(f.requests[0]!.body.response_construction.operator_provider_ids).toEqual(providers);
      const response = initialResponse();
      const prepared = response.prepare_result;
      for (const record of [prepared, prepared.challenge_packet, prepared.plan]) record.schema_id = record.schema_id.replace("sequential_function_tools_", "sequential_function_tools_constructed_");
      prepared.plan.response_construction = {
        schema_id: "agent.run.function_tools.response_construction.v1", schema_version: 1,
        selection: { schema_id: "agent.run.sequential.response_construction_selection.v1", schema_version: 1, operator_provider_ids: [...providers] },
        stages: [{ ordinal: 1, provider_id: providers[0] }],
        source_adapter_id: "agent.run.function_tools.response_source.v1",
        construction_port_id: "agent.run.function_tools.response.before_conversation.v1",
        gate_id: "agent.run.function_tools.conversation_response_gate.v1",
        sink_adapter_id: "agent.run.function_tools.conversation_response_sink.v1",
        disclosure_schema_id: "agent.run.function_tools.conversation_disclosure.v1",
        host_role_revision: "sha256:" + "a".repeat(64),
      };
      providers[0] = "example.substitute";
      f.setInitial(response);
      expect((await f.ops.observeInitial(coordinates)).review?.reviewId).toBe(INITIAL);
      prepared.plan.response_construction.selection.operator_provider_ids[0] = "example.substitute";
      await expect(f.ops.observeInitial(coordinates)).rejects.toThrow();
    } finally { f.session.invalidate(); }
  });

  test("submits exact read arguments and accepts the matching finite consent variant with Memory", async () => {
    const f = await fixture();
    try {
      const readRequests = [{ bindingId: id(30), maximumCallCount: 2, arguments: [{ document_id: "chosen" }] }];
      await f.ops.submit({ ...selection, sessionId: SESSION, goalTextBlocks: ["Read chosen document"], readRequests });
      expect(f.requests[0]!.body.read_requests).toEqual([{ binding_id: id(30), maximum_call_count: 2, arguments: [{ document_id: "chosen" }] }]);
      const response = initialResponse();
      const prepared = response.prepare_result;
      for (const record of [prepared, prepared.challenge_packet, prepared.plan]) record.schema_id = record.schema_id.replace("sequential_function_tools_", "sequential_function_tools_delegated_");
      prepared.plan.memory_mode = "bound";
      prepared.plan.function_tool_delegations = [{ binding_id: id(30), maximum_call_count: 2, requests: [{ schema_version: 1, document_id: "chosen" }], destination: "fixture.docs" }];
      f.setInitial(response);
      expect((await f.ops.observeInitial(coordinates)).review?.reviewId).toBe(INITIAL);
      readRequests[0]!.maximumCallCount = 9;
      expect((await f.ops.observeInitial(coordinates)).review?.reviewId).toBe(INITIAL);
      prepared.plan.function_tool_delegations[0].maximum_call_count = 3;
      await expect(f.ops.observeInitial(coordinates)).rejects.toThrow();
    } finally { f.session.invalidate(); }
  });

  test("sends exact imported attachment selectors only with explicit egress confirmation", async () => {
    const f = await fixture();
    const artifact = {
      artifactId: id(20), versionId: id(21), contentObjectId: "a".repeat(64),
      displayName: "context.txt", mediaType: "text/plain", contentSizeBytes: 7,
    };
    const options = { ...selection, sessionId: SESSION, goalTextBlocks: ["Read the attachment."], attachments: [artifact] };
    const before = f.requests.length;
    await expect(f.ops.submit(options)).rejects.toMatchObject({ kind: "invalid_request" });
    expect(f.requests).toHaveLength(before);
    const accepted = await f.ops.submit({ ...options, attachmentEgressConfirmed: true });
    expect(accepted.turn.attachments).toEqual([{ ...artifact, position: 1 }]);
    expect(f.requests.at(-1)?.body).toMatchObject({
      attachments: [{ position: 1, artifact_id: id(20), artifact_version_id: id(21),
        content_object_id: artifact.contentObjectId, display_name: "context.txt",
        media_type: "text/plain", size_bytes: 7 }],
      attachment_egress_confirmed: true,
    });
  });

  test("retirement fences an approval whose asynchronous signature has not dispatched", async () => {
    const f = await fixture();
    let release!: () => void;
    const gate = new Promise<void>((done) => {
      release = done;
    });
    try {
      await f.submit();
      f.running();
      await f.ops.observeInitial(coordinates);
      await f.ops.observeOperation(coordinates);
      const original = crypto.subtle.sign.bind(crypto.subtle);
      const signer = vi
        .spyOn(crypto.subtle, "sign")
        .mockImplementation(async (...args) => {
          const result = await original(...args);
          await gate;
          return result;
        });
      const approving = f.ops.decideOperation({
        ...coordinates,
        reviewId: APPROVAL,
        decision: "approve",
      });
      expect(await f.ops.retireToolPresenter(coordinates)).toBe("retired");
      release();
      expect(await approving).toBe("unavailable");
      expect(
        f.requests.some((request) =>
          request.url.pathname.endsWith(`/${APPROVAL}/approve`),
        ),
      ).toBe(false);
      signer.mockRestore();
    } finally {
      release();
      f.session.invalidate();
    }
  });
  test("retires only the owned child with a bodyless DELETE and never restores or repeats it", async () => {
    const f = await fixture();
    try {
      await f.submit();
      f.running();
      await f.ops.observeInitial(coordinates);
      await f.ops.observeOperation(coordinates);
      const before = f.requests.length;
      await expect(f.other.retireToolPresenter(coordinates)).rejects.toThrow();
      expect(f.requests).toHaveLength(before);
      expect(await f.ops.retireToolPresenter(coordinates)).toBe("retired");
      const command = f.requests.at(-1)!;
      expect(command.method).toBe("DELETE");
      expect(command.url.pathname).toBe(
        `/api/v1/agent-runs/${JOB}/function-tool-operation-approval/presenter-session/${CHILD}`,
      );
      expect(command.hasBody).toBe(false);
      expect(command.headers.get("Origin")).toBe(origin);
      expect(command.headers.get("Branespace-Presenter-Session-Id")).toBe(ROOT);
      expect(await f.ops.retireToolPresenter(coordinates)).toBe("unavailable");
      await expect(f.ops.observeOperation(coordinates)).rejects.toThrow();
      await expect(
        f.ops.decideOperation({
          ...coordinates,
          reviewId: APPROVAL,
          decision: "approve",
        }),
      ).rejects.toThrow();
      expect((await f.ops.observeInitial(coordinates)).toolPresenterReady).toBe(
        false,
      );
      expect(
        f.requests.filter((request) => request.method === "DELETE"),
      ).toHaveLength(1);
      expect(
        f.requests.filter((request) =>
          request.url.pathname.endsWith("/presenter-session"),
        ),
      ).toHaveLength(1);
    } finally {
      f.session.invalidate();
    }
  });

  test("lost or forged retirement receipts keep the local fence and never claim remote retirement", async () => {
    for (const forged of [false, true]) {
      const f = await fixture();
      try {
        await f.submit();
        f.running();
        await f.ops.observeInitial(coordinates);
        await f.ops.observeOperation(coordinates);
        if (forged)
          f.setRetirement({
            job_id: JOB,
            presenter_session_id: ROOT,
            retired: true,
          });
        else f.loseDecision();
        expect(await f.ops.retireToolPresenter(coordinates)).toBe(
          "outcome_unknown",
        );
        await expect(f.ops.observeOperation(coordinates)).rejects.toThrow();
        expect(await f.ops.retireToolPresenter(coordinates)).toBe(
          "unavailable",
        );
        expect(
          f.requests.filter((request) => request.method === "DELETE"),
        ).toHaveLength(1);
      } finally {
        f.session.invalidate();
      }
    }
  });
  test("a fresh view reads durable receipts without owning the original approval session", async () => {
    const f = await fixture();
    const response = receiptPageResponse();
    try {
      const query = {
        sessionId: response.session_id,
        turnId: response.turn_id,
      };
      expect(
        (await f.other.getTurnReceipts(query)).knownUnsuccessfulCount,
      ).toBe(1);
      expect(f.requests).toHaveLength(1);
      expect(f.requests[0]?.method).toBe("GET");
      expect(f.requests[0]?.url.pathname).toContain("/tool-receipts");
      await expect(f.other.observeOperation(query)).rejects.toThrow();
      expect(f.requests).toHaveLength(1);
      f.other.clear();
      await expect(f.other.getTurnReceipts(query)).rejects.toThrow();
      expect(f.requests).toHaveLength(1);
    } finally {
      f.session.invalidate();
    }
  });
  test.each([
    { issuedAt: "2026-09-08T10:00:00.000001Z" },
    { expiresAt: "2026-09-08T10:04:59.999999Z" },
    { issuedAt: "2026-02-31T10:00:00.000000Z" },
  ])("rejects an initial review outside its exact browser v2 parent interval: %j", async change => {
    const f = await fixture({ ...meta, issuedAt: meta.issuedAt.replace("Z", ".000000Z"),
      expiresAt: meta.expiresAt.replace("Z", ".000000Z"), ...change });
    try {
      await f.submit();
      await expect(f.ops.observeInitial(coordinates)).rejects.toThrow();
      expect(f.requests.some(request => request.url.pathname.includes(`/initial-consent/${INITIAL}/`))).toBe(false);
      expect(f.requests.some(request => request.url.pathname.endsWith("/presenter-session"))).toBe(false);
    } finally { f.session.invalidate(); }
  });

  test.each(["whole-second", "browser v2", "browser v2 capped expiry", "optional files v2"])("signs the exact initial and tool decisions with %s parent timestamps without exposing private material or crossing views", async format => {
    const f = await fixture(format !== "whole-second" ? {
      ...meta, issuedAt: meta.issuedAt.replace("Z", ".000000Z"),
      expiresAt: (format === "browser v2 capped expiry" ? EXPIRES : meta.expiresAt).replace("Z", ".000000Z"),
    } : meta);
    try {
      if (format === "optional files v2") {
        f.setSubmitResponse(async () => ({ turn: { ...turnResponse(), execution_profile: OPTIONAL_CONTEXT_FUNCTION_TOOLS }, duplicate: false }));
        const initial = initialResponse();
        initial.prepare_result.plan.execution_profile = OPTIONAL_CONTEXT_FUNCTION_TOOLS;
        f.setInitial(initial);
      }
      expect((await f.submit()).turn.turnId).toBe(TURN);
      const beforeForeign = f.requests.length;
      await expect(f.other.observeInitial(coordinates)).rejects.toThrow(
        "unavailable",
      );
      expect(f.requests).toHaveLength(beforeForeign);
      const prepared = await f.ops.observeInitial(coordinates);
      expect(prepared.review?.rendering).toBe("Core initial rendering\n");
      expect(JSON.stringify(prepared)).not.toMatch(
        /challenge_packet|challenge_token|presenter_nonce|presenter_session_key/,
      );
      expect(
        await f.ops.decideInitial({
          ...coordinates,
          reviewId: INITIAL,
          decision: "approve",
        }),
      ).toBe("initialized");
      const initial = f.requests.at(-1)!;
      const { mac: initialMac, ...initialUnsigned } =
        initial.body.presenter_proof;
      expect(initialUnsigned.target_kind).toBe("run_plan");
      expect(initialUnsigned.issued_at).toBe(ISSUED);
      expect(initialUnsigned.expires_at).toBe(EXPIRES);
      expect(initialMac).toBe(
        "hmac-sha256:" +
          createHmac("sha256", ROOT_BYTES)
            .update(canonicalJsonV1Bytes(initialUnsigned))
            .digest("hex"),
      );
      expect(initial.body.challenge_packet.challenge_id).toBe(INITIAL);
      expect(initial.headers.get("Origin")).toBe(origin);
      f.running();
      await f.ops.observeInitial(coordinates);
      const beforeBootstrap = f.requests.length;
      const pending = await f.ops.observeOperation(coordinates);
      expect(f.requests.slice(beforeBootstrap).map(request => ({ method: request.method, path: request.url.pathname }))).toEqual([
        { method: "POST", path: `/api/v1/agent-runs/${JOB}/function-tool-operation-approval/presenter-session` },
        { method: "GET", path: `/api/v1/agent-runs/${JOB}/function-tool-operation-approval` },
      ]);
      expect(pending.review?.reviewId).toBe(APPROVAL);
      expect(pending.review?.rendering).toBe(
        "Core exact tool request\nmessage: hello\n",
      );
      const beforeDecision = f.requests.length;
      await expect(
        f.other.decideOperation({
          ...coordinates,
          reviewId: APPROVAL,
          decision: "approve",
        }),
      ).rejects.toThrow("unavailable");
      expect(f.requests).toHaveLength(beforeDecision);
      expect(
        await f.ops.decideOperation({
          ...coordinates,
          reviewId: APPROVAL,
          decision: "approve",
        }),
      ).toBe("approved");
      const command = f.requests.at(-1)!;
      const { mac, ...unsigned } = command.body.presenter_proof;
      const childBytes = createHmac("sha256", ROOT_BYTES)
        .update(TOOL_KEY_PROTOCOL + "\0")
        .update(canonicalJsonV1Bytes(descriptor))
        .update(Buffer.from([1]))
        .digest();
      expect(mac).toBe(
        "hmac-sha256:" +
          createHmac("sha256", childBytes)
            .update(TOOL_PROOF_SCHEMA + "\0")
            .update(canonicalJsonV1Bytes(unsigned))
            .digest("hex"),
      );
      expect(command.body).toMatchObject({
        tool_presenter_session_id: CHILD,
        run_id: RUN,
        worker_generation: GENERATION,
        approval_revision: 1,
      });
      await expect(
        f.ops.decideOperation({
          ...coordinates,
          reviewId: APPROVAL,
          decision: "approve",
        }),
      ).rejects.toThrow("unavailable");
      expect(f.requests.at(-1)).toBe(command);
      expect(Object.keys(f.ops)).not.toEqual(
        expect.arrayContaining(["sign", "deriveKey", "key"]),
      );
      f.finished();
      await f.ops.observeInitial(coordinates);
      const afterTerminal = f.requests.length;
      await expect(f.ops.observeOperation(coordinates)).rejects.toThrow(
        "unavailable",
      );
      expect(f.requests).toHaveLength(afterTerminal);
    } finally {
      f.session.invalidate();
    }
  });

  test("rejects a mismatched initial plan and raw-key or foreign child delivery before signing", async () => {
    const f = await fixture();
    try {
      await f.submit();
      const wrong = initialResponse();
      wrong.prepare_result!.plan.saved_profile_revision =
        "rev_" + "f".repeat(32);
      f.setInitial(wrong);
      await expect(f.ops.observeInitial(coordinates)).rejects.toThrow(
        "unavailable",
      );
      await expect(
        f.ops.decideInitial({
          ...coordinates,
          reviewId: INITIAL,
          decision: "approve",
        }),
      ).rejects.toThrow("unavailable");
      f.running();
      await f.ops.observeInitial(coordinates);
      for (const change of [
        { presenter_session_key: "synthetic-secret" },
        { parent_presenter_session_id: CHILD },
      ]) {
        f.setDescriptor({ job_id: JOB, session: { ...descriptor, ...change } });
        await expect(f.ops.observeOperation(coordinates)).rejects.toThrow(
          "unavailable",
        );
      }
      expect(
        f.requests.filter((request) =>
          request.url.pathname.endsWith("/approve"),
        ),
      ).toEqual([]);
    } finally {
      f.session.invalidate();
    }
  });

  test("does not authorize modified rendering or retry a decision with a lost acknowledgement", async () => {
    const f = await fixture();
    try {
      await f.submit();
      f.running();
      await f.ops.observeInitial(coordinates);
      await f.ops.observeOperation(coordinates);
      f.setOperation({
        ...operationResponse(),
        rendering: "Uncommitted substituted request\n",
      });
      await expect(f.ops.observeOperation(coordinates)).rejects.toThrow(
        "unavailable",
      );
      await expect(
        f.ops.decideOperation({
          ...coordinates,
          reviewId: APPROVAL,
          decision: "approve",
        }),
      ).rejects.toThrow("unavailable");
      f.setOperation(operationResponse());
      await f.ops.observeOperation(coordinates);
      f.loseDecision();
      expect(
        await f.ops.decideOperation({
          ...coordinates,
          reviewId: APPROVAL,
          decision: "deny",
        }),
      ).toBe("outcome_unknown");
      const decisions = () =>
        f.requests.filter((request) => request.url.pathname.endsWith("/deny"));
      expect(decisions()).toHaveLength(1);
      const stillPending = await f.ops.observeOperation(coordinates);
      expect(stillPending.state).toBe("outcome_unknown");
      expect(stillPending.review).toBeNull();
      await expect(
        f.ops.decideOperation({
          ...coordinates,
          reviewId: APPROVAL,
          decision: "deny",
        }),
      ).rejects.toThrow("unavailable");
      expect(decisions()).toHaveLength(1);
    } finally {
      f.session.invalidate();
    }
  });

  test("clears view and root custody before any subsequent request", async () => {
    const f = await fixture();
    await f.submit();
    f.running();
    await f.ops.observeInitial(coordinates);
    await f.ops.observeOperation(coordinates);
    f.ops.clear();
    const before = f.requests.length;
    await expect(
      f.ops.decideOperation({
        ...coordinates,
        reviewId: APPROVAL,
        decision: "approve",
      }),
    ).rejects.toThrow("unavailable");
    f.session.invalidate();
    await expect(
      f.other.submit({
        ...selection,
        sessionId: SESSION,
        goalTextBlocks: ["after expiry"],
      }),
    ).rejects.toThrow("unavailable");
    expect(f.requests).toHaveLength(before);
  });
});

const submitOptions = () => ({ ...selection, sessionId: SESSION, goalTextBlocks: ["Use the selected tool."] });
const acceptedSubmission = () => ({
  turn: { ...turnResponse(), execution_profile: TEXT_FUNCTION_TOOLS }, duplicate: false,
});
const acceptedReceipt = () => ({ state: "accepted", submission: acceptedSubmission() });
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}
function recoveryFixture() {
  const client = {
    get: vi.fn<TrustedRouteClient["get"]>().mockImplementation(async () => acceptedReceipt()),
    post: vi.fn<TrustedRouteClient["post"]>().mockRejectedValue(new ApiClientError("Lost submission response.", "network")),
    postBinary: vi.fn<TrustedRouteClient["postBinary"]>(),
    put: vi.fn<TrustedRouteClient["put"]>(),
    delete: vi.fn<TrustedRouteClient["delete"]>(),
    postWithoutBody: vi.fn<TrustedRouteClient["postWithoutBody"]>(),
  };
  const current = vi.fn(() => ({ metadata: { ...meta }, generation: GENERATION }));
  const host = createFunctionToolConversationHost(client, {
    current, signInitial: vi.fn(), deriveKey: vi.fn(),
  });
  const attribution = { moduleId: "agentic", viewId: "same-attribution" };
  return { client, current, host, ops: host.bindView(attribution), other: host.bindView(attribution) };
}

describe("function-tool submission receipt recovery", () => {
  test("known tool change reply after presenter replacement cannot affect the new context", async () => {
    const f = recoveryFixture();
    const response = deferred<unknown>();
    f.client.post.mockImplementationOnce(async () => {
      await response.promise;
      throw new ApiClientError("fixed", "http", 409, "profile_tools_changed");
    });
    const submission = f.ops.submit(submitOptions());
    f.current.mockReturnValue({ metadata: { ...meta }, generation: id(99) });
    response.resolve(undefined);
    const error = await submission.catch((value: unknown) => value);
    expect(error).not.toBeInstanceOf(FunctionToolProfileToolsChangedError);
    expect(error).toMatchObject({ message: "Function-tool conversation control is unavailable." });
    expect(f.client.post).toHaveBeenCalledOnce();
    f.host.clear();
  });
  test("recovers a lost POST with its exact nonce and a bodyless GET, then owns the initial review once", async () => {
    const f = await fixture();
    try {
      const controller = new AbortController();
      f.setSubmitResponse(async () => { controller.abort(); throw new Error("Response wait stopped after acceptance."); });
      await expect(f.ops.submit({ ...submitOptions(), signal: controller.signal })).rejects.toMatchObject({ kind: "aborted" });
      const post = f.requests[0]!;
      await expect(f.submit()).rejects.toThrow("unavailable");
      expect(f.requests).toHaveLength(1);
      expect(await f.ops.recoverSubmission({ sessionId: SESSION })).toBeNull();
      await expect(f.submit()).rejects.toThrow("unavailable");
      f.setReceiptResponse(async () => acceptedReceipt());
      const result = await f.ops.recoverSubmission({ sessionId: SESSION });
      expect(result?.turn.turnId).toBe(TURN);
      expect(result?.duplicate).toBe(false);
      const reads = f.requests.slice(1);
      expect(reads).toHaveLength(2);
      for (const read of reads) {
        expect(read.method).toBe("GET");
        expect(read.url.pathname).toBe(`/api/v1/agent-sessions/${SESSION}/function-tool-turns/submission`);
        expect(read.url.search).toBe("");
        expect(read.hasBody).toBe(false);
        expect(read.headers.get("Idempotency-Key")).toBe(post.headers.get("Idempotency-Key"));
        expect(read.headers.get("Branespace-Presenter-Session-Id")).toBe(ROOT);
        expect(read.headers.get("Origin")).toBeNull();
      }
      expect(await f.ops.recoverSubmission({ sessionId: SESSION })).toBeNull();
      expect(f.requests).toHaveLength(3);
      await expect(f.other.observeInitial(coordinates)).rejects.toThrow("unavailable");
      expect((await f.ops.observeInitial(coordinates)).review?.reviewId).toBe(INITIAL);
      expect(f.requests.filter(request => request.method === "POST")).toHaveLength(1);
    } finally { f.session.invalidate(); }
  });

  test.each([400, 401, 403, 404, 409, 413, 422])("a definite HTTP %i rejection leaves no recoverable submission and permits a new explicit attempt", async status => {
    const f = recoveryFixture();
    f.client.post.mockRejectedValueOnce(new ApiClientError("Rejected.", "http", status));
    await expect(f.ops.submit(submitOptions())).rejects.toMatchObject({ status });
    expect(await f.ops.recoverSubmission({ sessionId: SESSION })).toBeNull();
    expect(f.client.get).not.toHaveBeenCalled();
    f.client.post.mockResolvedValueOnce(acceptedSubmission());
    expect((await f.ops.submit(submitOptions())).turn.turnId).toBe(TURN);
    expect(f.client.post).toHaveBeenCalledTimes(2);
    expect(f.client.post.mock.calls[0]![1].headers?.["Idempotency-Key"])
      .not.toBe(f.client.post.mock.calls[1]![1].headers?.["Idempotency-Key"]);
    f.host.clear();
  });

  test("invalid and pre-aborted requests dispatch nothing and leave no recoverable ghost", async () => {
    const f = recoveryFixture();
    await expect(f.ops.submit({ ...submitOptions(), computerAllowance: 0 })).rejects.toMatchObject({ kind: "invalid_request" });
    const controller = new AbortController(); controller.abort();
    await expect(f.ops.submit({ ...submitOptions(), signal: controller.signal })).rejects.toMatchObject({ kind: "invalid_request" });
    expect(await f.ops.recoverSubmission({ sessionId: SESSION })).toBeNull();
    expect(f.client.post).not.toHaveBeenCalled();
    expect(f.client.get).not.toHaveBeenCalled();
    f.host.clear();
    await expect(f.ops.submit(submitOptions())).rejects.toMatchObject({ kind: "invalid_request" });
    expect(f.client.post).not.toHaveBeenCalled();
  });

  test.each([408, 499])("ambiguous HTTP %i keeps nonce custody and reports an uncertain outcome", async status => {
    const f = recoveryFixture();
    f.client.post.mockRejectedValueOnce(new ApiClientError("Unclassified request outcome.", "http", status));
    await expect(f.ops.submit(submitOptions())).rejects.toMatchObject({ kind: "network", status });
    await expect(f.ops.submit(submitOptions())).rejects.toThrow("unavailable");
    expect((await f.ops.recoverSubmission({ sessionId: SESSION }))?.turn.turnId).toBe(TURN);
    expect(f.client.post).toHaveBeenCalledTimes(1);
    f.host.clear();
  });

  test("trusted host invalidation after a network failure retires pending custody instead of reattaching it", async () => {
    const f = await fixture();
    f.setSubmitResponse(async () => { throw new Error("Transport connection lost."); });
    await expect(f.submit()).rejects.toMatchObject({ kind: "network" });
    expect(f.session.isActive()).toBe(false);
    await expect(f.ops.recoverSubmission({ sessionId: SESSION })).rejects.toThrow("unavailable");
    await expect(f.other.recoverSubmission({ sessionId: SESSION })).rejects.toThrow("unavailable");
    expect(f.requests).toHaveLength(1);
  });

  test.each([503, 200])("a real HTTP %i unusable acknowledgment keeps the live presenter available for exact recovery", async status => {
    const f = await fixture();
    try {
      f.setSubmitResponse(async () => new Response(status === 503 ? "Unknown" : "{}", { status }));
      await expect(f.submit()).rejects.toThrow();
      expect(f.session.isActive()).toBe(true);
      f.setReceiptResponse(async () => acceptedReceipt());
      expect((await f.ops.recoverSubmission({ sessionId: SESSION }))?.turn.turnId).toBe(TURN);
      expect(f.requests.map(request => request.method)).toEqual(["POST", "GET"]);
    } finally { f.session.invalidate(); }
  });

  test.each([
    ["HTTP 503", () => Promise.reject(new ApiClientError("Unavailable.", "http", 503))],
    ["invalid JSON success", () => Promise.resolve({})],
    ["oversized success", () => Promise.reject(new ApiClientError("Too large.", "response_too_large", 202))],
  ] as const)("%s retains the exact uncertain POST until read recovery", async (_label, result) => {
    const f = recoveryFixture();
    f.client.post.mockImplementationOnce(result);
    await expect(f.ops.submit(submitOptions())).rejects.toThrow();
    await expect(f.ops.submit(submitOptions())).rejects.toThrow("unavailable");
    expect((await f.ops.recoverSubmission({ sessionId: SESSION }))?.turn.turnId).toBe(TURN);
    expect(f.client.post).toHaveBeenCalledTimes(1);
    f.host.clear();
  });

  test.each([
    ["extra field", () => ({ ...acceptedReceipt(), unexpected: true })],
    ["pending with a receipt", () => ({ state: "pending", submission: acceptedSubmission() })],
    ["accepted without receipt", () => ({ state: "accepted", submission: null })],
    ["wrong state", () => ({ state: "rejected", submission: null })],
    ["wrong session", () => { const value = acceptedReceipt(); value.submission.turn.session_id = id(40); return value; }],
    ["wrong profile", () => { const value = acceptedReceipt(); value.submission.turn.selection.preset_id = "preset_" + "b".repeat(32); return value; }],
    ["wrong revision", () => { const value = acceptedReceipt(); value.submission.turn.selection.preset_revision = "rev_" + "b".repeat(32); return value; }],
    ["duplicate receipt", () => { const value = acceptedReceipt(); value.submission.duplicate = true; return value; }],
  ] as const)("rejects %s without losing custody or allowing another POST", async (_label, value) => {
    const f = recoveryFixture();
    await expect(f.ops.submit(submitOptions())).rejects.toThrow();
    f.client.get.mockResolvedValueOnce(value());
    await expect(f.ops.recoverSubmission({ sessionId: SESSION })).rejects.toMatchObject({ kind: "invalid_json" });
    await expect(f.ops.observeInitial(coordinates)).rejects.toThrow("unavailable");
    await expect(f.ops.submit(submitOptions())).rejects.toThrow("unavailable");
    expect((await f.ops.recoverSubmission({ sessionId: SESSION }))?.turn.turnId).toBe(TURN);
    expect(f.client.post).toHaveBeenCalledTimes(1);
    f.host.clear();
  });

  test("failed receipt reads retain uncertainty, and no foreign view or session can look up its nonce", async () => {
    const f = recoveryFixture();
    await expect(f.ops.submit(submitOptions())).rejects.toThrow();
    expect(await f.other.recoverSubmission({ sessionId: SESSION })).toBeNull();
    await expect(f.ops.recoverSubmission({ sessionId: id(40) })).rejects.toThrow("unavailable");
    expect(f.client.get).not.toHaveBeenCalled();
    f.client.get.mockRejectedValueOnce(new ApiClientError("Owner unavailable.", "http", 503));
    await expect(f.ops.recoverSubmission({ sessionId: SESSION })).rejects.toMatchObject({ status: 503 });
    await expect(f.ops.submit(submitOptions())).rejects.toThrow("unavailable");
    expect((await f.ops.recoverSubmission({ sessionId: SESSION }))?.turn.turnId).toBe(TURN);
    expect(f.client.post).toHaveBeenCalledTimes(1);
    f.host.clear();
  });

  test("keeps the original immutable selection when the caller changes its request during a lost POST", async () => {
    const f = recoveryFixture();
    const gate = deferred<unknown>();
    f.client.post.mockReturnValueOnce(gate.promise);
    const options = submitOptions();
    const submitting = f.ops.submit(options);
    options.presetId = "preset_" + "b".repeat(32);
    options.presetRevision = "rev_" + "b".repeat(32);
    options.computerAllowance = 16;
    options.delegationLifetimeSeconds = 3600;
    const failed = expect(submitting).rejects.toMatchObject({ kind: "invalid_json" });
    gate.resolve({}); await failed;
    expect((await f.ops.recoverSubmission({ sessionId: SESSION }))?.turn.selection.presetId).toBe(PRESET);
    f.client.get.mockResolvedValueOnce(initialResponse());
    expect((await f.ops.observeInitial(coordinates)).review?.reviewId).toBe(INITIAL);
    f.host.clear();
  });

  test("cancels an abort-ignoring POST, recovers its receipt, and ignores the original late success", async () => {
    const f = recoveryFixture();
    const gate = deferred<unknown>();
    const controller = new AbortController();
    f.client.post.mockReturnValueOnce(gate.promise);
    const submitting = f.ops.submit({ ...submitOptions(), signal: controller.signal });
    expect(await f.ops.recoverSubmission({ sessionId: SESSION })).toBeNull();
    expect(f.client.get).not.toHaveBeenCalled();
    const stopped = expect(submitting).rejects.toMatchObject({ kind: "aborted" });
    controller.abort(); await stopped;
    expect((await f.ops.recoverSubmission({ sessionId: SESSION }))?.turn.turnId).toBe(TURN);
    f.ops.forgetTurn(coordinates);
    gate.resolve(acceptedSubmission()); await Promise.resolve(); await Promise.resolve();
    await expect(f.ops.observeInitial(coordinates)).rejects.toThrow("unavailable");
    expect(await f.ops.recoverSubmission({ sessionId: SESSION })).toBeNull();
    expect(f.client.get).toHaveBeenCalledTimes(1);
    expect(f.client.post).toHaveBeenCalledTimes(1);
    f.host.clear();
  });

  test("serializes receipt reads and ignores an aborted late result even when a new read succeeds", async () => {
    const f = recoveryFixture();
    await expect(f.ops.submit(submitOptions())).rejects.toThrow();
    const gate = deferred<unknown>();
    f.client.get.mockReturnValueOnce(gate.promise);
    const controller = new AbortController();
    const first = f.ops.recoverSubmission({ sessionId: SESSION, signal: controller.signal });
    await expect(f.ops.recoverSubmission({ sessionId: SESSION })).rejects.toThrow("unavailable");
    expect(f.client.get).toHaveBeenCalledTimes(1);
    const stopped = expect(first).rejects.toMatchObject({ kind: "aborted" });
    controller.abort(); await stopped;
    expect((await f.ops.recoverSubmission({ sessionId: SESSION }))?.turn.turnId).toBe(TURN);
    f.ops.forgetTurn(coordinates);
    gate.resolve(acceptedReceipt()); await Promise.resolve(); await Promise.resolve();
    await expect(f.ops.observeInitial(coordinates)).rejects.toThrow("unavailable");
    expect(f.client.get).toHaveBeenCalledTimes(2);
    f.host.clear();
  });

  test.each(["parent", "generation", "view", "host"] as const)("%s custody change fences an in-flight receipt and prevents later recovery", async change => {
    const f = recoveryFixture();
    await expect(f.ops.submit(submitOptions())).rejects.toThrow();
    const gate = deferred<unknown>();
    f.client.get.mockReturnValueOnce(gate.promise);
    const recovering = f.ops.recoverSubmission({ sessionId: SESSION });
    if (change === "parent") f.current.mockReturnValue({ metadata: { ...meta, presenterSessionId: CHILD }, generation: GENERATION });
    if (change === "generation") f.current.mockReturnValue({ metadata: { ...meta }, generation: id(40) });
    if (change === "view") f.ops.clear();
    if (change === "host") f.host.clear();
    const refused = expect(recovering).rejects.toThrow("unavailable");
    gate.resolve(acceptedReceipt()); await refused;
    await expect(f.ops.recoverSubmission({ sessionId: SESSION })).rejects.toThrow("unavailable");
    await expect(f.ops.observeInitial(coordinates)).rejects.toThrow("unavailable");
    expect(f.client.get).toHaveBeenCalledTimes(1);
    f.host.clear();
  });

  test("cannot adopt a turn already owned by another view", async () => {
    const f = recoveryFixture();
    f.client.post.mockResolvedValueOnce(acceptedSubmission());
    await f.other.submit(submitOptions());
    await expect(f.ops.submit(submitOptions())).rejects.toThrow();
    await expect(f.ops.recoverSubmission({ sessionId: SESSION })).rejects.toMatchObject({ kind: "invalid_json" });
    await expect(f.ops.observeInitial(coordinates)).rejects.toThrow("unavailable");
    await expect(f.ops.submit(submitOptions())).rejects.toThrow("unavailable");
    f.client.get.mockResolvedValueOnce(initialResponse());
    expect((await f.other.observeInitial(coordinates)).review?.reviewId).toBe(INITIAL);
    expect(f.client.post).toHaveBeenCalledTimes(2);
    f.host.clear();
  });

  test("unresolved submissions consume bounded custody, and clearing a view releases only its slot", async () => {
    const f = recoveryFixture();
    const views = Array.from({ length: 17 }, (_, index) => f.host.bindView({ moduleId: "agentic", viewId: String(index) }));
    for (const view of views.slice(0, 16)) await expect(view.submit(submitOptions())).rejects.toThrow();
    await expect(views[16]!.submit(submitOptions())).rejects.toMatchObject({ kind: "invalid_request" });
    expect(await views[16]!.recoverSubmission({ sessionId: SESSION })).toBeNull();
    expect(f.client.get).not.toHaveBeenCalled();
    expect(f.client.post).toHaveBeenCalledTimes(16);
    views[0]!.clear();
    await expect(views[16]!.submit(submitOptions())).rejects.toThrow("Lost submission response.");
    expect(f.client.post).toHaveBeenCalledTimes(17);
    expect((await views[1]!.recoverSubmission({ sessionId: SESSION }))?.turn.turnId).toBe(TURN);
    f.host.clear();
  });
});

function initialResponse(): any {
  return {
    revision: 1,
    state: "prepared",
    session_id: SESSION,
    turn_id: TURN,
    job_id: null,
    run_id: null,
    tool_presenter_ready: false,
    rendering: "Core initial rendering\n",
    prepare_result: {
      schema_id:
        "agent.run.prepare_result.sequential_function_tools_trusted_host.v1",
      schema_version: 1,
      plan_commitment: "hmac-sha256:" + "a".repeat(64),
      fingerprint: "a".repeat(16),
      challenge_packet: {
        schema_id:
          "agent.run.challenge_packet.sequential_function_tools_trusted_host.v1",
        schema_version: 1,
        challenge_id: INITIAL,
        challenge_token: "synthetic-fixture-token",
        safe_computer_resource_descriptor: {},
        prepare_request: {},
      },
      plan: {
        schema_id: "agent.run.plan.sequential_function_tools_trusted_host.v1",
        schema_version: 1,
        command_origin: "local.http",
        challenge_id: INITIAL,
        presenter_session_id: ROOT,
        host_generation_id: GENERATION,
        actor_id: meta.actorId,
        authority_scope: scope,
        saved_profile_id: PRESET,
        saved_profile_revision: REVISION,
        computer_allowance: 1,
        delegation_lifetime_seconds: 600,
        memory_mode: "disabled",
        execution_profile: TEXT_FUNCTION_TOOLS,
        issued_at: ISSUED,
        challenge_expires_at: EXPIRES,
        presenter_nonce: "A".repeat(43),
        request: {
          metadata: {
            "branespace.conversation_turn.v1": {
              turn_id: TURN,
              conversation_id: SESSION,
              preset_id: PRESET,
              preset_revision: REVISION,
            },
          },
        },
      },
    },
  };
}
function operationResponse() {
  const rendering = "Core exact tool request\nmessage: hello\n";
  return {
    job_id: JOB,
    presenter_session_id: CHILD,
    state: "pending",
    approval_revision: 1,
    approval_id: APPROVAL,
    rendering,
    approval: {
      schema_id: "agent.run.tool_operation_approval.v1",
      schema_version: 1,
      state: "prepared",
      revision: 1,
      approval_id: APPROVAL,
      challenge_id: id(10),
      job_id: JOB,
      run_id: RUN,
      presenter_session_id: CHILD,
      presenter_origin: "local.http",
      worker_generation: GENERATION,
      issued_at: ISSUED,
      deadline: EXPIRES,
      nonce: id(11),
      canonical_request_digest: "sha256:" + "c".repeat(64),
      trusted_rendering_digest:
        "sha256:" + createHash("sha256").update(rendering).digest("hex"),
    },
  };
}
function turnResponse() {
  return {
    turn_id: TURN,
    session_id: SESSION,
    state: "running",
    revision: 2,
    selection: {
      preset_id: PRESET,
      preset_revision: REVISION,
      preset_display_name: "Tool Profile",
      agent_provider_id: "fixture.agent",
      agent_provider_plugin_id: "fixture.agent",
      model_provider_id: "fixture.model",
      model_provider_plugin_id: "fixture.model",
      model_id: "fixture-model",
    },
    submitted_message_id: id(12),
    submitted_text_blocks: ["Use the selected tool."],
    submitted_content_error: null,
    attachments: [],
    attachment_egress_confirmed: false,
    output_message_id: null,
    output_text_blocks: [],
    output_content_error: null,
    output_artifacts: [],
    output_artifacts_error: null,
    agent_run_invocation_id: null,
    job_id: null,
    run_id: null,
    move_id: null,
    reason_code: "dispatch_started",
    reason: "Core started durable turn execution.",
    provider_failure_code: null,
    accepted_event_sequence: 40,
    latest_event_sequence: 41,
    created_at: ISSUED,
    updated_at: NOW,
    started_at: NOW,
    terminal_at: null,
  };
}
