import { afterEach, describe, expect, test, vi } from "vitest";

import type { TrustedRouteClient } from "./trustedRouteClient";
import {
  agenticRuntimeOperations,
  createAgenticHostOperations,
} from "./agenticClient";
import { ApiClientError } from "./apiClient";

const AGENT_PROVIDER = "ai.branespace.agent.default";
const MODEL_PROVIDER = "ai.branespace.model.default";
const MODEL_ID = "local-model:latest";

describe("Agentic Core HTTP adapter", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  test("reads only active handled providers from the real runtime projection", async () => {
    const fetchMock = vi.fn<typeof fetch>(async () =>
      jsonResponse({
        started: true,
        lifecycle_error: null,
        activation_error: null,
        active_providers: [
          provider(AGENT_PROVIDER, "ai.branespace.agent", "agent.run", true),
          provider(MODEL_PROVIDER, "ai.branespace.model", "model.infer", true),
          provider("ai.branespace.stale", "ai.branespace.model", "model.infer", false),
          provider("ai.branespace.other", "ai.branespace.other", "memory.recall", true),
        ],
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const catalog = await agenticRuntimeOperations.listProviders();

    expect(catalog.agentProviders.map((item) => item.providerId)).toEqual([
      AGENT_PROVIDER,
    ]);
    expect(catalog.modelProviders.map((item) => item.providerId)).toEqual([
      MODEL_PROVIDER,
    ]);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/plugins/runtime",
      expect.objectContaining({ cache: "no-store", credentials: "omit" }),
    );
  });

  test("binds view attribution and submits the exact model-only command once", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async (path) => {
      if (path.startsWith("/api/v1/model-provider-options/")) {
        return modelOptions();
      }
      throw new Error(`unexpected GET ${path}`);
    });
    const post = vi.fn<TrustedRouteClient["post"]>(async () =>
      completedSubmission(),
    );
    const host = createAgenticHostOperations(routeClient(get, post));
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "2aaaaaaa-0000-0000-8000-000000000002",
    });

    const options = await operations.listModelOptions(MODEL_PROVIDER);
    const submission = await operations.submitModelOnlyRun({
      intent: {
        agentProviderId: AGENT_PROVIDER,
        modelProviderId: MODEL_PROVIDER,
        modelId: MODEL_ID,
        goal: "Use the real Core route.",
      },
    });

    expect(options.dataEgressClass).toBe("local_only");
    expect(options.options).toEqual([
      { modelId: MODEL_ID, availability: "available" },
    ]);
    expect(submission.state).toBe("received");
    expect(submission.result?.resultState).toBe("completed");
    expect(submission.result?.output).toEqual(["real model output"]);
    expect(post).toHaveBeenCalledTimes(1);
    const [path, request] = post.mock.calls[0] ?? [];
    expect(path).toBe("/api/v1/agent-runs");
    expect(request?.acceptedStatuses).toEqual([409]);
    expect(request?.headers?.["Idempotency-Key"]).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
    );
    expect(request?.body).toEqual({
      agent_provider_id: AGENT_PROVIDER,
      model_provider_id: MODEL_PROVIDER,
      model_id: MODEL_ID,
      request: {
        schema_version: 1,
        goal: [{ type: "text", text: "Use the real Core route." }],
        metadata: {},
      },
    });
    host.clear();
  });

  test("classifies a lost command response as uncertain and never retries", async () => {
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockRejectedValue(new ApiClientError("lost response", "network"));
    const host = createAgenticHostOperations(
      routeClient(vi.fn(), post),
    );
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-one",
    });

    const submission = await operations.submitModelOnlyRun({
      intent: {
        agentProviderId: AGENT_PROVIDER,
        modelProviderId: MODEL_PROVIDER,
        modelId: MODEL_ID,
        goal: "Do not retry this automatically.",
      },
    });

    expect(submission).toMatchObject({
      state: "outcome_unknown",
      result: null,
    });
    expect(post).toHaveBeenCalledTimes(1);
    await Promise.resolve();
    expect(post).toHaveBeenCalledTimes(1);
    host.clear();
  });

  test("reconstructs bounded model-only lifecycle evidence from events and inspection", async () => {
    const jobId = "job-1";
    const get = vi.fn<TrustedRouteClient["get"]>(async (path) => {
      if (path === "/api/v1/events?after_sequence=0&limit=100") {
        return {
          app_home: "/not-rendered",
          database_error: null,
          after_sequence: 0,
          limit: 100,
          returned_count: 1,
          invalid_event_count: 0,
          events: [
            {
              sequence: 17,
              id: "event-17",
              event_type: "kernel.job.created",
              actor_id: "local.node.operator",
              source: "kernel.runtime",
              payload: {
                job_id: jobId,
                job_type: "agent.run.v1",
                state: "queued",
                payload: {
                  execution_profile: "agent.run.single_move.model_only.v1",
                  payload_persisted: false,
                  response_data_persisted: false,
                },
              },
              created_at: "2026-08-19T10:00:00Z",
            },
          ],
          invalid_events: [],
        };
      }
      if (path === `/api/v1/agent-runs/${jobId}`) {
        return legacyInspection(jobId);
      }
      throw new Error(`unexpected GET ${path}`);
    });
    const host = createAgenticHostOperations(routeClient(get, vi.fn()));
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-one",
    });

    const history = await operations.listDurableModelOnlyRuns();

    expect(history).toEqual({
      runs: [
        expect.objectContaining({
          jobId,
          inspectionState: "completed",
          jobState: "completed",
          runState: "completed",
          moveState: "completed",
        }),
      ],
      scannedThroughSequence: 17,
      historyTruncated: false,
    });
    expect(get).toHaveBeenCalledTimes(2);
    host.clear();
  });
});

function routeClient(
  get: TrustedRouteClient["get"],
  post: TrustedRouteClient["post"],
): TrustedRouteClient {
  return {
    get,
    post,
    put: vi.fn(),
    delete: vi.fn(),
    postWithoutBody: vi.fn(),
  };
}

function provider(
  providerId: string,
  pluginId: string,
  capabilityName: string,
  handlerRegistered: boolean,
) {
  return {
    provider_id: providerId,
    provider_plugin_id: pluginId,
    capability_name: capabilityName,
    risk_class: "high",
    handler_registered: handlerRegistered,
  };
}

function modelOptions() {
  return {
    state: "ready",
    reason: null,
    requested_provider_id: MODEL_PROVIDER,
    provider_id: MODEL_PROVIDER,
    provider_plugin_id: "ai.branespace.model",
    capability_name: "model.infer",
    provider_class: "local_process",
    data_egress_class: "local_only",
    connection_type_id: null,
    provider_artifact_digest: null,
    options: [
      {
        model_id: MODEL_ID,
        availability: "available",
        vector_space_digest: null,
        vector_space: null,
      },
    ],
  };
}

function completedSubmission() {
  return {
    command_name: "kernel.agent_runs.invoke",
    command_origin: "local.http",
    initiator_kind: "local_operator",
    initiator_id: "local.node.operator",
    capability_name: "agent.run",
    requested_agent_provider_id: AGENT_PROVIDER,
    requested_model_provider_id: MODEL_PROVIDER,
    selected_model_id: MODEL_ID,
    result_state: "completed",
    result_reason: "agent run completed.",
    idempotency_state: "reserved",
    idempotency_reason: "reserved",
    idempotency_record_state: "completed",
    idempotency_failure_category: null,
    idempotency_failure_reason: null,
    invocation_state: "succeeded",
    invocation_reason: "agent run completed.",
    agent_run_invocation_id: "agent-invocation-1",
    job_id: "job-1",
    run_id: "run-1",
    move_id: "move-1",
    child_model_invocation_id: "model-invocation-1",
    response: {
      schema_version: 1,
      job_id: "job-1",
      run_id: "run-1",
      move_id: "move-1",
      output: [{ type: "text", text: "real model output" }],
    },
    trace_event_id: "trace-event-1",
    trace_event_sequence: 42,
  };
}

function legacyInspection(jobId: string) {
  return {
    app_home: "/not-rendered",
    job_id: jobId,
    inspection_state: "completed",
    inspection_reason: "agent run completed with canonical durable facts.",
    agent_run_invocation_id: "agent-invocation-1",
    run_id: "run-1",
    move_id: "move-1",
    child_model_invocation_id: "model-invocation-1",
    job_state: "completed",
    run_state: "completed",
    move_state: "completed",
    relation_id: "relation-1",
    outer_trace_event_id: "trace-event-1",
    failure_closure_event_id: null,
    errors: [],
  };
}

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}
