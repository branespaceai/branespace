import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { describe, expect, test, vi } from "vitest";
import type { IndexingNoticeSource } from "../../../contracts/relevance/recovery";
import { SpatialRelevanceQueryError } from "../../../contracts/relevance/spatial";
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

  test("combines reindexing and a failed lookup without confusing their recovery or duplicating alerts", async () => {
    const index = noticeSource();
    const session = spatialAgentSession();
    const target = secondaryAgentSession();
    const operations = agenticViewOperationsForSessions([session, target]);
    let unavailable = true;
    operations.querySpatialSemanticNeighborhood = vi.fn(async (options) => {
      if (unavailable) throw new SpatialRelevanceQueryError("unavailable", "Unavailable");
      return semanticNeighborhoodForSessions(session, target, options.focusSessionId, options.focusTurnId);
    });
    bindAgenticView.mockImplementation(() => operations);
    const host = document.createElement("div"); document.body.append(host);
    const dispose = render(() => <ShellCompositionWorkspace agenticHost={agenticHost()}
      indexingNotice={index.source} spatialEnabledByDefault />, host);
    activeDisposers.push(() => { dispose(); host.remove(); });
    await waitFor(() => host.textContent?.includes("Related conversations could not be checked.") === true);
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
