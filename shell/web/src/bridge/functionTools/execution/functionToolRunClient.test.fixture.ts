import { createHash } from "node:crypto";
import { vi } from "vitest";

import { receiptPageResponse } from "../../../../test-support/functionToolReceipts";
import {
  CONTEXTUAL_FUNCTION_TOOLS,
  TEXT_FUNCTION_TOOLS,
} from "../../../contracts/functionTools/functionTools";
import { TOOL_SESSION_SCHEMA } from "../../../presenter/functionToolProof";
import { createTrustedShellSession } from "../../governance/authority/trustedShellSession";
import { ApiClientError } from "../../transport/apiClient";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import { createFunctionToolConversationHost } from "./functionToolRunClient";

export const id = (n: number) =>
  `${String(n).padStart(8, "0")}-1111-4111-8111-111111111111`;

export const ROOT = id(1),
  SESSION = id(2),
  TURN = id(3),
  JOB = id(4),
  RUN = id(5),
  CHILD = id(6),
  GENERATION = id(7),
  INITIAL = id(8),
  APPROVAL = id(9);

export const PRESET = "preset_" + "1".repeat(32),
  REVISION = "rev_" + "2".repeat(32);

export const ISSUED = "2026-09-08T10:00:00Z",
  NOW = "2026-09-08T10:01:00Z",
  EXPIRES = "2026-09-08T10:05:00Z";

export const ROOT_BYTES = Buffer.alloc(32, 107);

export const origin = "http://127.0.0.1:18873",
  scope = "app_home:/tmp/shell-tools-fixture";

export const selection = {
  presetId: PRESET,
  presetRevision: REVISION,
  computerAllowance: 1,
  delegationLifetimeSeconds: 600,
};

export const coordinates = { sessionId: SESSION, turnId: TURN };

export const meta = {
  presenterSessionId: ROOT,
  actorId: "local.node.operator" as const,
  authorityScope: scope,
  shellOrigin: origin,
  issuedAt: ISSUED,
  expiresAt: "2026-09-08T10:10:00Z",
};

export const descriptor = {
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

export async function fixture(parentMetadata = meta) {
  let initial = initialResponse();
  let operation = operationResponse();
  let artifact: unknown;
  let delivered: unknown = { job_id: JOB, session: descriptor };
  let loseDecision = false;
  let submitResponse: ((body: Record<string, any>) => Promise<unknown>) | undefined;
  let receiptResponse: () => Promise<unknown> = async () => ({ state: "pending", submission: null });
  let queueResponse: () => Promise<unknown> = async () => ({ control: { session_id: SESSION }, steering_turn_id: null, items: [] });
  let routingResponse: () => Promise<unknown> = async () => null;
  let scheduledResponse: () => Promise<unknown> = async () => new Response("not scheduled", { status: 409 });
  let initialReadResponse: (() => Promise<unknown>) | undefined;
  let initialDecisionResponse: (() => Promise<unknown>) | undefined;
  let operationDecisionResponse: (() => Promise<unknown>) | undefined;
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
    else if (url.pathname.startsWith("/api/v1/scheduled-tasks/presentation/")) value = await scheduledResponse();
    else if (url.pathname.endsWith("/inputs")) value = await queueResponse();
    else if (url.pathname.endsWith("/routing-turns/submission")) value = await routingResponse();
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
    else if (url.pathname.endsWith("/computer-artifact-approval")) value = artifact;
    else if (method === "GET") value = operation;
    else {
      if (loseDecision) return new Response("unknown", { status: 503 });
      value = operationDecisionResponse ? await operationDecisionResponse() : {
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
    setQueueResponse(handler: typeof queueResponse) { queueResponse = handler; },
    setRoutingResponse(handler: typeof routingResponse) { routingResponse = handler; },
    setScheduledResponse(handler: typeof scheduledResponse) { scheduledResponse = handler; },
    setInitialReadResponse(handler: typeof initialReadResponse) { initialReadResponse = handler; },
    setInitialDecisionResponse(handler: typeof initialDecisionResponse) { initialDecisionResponse = handler; },
    setOperationDecisionResponse(handler: typeof operationDecisionResponse) { operationDecisionResponse = handler; },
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
    setArtifact(value: unknown) { artifact = value; },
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

export const submitOptions = () => ({ ...selection, sessionId: SESSION, goalTextBlocks: ["Use the selected tool."] });

export const acceptedSubmission = () => ({
  turn: { ...turnResponse(), execution_profile: TEXT_FUNCTION_TOOLS }, duplicate: false,
});

export const acceptedReceipt = () => ({ state: "accepted", submission: acceptedSubmission() });

export function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}

export function recoveryFixture() {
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

export function initialResponse(): any {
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

export function operationResponse() {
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

export function turnResponse() {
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
