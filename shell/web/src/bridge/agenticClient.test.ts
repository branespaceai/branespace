import { afterEach, describe, expect, test, vi } from "vitest";

import type { TrustedRouteClient } from "./trustedRouteClient";
import {
  agenticRuntimeOperations,
  createAgenticHostOperations,
} from "./agenticClient";
import {
  getAgentSession,
  getAgentSessionTurn,
} from "./agentSessionClient";
import { ApiClientError } from "./apiClient";
import { parseModelOnlyRunAuthority } from "./agenticProfileProjections";

const AGENT_PROVIDER = "ai.branespace.agent.default";
const MODEL_PROVIDER = "ai.branespace.model.default";
const EMBEDDING_PROVIDER = "ai.branespace.embedding.default";
const MODEL_ID = "local-model:latest";
const EMBEDDING_MODEL_ID = "pplx-embed-context-v1-4b";
const VECTOR_SPACE_DIGEST = `sha256:${"b".repeat(64)}`;
const PRESET_ID = `preset_${"a".repeat(32)}`;
const PRESET_REVISION = `rev_${"c".repeat(32)}`;
const SESSION_ID = "3aaaaaaa-0000-4000-8000-000000000003";
const TURN_ID = "4aaaaaaa-0000-4000-8000-000000000004";
const SESSION_EXECUTION_PROFILE =
  "agent.run.single_move.conversation_history.model_only.v1" as const;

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
          provider(EMBEDDING_PROVIDER, "ai.branespace.enterprise", "model.embed", true),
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
    expect(catalog.embeddingProviders.map((item) => item.providerId)).toEqual([
      EMBEDDING_PROVIDER,
    ]);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/plugins/runtime",
      expect.objectContaining({ cache: "no-store", credentials: "omit" }),
    );
  });

  test("binds view attribution and submits the exact model-only command once", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async (path) => {
      if (path.startsWith("/api/v1/model-provider-options/")) {
        return path.includes(encodeURIComponent(EMBEDDING_PROVIDER))
          ? embeddingModelOptions()
          : modelOptions();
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
    const embeddingOptions = await operations.listEmbeddingModelOptions(
      EMBEDDING_PROVIDER,
    );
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
    expect(embeddingOptions.options).toEqual([
      {
        modelId: EMBEDDING_MODEL_ID,
        availability: "available",
        vectorSpaceDigest: VECTOR_SPACE_DIGEST,
        dimensions: 2_560,
      },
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

  test("creates, submits, and restores a durable Agentic session through Core", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async (path) => {
      if (path === "/api/v1/agent-sessions?limit=100") {
        return { sessions: [sessionSummaryResponse()] };
      }
      if (
        path ===
        `/api/v1/agent-sessions/${SESSION_ID}?limit=100`
      ) {
        return sessionResponse();
      }
      throw new Error(`unexpected GET ${path}`);
    });
    const post = vi.fn<TrustedRouteClient["post"]>(async (path) => {
      if (path === "/api/v1/agent-sessions") {
        return { session: sessionSummaryResponse(), duplicate: false };
      }
      if (path === `/api/v1/agent-sessions/${SESSION_ID}/turns`) {
        return { turn: sessionTurnResponse(), duplicate: false };
      }
      throw new Error(`unexpected POST ${path}`);
    });
    const host = createAgenticHostOperations(routeClient(get, post));
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-durable-session",
    });

    const catalog = await operations.listAgentSessions?.({ limit: 100 });
    const created = await operations.createAgentSession?.();
    const restored = await operations.getAgentSession?.({ sessionId: SESSION_ID });
    const accepted = await operations.submitAgentSessionTurn?.({
      sessionId: SESSION_ID,
      presetId: PRESET_ID,
      presetRevision: PRESET_REVISION,
      modelId: MODEL_ID,
      goalTextBlocks: ["Continue even if this browser closes."],
      attachments: [importedArtifact()],
      attachmentEgressConfirmed: true,
    });

    expect(catalog?.sessions[0]).toMatchObject({
      sessionId: SESSION_ID,
      activeTurnState: "running",
    });
    expect(created?.session.sessionId).toBe(SESSION_ID);
    expect(restored?.turns[0]).toMatchObject({
      turnId: TURN_ID,
      state: "running",
      submittedTextBlocks: ["Continue even if this browser closes."],
    });
    expect(accepted?.turn.turnId).toBe(TURN_ID);
    const createRequest = post.mock.calls.find(([path]) => path === "/api/v1/agent-sessions")?.[1];
    const turnRequest = post.mock.calls.find(([path]) => path.endsWith("/turns"))?.[1];
    expect(createRequest?.headers?.["Idempotency-Key"]).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
    );
    expect(turnRequest?.headers?.["Idempotency-Key"]).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
    );
    expect(turnRequest?.body).toEqual({
      preset_id: PRESET_ID,
      preset_revision: PRESET_REVISION,
      model_id: MODEL_ID,
      goal: [{ type: "text", text: "Continue even if this browser closes." }],
      attachments: [
        {
          position: 1,
          artifact_id: `brane_${"e".repeat(32)}`,
          artifact_version_id: `brane_${"f".repeat(32)}`,
          content_object_id: "a".repeat(64),
          display_name: "workspace.png",
          media_type: "image/png",
          size_bytes: 4,
        },
      ],
      attachment_egress_confirmed: true,
    });
    host.clear();
  });

  test("waits on the bounded metadata-only canonical corpus revision route", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async () => ({
      revision: 42,
      changed: true,
    }));
    const host = createAgenticHostOperations(routeClient(get, vi.fn()));
    const controller = new AbortController();

    const observation = await host.operations.sessionWorkspace
      ?.waitForAgentSessionCorpusRevision({
        afterRevision: 41,
        waitMilliseconds: 15_000,
        signal: controller.signal,
      });

    expect(observation).toEqual({ revision: 42, changed: true });
    expect(get).toHaveBeenCalledWith(
      "/api/v1/agent-sessions/corpus-revision?after_revision=41&wait_ms=15000",
      {
        signal: controller.signal,
        maxResponseBytes: 1_024,
      },
    );
    host.clear();
  });

  test("rejects a contradictory canonical corpus revision projection", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async () => ({
      revision: 41,
      changed: true,
    }));
    const host = createAgenticHostOperations(routeClient(get, vi.fn()));

    await expect(
      host.operations.sessionWorkspace?.waitForAgentSessionCorpusRevision({
        afterRevision: 41,
        waitMilliseconds: 0,
      }),
    ).rejects.toThrow(
      "Agent session corpus revision result is inconsistent.",
    );
    host.clear();
  });

  test("reads one exact durable turn through its bounded Core route", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async () =>
      sessionTurnResponse(),
    );

    const turn = await getAgentSessionTurn(routeClient(get, vi.fn()), {
      sessionId: SESSION_ID,
      turnId: TURN_ID,
    });

    expect(turn).toMatchObject({
      sessionId: SESSION_ID,
      turnId: TURN_ID,
      submittedMessageId: "5aaaaaaa-0000-4000-8000-000000000005",
    });
    expect(get).toHaveBeenCalledWith(
      `/api/v1/agent-sessions/${SESSION_ID}/turns/${TURN_ID}`,
      { signal: undefined, maxResponseBytes: 2_097_152 },
    );
  });

  test("rejects an exact-turn response whose canonical identity mismatches the request", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async () => ({
      ...sessionTurnResponse(),
      turn_id: "4bbbbbbb-0000-4000-8000-000000000004",
    }));

    await expect(
      getAgentSessionTurn(routeClient(get, vi.fn()), {
        sessionId: SESSION_ID,
        turnId: TURN_ID,
      }),
    ).rejects.toThrow(
      "Agent session turn identity does not match the request.",
    );
  });

  test("parses only the closed nullable provider failure code contract", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async () => ({
      ...sessionResponse(),
      turns: [
        {
          ...sessionTurnResponse(),
          provider_failure_code: "timeout",
        },
      ],
    }));

    const restored = await getAgentSession(routeClient(get, vi.fn()), {
      sessionId: SESSION_ID,
    });

    expect(restored.turns[0]?.providerFailureCode).toBe("timeout");
  });

  test("rejects an unknown provider failure code from the session projection", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async () => ({
      ...sessionResponse(),
      turns: [
        {
          ...sessionTurnResponse(),
          provider_failure_code: "request req_secret_123 failed",
        },
      ],
    }));

    await expect(
      getAgentSession(routeClient(get, vi.fn()), { sessionId: SESSION_ID }),
    ).rejects.toThrow("Provider failure code is invalid.");
  });

  test("parses exact Core live activity without turning deltas into durable messages", async () => {
    const stream = vi.fn<NonNullable<TrustedRouteClient["stream"]>>(
      async (_path, options) => {
        options.onEvent({
          event: "activity",
          id: `activity.${TURN_ID}.1`,
          data: JSON.stringify({
            session_id: SESSION_ID,
            turn_id: TURN_ID,
            sequence: 1,
            timestamp: "2026-08-23T10:00:00.000Z",
            kind: "output_text_delta",
            source_class: "model",
            payload: { text: "real provider delta" },
          }),
        });
      },
    );
    const host = createAgenticHostOperations(
      routeClient(vi.fn(), vi.fn(), vi.fn(), vi.fn(), vi.fn(), stream),
    );
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-live-activity",
    });
    const onSnapshot = vi.fn();
    const onActivity = vi.fn();

    await operations.streamAgentSession?.({
      sessionId: SESSION_ID,
      activityAfterByTurn: { [TURN_ID]: 4 },
      onSnapshot,
      onActivity,
    });

    expect(stream.mock.calls[0]?.[0]).toBe(
      `/api/v1/agent-sessions/${SESSION_ID}/stream?limit=100&activity_after=${encodeURIComponent(`${TURN_ID}:4`)}`,
    );
    expect(onSnapshot).not.toHaveBeenCalled();
    expect(onActivity).toHaveBeenCalledWith({
      sessionId: SESSION_ID,
      turnId: TURN_ID,
      sequence: 1,
      timestamp: "2026-08-23T10:00:00.000Z",
      kind: "output_text_delta",
      sourceClass: "model",
      payload: { text: "real provider delta" },
    });
    host.clear();
  });

  test("records a successful HTTP acceptance even when its projection is invalid", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>(async () => ({
      turn: { unexpected: true },
      duplicate: false,
    }));
    const host = createAgenticHostOperations(routeClient(vi.fn(), post));
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-invalid-accepted-projection",
    });

    await expect(
      operations.submitAgentSessionTurn?.({
        sessionId: SESSION_ID,
        presetId: PRESET_ID,
        presetRevision: PRESET_REVISION,
        modelId: MODEL_ID,
        goalTextBlocks: ["Reconcile this accepted turn."],
      }),
    ).rejects.toMatchObject({
      name: "ApiClientError",
      kind: "invalid_json",
      status: 202,
    });
    expect(post).toHaveBeenCalledTimes(1);
    host.clear();
  });

  test("reads a bounded provider-account model catalog through the trusted POST route", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>(async (path) => {
      if (path.startsWith("/api/v1/model-provider-account-catalog/")) {
        return providerAccountModels();
      }
      throw new Error(`unexpected POST ${path}`);
    });
    const host = createAgenticHostOperations(routeClient(vi.fn(), post));
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-account-models",
    });

    const catalog = await operations.listProviderAccountModels(MODEL_PROVIDER);

    expect(catalog).toMatchObject({
      state: "ready",
      requestedProviderId: MODEL_PROVIDER,
      providerId: MODEL_PROVIDER,
      models: [
        { modelId: "gpt-5.6", classification: "recommended" },
        { modelId: "gpt-4.1", classification: "adapter_supported" },
        {
          modelId: "text-embedding-3-small",
          classification: "account_available",
        },
      ],
    });
    expect(post).toHaveBeenCalledWith(
      `/api/v1/model-provider-account-catalog/${encodeURIComponent(MODEL_PROVIDER)}/query`,
      expect.objectContaining({
        acceptedStatuses: [503],
        body: { max_models: 256 },
        maxResponseBytes: 2_097_152,
      }),
    );
    host.clear();
  });

  test("imports bounded artifact bytes through the exact trusted binary route", async () => {
    const postBinary = vi
      .fn<TrustedRouteClient["postBinary"]>()
      .mockResolvedValue(artifactImportResponse());
    const host = createAgenticHostOperations(
      routeClient(vi.fn(), vi.fn(), vi.fn(), vi.fn(), postBinary),
    );
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-artifact-import",
    });
    const content = new Blob([new Uint8Array([0, 1, 2, 255])], {
      type: "image/png",
    });

    const outcome = await operations.importLocalArtifact({
      input: {
        content,
        displayName: "workspace.png",
        mediaType: "image/png",
      },
    });

    expect(outcome).toEqual({
      resultState: "completed",
      resultReason: "artifact import completed.",
      artifactId: `brane_${"e".repeat(32)}`,
      artifact: {
        artifactId: `brane_${"e".repeat(32)}`,
        versionId: `brane_${"f".repeat(32)}`,
        contentObjectId: "a".repeat(64),
        contentSizeBytes: 4,
        displayName: "workspace.png",
        mediaType: "image/png",
      },
    });
    expect(postBinary).toHaveBeenCalledTimes(1);
    const [path, request] = postBinary.mock.calls[0] ?? [];
    expect(path).toBe("/api/v1/artifact-imports");
    expect(request?.contentType).toBe(
      "application/vnd.branespace.artifact-import.v1",
    );
    expect(request?.acceptedStatuses).toEqual([202, 409]);
    expect(request?.headers?.["Idempotency-Key"]).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
    );
    const envelope = new Uint8Array(
      await (request?.body ?? new Blob()).arrayBuffer(),
    );
    const metadataLength = new DataView(
      envelope.buffer,
      envelope.byteOffset,
      4,
    ).getUint32(0, false);
    expect(
      JSON.parse(new TextDecoder().decode(envelope.slice(4, 4 + metadataLength))),
    ).toEqual({ display_name: "workspace.png", media_type: "image/png" });
    expect(Array.from(envelope.slice(4 + metadataLength))).toEqual([0, 1, 2, 255]);
    host.clear();
  });

  test("reads the default composition and manages only its exact model authorization", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async (path) => {
      if (path === "/api/v1/agent-run-composition-presets?limit=100") {
        return compositionPresets();
      }
      if (path.startsWith("/api/v1/agent-runs/model-authority?")) {
        return modelAuthority("inspect", "missing");
      }
      throw new Error(`unexpected GET ${path}`);
    });
    const put = vi.fn<TrustedRouteClient["put"]>(async () =>
      modelAuthority("grant", "active"),
    );
    const remove = vi.fn<TrustedRouteClient["delete"]>(async () =>
      modelAuthority("revoke", "revoked"),
    );
    const host = createAgenticHostOperations(
      routeClient(get, vi.fn(), put, remove),
    );
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-one",
    });
    const selection = {
      agentProviderId: AGENT_PROVIDER,
      expectedAgentProviderPluginId: "ai.branespace.agent",
      modelProviderId: MODEL_PROVIDER,
      expectedModelProviderPluginId: "ai.branespace.model",
      modelId: MODEL_ID,
      executionProfile: SESSION_EXECUTION_PROFILE,
    };

    const catalog = await operations.listModelOnlyCompositionPresets();
    const inspected = await operations.inspectModelOnlyRunAuthority({ selection });
    const granted = await operations.grantModelOnlyRunAuthority({ selection });
    const revoked = await operations.revokeModelOnlyRunAuthority({ selection });

    expect(catalog.defaultPresetId).toBe(PRESET_ID);
    expect(catalog.presets[0]).toMatchObject({
      displayName: "Local model",
      modelId: MODEL_ID,
    });
    expect(inspected.state).toBe("missing");
    expect(granted.state).toBe("active");
    expect(revoked.state).toBe("revoked");
    expect(get.mock.calls[1]?.[0]).toContain(
      "agent_provider_id=ai.branespace.agent.default",
    );
    expect(get.mock.calls[1]?.[0]).toContain(
      `execution_profile=${SESSION_EXECUTION_PROFILE}`,
    );
    expect(put).toHaveBeenCalledWith(
      "/api/v1/agent-runs/model-authority",
      expect.objectContaining({
        body: {
          agent_provider_id: AGENT_PROVIDER,
          expected_agent_provider_plugin_id: "ai.branespace.agent",
          model_provider_id: MODEL_PROVIDER,
          expected_model_provider_plugin_id: "ai.branespace.model",
          model_id: MODEL_ID,
          execution_profile: SESSION_EXECUTION_PROFILE,
        },
      }),
    );
    expect(remove).toHaveBeenCalledTimes(1);
    expect(remove).toHaveBeenCalledWith(
      "/api/v1/agent-runs/model-authority",
      expect.objectContaining({
        body: expect.objectContaining({
          execution_profile: SESSION_EXECUTION_PROFILE,
        }),
      }),
    );
    expect(put.mock.calls[0]?.[1]?.headers).toBeUndefined();
    host.clear();
  });

  test("requires the exact history profile and both conjunctive grants", () => {
    const contextualProfile =
      "agent.run.single_move.conversation_history.contextual.v1" as const;
    const selection = {
      agentProviderId: AGENT_PROVIDER,
      expectedAgentProviderPluginId: "ai.branespace.agent",
      modelProviderId: MODEL_PROVIDER,
      expectedModelProviderPluginId: "ai.branespace.model",
      modelId: MODEL_ID,
      executionProfile: contextualProfile,
    };
    const exact = modelAuthority("inspect", "active", contextualProfile);

    expect(parseModelOnlyRunAuthority(exact, selection, "inspect")).toMatchObject({
      executionProfile: contextualProfile,
      conjunctionActive: true,
      requiredGrants: [
        { kind: "leaf_model", state: "active" },
        { kind: "conversation_history", state: "active" },
      ],
    });

    const invalid: unknown[] = [
      { ...exact, execution_profile: SESSION_EXECUTION_PROFILE },
      { ...exact, required_grants: exact.required_grants.slice(0, 1) },
      { ...exact, required_grants: [...exact.required_grants].reverse() },
      { ...exact, conjunction_active: false },
      { ...exact, binding_digest: `sha256:${"A".repeat(64)}` },
      {
        ...exact,
        required_grants: [
          exact.required_grants[0],
          {
            ...exact.required_grants[1],
            authority_scope_schema_id: "model.infer.authority_scope.v1",
          },
        ],
      },
    ];
    for (const value of invalid) {
      expect(() =>
        parseModelOnlyRunAuthority(value, selection, "inspect"),
      ).toThrow(TypeError);
    }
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
  put: TrustedRouteClient["put"] = vi.fn(),
  remove: TrustedRouteClient["delete"] = vi.fn(),
  postBinary: TrustedRouteClient["postBinary"] = vi.fn(),
  stream?: NonNullable<TrustedRouteClient["stream"]>,
): TrustedRouteClient {
  return {
    get,
    post,
    postBinary,
    put,
    delete: remove,
    postWithoutBody: vi.fn(),
    stream,
  };
}

function sessionSummaryResponse() {
  return {
    session_id: SESSION_ID,
    title: "Continue even if this browser closes.",
    created_at: "2026-08-22T10:00:00.000Z",
    updated_at: "2026-08-22T10:00:01.000Z",
    turn_count: 1,
    latest_turn_id: TURN_ID,
    latest_turn_state: "running",
    active_turn_id: TURN_ID,
    active_turn_state: "running",
    archived: false,
    revision: 2,
  };
}

function sessionTurnResponse() {
  return {
    turn_id: TURN_ID,
    session_id: SESSION_ID,
    state: "running",
    revision: 2,
    selection: {
      preset_id: PRESET_ID,
      preset_revision: PRESET_REVISION,
      preset_display_name: "Local model",
      agent_provider_id: AGENT_PROVIDER,
      agent_provider_plugin_id: "ai.branespace.agent",
      model_provider_id: MODEL_PROVIDER,
      model_provider_plugin_id: "ai.branespace.model",
      model_id: MODEL_ID,
    },
    submitted_message_id: "5aaaaaaa-0000-4000-8000-000000000005",
    submitted_text_blocks: ["Continue even if this browser closes."],
    submitted_content_error: null,
    attachments: [
      {
        position: 1,
        artifact_id: `brane_${"e".repeat(32)}`,
        artifact_version_id: `brane_${"f".repeat(32)}`,
        content_object_id: "a".repeat(64),
        display_name: "workspace.png",
        media_type: "image/png",
        size_bytes: 4,
      },
    ],
    attachment_egress_confirmed: true,
    output_message_id: null,
    output_text_blocks: [],
    output_content_error: null,
    agent_run_invocation_id: null,
    job_id: null,
    run_id: null,
    move_id: null,
    reason_code: "dispatch_started",
    reason: "Core started durable turn execution.",
    provider_failure_code: null,
    accepted_event_sequence: 40,
    latest_event_sequence: 41,
    created_at: "2026-08-22T10:00:00.000Z",
    updated_at: "2026-08-22T10:00:01.000Z",
    started_at: "2026-08-22T10:00:01.000Z",
    terminal_at: null,
  };
}

function sessionResponse() {
  return {
    session: sessionSummaryResponse(),
    turns: [sessionTurnResponse()],
    has_more: false,
    next_cursor: null,
  };
}

function artifactImportResponse() {
  return {
    command_name: "kernel.artifacts.import",
    command_origin: "local.http",
    result_state: "completed",
    result_reason: "artifact import completed.",
    idempotency_state: "reserved",
    idempotency_reason: "command idempotency key reserved.",
    idempotency_record_state: "completed",
    idempotency_failure_category: null,
    idempotency_failure_reason: null,
    artifact_id: `brane_${"e".repeat(32)}`,
    artifact: {
      artifact_id: `brane_${"e".repeat(32)}`,
      version_id: `brane_${"f".repeat(32)}`,
      content_object_id: "a".repeat(64),
      content_size_bytes: 4,
      artifact_version_relation_id: `relation_${"b".repeat(32)}`,
      version_content_relation_id: `relation_${"c".repeat(32)}`,
      display_name: "workspace.png",
      media_type: "image/png",
    },
  };
}

function importedArtifact() {
  return {
    artifactId: `brane_${"e".repeat(32)}`,
    versionId: `brane_${"f".repeat(32)}`,
    contentObjectId: "a".repeat(64),
    contentSizeBytes: 4,
    displayName: "workspace.png",
    mediaType: "image/png",
  };
}

function compositionPresets() {
  return {
    family: "agent.run.composition_preset.model_only.v1",
    execution_profile: "agent.run.single_move.model_only.v1",
    limit: 100,
    returned_count: 1,
    next_after_preset_id: null,
    default: {
      preset_id: PRESET_ID,
      preset_revision: PRESET_REVISION,
      set_at: "2026-08-21T10:00:00Z",
    },
    presets: [
      {
        family: "agent.run.composition_preset.model_only.v1",
        execution_profile: "agent.run.single_move.model_only.v1",
        preset_id: PRESET_ID,
        display_name: "Local model",
        agent_provider_id: AGENT_PROVIDER,
        agent_provider_plugin_id: "ai.branespace.agent",
        model_provider_id: MODEL_PROVIDER,
        model_provider_plugin_id: "ai.branespace.model",
        model_id: MODEL_ID,
        revision: PRESET_REVISION,
        status: "active",
        created_at: "2026-08-21T10:00:00Z",
        updated_at: "2026-08-21T10:00:00Z",
        deleted_at: null,
        availability: "available",
        availability_reason: null,
      },
    ],
  };
}

function providerAccountModels() {
  return {
    state: "ready",
    reason: null,
    requested_provider_id: MODEL_PROVIDER,
    provider_id: MODEL_PROVIDER,
    provider_plugin_id: "ai.branespace.model",
    capability_name: "model.infer",
    provider_class: "cloud_api",
    data_egress_class: "external_provider",
    connection_type_id: "ai.branespace.provider.openai.connection.account",
    provider_artifact_digest: `sha256:${"d".repeat(64)}`,
    models: [
      {
        model_id: "gpt-5.6",
        classification: "recommended",
        owned_by: "openai",
        created_at: 3,
      },
      {
        model_id: "gpt-4.1",
        classification: "adapter_supported",
        owned_by: "openai",
        created_at: 2,
      },
      {
        model_id: "text-embedding-3-small",
        classification: "account_available",
        owned_by: "openai",
        created_at: 1,
      },
    ],
  };
}

function modelAuthority(
  operation: "inspect" | "grant" | "revoke",
  state: "active" | "missing" | "revoked",
  executionProfile:
    | "agent.run.single_move.conversation_history.model_only.v1"
    | "agent.run.single_move.conversation_history.contextual.v1" =
    SESSION_EXECUTION_PROFILE,
) {
  return {
    operation,
    state,
    reason: `authority is ${state}`,
    agent_provider_id: AGENT_PROVIDER,
    agent_provider_plugin_id: "ai.branespace.agent",
    model_provider_id: MODEL_PROVIDER,
    model_provider_plugin_id: "ai.branespace.model",
    model_id: MODEL_ID,
    provider_class: "local_process",
    data_egress_class: "local_only",
    connection_type_id: null,
    caller_plugin_id: "ai.branespace.agent",
    capability_name: "model.infer",
    risk_class: "high",
    execution_profile: executionProfile,
    binding_digest: `sha256:${"1".repeat(64)}`,
    required_grants: [
      {
        kind: "leaf_model",
        state,
        authority_scope_schema_id: "model.infer.authority_scope.v1",
        authority_scope_digest: `sha256:${"2".repeat(64)}`,
      },
      {
        kind: "conversation_history",
        state,
        authority_scope_schema_id:
          "agent.run.conversation_history_egress_authority_scope.v1",
        authority_scope_digest: `sha256:${"3".repeat(64)}`,
      },
    ],
    conjunction_active: state === "active",
    already_granted: false,
    reactivated: false,
    grant_found: operation === "revoke",
    already_revoked: false,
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

function embeddingModelOptions() {
  return {
    state: "ready",
    reason: null,
    requested_provider_id: EMBEDDING_PROVIDER,
    provider_id: EMBEDDING_PROVIDER,
    provider_plugin_id: "ai.branespace.enterprise",
    capability_name: "model.embed",
    provider_class: "local_runtime",
    data_egress_class: "local_process",
    connection_type_id: "ai.example.enterprise.embedding",
    provider_artifact_digest: `sha256:${"a".repeat(64)}`,
    options: [
      {
        model_id: EMBEDDING_MODEL_ID,
        availability: "available",
        vector_space_digest: VECTOR_SPACE_DIGEST,
        vector_space: {
          schema_id: "model.embed.vector_space.v1",
          provider_id: EMBEDDING_PROVIDER,
          provider_plugin_id: "ai.branespace.enterprise",
          model_id: EMBEDDING_MODEL_ID,
          dimensions: 2_560,
        },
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
