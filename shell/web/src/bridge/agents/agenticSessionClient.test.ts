// @vitest-environment node
import {
  afterEach,
  describe,
  expect,
  test,
  vi,
} from "vitest";

import { ApiClientError } from "../transport/apiClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createAgenticHostOperations, type AgenticPresenterAuthority } from "./agenticClient";
import {
  AGENT_PROVIDER,
  APPROVAL_COMMITMENT,
  CHALLENGE_ID,
  CURRENT_PRESENTER_ID,
  MODEL_ID,
  PRESET_ID,
  PRESET_REVISION,
  SEQUENTIAL_PRESET_ID,
  SEQUENTIAL_PRESET_REVISION,
  SESSION_ID,
  TURN_ID,
  currentPresenterAuthority,
  importedArtifact,
  outputArtifactResponse,
  routeClient,
  sessionResponse,
  sessionSummaryResponse,
  sessionTurnResponse,
} from "./agenticClient.test.fixture";
import {
  createPendingInputOperations,
  deleteAgentSessionPermanently,
  getAgentSession,
  getAgentSessionArtifactContent,
  getAgentSessionTurn,
} from "./agentSessionClient";

describe("Agentic Core HTTP adapter", () => {
  test("reads the exact creation receipt after a lost response without issuing another create", async () => {
    const key = crypto.randomUUID();
    const signal = new AbortController().signal;
    const get = vi.fn<TrustedRouteClient["get"]>()
      .mockResolvedValueOnce({ session: null })
      .mockResolvedValueOnce({ session: sessionSummaryResponse() })
      .mockResolvedValueOnce({ session: {} });
    const post = vi.fn<TrustedRouteClient["post"]>()
      .mockRejectedValue(new ApiClientError("Lost acknowledgement", "network"));
    const host = createAgenticHostOperations(routeClient(get, post));
    const workspace = host.operations.sessionWorkspace;
    const options = { idempotencyKey: key, signal };

    await expect(workspace.createAgentSession(options)).rejects.toMatchObject({ kind: "network" });
    await expect(workspace.readAgentSessionCreationReceipt(options)).resolves.toBeNull();
    await expect(workspace.readAgentSessionCreationReceipt(options)).resolves.toMatchObject({
      sessionId: SESSION_ID,
    });
    await expect(workspace.readAgentSessionCreationReceipt(options)).rejects.toThrow(TypeError);
    const request = expect.objectContaining({ headers: { "Idempotency-Key": key }, signal });
    expect(post.mock.calls).toEqual([["/api/v1/agent-sessions", request]]);
    for (const call of get.mock.calls) {
      expect(call).toEqual(["/api/v1/agent-sessions/creation-receipt", request]);
    }
    host.clear();
  });

  test.each(["", " padded", "split\r\nheader", "x".repeat(129)])(
    "rejects a malformed creation key before dispatch",
    async (idempotencyKey) => {
      const get = vi.fn<TrustedRouteClient["get"]>();
      const post = vi.fn<TrustedRouteClient["post"]>();
      const host = createAgenticHostOperations(routeClient(get, post));
      const workspace = host.operations.sessionWorkspace;
      await expect(workspace.createAgentSession({ idempotencyKey })).rejects.toThrow(TypeError);
      await expect(workspace.readAgentSessionCreationReceipt({ idempotencyKey })).rejects.toThrow(TypeError);
      expect(post).not.toHaveBeenCalled();
      expect(get).not.toHaveBeenCalled();
      host.clear();
    },
  );

  test("an app prompt cannot enter background dispatch even if the composer has stale state", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>();
    const get = vi.fn<TrustedRouteClient["get"]>();
    const lifetime = new AbortController();
    const ops = createPendingInputOperations(routeClient(get, post),
      () => currentPresenterAuthority().currentMetadata(), () => lifetime.signal);
    await expect(ops.enqueue({ sessionId: SESSION_ID, command: {
      input_id: TURN_ID, mode: "queue", family: "routing", submission: { text: "Make the chairs wooden" },
    } })).rejects.toThrow("Wait for the current app reply");
    expect(post).not.toHaveBeenCalled();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  test("recovers ordinary acceptance with the original view-owned key using reads only", async () => {
    let available = false;
    const get = vi.fn<TrustedRouteClient["get"]>(async (path) => {
      if (path.includes("/turn-submission?")) return { turn_id: available ? TURN_ID : null };
      if (path.endsWith(`/turns/${TURN_ID}`)) return sessionTurnResponse();
      throw new Error("Unexpected receipt read");
    });
    const post = vi.fn<TrustedRouteClient["post"]>().mockRejectedValue(new ApiClientError("Lost acknowledgement", "network"));
    const host = createAgenticHostOperations(routeClient(get, post));
    const first = host.operations.bindAgenticView({ moduleId: "agentic", viewId: "first" });
    const second = host.operations.bindAgenticView({ moduleId: "agentic", viewId: "second" });
    const options = { sessionId: SESSION_ID, presetId: PRESET_ID, presetRevision: PRESET_REVISION,
      modelId: MODEL_ID, goalTextBlocks: ["An exact message"] };
    await expect(first.submitAgentSessionTurn!(options)).rejects.toBeInstanceOf(ApiClientError);
    const query = { sessionId: SESSION_ID, agentProviderId: AGENT_PROVIDER };
    expect(await second.recoverAgentSessionTurnSubmission!(query)).toBeNull();
    expect(get).not.toHaveBeenCalled();
    expect(await first.recoverAgentSessionTurnSubmission!(query)).toBeNull();
    const key = post.mock.calls[0]![1].headers!["Idempotency-Key"];
    expect(get.mock.calls[0]![1]?.headers?.["Idempotency-Key"]).toBe(key);
    expect(get.mock.calls[0]![0]).not.toContain(key);
    available = true;
    const receipt = await first.recoverAgentSessionTurnSubmission!(query);
    expect(receipt?.turn.turnId).toBe(TURN_ID);
    expect(receipt?.duplicate).toBe(true);
    expect(post).toHaveBeenCalledOnce();
    await expect(second.submitAgentSessionTurn!(options)).rejects.toBeInstanceOf(ApiClientError);
    expect(post.mock.calls[1]![1].headers!["Idempotency-Key"]).not.toBe(key);
    host.clear();
  });

  test("creates, submits, and restores a durable Agentic session through Core", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async (path) => {
      if (path === "/api/v1/agent-sessions?limit=100") {
        return { sessions: [sessionSummaryResponse()], corpus_revision: 17 };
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
    expect(catalog?.corpusRevision).toBe(17);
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
    const runControls = { computerAllowance: 42, delegationLifetimeSeconds: 7200, responseOperators: null };
    const submitted = operations.submitAgentSessionTurn!({ sessionId: SESSION_ID, presetId: PRESET_ID,
      presetRevision: PRESET_REVISION, sequentialPresetId: SEQUENTIAL_PRESET_ID,
      sequentialPresetRevision: SEQUENTIAL_PRESET_REVISION, goalTextBlocks: ["Use captured limits."], runControls });
    runControls.computerAllowance = 16; runControls.delegationLifetimeSeconds = 1800;
    expect(post).toHaveBeenCalledTimes(1); expect(get).not.toHaveBeenCalled();
    expect(post.mock.calls[0]![1].body).toMatchObject({ run_defaults: {
      computer_allowance: 42, delegation_lifetime_seconds: 7200, response_operators: null,
    } });
    finish({ turn: sessionTurnResponse(), duplicate: false });
    await expect(submitted).resolves.toMatchObject({ duplicate: false }); host.clear();
  });

  test.each([
    null,
    { computerAllowance: 4, delegationLifetimeSeconds: 600, responseOperators: ["bad filter"] },
    { computerAllowance: 4, delegationLifetimeSeconds: 600, responseOperators: Array(33).fill("fixture.filter") },
    { computerAllowance: true, delegationLifetimeSeconds: 600, responseOperators: null },
    ...[0, -1, 1.5, Number.MAX_SAFE_INTEGER + 1, Number.POSITIVE_INFINITY].flatMap(value => [
      { computerAllowance: value, delegationLifetimeSeconds: 600, responseOperators: null },
      { computerAllowance: 4, delegationLifetimeSeconds: value, responseOperators: null },
    ]),
    { computerAllowance: 4, delegationLifetimeSeconds: 600 },
    { computerAllowance: 4, delegationLifetimeSeconds: 600, responseOperators: null, extra: true },
  ])("rejects unsupported or malformed ordinary run controls before dispatch", async (runControls) => {
    const post = vi.fn<TrustedRouteClient["post"]>();
    const host = createAgenticHostOperations(routeClient(vi.fn(), post), currentPresenterAuthority());
    const operations = host.operations.bindAgenticView({ moduleId: "ai.branespace.shell.agentic", viewId: "invalid-limits" });
    await expect(operations.submitAgentSessionTurn!({ sessionId: SESSION_ID, presetId: PRESET_ID,
      presetRevision: PRESET_REVISION, sequentialPresetId: SEQUENTIAL_PRESET_ID,
      sequentialPresetRevision: SEQUENTIAL_PRESET_REVISION, goalTextBlocks: ["Do not dispatch."],
      runControls: runControls as unknown as import("../../contracts/agents/runRequestControls").RunRequestControls,
    })).rejects.toMatchObject({ kind: "invalid_request" });
    expect(post).not.toHaveBeenCalled(); host.clear();
  });

  test("Basic Inference cannot receive unused Agent run limits", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>();
    const host = createAgenticHostOperations(routeClient(vi.fn(), post), currentPresenterAuthority());
    const operations = host.operations.bindAgenticView({ moduleId: "ai.branespace.shell.agentic", viewId: "wrong-profile-limits" });
    await expect(operations.submitAgentSessionTurn!({ sessionId: SESSION_ID, presetId: PRESET_ID,
      presetRevision: PRESET_REVISION, goalTextBlocks: ["Do not dispatch."],
      runControls: { computerAllowance: 4, delegationLifetimeSeconds: 600, responseOperators: null },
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

    expect(observation).toEqual({ revision: 42, changed: true, feedbackOnly: false });
    expect(get).toHaveBeenCalledWith(
      "/api/v1/agent-sessions/corpus-revision?after_revision=41&wait_ms=15000",
      {
        signal: controller.signal,
        maxResponseBytes: 1_024,
      },
    );
    host.clear();
  });

  test("preserves Core's feedback-only interval classification", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async () => ({
      revision: 42,
      changed: true,
      feedback_only: true,
    }));
    const host = createAgenticHostOperations(routeClient(get, vi.fn()));

    expect(await host.operations.sessionWorkspace?.waitForAgentSessionCorpusRevision({
      afterRevision: 41,
      waitMilliseconds: 0,
    })).toEqual({ revision: 42, changed: true, feedbackOnly: true });
    host.clear();
  });

  test.each([
    { revision: 41, changed: false, feedback_only: true },
    { revision: 42, changed: true, feedback_only: "true" },
    { revision: 42, changed: true, feedback_only: true, event_type: "private" },
  ])("rejects invalid feedback-only classification %j", async (projection) => {
    const get = vi.fn<TrustedRouteClient["get"]>(async () => projection);
    const host = createAgenticHostOperations(routeClient(get, vi.fn()));

    await expect(host.operations.sessionWorkspace?.waitForAgentSessionCorpusRevision({
      afterRevision: 41,
      waitMilliseconds: 0,
    })).rejects.toThrow();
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
      `/api/v1/agent-sessions/${SESSION_ID}/stream?limit=1&activity_after=${encodeURIComponent(`${TURN_ID}:4`)}`,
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
});


describe("ordinary conversation response-filter approval", () => {
  afterEach(() => vi.useRealTimers());
  function fixture() {
    vi.useFakeTimers(); vi.setSystemTime(new Date("2026-08-28T10:00:00Z"));
    const parent = currentPresenterAuthority();
    const metadata = parent.currentMetadata();
    const sign = vi.fn(async (unsigned: Parameters<AgenticPresenterAuthority["sign"]>[0]) => ({ ...unsigned, mac: APPROVAL_COMMITMENT }));
    const display = { schema_id: "agent.run.conversation.response_construction.v1", schema_version: 1,
      selection: { schema_id: "agent.run.sequential.response_construction_selection.v1", schema_version: 1, operator_provider_ids: [] },
      stages: [], source_adapter_id: "agent.run.conversation.response_source.v1", construction_port_id: "agent.run.conversation.response.before_conversation.v1",
      gate_id: "agent.run.conversation.conversation_response_gate.v1", sink_adapter_id: "agent.run.conversation.conversation_response_sink.v1",
      disclosure_schema_id: "agent.run.conversation.conversation_disclosure.v1", host_role_revision: "sha256:0fca7e1daf781ff5aa85da78033d3fba74172636b05dc5d6b2a1459fc72d3f87" };
    const review = { schema_id: "conversation.turn.response_construction_plan.v1", schema_version: 1, conversation_id: SESSION_ID, turn_id: TURN_ID,
      challenge_id: CHALLENGE_ID, presenter_session_id: metadata.presenterSessionId, presenter_nonce: "a".repeat(43), issued_at: "2026-08-28T09:59:00Z",
      expires_at: "2026-08-28T10:05:00Z", actor_id: metadata.actorId, authority_scope: metadata.authorityScope, shell_origin: metadata.shellOrigin,
      run_plan_commitment: APPROVAL_COMMITMENT, construction_display: display, plan_commitment: APPROVAL_COMMITMENT, fingerprint: APPROVAL_COMMITMENT.slice(12, 28) };
    const prepared = { schema_id: "conversation.turn.response_construction_review.v1", schema_version: 1, session_id: SESSION_ID, turn_id: TURN_ID, state: "prepared", review };
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(prepared);
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({ ...prepared, state: "finished", review: null });
    const host = createAgenticHostOperations(routeClient(get, post), { currentMetadata: () => metadata, sign });
    const ops = host.operations.bindAgenticView({ moduleId: "ai.branespace.shell.agentic", viewId: "construction" }).responseConstruction!;
    return { host, ops, get, post, sign, prepared, metadata, coordinates: { sessionId: SESSION_ID, turnId: TURN_ID } };
  }
  test.each(["approve", "deny"] as const)("%s signs only the inspected exact review and never replays it", async (decision) => {
    const f = fixture();
    const observed = await f.ops.observe(f.coordinates);
    expect(observed.review).toMatchObject({ reviewId: CHALLENGE_ID, fingerprint: APPROVAL_COMMITMENT.slice(12, 28) });
    expect(observed.review).not.toHaveProperty("presenterNonce"); expect(f.sign).not.toHaveBeenCalled();
    await f.ops.decide({ ...f.coordinates, reviewId: CHALLENGE_ID, decision });
    expect(f.sign).toHaveBeenCalledWith(expect.objectContaining({ target_kind: "run_plan", target_id: CHALLENGE_ID,
      target_commitment: APPROVAL_COMMITMENT, decision, issued_at: "2026-08-28T10:00:00Z" }));
    expect(f.post.mock.calls[0]![1].headers).toMatchObject({ Origin: f.metadata.shellOrigin, "Branespace-Presenter-Session-Id": CURRENT_PRESENTER_ID });
    await expect(f.ops.decide({ ...f.coordinates, reviewId: CHALLENGE_ID, decision })).rejects.toThrow();
    await expect(f.ops.observe(f.coordinates)).rejects.toThrow();
    expect(f.post).toHaveBeenCalledOnce(); f.host.clear();
  });
  test.each(["owner", "expired", "filters", "fingerprint", "revision"])("refuses malformed %s before signing", async (kind) => {
    const f = fixture();
    if (kind === "owner") f.prepared.review.presenter_session_id = TURN_ID;
    if (kind === "expired") f.prepared.review.expires_at = "2026-08-28T09:59:30Z";
    if (kind === "filters") f.prepared.review.construction_display.gate_id = "agent.run.function_tools.conversation_response_gate.v1";
    if (kind === "fingerprint") f.prepared.review.fingerprint = "f".repeat(16);
    if (kind === "revision") f.prepared.review.construction_display.host_role_revision = `sha256:${"b".repeat(64)}`;
    await expect(f.ops.observe(f.coordinates)).rejects.toThrow();
    await expect(f.ops.decide({ ...f.coordinates, reviewId: CHALLENGE_ID, decision: "approve" })).rejects.toThrow();
    expect(f.sign).not.toHaveBeenCalled(); expect(f.post).not.toHaveBeenCalled(); f.host.clear();
  });
  test("retired host or mismatched view cannot sign another view's review", async () => {
    const f = fixture(); await f.ops.observe(f.coordinates);
    const other = f.host.operations.bindAgenticView({ moduleId: "ai.branespace.shell.agentic", viewId: "other" }).responseConstruction!;
    await expect(other.decide({ ...f.coordinates, reviewId: CHALLENGE_ID, decision: "approve" })).rejects.toThrow();
    f.host.clear();
    await expect(f.ops.decide({ ...f.coordinates, reviewId: CHALLENGE_ID, decision: "approve" })).rejects.toThrow();
    expect(f.sign).not.toHaveBeenCalled(); expect(f.post).not.toHaveBeenCalled();
  });
  test("a refresh during signing cannot authorize a concurrent decision", async () => {
    const f = fixture();
    let finish!: () => void;
    f.sign.mockImplementationOnce((unsigned) => new Promise((resolve) => { finish = () => resolve({ ...unsigned, mac: APPROVAL_COMMITMENT }); }));
    await f.ops.observe(f.coordinates);
    const first = f.ops.decide({ ...f.coordinates, reviewId: CHALLENGE_ID, decision: "approve" });
    await f.ops.observe(f.coordinates);
    await expect(f.ops.decide({ ...f.coordinates, reviewId: CHALLENGE_ID, decision: "approve" })).rejects.toThrow();
    finish(); await first;
    expect(f.sign).toHaveBeenCalledOnce(); expect(f.post).toHaveBeenCalledOnce(); f.host.clear();
  });
  test("aborting before signing finishes sends no decision and allows a fresh review", async () => {
    const f = fixture(), abort = new AbortController();
    let finish!: () => void;
    f.sign.mockImplementationOnce((unsigned) => new Promise((resolve) => { finish = () => resolve({ ...unsigned, mac: APPROVAL_COMMITMENT }); }));
    await f.ops.observe(f.coordinates);
    const first = f.ops.decide({ ...f.coordinates, reviewId: CHALLENGE_ID, decision: "approve", signal: abort.signal });
    const rejected = expect(first).rejects.toThrow(); abort.abort(); finish(); await rejected;
    expect(f.post).not.toHaveBeenCalled();
    await expect(f.ops.observe(f.coordinates)).resolves.toMatchObject({ state: "prepared" }); f.host.clear();
  });
  test("uncertain POST retains no replayable decision", async () => {
    const f = fixture(); f.post.mockRejectedValue(new Error("Fixture lost response"));
    await f.ops.observe(f.coordinates);
    await expect(f.ops.decide({ ...f.coordinates, reviewId: CHALLENGE_ID, decision: "approve" })).rejects.toThrow();
    await expect(f.ops.observe(f.coordinates)).rejects.toThrow();
    await expect(f.ops.decide({ ...f.coordinates, reviewId: CHALLENGE_ID, decision: "approve" })).rejects.toThrow();
    expect(f.sign).toHaveBeenCalledOnce(); expect(f.post).toHaveBeenCalledOnce(); f.host.clear();
  });
  test.each([{ providers: [] as string[] }, { providers: ["fixture.second", "fixture.first", "fixture.second"] }])("serializes the explicit ordered ordinary stack", async ({ providers }) => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({ turn: sessionTurnResponse(), duplicate: false });
    const host = createAgenticHostOperations(routeClient(vi.fn(), post), currentPresenterAuthority());
    const ops = host.operations.bindAgenticView({ moduleId: "ai.branespace.shell.agentic", viewId: "ordinary-filters" });
    await ops.submitAgentSessionTurn!({ sessionId: SESSION_ID, presetId: PRESET_ID, presetRevision: PRESET_REVISION,
      sequentialPresetId: SEQUENTIAL_PRESET_ID, sequentialPresetRevision: SEQUENTIAL_PRESET_REVISION,
      goalTextBlocks: ["Filter this ordinary turn."], runControls: { computerAllowance: 4, delegationLifetimeSeconds: 600, responseOperators: providers } });
    expect(post.mock.calls[0]![1].body).toMatchObject({ run_defaults: { response_operators: [...providers] } });
    providers.push("fixture.later");
    expect((post.mock.calls[0]![1].body as { run_defaults: { response_operators: string[] } }).run_defaults.response_operators).not.toContain("fixture.later");
    host.clear();
  });
});
