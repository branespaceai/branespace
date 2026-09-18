import { afterEach, describe, expect, test, vi } from "vitest";

import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import {
  agenticRuntimeOperations,
  createAgenticHostOperations,
  type AgenticPresenterAuthority,
} from "./agenticClient";
import {
  deleteAgentSessionPermanently,
  getAgentSession,
  getAgentSessionArtifactContent,
  getAgentSessionTurn,
} from "./agentSessionClient";
import { ApiClientError } from "../transport/apiClient";
import { parseModelOnlyRunAuthority } from "./agenticProfileProjections";
import type {
  AgentSessionExecutionProfile,
  ModelOnlyRunAuthorityInput,
} from "../../contracts/agents/agentic";

const AGENT_PROVIDER = "ai.branespace.agent.default";
const MODEL_PROVIDER = "ai.branespace.model.default";
const EMBEDDING_PROVIDER = "ai.branespace.embedding.default";
const MODEL_ID = "local-model:latest";
const EMBEDDING_MODEL_ID = "pplx-embed-context-v1-4b";
const VECTOR_SPACE_DIGEST = `sha256:${"b".repeat(64)}`;
const PRESET_ID = `preset_${"a".repeat(32)}`;
const PRESET_REVISION = `rev_${"c".repeat(32)}`;
const SEQUENTIAL_PRESET_ID = `preset_${"d".repeat(32)}`;
const SEQUENTIAL_PRESET_REVISION = `rev_${"e".repeat(32)}`;
const SESSION_ID = "3aaaaaaa-0000-4000-8000-000000000003";
const TURN_ID = "4aaaaaaa-0000-4000-8000-000000000004";
const CHALLENGE_ID = "6aaaaaaa-0000-4000-8000-000000000006";
const APPROVAL_ID = "7aaaaaaa-0000-4000-8000-000000000007";
const ORIGINAL_PRESENTER_ID = "8aaaaaaa-0000-4000-8000-000000000008";
const CURRENT_PRESENTER_ID = "9aaaaaaa-0000-4000-8000-000000000009";
const APPROVAL_COMMITMENT = `hmac-sha256:${"a".repeat(64)}`;
const SESSION_EXECUTION_PROFILE =
  "agent.run.single_move.conversation_history.model_only.v1" as const;
const TOOL_EXECUTION_PROFILE =
  "agent.run.sequential.conversation_tools_trusted_host.v4" as const;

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

  test("rejects retired single-move artifact-authoring authority before HTTP", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>();
    const host = createAgenticHostOperations(routeClient(get, vi.fn()));
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-retired-session-profile",
    });

    for (const executionProfile of [
      "agent.run.single_move.conversation_artifacts.model_only.v1",
      "agent.run.single_move.conversation_artifacts.contextual.v1",
    ]) {
      await expect(
        operations.inspectModelOnlyRunAuthority({
          selection: {
            agentProviderId: AGENT_PROVIDER,
            expectedAgentProviderPluginId: "ai.branespace.agent",
            modelProviderId: MODEL_PROVIDER,
            expectedModelProviderPluginId: "ai.branespace.model",
            modelId: MODEL_ID,
            executionProfile: executionProfile as AgentSessionExecutionProfile,
          } as unknown as ModelOnlyRunAuthorityInput,
        }),
      ).rejects.toThrow("Agent Session execution profile is invalid.");
    }
    expect(get).not.toHaveBeenCalled();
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
    const host = createAgenticHostOperations(
      routeClient(get, post),
      currentPresenterAuthority(),
    );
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
      sequentialPresetId: SEQUENTIAL_PRESET_ID,
      sequentialPresetRevision: SEQUENTIAL_PRESET_REVISION,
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
    expect(turnRequest?.headers).toEqual({
      "Idempotency-Key": expect.stringMatching(
        /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
      ),
      "Branespace-Presenter-Session-Id": CURRENT_PRESENTER_ID,
    });
    expect(turnRequest?.body).not.toHaveProperty("run_defaults");
    expect(turnRequest?.body).toEqual({
      preset_id: PRESET_ID,
      preset_revision: PRESET_REVISION,
      sequential_preset_id: SEQUENTIAL_PRESET_ID,
      sequential_preset_revision: SEQUENTIAL_PRESET_REVISION,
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
    expect(JSON.stringify(turnRequest?.body)).not.toContain(
      CURRENT_PRESENTER_ID,
    );
    host.clear();
  });

  test("preserves ordinary trailing whitespace in a free-form session message", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>(async (path) => {
      if (path === `/api/v1/agent-sessions/${SESSION_ID}/turns`) {
        return { turn: sessionTurnResponse(), duplicate: false };
      }
      throw new Error(`unexpected POST ${path}`);
    });
    const host = createAgenticHostOperations(routeClient(vi.fn(), post));
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-free-form-message",
    });
    const message = "The C++ is one of the greatest programming languages. ";

    await operations.submitAgentSessionTurn?.({
      sessionId: SESSION_ID,
      presetId: PRESET_ID,
      presetRevision: PRESET_REVISION,
      modelId: MODEL_ID,
      goalTextBlocks: [message],
    });

    expect(post).toHaveBeenCalledWith(
      `/api/v1/agent-sessions/${SESSION_ID}/turns`,
      expect.objectContaining({
        headers: {
          "Idempotency-Key": expect.stringMatching(
            /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
          ),
        },
        body: expect.objectContaining({
          goal: [{ type: "text", text: message }],
        }),
      }),
    );
    host.clear();
  });

  test("classifies invalid local turn input before any HTTP dispatch", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>();
    const host = createAgenticHostOperations(
      routeClient(vi.fn(), post),
      currentPresenterAuthority(),
    );
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-invalid-local-message",
    });

    await expect(
      operations.submitAgentSessionTurn?.({
        sessionId: SESSION_ID,
        presetId: PRESET_ID,
        presetRevision: PRESET_REVISION,
        modelId: MODEL_ID,
        goalTextBlocks: [""],
      }),
    ).rejects.toMatchObject({
      name: "ApiClientError",
      kind: "invalid_request",
      status: undefined,
    });
    expect(post).not.toHaveBeenCalled();
    host.clear();
  });

  test("captures ordinary Agent limits once without looking up mutable saved defaults", async () => {
    let finish!: (value: unknown) => void;
    const post = vi.fn<TrustedRouteClient["post"]>(() => new Promise((resolve) => { finish = resolve; }));
    const get = vi.fn<TrustedRouteClient["get"]>();
    const host = createAgenticHostOperations(routeClient(get, post), currentPresenterAuthority());
    const operations = host.operations.bindAgenticView({ moduleId: "ai.branespace.shell.agentic", viewId: "captured-limits" });
    const runDefaults = { computerAllowance: 4, delegationLifetimeSeconds: 600, responseOperators: null };
    const submitted = operations.submitAgentSessionTurn!({ sessionId: SESSION_ID, presetId: PRESET_ID,
      presetRevision: PRESET_REVISION, sequentialPresetId: SEQUENTIAL_PRESET_ID,
      sequentialPresetRevision: SEQUENTIAL_PRESET_REVISION, goalTextBlocks: ["Use captured limits."], runDefaults });
    runDefaults.computerAllowance = 16; runDefaults.delegationLifetimeSeconds = 1800;
    expect(post).toHaveBeenCalledTimes(1); expect(get).not.toHaveBeenCalled();
    expect(post.mock.calls[0]![1].body).toMatchObject({ run_defaults: {
      computer_allowance: 4, delegation_lifetime_seconds: 600, response_operators: null,
    } });
    finish({ turn: sessionTurnResponse(), duplicate: false });
    await expect(submitted).resolves.toMatchObject({ duplicate: false }); host.clear();
  });

  test.each([
    null,
    { computerAllowance: 4, delegationLifetimeSeconds: 600, responseOperators: [] },
    { computerAllowance: 4, delegationLifetimeSeconds: 600, responseOperators: ["fixture.filter"] },
    { computerAllowance: true, delegationLifetimeSeconds: 600, responseOperators: null },
    { computerAllowance: 17, delegationLifetimeSeconds: 600, responseOperators: null },
    { computerAllowance: 4, delegationLifetimeSeconds: 3601, responseOperators: null },
    { computerAllowance: 4, delegationLifetimeSeconds: 600 },
    { computerAllowance: 4, delegationLifetimeSeconds: 600, responseOperators: null, extra: true },
  ])("rejects unsupported or malformed ordinary run defaults before dispatch", async (runDefaults) => {
    const post = vi.fn<TrustedRouteClient["post"]>();
    const host = createAgenticHostOperations(routeClient(vi.fn(), post), currentPresenterAuthority());
    const operations = host.operations.bindAgenticView({ moduleId: "ai.branespace.shell.agentic", viewId: "invalid-limits" });
    await expect(operations.submitAgentSessionTurn!({ sessionId: SESSION_ID, presetId: PRESET_ID,
      presetRevision: PRESET_REVISION, sequentialPresetId: SEQUENTIAL_PRESET_ID,
      sequentialPresetRevision: SEQUENTIAL_PRESET_REVISION, goalTextBlocks: ["Do not dispatch."],
      runDefaults: runDefaults as unknown as import("../../contracts/agents/agenticRunDefaults").AgenticRunDefaults,
    })).rejects.toMatchObject({ kind: "invalid_request" });
    expect(post).not.toHaveBeenCalled(); host.clear();
  });

  test("Basic Inference cannot receive unused Agent run limits", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>();
    const host = createAgenticHostOperations(routeClient(vi.fn(), post), currentPresenterAuthority());
    const operations = host.operations.bindAgenticView({ moduleId: "ai.branespace.shell.agentic", viewId: "wrong-profile-limits" });
    await expect(operations.submitAgentSessionTurn!({ sessionId: SESSION_ID, presetId: PRESET_ID,
      presetRevision: PRESET_REVISION, goalTextBlocks: ["Do not dispatch."],
      runDefaults: { computerAllowance: 4, delegationLifetimeSeconds: 600, responseOperators: null },
    })).rejects.toMatchObject({ kind: "invalid_request" });
    expect(post).not.toHaveBeenCalled(); host.clear();
  });

  test("rejects turn submission without presenter authority before dispatch", () => {
    const post = vi.fn<TrustedRouteClient["post"]>();
    const host = createAgenticHostOperations(routeClient(vi.fn(), post));
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-missing-turn-presenter",
    });

    expect(() =>
      operations.submitAgentSessionTurn?.({
        sessionId: SESSION_ID,
        presetId: PRESET_ID,
        presetRevision: PRESET_REVISION,
        sequentialPresetId: SEQUENTIAL_PRESET_ID,
        sequentialPresetRevision: SEQUENTIAL_PRESET_REVISION,
        modelId: MODEL_ID,
        goalTextBlocks: ["Do not dispatch this turn."],
      }),
    ).toThrow("Agent session turn presentation is unavailable.");
    expect(post).not.toHaveBeenCalled();
    host.clear();
  });

  test("uses a refreshed presenter to inspect and decide one exact computer operation", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async (path, options) => {
      if (path === "/api/v1/agent-run-sequential-composition-presets?limit=100") {
        return sequentialPresetCatalogResponse();
      }
      if (
        path ===
        `/api/v1/agent-sessions/${SESSION_ID}/turns/${TURN_ID}/sequential-challenge`
      ) {
        return {
          schema_id: "conversation.turn.sequential_challenge.v1",
          schema_version: 1,
          state: "active",
          challenge_id: CHALLENGE_ID,
        };
      }
      if (
        path ===
        `/api/v1/agent-runs/sequential/challenges/${CHALLENGE_ID}` +
          "/computer-operation-approval"
      ) {
        expect(options?.headers).toEqual({
          "Branespace-Presenter-Session-Id": CURRENT_PRESENTER_ID,
        });
        return computerOperationApprovalResponse();
      }
      throw new Error(`unexpected GET ${path}`);
    });
    const post = vi.fn<TrustedRouteClient["post"]>(async () => ({
      schema_id: "agent.run.computer_operation_approval_decision_result.v1",
      schema_version: 1,
      approval_id: APPROVAL_ID,
      state: "approved",
    }));
    const sign = vi.fn<AgenticPresenterAuthority["sign"]>(async (unsigned) => ({
      ...unsigned,
      mac: `hmac-sha256:${"f".repeat(64)}`,
    }));
    const presenterAuthority: AgenticPresenterAuthority = {
      currentMetadata: () => ({
        presenterSessionId: CURRENT_PRESENTER_ID,
        shellOrigin: "http://127.0.0.1:5173",
        actorId: "local.node.operator",
        authorityScope: "app_home:/tmp/branespace-dev",
        issuedAt: "2026-08-27T10:00:00Z",
        expiresAt: "2026-08-27T18:00:00Z",
      }),
      sign,
    };
    const host = createAgenticHostOperations(
      routeClient(get, post),
      presenterAuthority,
    );
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-computer-approval",
    });

    const presets = await operations.listSequentialCompositionPresets?.();
    const query = await operations.getAgentSessionComputerOperationApproval?.({
      sessionId: SESSION_ID,
      turnId: TURN_ID,
    });
    const outcome = await operations.decideAgentSessionComputerOperation?.({
      sessionId: SESSION_ID,
      turnId: TURN_ID,
      approvalId: APPROVAL_ID,
      decision: "approve",
    });

    expect(presets?.defaultPresetId).toBe(SEQUENTIAL_PRESET_ID);
    expect(query).toEqual({
      state: "pending",
      operation: {
        approvalId: APPROVAL_ID,
        executable: "/usr/bin/env",
        arguments: ["lp", "-d", "HP30138B534DD6", "summary.pdf"],
        cwd: "/tmp/branespace-work/outputs",
        resourceReference: "aaaaaaaa-0000-4000-8000-00000000000a",
        principalClass: "current_user",
        fingerprint: "aaaaaaaaaaaaaaaa",
        expiresAt: "2026-08-27T10:05:00Z",
      },
    });
    expect(sign).toHaveBeenCalledWith(
      expect.objectContaining({
        presenter_session_id: CURRENT_PRESENTER_ID,
        target_id: APPROVAL_ID,
        target_commitment: APPROVAL_COMMITMENT,
        presenter_nonce: "A".repeat(43),
      }),
    );
    expect(outcome).toEqual({ approvalId: APPROVAL_ID, state: "approved" });
    expect(post).toHaveBeenCalledWith(
      `/api/v1/agent-runs/sequential/challenges/${CHALLENGE_ID}` +
        `/computer-operation-approvals/${APPROVAL_ID}/decisions`,
      expect.objectContaining({
        acceptedStatuses: [409, 410, 503],
        body: expect.objectContaining({
          approval_id: APPROVAL_ID,
          approval_plan_commitment: APPROVAL_COMMITMENT,
          decision: "approve",
        }),
      }),
    );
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

  test("permanently deletes one exact archived session through the bounded Core route", async () => {
    const client = routeClient(vi.fn(), vi.fn());
    const postWithoutBody = vi.mocked(client.postWithoutBody);
    postWithoutBody.mockResolvedValue({
      session_id: SESSION_ID,
      deleted: true,
      duplicate: false,
      content_cleanup_pending: true,
    });
    const controller = new AbortController();

    const outcome = await deleteAgentSessionPermanently(client, {
      sessionId: SESSION_ID,
      signal: controller.signal,
    });

    expect(outcome).toEqual({
      sessionId: SESSION_ID,
      deleted: true,
      duplicate: false,
      contentCleanupPending: true,
    });
    expect(postWithoutBody).toHaveBeenCalledWith(
      `/api/v1/agent-sessions/${SESSION_ID}/delete-permanently`,
      {
        signal: controller.signal,
        headers: { "Idempotency-Key": expect.any(String) },
        maxResponseBytes: 262_144,
      },
    );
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

  test("parses and reads one exact durable generated artifact", async () => {
    const artifactVersionId = `brane_${"7".repeat(32)}`;
    const get = vi.fn<TrustedRouteClient["get"]>(async () => ({
      ...sessionTurnResponse(),
      output_artifacts: [
        {
          position: 1,
          artifact_id: `brane_${"6".repeat(32)}`,
          artifact_version_id: artifactVersionId,
          content_object_id: "b".repeat(64),
          display_name: "john-von-neumann.pdf",
          media_type: "application/pdf",
          size_bytes: 4,
        },
      ],
    }));
    const getBinary = vi.fn<NonNullable<TrustedRouteClient["getBinary"]>>(
      async () => new Blob(["%PDF"], { type: "application/pdf" }),
    );
    const client = routeClient(
      get,
      vi.fn(),
      vi.fn(),
      vi.fn(),
      vi.fn(),
      undefined,
      getBinary,
    );

    const turn = await getAgentSessionTurn(client, {
      sessionId: SESSION_ID,
      turnId: TURN_ID,
    });
    const artifact = turn.outputArtifacts[0]!;
    const content = await getAgentSessionArtifactContent(client, {
      sessionId: SESSION_ID,
      turnId: TURN_ID,
      artifact,
    });

    expect(artifact).toMatchObject({
      position: 1,
      sessionId: SESSION_ID,
      turnId: TURN_ID,
      versionId: artifactVersionId,
      displayName: "john-von-neumann.pdf",
      mediaType: "application/pdf",
      contentSizeBytes: 4,
    });
    expect(await content.text()).toBe("%PDF");
    expect(getBinary).toHaveBeenCalledWith(
      `/api/v1/agent-sessions/${SESSION_ID}/turns/${TURN_ID}` +
        `/artifacts/${artifactVersionId}/content`,
      { signal: undefined, maxResponseBytes: 4 },
    );
  });

  test("accepts native image output metadata at the eight MiB file and sixteen MiB aggregate bounds", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async () => ({
      ...sessionTurnResponse(),
      output_artifacts: [
        outputArtifactResponse(1, "one.png", 8 * 1024 * 1024),
        outputArtifactResponse(2, "two.png", 8 * 1024 * 1024),
      ],
    }));

    const turn = await getAgentSessionTurn(routeClient(get, vi.fn()), {
      sessionId: SESSION_ID,
      turnId: TURN_ID,
    });

    expect(turn.outputArtifacts.map((artifact) => artifact.contentSizeBytes)).toEqual([
      8 * 1024 * 1024,
      8 * 1024 * 1024,
    ]);
  });

  test("rejects output metadata above the native file or mixed aggregate bounds", async () => {
    const invalidOutputs = [
      [outputArtifactResponse(1, "too-large.png", 8 * 1024 * 1024 + 1)],
      [
        outputArtifactResponse(1, "one.png", 8 * 1024 * 1024),
        outputArtifactResponse(2, "two.png", 8 * 1024 * 1024),
        outputArtifactResponse(3, "extra.txt", 1),
      ],
    ];
    for (const outputArtifacts of invalidOutputs) {
      const get = vi.fn<TrustedRouteClient["get"]>(async () => ({
        ...sessionTurnResponse(),
        output_artifacts: outputArtifacts,
      }));

      await expect(
        getAgentSessionTurn(routeClient(get, vi.fn()), {
          sessionId: SESSION_ID,
          turnId: TURN_ID,
        }),
      ).rejects.toThrow();
    }
  });

  test("reads one exact durable input attachment through the turn-bound route", async () => {
    const artifact = {
      position: 1,
      artifactId: `brane_${"8".repeat(32)}`,
      versionId: `brane_${"9".repeat(32)}`,
      contentObjectId: "c".repeat(64),
      displayName: "reference.png",
      mediaType: "image/png",
      contentSizeBytes: 8_388_608,
    } as const;
    const getBinary = vi.fn<NonNullable<TrustedRouteClient["getBinary"]>>(
      async () => new Blob([new Uint8Array(artifact.contentSizeBytes)], { type: "image/png" }),
    );
    const client = routeClient(
      vi.fn(),
      vi.fn(),
      vi.fn(),
      vi.fn(),
      vi.fn(),
      undefined,
      getBinary,
    );

    await expect(
      getAgentSessionArtifactContent(client, {
        sessionId: SESSION_ID,
        turnId: TURN_ID,
        artifact,
      }),
    ).resolves.toHaveProperty("size", artifact.contentSizeBytes);
    expect(getBinary).toHaveBeenCalledWith(
      `/api/v1/agent-sessions/${SESSION_ID}/turns/${TURN_ID}` +
        `/artifacts/${artifact.versionId}/content`,
      { signal: undefined, maxResponseBytes: artifact.contentSizeBytes },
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
    expect(stream.mock.calls[0]?.[1].headers).toEqual({ "X-Branespace-Activity-Features": "output_text_snapshot" });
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

  test("preserves whitespace-bearing free-form activity from the Core stream", async () => {
    const activity = [
      {
        kind: "output_text_snapshot",
        sourceClass: "core",
        payload: { text_blocks: ["", " Complete answer. \n", "Second block."] },
      },
      {
        kind: "output_text_delta",
        sourceClass: "model",
        payload: { text: " \t " },
      },
      {
        kind: "status",
        sourceClass: "core",
        payload: { message: "  Waiting for the exact effect.  " },
      },
      {
        kind: "reasoning_summary",
        sourceClass: "agent",
        payload: { summary: "\n Preserving the exact reasoning summary. \t" },
      },
      {
        kind: "tool_progress",
        sourceClass: "tool",
        payload: {
          tool_name: "Search",
          summary: "  Reading the selected artifact. \n",
        },
      },
    ] as const;
    const stream = vi.fn<NonNullable<TrustedRouteClient["stream"]>>(
      async (_path, options) => {
        activity.forEach((item, index) => {
          options.onEvent({
            event: "activity",
            id: `activity.${TURN_ID}.${index + 1}`,
            data: JSON.stringify({
              session_id: SESSION_ID,
              turn_id: TURN_ID,
              sequence: index + 1,
              timestamp: `2026-08-23T10:00:0${index}.000Z`,
              kind: item.kind,
              source_class: item.sourceClass,
              payload: item.payload,
            }),
          });
        });
      },
    );
    const host = createAgenticHostOperations(
      routeClient(vi.fn(), vi.fn(), vi.fn(), vi.fn(), vi.fn(), stream),
    );
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-whitespace-activity",
    });
    const onActivity = vi.fn();

    await operations.streamAgentSession?.({
      sessionId: SESSION_ID,
      onSnapshot: vi.fn(),
      onActivity,
    });

    expect(onActivity.mock.calls.map(([item]) => item.payload)).toEqual(
      activity.map((item) => item.payload),
    );
    host.clear();
  });

  test.each([
    ...["model", "agent", "tool"].map((source_class) =>
      ({ source_class, payload: { text_blocks: ["Answer"] } })),
    { source_class: "core", payload: { text_blocks: ["Answer"], secret: "excluded" } },
    { source_class: "core", payload: { text: "Answer" } },
    { source_class: "core", payload: { text_blocks: "Answer" } },
    { source_class: "core", payload: { text_blocks: [17] } },
    { source_class: "core", payload: { text_blocks: [] } },
    { source_class: "core", payload: { text_blocks: [""] } },
    { source_class: "core", payload: { text_blocks: ["é".repeat(8_200)] } },
    { source_class: "core", payload: { text_blocks: ["a".repeat(16_370)] } },
  ])("rejects malformed or oversized Core output snapshots: %j", async (item) => {
    const stream = vi.fn<NonNullable<TrustedRouteClient["stream"]>>(
      async (_path, options) => options.onEvent({
        event: "activity",
        id: `activity.${TURN_ID}.1`,
        data: JSON.stringify({
          session_id: SESSION_ID,
          turn_id: TURN_ID,
          sequence: 1,
          timestamp: "2026-08-23T10:00:00.000Z",
          kind: "output_text_snapshot",
          ...item,
        }),
      }),
    );
    const host = createAgenticHostOperations(
      routeClient(vi.fn(), vi.fn(), vi.fn(), vi.fn(), vi.fn(), stream),
    );
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-invalid-snapshot",
    });
    const onActivity = vi.fn();
    await expect(operations.streamAgentSession?.({
      sessionId: SESSION_ID,
      onSnapshot: vi.fn(),
      onActivity,
    })).rejects.toThrow();
    expect(onActivity).not.toHaveBeenCalled();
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

    const v1WithCompanionFields = {
      ...selection,
      conversationAuthorityAgentProviderId:
        "ai.branespace.agent.conversation",
      expectedConversationAuthorityAgentProviderPluginId:
        "ai.branespace.agent",
    } as unknown as ModelOnlyRunAuthorityInput;
    const requestCount = get.mock.calls.length;
    await expect(
      operations.inspectModelOnlyRunAuthority({
        selection: v1WithCompanionFields,
      }),
    ).rejects.toThrow("selection shape is invalid");
    expect(get).toHaveBeenCalledTimes(requestCount);
    host.clear();
  });

  test("shares concurrent composition catalog reads across open views", async () => {
    let resolveModelCatalog!: (value: unknown) => void;
    let resolveSequentialCatalog!: (value: unknown) => void;
    const modelCatalog = new Promise<unknown>((resolve) => {
      resolveModelCatalog = resolve;
    });
    const sequentialCatalog = new Promise<unknown>((resolve) => {
      resolveSequentialCatalog = resolve;
    });
    const get = vi.fn<TrustedRouteClient["get"]>(async (path) => {
      if (path === "/api/v1/agent-run-composition-presets?limit=100") {
        return modelCatalog;
      }
      if (path === "/api/v1/agent-run-sequential-composition-presets?limit=100") {
        return sequentialCatalog;
      }
      throw new Error(`unexpected GET ${path}`);
    });
    const host = createAgenticHostOperations(routeClient(get, vi.fn()));
    const first = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-one",
    });
    const second = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-two",
    });

    const modelReads = [
      first.listModelOnlyCompositionPresets(),
      second.listModelOnlyCompositionPresets(),
    ];
    const sequentialReads = [
      first.listSequentialCompositionPresets?.(),
      second.listSequentialCompositionPresets?.(),
    ];

    expect(
      get.mock.calls.filter(
        ([path]) => path === "/api/v1/agent-run-composition-presets?limit=100",
      ),
    ).toHaveLength(1);
    expect(
      get.mock.calls.filter(
        ([path]) =>
          path === "/api/v1/agent-run-sequential-composition-presets?limit=100",
      ),
    ).toHaveLength(1);

    resolveModelCatalog(compositionPresets());
    resolveSequentialCatalog(sequentialPresetCatalogResponse());
    await Promise.all([...modelReads, ...sequentialReads]);

    await first.listModelOnlyCompositionPresets();
    expect(
      get.mock.calls.filter(
        ([path]) => path === "/api/v1/agent-run-composition-presets?limit=100",
      ),
    ).toHaveLength(2);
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

  test("sends and strictly parses the complete current native-tool authority contract", async () => {
    const selection = toolAuthoritySelection();
    const get = vi.fn<TrustedRouteClient["get"]>(async () =>
      toolAuthority("inspect", "active"),
    );
    const put = vi.fn<TrustedRouteClient["put"]>(async () =>
      toolAuthority("grant", "active"),
    );
    const remove = vi.fn<TrustedRouteClient["delete"]>(async () =>
      toolAuthority("revoke", "revoked", "web_search"),
    );
    const host = createAgenticHostOperations(
      routeClient(get, vi.fn(), put, remove),
    );
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-tools",
    });

    const inspected = await operations.inspectModelOnlyRunAuthority({ selection });
    const granted = await operations.grantModelOnlyRunAuthority({ selection });
    const revoked = await operations.revokeModelOnlyRunAuthority({
      selection,
      grantKind: "web_search",
    });

    expect(inspected.requiredGrants.map((grant) => grant.kind)).toEqual([
      "leaf_model",
      "conversation_history",
      "memory_retention",
      "memory_embedding",
      "image_generation",
      "web_search",
    ]);
    expect(granted.conjunctionActive).toBe(true);
    expect(revoked).toMatchObject({
      state: "revoked",
      conjunctionActive: false,
      requiredGrants: [
        { kind: "leaf_model", state: "active" },
        { kind: "conversation_history", state: "active" },
        { kind: "memory_retention", state: "active" },
        { kind: "memory_embedding", state: "active" },
        { kind: "image_generation", state: "active" },
        { kind: "web_search", state: "revoked" },
      ],
    });
    expect(get.mock.calls[0]?.[0]).toContain(
      "image_generation_provider_id=ai.branespace.provider.openai.image",
    );
    expect(get.mock.calls[0]?.[0]).toContain(
      "conversation_authority_agent_provider_id=ai.branespace.agent.conversation",
    );
    expect(get.mock.calls[0]?.[0]).toContain(
      "expected_conversation_authority_agent_provider_plugin_id=ai.branespace.agent",
    );
    expect(get.mock.calls[0]?.[0]).toContain(
      "web_search_model_id=gpt-5.6",
    );
    const expectedToolBody = {
      agent_provider_id: AGENT_PROVIDER,
      expected_agent_provider_plugin_id: "ai.branespace.agent",
      model_provider_id: MODEL_PROVIDER,
      expected_model_provider_plugin_id: "ai.branespace.model",
      model_id: MODEL_ID,
      execution_profile: TOOL_EXECUTION_PROFILE,
      conversation_authority_agent_provider_id:
        "ai.branespace.agent.conversation",
      expected_conversation_authority_agent_provider_plugin_id:
        "ai.branespace.agent",
      memory_mode: "bound",
      memory_plugin_id: "ai.branespace.memory",
      memory_recall_provider_id: "ai.branespace.memory.recall",
      memory_observe_provider_id: "ai.branespace.memory.observe",
      memory_scope_id: "default",
      image_generation_provider_id: "ai.branespace.provider.openai.image",
      image_generation_provider_plugin_id: "ai.branespace.provider.openai",
      image_generation_model_id: "gpt-image-1",
      web_search_provider_id: "ai.branespace.provider.openai.web_search",
      web_search_provider_plugin_id: "ai.branespace.provider.openai",
      web_search_model_id: "gpt-5.6",
    };
    expect(put.mock.calls[0]?.[1]?.body).toEqual(expectedToolBody);
    expect(remove.mock.calls[0]?.[1]?.body).toEqual({
      ...expectedToolBody,
      grant_kind: "web_search",
    });
    await expect(
      operations.revokeModelOnlyRunAuthority({ selection }),
    ).rejects.toThrow("requires one exact grant kind");
    expect(remove).toHaveBeenCalledTimes(1);

    for (const missingKey of [
      "conversationAuthorityAgentProviderId",
      "expectedConversationAuthorityAgentProviderPluginId",
      "memoryMode",
      "memoryPluginId",
      "memoryRecallProviderId",
      "memoryObserveProviderId",
      "memoryScopeId",
    ]) {
      const missingCompanion = { ...selection } as Record<string, unknown>;
      delete missingCompanion[missingKey];
      await expect(
        operations.inspectModelOnlyRunAuthority({
          selection: missingCompanion as unknown as ModelOnlyRunAuthorityInput,
        }),
      ).rejects.toThrow("selection shape is invalid");
    }
    for (const invalidCompanion of [
      { ...selection, conversationAuthorityAgentProviderId: " " },
      {
        ...selection,
        expectedConversationAuthorityAgentProviderPluginId:
          "ai.branespace.agent ",
      },
    ]) {
      await expect(
        operations.inspectModelOnlyRunAuthority({
          selection: invalidCompanion,
        }),
      ).rejects.toThrow("identity is invalid");
    }
    for (const invalidMemory of [
      { ...selection, memoryMode: "disabled" as const },
      { ...selection, memoryPluginId: null },
    ]) {
      await expect(
        operations.inspectModelOnlyRunAuthority({ selection: invalidMemory }),
      ).rejects.toThrow("Memory binding is inconsistent");
    }
    await expect(
      operations.inspectModelOnlyRunAuthority({
        selection: {
          ...selection,
          unexpectedAuthorityField: "must-not-reach-Core",
        } as unknown as ModelOnlyRunAuthorityInput,
      }),
    ).rejects.toThrow("selection shape is invalid");
    expect(get).toHaveBeenCalledTimes(1);

    const exact = toolAuthority("inspect", "active");
    for (const malformed of [
      {
        ...exact,
        required_grants: exact.required_grants.map((grant, index) =>
          index === 2 ? { ...grant, unexpected: true } : grant,
        ),
      },
      {
        ...exact,
        required_grants: exact.required_grants.map((grant, index) =>
          index === 2
            ? { ...grant, caller_plugin_id: "ai.branespace.agent" }
            : grant,
        ),
      },
      {
        ...exact,
        required_grants: [
          exact.required_grants[0],
          exact.required_grants[1],
          exact.required_grants[3],
          exact.required_grants[2],
          exact.required_grants[4],
          exact.required_grants[5],
        ],
      },
      {
        ...exact,
        required_grants: exact.required_grants.slice(0, 3),
      },
    ]) {
      expect(() =>
        parseModelOnlyRunAuthority(malformed, selection, "inspect"),
      ).toThrow(TypeError);
    }

    const disabledSelection = {
      ...selection,
      memoryMode: "disabled" as const,
      memoryPluginId: null,
      memoryRecallProviderId: null,
      memoryObserveProviderId: null,
      memoryScopeId: null,
    };
    const disabledGet = vi.fn<TrustedRouteClient["get"]>(async () =>
      toolAuthority("inspect", "active", undefined, false),
    );
    const disabledPut = vi.fn<TrustedRouteClient["put"]>(async () =>
      toolAuthority("grant", "active", undefined, false),
    );
    const disabledHost = createAgenticHostOperations(
      routeClient(disabledGet, vi.fn(), disabledPut),
    );
    const disabledOperations = disabledHost.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-tools-memory-disabled",
    });
    await disabledOperations.inspectModelOnlyRunAuthority({
      selection: disabledSelection,
    });
    await disabledOperations.grantModelOnlyRunAuthority({
      selection: disabledSelection,
    });
    expect(disabledGet.mock.calls[0]?.[0]).toContain("memory_mode=disabled");
    expect(disabledGet.mock.calls[0]?.[0]).not.toContain("memory_plugin_id");
    expect(disabledPut.mock.calls[0]?.[1]?.body).toMatchObject({
      memory_mode: "disabled",
      memory_plugin_id: null,
      memory_recall_provider_id: null,
      memory_observe_provider_id: null,
      memory_scope_id: null,
    });
    disabledHost.clear();
    host.clear();
  });

  test("parses the current v4 native-tool authority contract", () => {
    const currentSelection = toolAuthoritySelection();
    const currentAuthority = toolAuthority("inspect", "active");

    const parsedCurrent = parseModelOnlyRunAuthority(
      currentAuthority,
      currentSelection,
      "inspect",
    );
    expect(parsedCurrent.executionProfile).toBe(TOOL_EXECUTION_PROFILE);
    expect(
      parsedCurrent.requiredGrants.find(
        (grant) => grant.kind === "image_generation",
      )?.authorityScopeSchemaId,
    ).toBe("image.generate.authority_scope.v2");
    expect(() =>
      parseModelOnlyRunAuthority(
        {
          ...currentAuthority,
          required_grants: currentAuthority.required_grants.map((grant) =>
            grant.kind === "image_generation"
              ? {
                  ...grant,
                  authority_scope_schema_id:
                    "image.generate.authority_scope.v1",
                }
              : grant,
          ),
        },
        currentSelection,
        "inspect",
      ),
    ).toThrow("Exact tool-aware required grant is invalid");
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

function currentPresenterAuthority(): AgenticPresenterAuthority {
  return {
    currentMetadata: () => ({
      presenterSessionId: CURRENT_PRESENTER_ID,
      shellOrigin: "http://127.0.0.1:5173",
      actorId: "local.node.operator",
      authorityScope: "app_home:/tmp/branespace-dev",
      issuedAt: "2026-08-28T08:00:00Z",
      expiresAt: "2026-08-28T16:00:00Z",
    }),
    sign: vi.fn(async (unsigned) => ({
      ...unsigned,
      mac: `hmac-sha256:${"f".repeat(64)}`,
    })),
  };
}

function routeClient(
  get: TrustedRouteClient["get"],
  post: TrustedRouteClient["post"],
  put: TrustedRouteClient["put"] = vi.fn(),
  remove: TrustedRouteClient["delete"] = vi.fn(),
  postBinary: TrustedRouteClient["postBinary"] = vi.fn(),
  stream?: NonNullable<TrustedRouteClient["stream"]>,
  getBinary?: NonNullable<TrustedRouteClient["getBinary"]>,
): TrustedRouteClient {
  return {
    get,
    getBinary,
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

function sequentialPresetCatalogResponse() {
  return {
    family: "agent.run.composition_preset.sequential_trusted_host.v1",
    execution_profile: "agent.run.sequential.trusted_host.v1",
    limit: 100,
    returned_count: 1,
    next_after_preset_id: null,
    default: {
      preset_id: SEQUENTIAL_PRESET_ID,
      preset_revision: SEQUENTIAL_PRESET_REVISION,
      set_at: "2026-08-27T10:00:00Z",
    },
    presets: [
      {
        family: "agent.run.composition_preset.sequential_trusted_host.v1",
        execution_profile: "agent.run.sequential.trusted_host.v1",
        preset_id: SEQUENTIAL_PRESET_ID,
        display_name: "Standard agent",
        agent_provider_id: AGENT_PROVIDER,
        agent_provider_plugin_id: "ai.branespace.agent",
        model_provider_id: MODEL_PROVIDER,
        model_provider_plugin_id: "ai.branespace.model",
        model_id: MODEL_ID,
        memory_mode: "bound",
        memory_plugin_id: "ai.branespace.memory",
        memory_recall_provider_id: "ai.branespace.memory.recall",
        memory_observe_provider_id: "ai.branespace.memory.observe",
        memory_scope_id: "default",
        computer_resource_reference: "aaaaaaaa-0000-4000-8000-00000000000a",
        revision: SEQUENTIAL_PRESET_REVISION,
        status: "active",
        created_at: "2026-08-27T10:00:00Z",
        updated_at: "2026-08-27T10:00:00Z",
        deleted_at: null,
        availability: "available",
        availability_reason: null,
      },
    ],
  };
}

function computerOperationApprovalResponse() {
  return {
    schema_id: "agent.run.computer_operation_approval_query_result.v1",
    schema_version: 1,
    state: "pending",
    approval_id: APPROVAL_ID,
    packet: {
      schema_id: "agent.run.computer_operation_approval_packet.v1",
      schema_version: 1,
      approval_plan_commitment: APPROVAL_COMMITMENT,
      fingerprint: "aaaaaaaaaaaaaaaa",
      plan: {
        schema_id: "agent.run.computer_operation_approval_plan.v1",
        schema_version: 1,
        approval_id: APPROVAL_ID,
        invocation_id: "baaaaaaa-0000-4000-8000-00000000000b",
        job_id: "caaaaaaa-0000-4000-8000-00000000000c",
        run_id: "daaaaaaa-0000-4000-8000-00000000000d",
        delegation_id: "eaaaaaaa-0000-4000-8000-00000000000e",
        worker_generation_id: "faaaaaaa-0000-4000-8000-00000000000f",
        callback_ordinal: 1,
        predicate_ordinal: 1,
        approval_requirement: "per_operation",
        expected_delegation_revision: 1,
        operation_id: "1bbbbbbb-0000-4000-8000-000000000001",
        prospective_allowance_ordinal: 1,
        operation_request_commitment: `hmac-sha256:${"b".repeat(64)}`,
        resource_reference: "aaaaaaaa-0000-4000-8000-00000000000a",
        principal_class: "current_user",
        computer_output_flow_id:
          "computer.output_to_agent_bound_model_and_local_operator.v1",
        presenter_session_id: ORIGINAL_PRESENTER_ID,
        presenter_nonce: "A".repeat(43),
        issued_at: "2026-08-27T10:00:00Z",
        expires_at: "2026-08-27T10:05:00Z",
        request: {
          schema_version: 1,
          executable: "/usr/bin/env",
          arguments: ["lp", "-d", "HP30138B534DD6", "summary.pdf"],
          cwd: "/tmp/branespace-work/outputs",
        },
      },
    },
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
    created_at: "2026-08-22T10:00:00.000Z",
    updated_at: "2026-08-22T10:00:01.000Z",
    started_at: "2026-08-22T10:00:01.000Z",
    terminal_at: null,
  };
}

function outputArtifactResponse(position: number, displayName: string, sizeBytes: number) {
  const ordinal = position.toString(16);
  return {
    position,
    artifact_id: `brane_${ordinal.repeat(32)}`,
    artifact_version_id: `brane_${ordinal.repeat(31)}f`,
    content_object_id: ordinal.repeat(64),
    display_name: displayName,
    media_type: displayName.endsWith(".png") ? "image/png" : "text/plain",
    size_bytes: sizeBytes,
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
          "agent.run.conversation_context_egress_authority_scope.v2",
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

function toolAuthoritySelection() {
  return {
    agentProviderId: AGENT_PROVIDER,
    expectedAgentProviderPluginId: "ai.branespace.agent",
    modelProviderId: MODEL_PROVIDER,
    expectedModelProviderPluginId: "ai.branespace.model",
    modelId: MODEL_ID,
    executionProfile: TOOL_EXECUTION_PROFILE,
    conversationAuthorityAgentProviderId:
      "ai.branespace.agent.conversation",
    expectedConversationAuthorityAgentProviderPluginId:
      "ai.branespace.agent",
    memoryMode: "bound",
    memoryPluginId: "ai.branespace.memory",
    memoryRecallProviderId: "ai.branespace.memory.recall",
    memoryObserveProviderId: "ai.branespace.memory.observe",
    memoryScopeId: "default",
    imageGenerationProviderId: "ai.branespace.provider.openai.image",
    imageGenerationProviderPluginId: "ai.branespace.provider.openai",
    imageGenerationModelId: "gpt-image-1",
    webSearchProviderId: "ai.branespace.provider.openai.web_search",
    webSearchProviderPluginId: "ai.branespace.provider.openai",
    webSearchModelId: "gpt-5.6",
  } as const;
}

function toolAuthority(
  operation: "inspect" | "grant" | "revoke",
  state: "active" | "missing" | "revoked",
  revokedKind?:
    | "conversation_history"
    | "memory_retention"
    | "memory_embedding"
    | "image_generation"
    | "web_search",
  memoryBound = true,
  executionProfile: typeof TOOL_EXECUTION_PROFILE = TOOL_EXECUTION_PROFILE,
) {
  const grant = (
    kind:
      | "leaf_model"
      | "conversation_history"
      | "memory_retention"
      | "memory_embedding"
      | "image_generation"
      | "web_search",
    callerPluginId: string,
    capabilityName:
      | "model.infer"
      | "model.embed"
      | "image.generate"
      | "web.search",
    authorityScopeSchemaId: string,
    providerId: string,
    providerPluginId: string,
    modelId: string,
    digestCharacter: string,
  ) => ({
    kind,
    state:
      revokedKind === kind
        ? "revoked"
        : revokedKind === undefined
          ? state
          : "active",
    authority_scope_schema_id: authorityScopeSchemaId,
    authority_scope_digest: `sha256:${digestCharacter.repeat(64)}`,
    caller_plugin_id: callerPluginId,
    capability_name: capabilityName,
    risk_class: "high",
    provider_id: providerId,
    provider_plugin_id: providerPluginId,
    model_id: modelId,
    provider_class: "remote_service",
    data_egress_class: "external_provider",
    connection_type_id: "ai.branespace.provider.connection",
  });
  const grants = [
    grant(
      "leaf_model",
      "ai.branespace.agent",
      "model.infer",
      "model.infer.authority_scope.v1",
      MODEL_PROVIDER,
      "ai.branespace.model",
      MODEL_ID,
      "2",
    ),
    grant(
      "conversation_history",
      "ai.branespace.agent",
      "model.infer",
      "agent.run.conversation_context_egress_authority_scope.v2",
      MODEL_PROVIDER,
      "ai.branespace.model",
      MODEL_ID,
      "3",
    ),
    ...(memoryBound ? [
      grant(
        "memory_retention",
        "ai.branespace.memory",
        "model.infer",
        "model.infer.authority_scope.v1",
        "ai.branespace.provider.openai.memory-retention",
        "ai.branespace.provider.openai",
        "gpt-5.6",
        "6",
      ),
      grant(
        "memory_embedding",
        "ai.branespace.memory",
        "model.embed",
        "model.embed.authority_scope.v1",
        "ai.branespace.provider.openai.embedding",
        "ai.branespace.provider.openai",
        "text-embedding-3-small",
        "7",
      ),
    ] : []),
    grant(
      "image_generation",
      "ai.branespace.agent",
      "image.generate",
      "image.generate.authority_scope.v2",
      "ai.branespace.provider.openai.image",
      "ai.branespace.provider.openai",
      "gpt-image-1",
      "4",
    ),
    grant(
      "web_search",
      "ai.branespace.agent",
      "web.search",
      "web.search.authority_scope.v1",
      "ai.branespace.provider.openai.web_search",
      "ai.branespace.provider.openai",
      "gpt-5.6",
      "5",
    ),
  ];
  const conjunctionActive = grants.every((item) => item.state === "active");
  return {
    operation,
    state: conjunctionActive ? "active" : state,
    reason: `authority is ${state}`,
    agent_provider_id: AGENT_PROVIDER,
    agent_provider_plugin_id: "ai.branespace.agent",
    model_provider_id: MODEL_PROVIDER,
    model_provider_plugin_id: "ai.branespace.model",
    model_id: MODEL_ID,
    provider_class: "remote_service",
    data_egress_class: "external_provider",
    connection_type_id: "ai.branespace.provider.connection",
    caller_plugin_id: "ai.branespace.agent",
    capability_name: "model.infer",
    risk_class: "high",
    execution_profile: executionProfile,
    binding_digest: `sha256:${"1".repeat(64)}`,
    required_grants: grants,
    conjunction_active: conjunctionActive,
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
