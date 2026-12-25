import { createSignal, type JSX } from "solid-js";

import { render } from "solid-js/web";

import { afterEach, beforeEach, vi } from "vitest";

import type {
  AgenticHostOperations,
  AgenticViewOperations,
  AgentSessionTurn,
  AgentSessionView,
  AgentSessionWorkspaceOperations,
  ModelOnlyCompositionPresetCatalog,
} from "../../../contracts/agents/agentic";

import type { DomainRecordOperations } from "../../../contracts/records/domainRecords";
import type { RunRequestControlsSource } from "../../../contracts/agents/runRequestControls";

import type { PluginViewOperations, PluginViewTypeDescriptor } from "../../../contracts/plugins/pluginViews";

import type { SpatialSemanticNeighborhood } from "../../../contracts/relevance/spatial";

import { ShellCompositionWorkspace } from "./ShellCompositionWorkspace";

const AGENT_PROVIDER = "ai.branespace.agent.default";

const MODEL_PROVIDER = "ai.branespace.model.default";

const SEMANTIC_NAVIGATION_TEST_DEADLINE_MS = 35_000;

const activeDisposers: Array<() => void> = [];

let bindAgenticView: ReturnType<typeof vi.fn<AgenticHostOperations["bindAgenticView"]>>;

let sessionWorkspace: AgentSessionWorkspaceOperations;

function agenticHost(): AgenticHostOperations {
  return { sessionWorkspace, bindAgenticView };
}

function installedViewDescriptor(): PluginViewTypeDescriptor {
  return {
    declaringPluginId: "ai.example.records",
    pluginName: "Example records",
    pluginVersion: "1.0.0",
    viewTypeId: "example.records.view.v1",
    title: "Example records",
    description: "Browse local example records.",
    declarationDigest: `sha256:${"a".repeat(64)}`,
    manifestDigest: `sha256:${"b".repeat(64)}`,
    activationLifecycleRevision: 7,
    runtimeArtifactRevision: `sha256:${"c".repeat(64)}`,
    assets: [
      {
        role: "script",
        path: "web/example.js",
        sizeBytes: 32,
        contentDigest: `sha256:${"d".repeat(64)}`,
      },
    ],
    recordAccess: [
      {
        recordTypeId: "example.record.v1",
        declarationDigest: `sha256:${"e".repeat(64)}`,
        operations: ["query", "read", "present_create"],
      },
    ],
  };
}

function emptyDomainRecordOperations(): DomainRecordOperations {
  return {
    listDomainRecordTypes: vi.fn(async () => ({
      schemaVersion: 1,
      recordTypes: [],
    })),
    queryDomainRecords: vi.fn(),
    readDomainRecord: vi.fn(),
    createDomainRecord: vi.fn(),
    replaceDomainRecord: vi.fn(),
    tombstoneDomainRecord: vi.fn(),
  } as unknown as DomainRecordOperations;
}

function mountWorkspaceRoot(view: () => JSX.Element, tabsMount?: HTMLElement) {
  const host = document.createElement("div");
  if (tabsMount) document.body.append(tabsMount, host);
  else document.body.append(host);
  const disposeSolid = render(view, host);
  const dispose = () => {
    disposeSolid();
    tabsMount?.remove();
    host.remove();
  };
  activeDisposers.push(dispose);
  return { host, dispose };
}

function renderWorkspace(
  agenticHost: AgenticHostOperations,
  options: {
    onArchiveDialogClose?: () => void;
    spatialEnabledByDefault?: boolean;
    runControls?: RunRequestControlsSource;
    pluginViews?: PluginViewOperations;
    domainRecords?: DomainRecordOperations;
  } = {},
) {
  const [utilityRequest, setUtilityRequest] = createSignal<
    | {
        id: number;
        command: "toggle-spatial" | "toggle-safe-mode" | "open-archive";
      }
    | undefined
  >();
  let utilityRequestId = 0;
  const { dispose } = mountWorkspaceRoot(() => (
    <ShellCompositionWorkspace
      agenticHost={agenticHost}
      runControls={options.runControls}
      domainRecords={options.domainRecords}
      onArchiveDialogClose={options.onArchiveDialogClose}
      pluginViews={options.pluginViews}
      spatialEnabledByDefault={options.spatialEnabledByDefault}
      utilityRequest={utilityRequest()}
    />
  ));
  return {
    host: document.body,
    dispose,
    requestUtility(command: "toggle-spatial" | "toggle-safe-mode" | "open-archive") {
      utilityRequestId += 1;
      setUtilityRequest({ id: utilityRequestId, command });
    },
  };
}

function localModelCatalog(): ModelOnlyCompositionPresetCatalog {
  return {
    defaultPresetId: "preset_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    presets: [
      {
        presetId: "preset_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        displayName: "Local model",
        agentProviderId: AGENT_PROVIDER,
        agentProviderPluginId: "ai.branespace.agent",
        modelProviderId: MODEL_PROVIDER,
        modelProviderPluginId: "ai.branespace.model",
        modelId: "local-model:latest",
        revision: "rev_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        availability: "available",
        availabilityReason: null,
      },
    ],
  };
}

function agenticViewOperations(): AgenticViewOperations {
  const session = spatialAgentSession();
  return {
    importLocalArtifact: vi.fn<AgenticViewOperations["importLocalArtifact"]>(),
    listModelOnlyCompositionPresets: vi
      .fn<AgenticViewOperations["listModelOnlyCompositionPresets"]>()
      .mockResolvedValue(localModelCatalog()),
    inspectModelOnlyRunAuthority: vi
      .fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>()
      .mockResolvedValue({
      operation: "inspect",
      state: "active",
      reason: "active",
      agentProviderId: "ai.branespace.agent.default",
      agentProviderPluginId: "ai.branespace.agent",
      modelProviderId: "ai.branespace.model.default",
      modelProviderPluginId: "ai.branespace.model",
      modelId: "local-model:latest",
      providerClass: "local_process",
      dataEgressClass: "local_only",
      connectionTypeId: null,
      callerPluginId: "ai.branespace.agent",
      capabilityName: "model.infer",
      riskClass: "high",
      executionProfile:
        "agent.run.single_move.conversation_history.model_only.v1",
      bindingDigest: `sha256:${"1".repeat(64)}`,
      requiredGrants: [
        {
          kind: "leaf_model",
          state: "active",
          authorityScopeSchemaId: "model.infer.authority_scope.v1",
          authorityScopeDigest: `sha256:${"2".repeat(64)}`,
        },
        {
          kind: "conversation_history",
          state: "active",
          authorityScopeSchemaId:
            "agent.run.conversation_context_egress_authority_scope.v2",
          authorityScopeDigest: `sha256:${"3".repeat(64)}`,
        },
      ],
      conjunctionActive: true,
      alreadyGranted: false,
      reactivated: false,
      grantFound: false,
      alreadyRevoked: false,
      }),
    grantModelOnlyRunAuthority: vi.fn(),
    revokeModelOnlyRunAuthority: vi.fn(),
    listModelOptions: vi
      .fn<AgenticViewOperations["listModelOptions"]>()
      .mockImplementation(async (providerId) => ({
        state: "ready",
        reason: null,
        requestedProviderId: providerId,
        providerId,
        providerPluginId: "ai.branespace.model",
        capabilityName: "model.infer",
        providerClass: "local_process",
        dataEgressClass: "local_only",
        connectionTypeId: null,
        providerArtifactDigest: null,
        options: [
          { modelId: "local-model:latest", availability: "available" },
        ],
      })),
    listProviderAccountModels: vi
      .fn<AgenticViewOperations["listProviderAccountModels"]>()
      .mockImplementation(async (providerId) => ({
        state: "unavailable",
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
    submitModelOnlyRun: vi.fn(),
    listDurableModelOnlyRuns: vi.fn(async () => ({
      runs: [
        {
          jobId: "job-spatial-1",
          createdAt: "2026-08-19T10:00:00Z",
          inspectionState: "completed",
          inspectionReason: "Durable spatial lifecycle evidence.",
          agentRunInvocationId: "agent-invocation-spatial-1",
          runId: "run-spatial-1",
          moveId: "move-spatial-1",
          childModelInvocationId: "model-invocation-spatial-1",
          jobState: "completed",
          runState: "completed",
          moveState: "completed",
          relationId: "relation-spatial-1",
          outerTraceEventId: "trace-spatial-1",
          failureClosureEventId: null,
          diagnosticCount: 0,
        },
      ],
      scannedThroughSequence: 0,
      historyTruncated: false,
    })),
    listAgentSessions: vi.fn(async () => ({ sessions: [session.summary] })),
    createAgentSession: vi.fn(async () => ({
      session: session.summary,
      duplicate: false,
    })),
    getAgentSession: vi.fn(async () => session),
    submitAgentSessionTurn: vi.fn(async () => ({
      turn: session.turns[0]!,
      duplicate: false,
    })),
  };
}

function agenticViewOperationsForSessions(
  sessions: readonly AgentSessionView[],
): AgenticViewOperations {
  const operations = agenticViewOperations();
  return {
    ...operations,
    listAgentSessions: vi.fn(async () => ({
      sessions: sessions.map((session) => session.summary),
    })),
    getAgentSession: vi.fn(async ({ sessionId }) => {
      const session = sessions.find(
        (candidate) => candidate.summary.sessionId === sessionId,
      );
      if (session === undefined) throw new Error("Unknown durable test session.");
      return session;
    }),
    cancelAgentSessionTurn: vi.fn(),
  };
}

function spatialAgentSession(): AgentSessionView {
  const sessionId = "1aaaaaaa-0000-4000-8000-000000000001";
  const turnId = "2aaaaaaa-0000-4000-8000-000000000002";
  const createdAt = "2026-08-19T10:00:00.000Z";
  const updatedAt = "2026-08-19T10:00:02.000Z";
  return {
    summary: {
      sessionId,
      title: "Spatial durable session",
      createdAt,
      updatedAt,
      turnCount: 1,
      latestTurnId: turnId,
      latestTurnState: "completed",
      activeTurnId: null,
      activeTurnState: null,
      archived: false,
      revision: 1,
    },
    turns: [
      {
        turnId,
        sessionId,
        state: "completed",
        revision: 3,
        selection: {
          presetId: "preset_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
          presetRevision: "rev_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
          presetDisplayName: "Local model",
          agentProviderId: AGENT_PROVIDER,
          agentProviderPluginId: "ai.branespace.agent",
          modelProviderId: MODEL_PROVIDER,
          modelProviderPluginId: "ai.branespace.model",
          modelId: "local-model:latest",
        },
        submittedMessageId: "3aaaaaaa-0000-4000-8000-000000000003",
        submittedTextBlocks: ["Preserve this turn across refreshes."],
        submittedContentError: null,
        attachments: [],
        attachmentEgressConfirmed: false,
        outputMessageId: "4aaaaaaa-0000-4000-8000-000000000004",
        outputTextBlocks: ["Durable spatial lifecycle evidence."],
        outputContentError: null,
        outputArtifacts: [],
        outputArtifactsError: null,
        agentRunInvocationId: "agent-invocation-spatial-1",
        jobId: "job-spatial-1",
        runId: "run-spatial-1",
        moveId: "move-spatial-1",
        reasonCode: "completed",
        reason: "Durable spatial lifecycle evidence.",
        providerFailureCode: null,
        acceptedEventSequence: 10,
        latestEventSequence: 12,
        createdAt,
        updatedAt,
        startedAt: "2026-08-19T10:00:01.000Z",
        terminalAt: updatedAt,
      },
    ],
    hasMore: false,
    nextCursor: null,
  };
}

function secondaryAgentSession(): AgentSessionView {
  const base = spatialAgentSession();
  const sessionId = "5aaaaaaa-0000-4000-8000-000000000005";
  const turnId = "6aaaaaaa-0000-4000-8000-000000000006";
  return {
    ...base,
    summary: {
      ...base.summary,
      sessionId,
      title: "Secondary durable session",
      latestTurnId: turnId,
      revision: 2,
    },
    turns: base.turns.map((turn) => ({
      ...turn,
      sessionId,
      turnId,
      submittedMessageId: "7aaaaaaa-0000-4000-8000-000000000007",
      submittedTextBlocks: ["Restore this second session after refresh."],
      outputMessageId: "8aaaaaaa-0000-4000-8000-000000000008",
      outputTextBlocks: ["Durable secondary lifecycle evidence."],
      jobId: "job-spatial-2",
      runId: "run-spatial-2",
      moveId: "move-spatial-2",
    })),
  };
}

function numberedAgentSession(index: number): AgentSessionView {
  const base = spatialAgentSession();
  const serial = index.toString(16).padStart(12, "0");
  const sessionId = `10000000-0000-4000-8000-${serial}`;
  const turnId = `20000000-0000-4000-8000-${serial}`;
  return {
    ...base,
    summary: {
      ...base.summary,
      sessionId,
      title: `Overflow conversation ${index}`,
      latestTurnId: turnId,
      revision: index,
    },
    turns: base.turns.map((turn) => ({
      ...turn,
      sessionId,
      turnId,
      submittedMessageId: `30000000-0000-4000-8000-${serial}`,
      submittedTextBlocks: [`Overflow prompt ${index}.`],
      outputMessageId: `40000000-0000-4000-8000-${serial}`,
      outputTextBlocks: [`Overflow response ${index}.`],
      jobId: `job-overflow-${index}`,
      runId: `run-overflow-${index}`,
      moveId: `move-overflow-${index}`,
    })),
  };
}

function semanticNeighborhoodForSessions(
  focusSession: AgentSessionView,
  targetSession: AgentSessionView,
  focusSessionId: string,
  focusTurnId: string | undefined,
  target?: { turn: AgentSessionTurn; title: string },
): SpatialSemanticNeighborhood {
  const focusTurn = focusSession.turns[0]!;
  const targetTurn = target?.turn ?? targetSession.turns[0]!;
  return {
    schemaId: "spatial.semantic_neighborhood.v1",
    state: "ready",
    focusSessionId,
    focusTurnId: focusTurnId ?? null,
    sourceWatermark: 12,
    providerId: "ai.branespace.spatial.local_lexical.default",
    providerPluginId: "ai.branespace.spatial.local_lexical",
    providerCapabilityName: "spatial.semantic_neighborhood.rank",
    truncated: false,
    nodes: [
      {
        braneId: focusTurn.outputMessageId!,
        sessionId: focusSession.summary.sessionId,
        turnId: focusTurn.turnId,
        role: "assistant",
        title: "Current answer",
        summary: focusTurn.outputTextBlocks.join(" "),
        createdAt: focusTurn.updatedAt,
        sourceEventSequence: focusTurn.latestEventSequence,
        isFocus: true,
      },
      {
        braneId: targetTurn.outputMessageId!,
        sessionId: targetSession.summary.sessionId,
        turnId: targetTurn.turnId,
        role: "assistant",
        title: target?.title ?? "Related answer",
        summary: targetTurn.outputTextBlocks.join(" "),
        createdAt: targetTurn.updatedAt,
        sourceEventSequence: targetTurn.latestEventSequence,
        isFocus: false,
      },
    ],
    edges: [
      {
        sourceBraneId: focusTurn.outputMessageId!,
        targetBraneId: targetTurn.outputMessageId!,
        kind: "semantic_similarity",
        score: 0.9,
        rank: 1,
      },
    ],
  };
}

function runtimeProjection() {
  return {
    started: true,
    lifecycle_error: null,
    activation_error: null,
    active_providers: [
      {
        provider_id: AGENT_PROVIDER,
        provider_plugin_id: "ai.branespace.agent",
        capability_name: "agent.run",
        risk_class: "high",
        handler_registered: true,
      },
      {
        provider_id: MODEL_PROVIDER,
        provider_plugin_id: "ai.branespace.model",
        capability_name: "model.infer",
        risk_class: "high",
        handler_registered: true,
      },
    ],
  };
}

function queryButton(root: ParentNode, label: string) {
  return Array.from(root.querySelectorAll("button")).find(
    (button) => button.textContent?.trim() === label,
  );
}

function viewMenuTrigger(root: ParentNode): HTMLButtonElement | undefined {
  return root.querySelector<HTMLButtonElement>('button[aria-label="Choose a view type"]') ?? undefined;
}

function openViewMenu(root: ParentNode): HTMLElement {
  const trigger = viewMenuTrigger(root);
  if (trigger === undefined) throw new Error("Missing + View menu.");
  if (trigger.getAttribute("aria-expanded") !== "true") {
    trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
  }
  const menu = document.getElementById(trigger.getAttribute("aria-controls") ?? "");
  if (menu === null) throw new Error("Missing portaled + View menu.");
  return menu;
}

function chooseViewType(root: ParentNode, title: string): void {
  const item = Array.from(
    openViewMenu(root).querySelectorAll<HTMLElement>("[role='menuitem']"),
  ).find((item) => item.querySelector("strong")?.textContent === title);
  if (item === undefined) throw new Error(`Missing ${title} view type.`);
  item.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
}

function openSessionOptions(
  root: ParentNode,
  index = 0,
): { trigger: HTMLButtonElement; panel: HTMLElement } {
  const trigger = root.querySelectorAll<HTMLButtonElement>(
    'button[aria-label^="Session options for "]',
  )[index];
  if (trigger === undefined) throw new Error(`Missing session menu ${index}.`);
  trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
  const panel = document.getElementById(trigger.getAttribute("aria-controls") ?? "");
  if (panel === null) throw new Error(`Missing portaled session menu ${index}.`);
  return { trigger, panel };
}

function activateMenuItem(item: HTMLElement | undefined): void {
  if (item === undefined) throw new Error("Missing menu action.");
  item.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
}

async function waitForElement<T extends Element>(
  root: ParentNode,
  selector: string,
): Promise<T> {
  await waitFor(() => root.querySelector(selector) !== null);
  const value = root.querySelector<T>(selector);
  if (value === null) throw new Error(`Missing ${selector}.`);
  return value;
}

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function deferred<T>(): {
  readonly promise: Promise<T>;
  readonly resolve: (value: T) => void;
} {
  let resolve: ((value: T) => void) | undefined;
  const promise = new Promise<T>((complete) => {
    resolve = complete;
  });
  return {
    promise,
    resolve(value) {
      if (resolve === undefined) {
        throw new Error("Deferred promise is unavailable.");
      }
      resolve(value);
    },
  };
}

async function waitUntilAborted(signal: AbortSignal): Promise<void> {
  if (signal.aborted) return;
  await new Promise<void>((resolve) => {
    signal.addEventListener("abort", () => resolve(), { once: true });
  });
}

async function waitFor(assertion: () => boolean | undefined): Promise<void> {
  // Lazy bundled modules may still be compiling during a fresh multi-file run.
  const deadline = performance.now() + 2_000;
  while (performance.now() < deadline) {
    if (assertion()) {
      return;
    }
    await new Promise((resolve) => window.setTimeout(resolve, 2));
  }
  throw new Error("Timed out waiting for contribution workspace state.");
}

async function flushMicrotasks(): Promise<void> {
  for (let attempt = 0; attempt < 8; attempt += 1) {
    await Promise.resolve();
  }
}

export function setupWorkspaceFixtures(): void {
  beforeEach(() => {
    document.body.replaceChildren();
    vi.stubGlobal("ResizeObserver", class {
      observe() {}
      unobserve() {}
      disconnect() {}
    });
    window.history.replaceState({}, "", "/");
    vi.stubGlobal("confirm", vi.fn(() => true));
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () => jsonResponse(runtimeProjection())),
    );
    bindAgenticView = vi.fn(() => agenticViewOperations());
    let createdCount = 0;
    sessionWorkspace = {
      readAgentSessionCreationReceipt: async () => null,
      waitForAgentSessionCorpusRevision: vi.fn(
        async ({ afterRevision, waitMilliseconds, signal }) => {
          if (waitMilliseconds === 0) {
            return { revision: 1, changed: afterRevision < 1 };
          }
          await waitUntilAborted(signal);
          throw new DOMException("Aborted", "AbortError");
        },
      ),
      listAgentSessions: vi.fn(async () => ({
        sessions: [spatialAgentSession().summary],
        corpusRevision: 1,
      })),
      createAgentSession: vi.fn(async () => {
        createdCount += 1;
        return {
          session: {
            ...spatialAgentSession().summary,
            sessionId: `9aaaaaaa-0000-4000-8000-${String(createdCount).padStart(12, "0")}`,
            title: `New session ${createdCount}`,
          },
          duplicate: false,
        };
      }),
      renameAgentSession: vi.fn(async ({ sessionId, title }) => ({
        session: { ...spatialAgentSession().summary, sessionId, title },
        duplicate: false,
      })),
      archiveAgentSession: vi.fn(async ({ sessionId }) => ({
        session: {
          ...spatialAgentSession().summary,
          sessionId,
          archived: true,
        },
        duplicate: false,
      })),
      restoreAgentSession: vi.fn(async ({ sessionId }) => ({
        session: { ...spatialAgentSession().summary, sessionId },
        duplicate: false,
      })),
      deleteAgentSessionPermanently: vi.fn<
        AgentSessionWorkspaceOperations["deleteAgentSessionPermanently"]
      >(async ({ sessionId }) => ({
          sessionId,
          deleted: true,
          duplicate: false,
          contentCleanupPending: false,
        })),
    };
  });

  afterEach(() => {
    for (const dispose of activeDisposers.splice(0)) {
      dispose();
    }
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });
}

export {
  activeDisposers,
  AGENT_PROVIDER,
  agenticHost,
  agenticViewOperations,
  agenticViewOperationsForSessions,
  bindAgenticView,
  chooseViewType,
  deferred,
  emptyDomainRecordOperations,
  flushMicrotasks,
  installedViewDescriptor,
  jsonResponse,
  localModelCatalog,
  MODEL_PROVIDER,
  mountWorkspaceRoot,
  numberedAgentSession,
  openSessionOptions,
  activateMenuItem,
  queryButton,
  renderWorkspace,
  runtimeProjection,
  secondaryAgentSession,
  SEMANTIC_NAVIGATION_TEST_DEADLINE_MS,
  semanticNeighborhoodForSessions,
  sessionWorkspace,
  spatialAgentSession,
  viewMenuTrigger,
  openViewMenu,
  waitFor,
  waitForElement,
  waitUntilAborted,
};
