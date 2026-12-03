import { pdfPreviewMocks } from "./pdfPreviewMock.test.fixture";
import { COMPOSER_PROFILE_STORAGE_KEY } from "../profiles/preference";
import type { AgenticViewOperations, ModelOnlyCompositionPresetCatalog, AgentSessionView, ImportedLocalArtifact, AgenticHostOperations, AgenticRuntimeOperations, AgentSessionSummary } from "../../../contracts/agents/agentic";
import type { RunRequestControlsSource } from "../../../contracts/agents/runRequestControls";
import type { AgenticModuleBindings } from "../workspace/module";
import type { SequentialCompositionPresetList } from "../../../contracts/onboarding/onboarding";
import { emptySession, completedSubmission, completedArtifactImport, emptyHistory, completedSessionTurn, sessionWithTurn, SESSION_ID } from "./sessions.test.fixture";
import { vi, afterEach } from "vitest";
import { runControlsFixture, defaultCatalog, defaultSequentialCatalog, authority, historyRevokedAuthority, defaultModelOptions, AGENT_PROVIDER, MODEL_PROVIDER, MODEL_ID } from "./profiles.test.fixture";
import { createAgenticModule } from "../workspace/module";
import type { AgenticSpatialSurfaceV3 } from "../../../contracts/relevance/spatial";
import { AGENTIC_WORKSPACE_CONTRIBUTION_ID, AGENTIC_FRONTEND_MODULE_ID } from "../workspace/descriptor";
import { waitFor } from "./browser.test.fixture";
import type { FrontendModuleContext, FrontendViewContext, Disposable } from "../../../composition/contracts";

export interface RenderOptions {
  readonly pendingInputs?: AgenticViewOperations["pendingInputs"];
  readonly functionTools?: AgenticViewOperations["functionTools"];
  readonly routing?: AgenticViewOperations["routing"];
  readonly onOpenProfiles?: AgenticModuleBindings["onOpenProfiles"];
  readonly onOpenRoutingProfileDetails?: AgenticModuleBindings["onOpenRoutingProfileDetails"];
  readonly responseConstruction?: AgenticViewOperations["responseConstruction"];
  readonly runControls?: RunRequestControlsSource;
  readonly onOpenFunctionToolProfileDetails?: AgenticModuleBindings["onOpenFunctionToolProfileDetails"];
  readonly onOpenRunControls?: AgenticModuleBindings["onOpenRunControls"];
  readonly awaitReady?: boolean;
  readonly catalog?: ModelOnlyCompositionPresetCatalog;
  readonly sequentialCatalog?: SequentialCompositionPresetList;
  readonly listModelOnlyCompositionPresets?: AgenticViewOperations["listModelOnlyCompositionPresets"];
  readonly listSequentialCompositionPresets?: AgenticViewOperations["listSequentialCompositionPresets"];
  readonly readSavedNativeTools?: AgenticViewOperations["readSavedNativeTools"];
  readonly readChatOnlyPresetId?: AgenticViewOperations["readChatOnlyPresetId"];
  readonly readComputerShellReview?: AgenticViewOperations["readComputerShellReview"];
  readonly onReviewWindowsShell?: AgenticModuleBindings["onReviewWindowsShell"];
  readonly durableSession?: AgentSessionView;
  readonly importLocalArtifact?: AgenticViewOperations["importLocalArtifact"];
  readonly submitModelOnlyRun?: AgenticViewOperations["submitModelOnlyRun"];
  readonly inspectModelOnlyRunAuthority?: AgenticViewOperations["inspectModelOnlyRunAuthority"];
  readonly grantModelOnlyRunAuthority?: AgenticViewOperations["grantModelOnlyRunAuthority"];
  readonly revokeModelOnlyRunAuthority?: AgenticViewOperations["revokeModelOnlyRunAuthority"];
  readonly listModelOptions?: AgenticViewOperations["listModelOptions"];
  readonly listProviderAccountModels?: AgenticViewOperations["listProviderAccountModels"];
  readonly cancelAgentSessionTurn?: AgenticViewOperations["cancelAgentSessionTurn"];
  readonly streamAgentSession?: AgenticViewOperations["streamAgentSession"];
  readonly getAgentSession?: AgenticViewOperations["getAgentSession"];
  readonly getAgentSessionTurn?: AgenticViewOperations["getAgentSessionTurn"];
  readonly getAgentSessionArtifactContent?: AgenticViewOperations["getAgentSessionArtifactContent"];
  readonly recoverAgentSessionTurnSubmission?: AgenticViewOperations["recoverAgentSessionTurnSubmission"];
  readonly submitAgentSessionTurn?: AgenticViewOperations["submitAgentSessionTurn"];
  readonly getAgentSessionComputerOperationApproval?: AgenticViewOperations["getAgentSessionComputerOperationApproval"];
  readonly decideAgentSessionComputerOperation?: AgenticViewOperations["decideAgentSessionComputerOperation"];
  readonly querySpatialSemanticNeighborhood?: AgenticViewOperations["querySpatialSemanticNeighborhood"];
  readonly onForkResponse?: AgenticModuleBindings["onForkResponse"];
  readonly subscribeAgentSessionSummary?: AgenticModuleBindings["subscribeAgentSessionSummary"];
  readonly subscribeCoreConfigurationInvalidation?: AgenticModuleBindings["subscribeCoreConfigurationInvalidation"];
  readonly subscribeSpatialCandidateCorpusInvalidation?: AgenticModuleBindings["subscribeSpatialCandidateCorpusInvalidation"];
  readonly subscribeSemanticNavigationTargets?: AgenticModuleBindings["subscribeSemanticNavigationTargets"];
  readonly onComputerOperationApprovalAttentionChange?: AgenticModuleBindings["onComputerOperationApprovalAttentionChange"];
}

export function moduleContext(): FrontendModuleContext {
  const disposable = () => ({ dispose() { } });
  return {
    moduleId: AGENTIC_FRONTEND_MODULE_ID,
    abortSignal: new AbortController().signal,
    extensions: { contribute: disposable },
    presentations: { register: disposable, decorate: disposable },
    uiCommands: { register: disposable },
  };
}

export function viewContext(
  state: unknown = { schemaVersion: 1, sessionId: SESSION_ID },
  viewId = "2aaaaaaa-0000-0000-8000-000000000002",
): FrontendViewContext {
  return {
    view: {
      id: viewId,
      moduleId: AGENTIC_FRONTEND_MODULE_ID,
      contributionId: AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      hostId: "ai.branespace.shell.native",
      title: "Agentic",
      state,
      createdAt: 1,
    },
    abortSignal: new AbortController().signal,
    extensions: { createOutlet: () => ({ dispose() { } }) },
    setTitle() { },
  };
}

export function testHostOperations(
  sessions: readonly AgentSessionSummary[],
  operationsByViewId: ReadonlyMap<string, AgenticViewOperations>,
): AgenticHostOperations {
  const fallback = sessions[0];
  if (fallback === undefined) throw new TypeError("Expected a test session.");
  return {
    sessionWorkspace: {
      readAgentSessionCreationReceipt: async () => null,
      waitForAgentSessionCorpusRevision: async ({ afterRevision }) => ({
        revision: afterRevision,
        changed: false,
      }),
      listAgentSessions: async () => ({ sessions }),
      createAgentSession: async () => ({ session: fallback, duplicate: false }),
      renameAgentSession: async ({ sessionId }) => ({
        session: sessions.find((session) => session.sessionId === sessionId) ?? fallback,
        duplicate: false,
      }),
      archiveAgentSession: async ({ sessionId }) => ({
        session: {
          ...(sessions.find((session) => session.sessionId === sessionId) ?? fallback),
          archived: true,
        },
        duplicate: false,
      }),
      restoreAgentSession: async ({ sessionId }) => ({
        session: {
          ...(sessions.find((session) => session.sessionId === sessionId) ?? fallback),
          archived: false,
        },
        duplicate: false,
      }),
      deleteAgentSessionPermanently: async ({ sessionId }) => ({
        sessionId,
        deleted: true,
        duplicate: false,
        contentCleanupPending: false,
      }),
    },
    bindAgenticView({ viewId }) {
      const operations = operationsByViewId.get(viewId);
      if (operations === undefined) {
        throw new TypeError(`Missing Agentic operations for ${viewId}.`);
      }
      return operations;
    },
  };
}

export function testSessionOperations(
  session: AgentSessionView,
  overrides: Partial<AgenticViewOperations> = {},
): AgenticViewOperations {
  return {
    importLocalArtifact: vi.fn(async ({ input }) =>
      completedArtifactImport(input.content),
    ),
    listModelOnlyCompositionPresets: vi.fn(async () => defaultCatalog()),
    listSequentialCompositionPresets: vi.fn(async () =>
      defaultSequentialCatalog(),
    ),
    inspectModelOnlyRunAuthority: vi.fn(async ({ selection }) =>
      authority(
        "inspect",
        "active",
        selection.modelId,
        selection.executionProfile,
      ),
    ),
    grantModelOnlyRunAuthority: vi.fn(async ({ selection }) =>
      authority(
        "grant",
        "active",
        selection.modelId,
        selection.executionProfile,
      ),
    ),
    revokeModelOnlyRunAuthority: vi.fn(async ({ selection }) =>
      authority(
        "revoke",
        "revoked",
        selection.modelId,
        selection.executionProfile,
      ),
    ),
    listModelOptions: vi.fn(async () => defaultModelOptions()),
    listProviderAccountModels: vi.fn(async (providerId) => ({
      state: "unavailable" as const,
      reason: "model provider account catalog unavailable.",
      requestedProviderId: providerId,
      providerId: null,
      providerPluginId: null,
      capabilityName: null,
      providerClass: null,
      dataEgressClass: null,
      connectionTypeId: null,
      providerArtifactDigest: null,
      models: [],
    })),
    listEmbeddingModelOptions: vi.fn(),
    submitModelOnlyRun: vi.fn(async () => completedSubmission()),
    listDurableModelOnlyRuns: vi.fn(async () => emptyHistory()),
    getAgentSession: vi.fn(async () => session),
    submitAgentSessionTurn: vi.fn(async () => {
      throw new Error("Unexpected Agentic turn submission in projection test.");
    }),
    ...overrides,
  };
}
/** Each suite owns its mounted views and reverse-order cleanup stack. */
export function createWorkspaceFixture() {

  const disposers: Disposable[] = [];

  afterEach(async () => {
    for (const disposable of disposers.splice(0).reverse()) {
      await disposable.dispose();
    }
    pdfPreviewMocks.openLocalPdfPreview.mockReset();
    document.body.replaceChildren();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    window.localStorage.removeItem(COMPOSER_PROFILE_STORAGE_KEY);
  });

  async function renderAgentic(options: RenderOptions = {}) {
    let durableSession = options.durableSession ?? emptySession();
    const submitLegacy =
      options.submitModelOnlyRun ?? vi.fn(async () => completedSubmission());
    const operations: AgenticViewOperations = {
      pendingInputs: options.pendingInputs,
      functionTools: options.functionTools,
      routing: options.routing,
      responseConstruction: options.responseConstruction,
      importLocalArtifact:
        options.importLocalArtifact ??
        vi.fn(async ({ input }) => completedArtifactImport(input.content)),
      listModelOnlyCompositionPresets:
        options.listModelOnlyCompositionPresets ??
        vi.fn(async () => options.catalog ?? defaultCatalog()),
      readSavedNativeTools: options.readSavedNativeTools,
      readChatOnlyPresetId: options.readChatOnlyPresetId,
      readComputerShellReview: options.readComputerShellReview,
      listSequentialCompositionPresets:
        options.listSequentialCompositionPresets ??
        vi.fn(async () => options.sequentialCatalog ?? defaultSequentialCatalog()),
      inspectModelOnlyRunAuthority:
        options.inspectModelOnlyRunAuthority ??
        vi.fn(async ({ selection }) =>
          authority(
            "inspect",
            "active",
            selection.modelId,
            selection.executionProfile,
          ),
        ),
      grantModelOnlyRunAuthority:
        options.grantModelOnlyRunAuthority ??
        vi.fn(async ({ selection }) =>
          authority(
            "grant",
            "active",
            selection.modelId,
            selection.executionProfile,
          ),
        ),
      revokeModelOnlyRunAuthority:
        options.revokeModelOnlyRunAuthority ??
        vi.fn(async ({ selection }) =>
          historyRevokedAuthority(selection.modelId, selection.executionProfile),
        ),
      listModelOptions:
        options.listModelOptions ?? vi.fn(async () => defaultModelOptions()),
      listProviderAccountModels:
        options.listProviderAccountModels ??
        vi.fn(async (providerId) => ({
          state: "unavailable" as const,
          reason: "model provider account catalog unavailable.",
          requestedProviderId: providerId,
          providerId: null,
          providerPluginId: null,
          capabilityName: null,
          providerClass: null,
          dataEgressClass: null,
          connectionTypeId: null,
          providerArtifactDigest: null,
          models: [],
        })),
      listEmbeddingModelOptions: vi.fn(),
      submitModelOnlyRun: submitLegacy,
      listDurableModelOnlyRuns: vi.fn(async () => emptyHistory()),
      listAgentSessions: vi.fn(async () => ({
        sessions: [durableSession.summary],
      })),
      createAgentSession: vi.fn(async () => ({
        session: durableSession.summary,
        duplicate: false,
      })),
      getAgentSession:
        options.getAgentSession ?? vi.fn(async () => durableSession),
      getAgentSessionTurn: options.getAgentSessionTurn,
      getAgentSessionArtifactContent:
        options.getAgentSessionArtifactContent,
      recoverAgentSessionTurnSubmission: options.recoverAgentSessionTurnSubmission,
      submitAgentSessionTurn: options.submitAgentSessionTurn ?? vi.fn(async (submission) => {
        const legacy = await submitLegacy({
          intent: {
            agentProviderId: AGENT_PROVIDER,
            modelProviderId: MODEL_PROVIDER,
            modelId: submission.modelId ?? MODEL_ID,
            goal: submission.goalTextBlocks.join("\n"),
          },
          signal: submission.signal,
        });
        if (legacy.state === "outcome_unknown") {
          throw new Error("lost durable acceptance response");
        }
        const turn = {
          ...completedSessionTurn(submission.goalTextBlocks, legacy),
          attachments: (submission.attachments ?? []).map(
            (attachment: ImportedLocalArtifact, index: number) => ({
              ...attachment,
              position: index + 1,
            }),
          ),
          attachmentEgressConfirmed: submission.attachmentEgressConfirmed ?? false,
        };
        durableSession = sessionWithTurn(durableSession, turn);
        return { turn, duplicate: false };
      }),
      getAgentSessionComputerOperationApproval:
        options.getAgentSessionComputerOperationApproval,
      decideAgentSessionComputerOperation:
        options.decideAgentSessionComputerOperation,
      cancelAgentSessionTurn: options.cancelAgentSessionTurn,
      streamAgentSession: options.streamAgentSession,
      querySpatialSemanticNeighborhood:
        options.querySpatialSemanticNeighborhood,
    };
    const commands: AgenticHostOperations = {
      sessionWorkspace: {
        readAgentSessionCreationReceipt: async () => null,
        waitForAgentSessionCorpusRevision: async ({ afterRevision }) => ({
          revision: afterRevision,
          changed: false,
        }),
        listAgentSessions: async () => ({ sessions: [durableSession.summary] }),
        createAgentSession: async () => ({
          session: durableSession.summary,
          duplicate: false,
        }),
        renameAgentSession: async () => ({
          session: durableSession.summary,
          duplicate: false,
        }),
        archiveAgentSession: async () => ({
          session: { ...durableSession.summary, archived: true },
          duplicate: false,
        }),
        restoreAgentSession: async () => ({
          session: durableSession.summary,
          duplicate: false,
        }),
        deleteAgentSessionPermanently: async ({ sessionId }) => ({
          sessionId,
          deleted: true,
          duplicate: false,
          contentCleanupPending: false,
        }),
      },
      bindAgenticView: vi.fn(() => operations),
    };
    const runtime: AgenticRuntimeOperations = {
      listProviders: vi.fn(),
    };
    const module = createAgenticModule({
      runtime,
      commands,
      runControls: Object.hasOwn(options, "runControls") ? options.runControls : runControlsFixture({
        computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null,
      }).source,
      onOpenFunctionToolProfileDetails: options.onOpenFunctionToolProfileDetails,
      onOpenProfiles: options.onOpenProfiles,
      onOpenRoutingProfileDetails: options.onOpenRoutingProfileDetails,
      onOpenRunControls: options.onOpenRunControls,
      onReviewWindowsShell: options.onReviewWindowsShell,
      onForkResponse: options.onForkResponse,
      subscribeAgentSessionSummary: options.subscribeAgentSessionSummary,
      subscribeCoreConfigurationInvalidation:
        options.subscribeCoreConfigurationInvalidation,
      subscribeSpatialCandidateCorpusInvalidation:
        options.subscribeSpatialCandidateCorpusInvalidation,
      subscribeSemanticNavigationTargets:
        options.subscribeSemanticNavigationTargets,
      onComputerOperationApprovalAttentionChange:
        options.onComputerOperationApprovalAttentionChange,
    });
    const moduleRuntime = await module.activate(moduleContext());
    disposers.push(moduleRuntime);
    let spatialSurface: AgenticSpatialSurfaceV3 | undefined;
    const context = viewContext();
    context.extensions.createOutlet = (descriptor) => {
      spatialSurface = descriptor.getSnapshot() as AgenticSpatialSurfaceV3;
      return { dispose() { } };
    };
    const controller = await moduleRuntime.createView(
      AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      context,
    );
    disposers.push(controller);
    const host = document.createElement("div");
    document.body.append(host);
    const mounted = await controller.mount(host, context);
    if (mounted !== undefined) disposers.push(mounted);
    await controller.activate?.();
    if (options.awaitReady !== false) {
      await waitFor(
        () =>
          host.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden ===
          true,
      );
    }
    return {
      host,
      operations,
      controller,
      context,
      getSpatialSurface() {
        if (spatialSurface === undefined) {
          throw new Error("Agentic spatial surface was not mounted.");
        }
        return spatialSurface;
      },
    };
  }

  async function disposeRenderedAgenticViews(): Promise<void> {
    for (const disposable of disposers.splice(0).reverse()) {
      await disposable.dispose();
    }
  }

  async function renderAgenticWithoutCommands() {
    const runtime: AgenticRuntimeOperations = { listProviders: vi.fn() };
    const module = createAgenticModule({ runtime, commands: undefined });
    const moduleRuntime = await module.activate(moduleContext());
    disposers.push(moduleRuntime);
    const controller = await moduleRuntime.createView(
      AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      viewContext(),
    );
    disposers.push(controller);
    const host = document.createElement("div");
    document.body.append(host);
    const mounted = await controller.mount(host, viewContext());
    if (mounted !== undefined) disposers.push(mounted);
    await controller.activate?.();
    return { host };
  }
  return { disposers, renderAgentic, disposeRenderedAgenticViews, renderAgenticWithoutCommands };
}
