import { createHash, createHmac, webcrypto } from "node:crypto";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { CONTEXTUAL_FUNCTION_TOOLS, TEXT_FUNCTION_TOOLS } from "../contracts/functionTools";
import { canonicalJsonV1Bytes } from "../presenter/canonicalJson";
import {
  TOOL_KEY_PROTOCOL,
  TOOL_PROOF_SCHEMA,
  TOOL_SESSION_SCHEMA,
} from "../presenter/functionToolProof";
import { createTrustedShellSession } from "./trustedShellSession";
import { receiptPageResponse } from "../../test-support/functionToolReceipts";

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

async function fixture() {
  let initial = initialResponse();
  let operation = operationResponse();
  let delivered: unknown = { job_id: JOB, session: descriptor };
  let loseDecision = false;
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
      value = { turn: {
        ...turnResponse(), attachments: body.attachments ?? [],
        attachment_egress_confirmed: body.attachment_egress_confirmed ?? false,
        execution_profile: body.attachments?.length ? CONTEXTUAL_FUNCTION_TOOLS : TEXT_FUNCTION_TOOLS,
      }, duplicate: false };
    else if (url.pathname.endsWith("/initial-consent")) value = initial;
    else if (url.pathname.includes("/initial-consent/")) {
      if (loseDecision) throw new Error("synthetic lost acknowledgement");
      value = {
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
    meta,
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
  test("signs the exact initial and tool decisions without exposing private material or crossing views", async () => {
    const f = await fixture();
    try {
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
      const pending = await f.ops.observeOperation(coordinates);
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
