import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { describe, expect, test, vi } from "vitest";
import type { IndexingNoticeSource } from "../../../contracts/relevance/recovery";
import { SpatialRelevanceIndexingPending, SpatialRelevanceQueryBusy, SpatialRelevanceQueryError } from "../../../contracts/relevance/spatial";
import type { AgenticViewOperations, AgentSessionView } from "../../../contracts/agents/agentic";
import { ShellCompositionWorkspace, type WorkspaceCommandRequest } from "./ShellCompositionWorkspace";
import { activeDisposers, agenticHost, agenticViewOperationsForSessions, bindAgenticView,
  sessionWorkspace, setupWorkspaceFixtures, spatialAgentSession, secondaryAgentSession, semanticNeighborhoodForSessions, waitFor } from "./workspaceFixtures";

describe("Conversation index recovery", () => {
  setupWorkspaceFixtures();

  function noticeSource() {
    let count = 4;
    const listeners = new Set<() => void>();
    const source: IndexingNoticeSource = {
      neededCount: () => count, review: vi.fn(),
      subscribe(listener) { listeners.add(listener); return { dispose: () => { listeners.delete(listener); } }; },
    };
    return { source, listeners, update(value: number) { count = value; for (const listener of listeners) listener(); } };
  }

  test("opens Plugins for an unavailable source, preserves fresh permission requirements, then clears after success", async () => {
    const session = spatialAgentSession();
    const target = secondaryAgentSession();
    const operations = agenticViewOperationsForSessions([session, target]);
    let release!: () => void;
    const pending = new Promise<void>(resolve => { release = resolve; });
    const query = vi.fn<NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>>()
      .mockRejectedValueOnce(new SpatialRelevanceQueryError("source_unavailable", "Unavailable"))
      .mockImplementationOnce(async () => {
        await pending;
        throw new SpatialRelevanceQueryError("permission_needed", "Permission required");
      })
      .mockImplementation(async options => semanticNeighborhoodForSessions(session, target, options.focusSessionId, options.focusTurnId));
    operations.querySpatialSemanticNeighborhood = query;
    bindAgenticView.mockImplementation(() => operations);
    const [revision, setRevision] = createSignal(0);
    const openPlugins = vi.fn();
    const openPermissions = vi.fn();
    const host = document.createElement("div"); document.body.append(host);
    const dispose = render(() => <ShellCompositionWorkspace agenticHost={agenticHost()}
      onOpenPlugins={openPlugins} onOpenRelevancePermissions={openPermissions}
      relevanceAuthorizationRevision={revision()} spatialEnabledByDefault />, host);
    activeDisposers.push(() => { dispose(); host.remove(); });
    await waitFor(() => host.textContent?.includes("The source plugin for related conversations is unavailable") === true);
    const panel = host.querySelector<HTMLElement>(".conversation-recovery")!;
    expect(panel.nextElementSibling?.classList.contains("agentic-composer")).toBe(true);
    expect(panel.querySelectorAll(".agentic-notice--warning[role=status]")).toHaveLength(1);
    expect(panel.textContent).not.toContain("could not be checked");
    expect(panel.querySelector(".spatial-indexing-setup, .spatial-retrieval-retry, .spatial-relevance-permissions")).toBeNull();
    const action = panel.querySelector<HTMLButtonElement>(".spatial-source-plugins")!;
    expect(action.textContent).toBe("Open plugins");
    action.click();
    expect(openPlugins).toHaveBeenCalledOnce();
    expect(query).toHaveBeenCalledOnce();
    setRevision(1);
    await waitFor(() => query.mock.calls.length === 2);
    expect(panel.hidden).toBe(false);
    expect(panel.querySelector(".spatial-source-plugins")).toBe(action);
    release();
    await waitFor(() => panel.textContent?.includes("Allow access to your selected sources") === true);
    expect(panel.querySelector(".spatial-source-plugins")).toBeNull();
    panel.querySelector<HTMLButtonElement>(".spatial-relevance-permissions")!.click();
    expect(openPermissions).toHaveBeenCalledExactlyOnceWith("query");
    expect(query).toHaveBeenCalledTimes(2);
    setRevision(2);
    await waitFor(() => panel.hidden === true);
    expect(query).toHaveBeenCalledTimes(3);
    expect(panel.textContent).not.toContain("The source plugin for related conversations is unavailable");
  });

  test("does not flash a failure during prolonged Core contention, then displays recovered results", async () => {
    const session = spatialAgentSession();
    const target = secondaryAgentSession();
    const operations = agenticViewOperationsForSessions([session, target]);
    let rejectInitial!: (error: unknown) => void;
    const initial = new Promise<never>((_resolve, reject) => { rejectInitial = reject; });
    const query = vi.fn<NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>>()
      .mockReturnValueOnce(initial)
      .mockRejectedValue(new SpatialRelevanceQueryBusy());
    operations.querySpatialSemanticNeighborhood = query;
    bindAgenticView.mockImplementation(() => operations);
    const host = document.createElement("div"); document.body.append(host);
    const dispose = render(() => <ShellCompositionWorkspace agenticHost={agenticHost()} spatialEnabledByDefault />, host);
    try {
      await waitFor(() => query.mock.calls.length === 1);
      vi.useFakeTimers();
      rejectInitial(new SpatialRelevanceQueryBusy());
      await vi.advanceTimersByTimeAsync(20_000);
      expect(query).toHaveBeenCalledTimes(4);
      expect(host.textContent).not.toContain("could not be checked");
      expect(host.querySelector(".spatial-retrieval-retry")).toBeNull();
      query.mockImplementation(async options => semanticNeighborhoodForSessions(session, target, options.focusSessionId, options.focusTurnId));
      await vi.advanceTimersByTimeAsync(10_000);
      expect(query).toHaveBeenCalledTimes(5);
      expect(host.querySelector<HTMLElement>(".spatial-status")?.dataset.semanticState).toBe("current");
      expect(host.textContent).not.toContain("could not be checked");
      expect(host.querySelector<HTMLElement>(".spatial-status")?.hidden).toBe(true);
    } finally { dispose(); host.remove(); vi.useRealTimers(); }
  });

  test("keeps the same failure panel through snapshots and pending indexing until recovery is confirmed", async () => {
    const session = spatialAgentSession();
    const target = secondaryAgentSession();
    const operations = agenticViewOperationsForSessions([session, target]);
    let snapshot: ((view: AgentSessionView) => void) | undefined;
    operations.streamAgentSession = vi.fn(({ signal, onSnapshot }) => new Promise<void>((resolve) => {
      snapshot = onSnapshot;
      signal?.addEventListener("abort", () => resolve(), { once: true });
    }));
    let rejectInitial!: (error: unknown) => void;
    const initial = new Promise<never>((_resolve, reject) => { rejectInitial = reject; });
    const query = vi.fn<NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>>()
      .mockReturnValueOnce(initial)
      .mockRejectedValueOnce(new SpatialRelevanceIndexingPending())
      .mockImplementation(async (options) => semanticNeighborhoodForSessions(session, target, options.focusSessionId, options.focusTurnId));
    operations.querySpatialSemanticNeighborhood = query;
    bindAgenticView.mockImplementation(() => operations);
    const host = document.createElement("div"); document.body.append(host);
    const dispose = render(() => <ShellCompositionWorkspace agenticHost={agenticHost()} spatialEnabledByDefault />, host);
    activeDisposers.push(() => { dispose(); host.remove(); });
    await waitFor(() => query.mock.calls.length === 1);
    vi.useFakeTimers();
    try {
      rejectInitial(new SpatialRelevanceQueryError("unavailable", "Unavailable"));
      await vi.advanceTimersByTimeAsync(0);
      const panel = host.querySelector<HTMLElement>(".conversation-recovery")!;
      expect(panel.hidden).toBe(true);
      await vi.advanceTimersByTimeAsync(5_000);
      expect(panel.textContent).toContain("Related conversations could not be checked.");
      const notice = panel.querySelector('[role="alert"]');
      const retry = panel.querySelector<HTMLButtonElement>(".spatial-retrieval-retry")!;
      retry.focus();
      snapshot?.({ ...session });
      await vi.advanceTimersByTimeAsync(0);
      expect(query).toHaveBeenCalledOnce();
      expect(panel.querySelector('[role="alert"]')).toBe(notice);
      expect(document.activeElement).toBe(retry);
      retry.click();
      await vi.advanceTimersByTimeAsync(0);
      expect(query).toHaveBeenCalledTimes(2);
      expect(panel.hidden).toBe(false);
      expect(panel.querySelector('[role="alert"]')).toBe(notice);
      expect(document.activeElement).toBe(retry);
      await vi.advanceTimersByTimeAsync(2_000);
      expect(query).toHaveBeenCalledTimes(3);
      expect(panel.hidden).toBe(true);
    } finally { vi.useRealTimers(); }
  });

  test("combines reindexing and a failed lookup without confusing their recovery or duplicating alerts", async () => {
    const index = noticeSource();
    const session = spatialAgentSession();
    const target = secondaryAgentSession();
    const operations = agenticViewOperationsForSessions([session, target]);
    let unavailable = true;
    let releaseInitial!: () => void;
    const initial = new Promise<void>(resolve => { releaseInitial = resolve; });
    operations.querySpatialSemanticNeighborhood = vi.fn(async (options) => {
      await initial;
      if (unavailable) throw new SpatialRelevanceQueryError("unavailable", "Unavailable");
      return semanticNeighborhoodForSessions(session, target, options.focusSessionId, options.focusTurnId);
    });
    bindAgenticView.mockImplementation(() => operations);
    const host = document.createElement("div"); document.body.append(host);
    const dispose = render(() => <ShellCompositionWorkspace agenticHost={agenticHost()}
      indexingNotice={index.source} spatialEnabledByDefault />, host);
    activeDisposers.push(() => { dispose(); host.remove(); });
    await waitFor(() => vi.mocked(operations.querySpatialSemanticNeighborhood!).mock.calls.length === 1);
    vi.useFakeTimers();
    try {
      releaseInitial();
      await vi.advanceTimersByTimeAsync(0);
      expect(host.textContent).toContain("Reindexing needed (4)");
      expect(host.textContent).not.toContain("Related conversations could not be checked.");
      await vi.advanceTimersByTimeAsync(5_000);
      expect(host.textContent).toContain("Related conversations could not be checked.");
    } finally { vi.useRealTimers(); }
    const panel = host.querySelector<HTMLElement>(".conversation-recovery")!;
    expect(panel.nextElementSibling?.classList.contains("agentic-composer")).toBe(true);
    expect(panel.textContent).toContain("Reindexing needed (4)");
    expect(panel.querySelectorAll(".agentic-notice")).toHaveLength(1);
    const review = panel.querySelector<HTMLButtonElement>(".conversation-indexing-review")!;
    review.focus();
    index.update(4);
    expect(document.activeElement).toBe(review);
    review.click();
    expect(index.source.review).toHaveBeenCalledExactlyOnceWith(true);
    // The other owner still reports a failure after indexes recover.
    index.update(0);
    expect(panel.hidden).toBe(false);
    expect(panel.textContent).not.toContain("Reindexing needed");
    expect(panel.textContent).toContain("Related conversations could not be checked.");
    index.update(4);
    unavailable = false;
    panel.querySelector<HTMLButtonElement>(".spatial-retrieval-retry")!.click();
    await waitFor(() => !panel.textContent?.includes("could not be checked"));
    expect(panel.hidden).toBe(false);
    expect(panel.textContent).toContain("Reindexing needed (4)");
    expect(panel.querySelector('[role="status"]')).not.toBeNull();
    index.update(0);
    expect(panel.hidden).toBe(true);
    dispose();
    await waitFor(() => index.listeners.size === 0);
  });

  test("retains index review on an empty conversation with spatial disabled, enabled, and disabled again", async () => {
    const index = noticeSource();
    const session = { ...spatialAgentSession(), turns: [] };
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({ sessions: [session.summary] }));
    bindAgenticView.mockImplementation(() => agenticViewOperationsForSessions([session]));
    const [utility, setUtility] = createSignal<WorkspaceCommandRequest>();
    const host = document.createElement("div"); document.body.append(host);
    const dispose = render(() => <ShellCompositionWorkspace agenticHost={agenticHost()}
      indexingNotice={index.source} utilityRequest={utility()} />, host);
    activeDisposers.push(() => { dispose(); host.remove(); });
    await waitFor(() => host.textContent?.includes("Reindexing needed (4)") === true);
    const panel = host.querySelector<HTMLElement>(".conversation-recovery")!;
    expect(panel.hidden).toBe(false);
    setUtility({ id: 1, command: "toggle-spatial" });
    await waitFor(() => host.querySelector(".spatial-enhancement") !== null);
    expect(panel.hidden).toBe(false);
    setUtility({ id: 2, command: "toggle-spatial" });
    await waitFor(() => host.querySelector(".spatial-enhancement") === null);
    expect(panel.hidden).toBe(false);
    expect(host.querySelectorAll(".conversation-recovery")).toHaveLength(1);
    panel.querySelector<HTMLButtonElement>(".conversation-indexing-review")!.click();
    expect(index.source.review).toHaveBeenCalledTimes(1);
  });
});
