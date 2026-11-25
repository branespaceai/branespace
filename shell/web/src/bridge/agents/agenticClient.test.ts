import {
  afterEach,
  describe,
  expect,
  test,
  vi,
} from "vitest";

import {
  AGENT_PROVIDER,
  SESSION_ID,
  TURN_ID,
  PRESET_REVISION,
  sessionTurnResponse,
  EMBEDDING_MODEL_ID,
  EMBEDDING_PROVIDER,
  MODEL_ID,
  MODEL_PROVIDER,
  PRESET_ID,
  SESSION_EXECUTION_PROFILE,
  TOOL_EXECUTION_PROFILE,
  VECTOR_SPACE_DIGEST,
  artifactImportResponse,
  completedSubmission,
  compositionPresets,
  embeddingModelOptions,
  jsonResponse,
  legacyInspection,
  modelAuthority,
  modelOptions,
  provider,
  providerAccountModels,
  routeClient,
  sequentialPresetCatalogResponse,
  toolAuthority,
  toolAuthoritySelection,
} from "./agenticClient.test.fixture";
import type {
  AgentSessionExecutionProfile,
  ModelOnlyRunAuthorityInput,
} from "../../contracts/agents/agentic";
import { ApiClientError } from "../transport/apiClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { agenticRuntimeOperations, createAgenticHostOperations } from "./agenticClient";
import { parseModelOnlyRunAuthority } from "./agenticProfileProjections";
import { parseTurn } from "./agentSessionProjections";

describe("Agentic Core HTTP adapter", () => {
  test("looks up only saved tool bindings for a profile suggestion and stops after revocation", async () => {
    const selection = { capabilityName: "image.generate" as const, providerId: "fixture.image",
      providerPluginId: "fixture.plugin", modelId: "saved-image-model" };
    const coordinate = { capability_name: selection.capabilityName, provider_id: selection.providerId,
      provider_plugin_id: selection.providerPluginId, model_id: selection.modelId };
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({
      schema_version: 1, catalog_digest: `sha256:${"b".repeat(64)}`, next_cursor: null,
      options: [{ ...coordinate, compatibility: "supported", evidence: "checked" }],
    });
    const host = createAgenticHostOperations(routeClient(vi.fn(), post));
    const read = host.operations.bindAgenticView({ moduleId: "agentic", viewId: "recovery" }).readSavedNativeTools!;
    const signal = new AbortController().signal;
    await expect(read([], signal)).rejects.toThrow();
    await expect(read([selection], signal)).resolves.toMatchObject([{ ...selection, compatibility: "supported", evidence: "checked" }]);
    host.clear();
    await expect(read([selection], signal)).rejects.toThrow();
    expect(post).toHaveBeenCalledExactlyOnceWith("/api/v1/onboarding/native-tool-options/query",
      expect.objectContaining({ body: { selections: [coordinate] }, signal }));
  });

  test.each([true, false, null])("preserves Core input origin evidence (%s) without changing output artifacts", proof => {
    const raw = sessionTurnResponse();
    const attachments = raw.attachments.map(item => ({ ...item, is_first_appearance: proof }));
    const turn = parseTurn({ ...raw, attachments }, SESSION_ID);
    expect(turn.attachments[0]?.isFirstAppearance).toBe(proof);
    expect(parseTurn(raw, SESSION_ID).attachments[0]?.isFirstAppearance).toBeUndefined();
    expect(() => parseTurn({ ...raw, attachments: attachments.map(item => ({ ...item, is_first_appearance: "true" })) }, SESSION_ID)).toThrow();
  });

  test.each([
    [null, true],
    [{ input_tokens: 100, output_tokens: 25, total_tokens: 125, model_calls: 3, reported_calls: 3, unreported_calls: 0 }, true],
    [{ input_tokens: 0, output_tokens: null, total_tokens: 0, model_calls: 1, reported_calls: 1, unreported_calls: 1 }, true],
    [{ input_tokens: null, output_tokens: null, total_tokens: null, model_calls: 1, reported_calls: 0, unreported_calls: 1 }, true],
    [{ input_tokens: -1, output_tokens: 1, total_tokens: 0, model_calls: 1, reported_calls: 1, unreported_calls: 0 }, false],
    [{ input_tokens: 2 ** 53, output_tokens: 0, total_tokens: 2 ** 53, model_calls: 1, reported_calls: 1, unreported_calls: 0 }, false],
    [{ input_tokens: 100, output_tokens: 25, total_tokens: 100, model_calls: 1, reported_calls: 1, unreported_calls: 0 }, false],
    [{ input_tokens: 0, output_tokens: null, total_tokens: 0, model_calls: 1, reported_calls: 1, unreported_calls: 0 }, false],
    [{ input_tokens: 1, output_tokens: 1, total_tokens: 2, model_calls: 1, reported_calls: 2, unreported_calls: 0 }, false],
  ])("parses optional per-turn token usage without confusing partial, zero, or unknown (%#)", (usage, valid) => {
    const parse = () => parseTurn({ ...sessionTurnResponse(), token_usage: usage }, SESSION_ID);
    if (!valid) expect(parse).toThrow();
    else expect(parse().tokenUsage?.totalTokens ?? null).toBe(usage?.total_tokens ?? null);
    expect(parseTurn(sessionTurnResponse(), SESSION_ID).tokenUsage).toBeUndefined();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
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

  test("accepts provider-declared multimodal embedding options and rejects unknown spaces", async () => {
    const catalog = embeddingModelOptions();
    catalog.options[0]!.vector_space.schema_id = "model.embed.multimodal.vector_space.v1";
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(catalog);
    const host = createAgenticHostOperations(routeClient(get, vi.fn()));
    const operations = host.operations.bindAgenticView({ moduleId: "ai.branespace.shell.agentic",
      viewId: "2aaaaaaa-0000-0000-8000-000000000002" });
    expect((await operations.listEmbeddingModelOptions(EMBEDDING_PROVIDER)).options[0]?.modelId).toBe(EMBEDDING_MODEL_ID);
    catalog.options[0]!.vector_space.schema_id = "unknown.space";
    await expect(operations.listEmbeddingModelOptions(EMBEDDING_PROVIDER)).rejects.toThrow();
    host.clear();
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
      { modelId: MODEL_ID, availability: "available", contextFacts: null },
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

  test("distinguishes local artifact preflight rejection from a malformed post-dispatch response", async () => {
    const postBinary = vi.fn<TrustedRouteClient["postBinary"]>().mockResolvedValue({});
    const host = createAgenticHostOperations(routeClient(vi.fn(), vi.fn(), vi.fn(), vi.fn(), postBinary));
    const operations = host.operations.bindAgenticView({ moduleId: "ai.branespace.shell.agentic", viewId: "import-preflight" });
    const input = { content: new Blob(["image"]), displayName: "x".repeat(256), mediaType: "image/png" };
    await expect(operations.importLocalArtifact({ input })).rejects.toMatchObject({ kind: "invalid_request" });
    expect(postBinary).not.toHaveBeenCalled();
    await expect(operations.importLocalArtifact({ input: { ...input, displayName: "image.png" } })).rejects.toBeInstanceOf(TypeError);
    expect(postBinary).toHaveBeenCalledOnce();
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

  test.each(["listModelOnlyCompositionPresets", "listSequentialCompositionPresets"] as const)(
    "%s isolates caller cancellation and cancels abandoned shared reads",
    async (method) => {
      const pending: { signal: AbortSignal; resolve: (value: unknown) => void }[] = [];
      const get = vi.fn<TrustedRouteClient["get"]>((_path, options) => new Promise((resolve, reject) => {
        const signal = options!.signal!;
        pending.push({ signal, resolve });
        signal.addEventListener("abort", () => reject(new DOMException("Cancelled", "AbortError")), { once: true });
      }));
      const host = createAgenticHostOperations(routeClient(get, vi.fn()));
      const first = host.operations.bindAgenticView({ moduleId: "audit", viewId: "first" });
      const second = host.operations.bindAgenticView({ moduleId: "audit", viewId: "second" });
      const cancelled = new AbortController();
      cancelled.abort();
      await expect(first[method]!({ signal: cancelled.signal })).rejects.toMatchObject({ name: "AbortError" });
      expect(get).not.toHaveBeenCalled();
      const oneLifetime = new AbortController();
      const twoLifetime = new AbortController();
      const one = first[method]!({ signal: oneLifetime.signal });
      const two = second[method]!({ signal: twoLifetime.signal });
      expect(get).toHaveBeenCalledOnce();
      const rejected = expect(one).rejects.toMatchObject({ name: "AbortError" });
      oneLifetime.abort();
      await rejected;
      expect(pending[0]!.signal.aborted).toBe(false);
      pending[0]!.resolve(method === "listModelOnlyCompositionPresets"
        ? compositionPresets() : sequentialPresetCatalogResponse());
      await expect(two).resolves.toHaveProperty("presets");

      const threeLifetime = new AbortController();
      const three = first[method]!({ signal: threeLifetime.signal });
      const abandoned = expect(three).rejects.toMatchObject({ name: "AbortError" });
      threeLifetime.abort();
      await abandoned;
      expect(pending[1]!.signal.aborted).toBe(true);
      const fresh = second[method]!();
      expect(get).toHaveBeenCalledTimes(3);
      expect(pending[2]!.signal.aborted).toBe(false);
      const closed = expect(fresh).rejects.toMatchObject({ name: "AbortError" });
      host.clear();
      await closed;
      expect(pending[2]!.signal.aborted).toBe(true);
      await expect(second[method]!()).rejects.toMatchObject({ name: "AbortError" });
      expect(get).toHaveBeenCalledTimes(3);
    },
  );

  test("bounds shared catalog reads even when transport ignores cancellation", async () => {
    vi.useFakeTimers();
    const pending: { signal: AbortSignal; resolve: (value: unknown) => void }[] = [];
    const get = vi.fn<TrustedRouteClient["get"]>((_path, options) => new Promise(resolve => {
      pending.push({ signal: options!.signal!, resolve });
    }));
    const host = createAgenticHostOperations(routeClient(get, vi.fn()));
    try {
      const view = host.operations.bindAgenticView({ moduleId: "audit", viewId: "deadline" });
      const loading = view.listModelOnlyCompositionPresets();
      await vi.advanceTimersByTimeAsync(9_000);
      expect(pending[0]!.signal.aborted).toBe(false);
      pending.shift()!.resolve(compositionPresets());
      await expect(loading).resolves.toHaveProperty("presets");
      const expired = expect(view.listModelOnlyCompositionPresets()).rejects.toMatchObject({ name: "AbortError" });
      await vi.advanceTimersByTimeAsync(20_000);
      await expired;
      expect(pending[0]!.signal.aborted).toBe(true);
      const fresh = view.listModelOnlyCompositionPresets();
      pending[0]!.resolve(compositionPresets());
      await vi.advanceTimersByTimeAsync(0);
      const shared = view.listModelOnlyCompositionPresets();
      expect(get).toHaveBeenCalledTimes(3);
      expect(pending[1]!.signal.aborted).toBe(false);
      pending[1]!.resolve(compositionPresets());
      await expect(fresh).resolves.toHaveProperty("presets");
      await expect(shared).resolves.toHaveProperty("presets");
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      host.clear();
      vi.useRealTimers();
    }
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
