import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import type { AgentSessionView, AgenticViewOperations } from "../../../contracts/agents/agentic";
import { SpatialRelevanceQueryError } from "../../../contracts/relevance/spatial";
import { ShellCompositionWorkspace } from "./ShellCompositionWorkspace";
import { createIndexingController, type IndexingController } from "../../indexing/controller";
import { IndexingDialog } from "../../indexing/IndexingDialog";
import type { RelevanceIndex } from "../../../contracts/relevance/reindex";
import {
  SEMANTIC_NAVIGATION_TEST_DEADLINE_MS,
  activeDisposers,
  agenticHost,
  agenticViewOperationsForSessions,
  bindAgenticView,
  flushMicrotasks,
  queryButton,
  renderWorkspace,
  secondaryAgentSession,
  semanticNeighborhoodForSessions,
  sessionWorkspace,
  setupWorkspaceFixtures,
  spatialAgentSession,
  waitFor,
  waitForElement,
  waitUntilAborted,
} from "./workspaceFixtures";

describe("Shell contribution workspace", () => {
  setupWorkspaceFixtures();

  test("reviews an authorized index from compact details and recovers without a composer warning or reload", async () => {
    const focus = spatialAgentSession(), target = secondaryAgentSession();
    let index: RelevanceIndex = {
      sourcePluginId: "example.conversations", ownerPluginId: "example.relevance",
      embeddingProviderId: "example.embedding", embeddingModelId: "model-b", externalEgress: false,
      state: "needs_reindex", needsReindex: true, targetKey: "new-target", confirmationDigest: "confirmation",
      jobId: "old-job", completedRevisions: null, totalRevisions: null, canReindex: true,
    };
    const operations = agenticViewOperationsForSessions([focus, target]);
    operations.querySpatialSemanticNeighborhood = vi.fn(async ({ focusSessionId, focusTurnId }) => {
      if (index.state !== "ready") throw new SpatialRelevanceQueryError("indexing_needs_attention", "Index unavailable");
      return semanticNeighborhoodForSessions(focus, target, focusSessionId, focusTurnId);
    });
    bindAgenticView.mockImplementation(() => operations);
    const indexingOperations = {
      inspectRelevanceIndexes: vi.fn(async () => [index]),
      startRelevanceReindex: vi.fn(async () => {
        index = { ...index, state: "indexing", jobId: "new-job", canReindex: false,
          needsReindex: false, completedRevisions: 0, totalRevisions: 10 };
        return index;
      }),
    };
    const permissions = vi.fn();
    let indexing!: IndexingController;
    const host = document.createElement("div"); document.body.append(host);
    const dispose = render(() => {
      indexing = createIndexingController({ relevance: () => indexingOperations, memory: () => undefined,
        settings: () => undefined, profiles: () => undefined, providers: async () => [], enabled: () => true });
      return <>
        <ShellCompositionWorkspace agenticHost={agenticHost()} spatialEnabledByDefault
          indexingNotice={indexing.notice}
          relevanceAuthorizationRevision={indexing.relevanceRevision()} onOpenIndexing={indexing.openRelevance}
          onOpenRelevancePermissions={permissions} />
        <IndexingDialog controller={indexing} name={value => value} onPermissions={permissions} onOperationalStatus={() => {}} />
      </>;
    }, host);
    activeDisposers.push(() => { dispose(); host.remove(); });
    await waitFor(() => host.querySelector<HTMLButtonElement>('[aria-label="Indexing details"]')?.hidden === false);
    const alert = host.querySelector(".conversation-recovery")!;
    expect(alert.textContent).not.toContain("Reindexing needed");
    expect(alert.nextElementSibling?.classList.contains("agentic-composer")).toBe(true);
    expect(alert.querySelectorAll(".agentic-notice")).toHaveLength(0);
    expect(alert.querySelector(".spatial-indexing-setup")).toBeNull();
    host.querySelector<HTMLButtonElement>('[aria-label="Indexing details"]')!.click();
    await waitFor(() => document.querySelector('.related-read-status-details') !== null);
    document.querySelector<HTMLButtonElement>(".conversation-indexing-review")!.click();
    await waitFor(() => document.body.textContent?.includes("The model or plugin setup has changed.") === true);
    expect(permissions).not.toHaveBeenCalled();
    expect(indexingOperations.startRelevanceReindex).not.toHaveBeenCalled();
    [...document.querySelectorAll<HTMLButtonElement>("button")].find(item => item.textContent === "Reindex now")!.click();
    await waitFor(() => document.querySelector('[role="progressbar"]') !== null);
    expect(indexingOperations.startRelevanceReindex).toHaveBeenCalledExactlyOnceWith({
      sourcePluginId: "example.conversations", confirmationDigest: "confirmation", confirmed: true,
    });
    indexing.close();
    index = { ...index, state: "ready", canReindex: true, completedRevisions: 10 };
    await indexing.refresh();
    await waitFor(() => host.querySelector('button[aria-label="Open related session: Related answer"]') !== null);
    expect(host.querySelector(".spatial-status .agentic-notice__message")).toBeNull();
    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(1);
  });

  test("refreshes conversation relevance after a permission change without reloading the workspace", async () => {
    const focusSession = spatialAgentSession();
    const targetSession = secondaryAgentSession();
    let authorized = false;
    const operations = agenticViewOperationsForSessions([focusSession, targetSession]);
    const query = vi.fn<NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>>(
      async ({ focusSessionId, focusTurnId }) => {
        if (!authorized) throw new SpatialRelevanceQueryError("permission_needed", "Permission required");
        return semanticNeighborhoodForSessions(focusSession, targetSession, focusSessionId, focusTurnId);
      },
    );
    operations.querySpatialSemanticNeighborhood = query;
    bindAgenticView.mockImplementation(() => operations);
    const [authorizationRevision, setAuthorizationRevision] = createSignal(0);
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => <ShellCompositionWorkspace agenticHost={agenticHost()}
      spatialEnabledByDefault relevanceAuthorizationRevision={authorizationRevision()} />, host);
    activeDisposers.push(() => { dispose(); host.remove(); });
    const permissionWarning = () => host.querySelector<HTMLElement>(".spatial-status .agentic-notice__message");
    await waitFor(() => permissionWarning()?.textContent?.includes("Allow access to your selected sources") === true);
    const readsBeforeGrant = query.mock.calls.length;

    authorized = true;
    setAuthorizationRevision(1);
    await waitFor(() => host.querySelector('button[aria-label="Open related session: Related answer"]') !== null);
    expect(permissionWarning()).toBeNull();
    expect(query).toHaveBeenCalledTimes(readsBeforeGrant + 1);

    authorized = false;
    setAuthorizationRevision(2);
    await waitFor(() => permissionWarning()?.textContent?.includes("Allow access to your selected sources") === true);
    expect(host.querySelector<HTMLButtonElement>('button[aria-label="Open related session: Related answer"]')?.disabled).toBe(true);
    expect(query).toHaveBeenCalledTimes(readsBeforeGrant + 2);
    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(1);
  });

  test("degrades retained semantic navigation on corpus-monitor loss and recovers only after a catalog fence", async () => {
    const focusSession = spatialAgentSession();
    const targetSession = secondaryAgentSession();
    let rejectLongWait: ((reason: unknown) => void) | undefined;
    let longWaitCount = 0;
    sessionWorkspace.waitForAgentSessionCorpusRevision = vi.fn(
      async ({ afterRevision, waitMilliseconds, signal }) => {
        if (waitMilliseconds === 0) {
          return { revision: 1, changed: afterRevision < 1 };
        }
        longWaitCount += 1;
        if (longWaitCount === 1) {
          return await new Promise<never>((_, reject) => {
            rejectLongWait = reject;
          });
        }
        await waitUntilAborted(signal);
        throw new DOMException("Aborted", "AbortError");
      },
    );
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [focusSession.summary, targetSession.summary],
    }));
    const operations = agenticViewOperationsForSessions([
      focusSession,
      targetSession,
    ]);
    operations.querySpatialSemanticNeighborhood = vi.fn(async (request) =>
      semanticNeighborhoodForSessions(
        focusSession,
        targetSession,
        request.focusSessionId,
        request.focusTurnId,
      ),
    );
    bindAgenticView.mockImplementation(() => operations);
    const { host } = renderWorkspace(agenticHost(), {
      spatialEnabledByDefault: true,
    });

    const enhancement = await waitForElement<HTMLElement>(
      host,
      '[role="tabpanel"]:not([hidden]) .spatial-enhancement',
    );
    await waitFor(() => enhancement.dataset.semanticProjectionState === "current");
    const relatedLabel = 'button[aria-label="Open related session: Related answer"]';
    expect(host.querySelector(relatedLabel)).not.toBeNull();
    await waitFor(() => rejectLongWait !== undefined);

    rejectLongWait?.(new TypeError("canonical monitor disconnected"));
    await waitFor(
      () => enhancement.dataset.semanticProjectionState === "degraded",
    );
    expect(
      host.querySelector<HTMLButtonElement>(relatedLabel)?.disabled,
    ).toBe(true);

    await new Promise((resolve) => window.setTimeout(resolve, 1_050));
    await waitFor(
      () => vi.mocked(sessionWorkspace.listAgentSessions).mock.calls.length >= 2,
    );
    await waitFor(() => enhancement.dataset.semanticProjectionState === "current");
    expect(
      host.querySelector<HTMLButtonElement>(relatedLabel)?.disabled,
    ).toBe(false);
    expect(
      vi.mocked(operations.querySpatialSemanticNeighborhood!).mock.calls.length,
    ).toBeGreaterThanOrEqual(2);
  });

  test("fetches, renders, and focuses an exact semantic target outside the bounded transcript window", async () => {
    const focusSession = spatialAgentSession();
    const ordinaryTargetSession = secondaryAgentSession();
    const ordinaryTargetTurn = ordinaryTargetSession.turns[0]!;
    const exactTargetTurn = {
      ...ordinaryTargetTurn,
      turnId: "6bbbbbbb-0000-4000-8000-000000000006",
      submittedMessageId: "7bbbbbbb-0000-4000-8000-000000000007",
      submittedTextBlocks: ["Restore an exact turn beyond the page cap."],
      outputMessageId: "8bbbbbbb-0000-4000-8000-000000000008",
      outputTextBlocks: ["Exact durable lifecycle evidence beyond page 20."],
      acceptedEventSequence: 2_501,
      latestEventSequence: 2_502,
    };
    const targetSession: AgentSessionView = {
      ...ordinaryTargetSession,
      summary: {
        ...ordinaryTargetSession.summary,
        turnCount: 2_501,
        latestTurnId: exactTargetTurn.turnId,
      },
      hasMore: true,
      nextCursor: 2_000,
    };
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [focusSession.summary],
    }));
    const operations = agenticViewOperationsForSessions([
      focusSession,
      targetSession,
    ]);
    operations.getAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSession"]>
    >(async ({ sessionId, afterSequence }) => {
      if (sessionId === focusSession.summary.sessionId) return focusSession;
      if (sessionId !== targetSession.summary.sessionId) {
        throw new Error("Unknown durable test session.");
      }
      return {
        summary: targetSession.summary,
        turns: afterSequence === undefined ? [ordinaryTargetTurn] : [],
        hasMore: true,
        nextCursor: (afterSequence ?? 0) + 100,
      };
    });
    operations.getAgentSessionTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async ({ sessionId, turnId }) => {
      if (
        sessionId !== targetSession.summary.sessionId ||
        turnId !== exactTargetTurn.turnId
      ) {
        throw new Error("Unknown exact durable test turn.");
      }
      return exactTargetTurn;
    });
    operations.querySpatialSemanticNeighborhood = vi.fn<
      NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
    >(async ({ focusSessionId, focusTurnId }) => {
      if (focusSessionId !== focusSession.summary.sessionId) {
        return {
          schemaId: "spatial.semantic_neighborhood.v1",
          state: "empty",
          focusSessionId,
          focusTurnId: focusTurnId ?? null,
          sourceWatermark: 12,
          providerId: "ai.branespace.spatial.local_lexical.default",
          providerPluginId: "ai.branespace.spatial.local_lexical",
          providerCapabilityName: "spatial.semantic_neighborhood.rank",
          truncated: false,
          nodes: [],
          edges: [],
        };
      }
      const focusTurn = focusSession.turns[0]!;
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
            sessionId: focusSessionId,
            turnId: focusTurn.turnId,
            role: "assistant",
            title: "Current answer",
            summary: focusTurn.outputTextBlocks.join(" "),
            createdAt: focusTurn.updatedAt,
            sourceEventSequence: focusTurn.latestEventSequence,
            isFocus: true,
          },
          {
            braneId: exactTargetTurn.outputMessageId!,
            sessionId: targetSession.summary.sessionId,
            turnId: exactTargetTurn.turnId,
            role: "assistant",
            title: "Related answer",
            summary: exactTargetTurn.outputTextBlocks.join(" "),
            createdAt: exactTargetTurn.updatedAt,
            sourceEventSequence: exactTargetTurn.latestEventSequence,
            isFocus: false,
          },
        ],
        edges: [
          {
            sourceBraneId: focusTurn.outputMessageId!,
            targetBraneId: exactTargetTurn.outputMessageId!,
            kind: "semantic_similarity",
            score: 0.9,
            rank: 1,
          },
        ],
      };
    });
    bindAgenticView.mockImplementation(() => operations);
    const { host } = renderWorkspace(agenticHost());

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    queryButton(host, "Enable spatial")?.click();
    const related = await waitForElement<HTMLButtonElement>(
      host,
      'button[aria-label="Open related session: Related answer"]',
    );
    related.click();

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 2);
    const exactMessage = await waitForElement<HTMLElement>(
      host,
      `[data-spatial-id="${exactTargetTurn.outputMessageId}"]`,
    );
    await waitFor(() => document.activeElement === exactMessage);
    expect(exactMessage.dataset.spatialTurnId).toBe(exactTargetTurn.turnId);
    expect(exactMessage.classList).toContain(
      "agentic-session-message--semantic-target",
    );
    expect(
      host
        .querySelector(`[role="tabpanel"]:not([hidden])`)
        ?.contains(exactMessage),
    ).toBe(true);
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      targetSession.summary.sessionId,
    );
    expect(new URL(window.location.href).searchParams.get("turn")).toBe(
      exactTargetTurn.turnId,
    );
    expect(new URL(window.location.href).searchParams.get("message")).toBe(
      exactTargetTurn.outputMessageId,
    );
    expect(operations.getAgentSession).toHaveBeenCalledWith(
      expect.objectContaining({ sessionId: targetSession.summary.sessionId }),
    );
    expect(
      vi.mocked(operations.getAgentSession!).mock.calls.filter(
        ([request]) => request.sessionId === targetSession.summary.sessionId,
      ),
    ).toHaveLength(20);
    expect(operations.getAgentSessionTurn).toHaveBeenCalledWith({
      sessionId: targetSession.summary.sessionId,
      turnId: exactTargetTurn.turnId,
      signal: expect.any(AbortSignal),
    });
  });

  test("fails closed when a semantic particle targets a known archived session", async () => {
    const focusSession = spatialAgentSession();
    const targetBase = secondaryAgentSession();
    const archivedTarget: AgentSessionView = {
      ...targetBase,
      summary: { ...targetBase.summary, archived: true },
    };
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [focusSession.summary, archivedTarget.summary],
    }));
    sessionWorkspace.createAgentSession = vi.fn();
    const operations = agenticViewOperationsForSessions([
      focusSession,
      archivedTarget,
    ]);
    operations.getAgentSessionTurn = vi.fn();
    operations.querySpatialSemanticNeighborhood = vi.fn(async (request) =>
      semanticNeighborhoodForSessions(
        focusSession,
        archivedTarget,
        request.focusSessionId,
        request.focusTurnId,
      ),
    );
    bindAgenticView.mockImplementation(() => operations);

    const { host } = renderWorkspace(agenticHost(), {
      spatialEnabledByDefault: true,
    });
    const related = await waitForElement<HTMLButtonElement>(
      host,
      'button[aria-label="Open related session: Related answer"]',
    );
    related.click();
    await waitFor(() =>
      Array.from(host.querySelectorAll<HTMLElement>(".spatial-live")).some(
        (candidate) =>
          candidate.textContent ===
            "Could not open the exact related message: Related answer.",
      ),
    );

    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(1);
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      focusSession.summary.sessionId,
    );
    expect(new URL(window.location.href).searchParams.get("turn")).toBeNull();
    expect(new URL(window.location.href).searchParams.get("message")).toBeNull();
    expect(
      vi.mocked(operations.getAgentSession!).mock.calls.some(
        ([request]) => request.sessionId === archivedTarget.summary.sessionId,
      ),
    ).toBe(false);
  });

  test("does not acknowledge semantic navigation when the exact canonical target is absent", async () => {
    const focusSession = spatialAgentSession();
    const targetSession = secondaryAgentSession();
    const missingMessageId = "9ddddddd-0000-4000-8000-000000000001";
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [focusSession.summary],
    }));
    const operations = agenticViewOperationsForSessions([
      focusSession,
      targetSession,
    ]);
    operations.querySpatialSemanticNeighborhood = vi.fn<
      NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
    >(async ({ focusSessionId, focusTurnId }) => {
      if (focusSessionId !== focusSession.summary.sessionId) {
        return {
          schemaId: "spatial.semantic_neighborhood.v1",
          state: "empty",
          focusSessionId,
          focusTurnId: focusTurnId ?? null,
          sourceWatermark: 12,
          providerId: "ai.branespace.spatial.local_lexical.default",
          providerPluginId: "ai.branespace.spatial.local_lexical",
          providerCapabilityName: "spatial.semantic_neighborhood.rank",
          truncated: false,
          nodes: [],
          edges: [],
        };
      }
      const focusTurn = focusSession.turns[0]!;
      const targetTurn = targetSession.turns[0]!;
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
            sessionId: focusSessionId,
            turnId: focusTurn.turnId,
            role: "assistant",
            title: "Current answer",
            summary: focusTurn.outputTextBlocks.join(" "),
            createdAt: focusTurn.updatedAt,
            sourceEventSequence: focusTurn.latestEventSequence,
            isFocus: true,
          },
          {
            braneId: missingMessageId,
            sessionId: targetSession.summary.sessionId,
            turnId: targetTurn.turnId,
            role: "assistant",
            title: "Stale related answer",
            summary: targetTurn.outputTextBlocks.join(" "),
            createdAt: targetTurn.updatedAt,
            sourceEventSequence: targetTurn.latestEventSequence,
            isFocus: false,
          },
        ],
        edges: [
          {
            sourceBraneId: focusTurn.outputMessageId!,
            targetBraneId: missingMessageId,
            kind: "semantic_similarity",
            score: 0.9,
            rank: 1,
          },
        ],
      };
    });
    bindAgenticView.mockImplementation(() => operations);
    const { host } = renderWorkspace(agenticHost());

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    queryButton(host, "Enable spatial")?.click();
    const related = await waitForElement<HTMLButtonElement>(
      host,
      'button[aria-label="Open related session: Stale related answer"]',
    );

    vi.useFakeTimers();
    try {
      related.click();
      await vi.advanceTimersByTimeAsync(SEMANTIC_NAVIGATION_TEST_DEADLINE_MS);
      await flushMicrotasks();

      const failure = Array.from(
        host.querySelectorAll<HTMLElement>(".spatial-live"),
      ).find((candidate) =>
        candidate.textContent?.includes("Could not open the exact related message"),
      );
      expect(failure?.textContent).toBe(
        "Could not open the exact related message: Stale related answer.",
      );
      expect(host.textContent).not.toContain(
        "Opened related session: Stale related answer.",
      );
      expect(
        host.querySelector(".agentic-session-message--semantic-target"),
      ).toBeNull();
      expect(new URL(window.location.href).searchParams.get("session")).toBe(
        targetSession.summary.sessionId,
      );
      expect(new URL(window.location.href).searchParams.get("turn")).toBeNull();
      expect(new URL(window.location.href).searchParams.get("message")).toBeNull();

      window.history.pushState(
        {},
        "",
        `/?session=${targetSession.summary.sessionId}` +
          `&turn=${targetSession.turns[0]!.turnId}` +
          `&message=${missingMessageId}`,
      );
      window.dispatchEvent(new PopStateEvent("popstate", { state: {} }));
      await vi.advanceTimersByTimeAsync(SEMANTIC_NAVIGATION_TEST_DEADLINE_MS);
      await flushMicrotasks();
      expect(new URL(window.location.href).searchParams.get("session")).toBe(
        targetSession.summary.sessionId,
      );
      expect(new URL(window.location.href).searchParams.get("turn")).toBeNull();
      expect(new URL(window.location.href).searchParams.get("message")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });
});
