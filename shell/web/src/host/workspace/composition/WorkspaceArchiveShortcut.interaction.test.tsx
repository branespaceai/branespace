import { afterEach, describe, expect, test, vi } from "vitest";
import type { AgentSessionSummary, AgentSessionMutationOutcome } from "../../../contracts/agents/agentic";
import {
  agenticHost, agenticViewOperationsForSessions, bindAgenticView, deferred,
  renderWorkspace, secondaryAgentSession, sessionWorkspace, setupWorkspaceFixtures,
  spatialAgentSession, waitFor,
} from "./workspaceFixtures";

describe("conversation archive keyboard workflow", () => {
  setupWorkspaceFixtures();
  afterEach(() => vi.restoreAllMocks());

  test.each(["MacIntel", "Win32", "Linux x86_64"])("archives the selected conversation directly on %s", async platform => {
    vi.spyOn(navigator, "platform", "get").mockReturnValue(platform);
    const first = spatialAgentSession(), second = secondaryAgentSession();
    let catalog: AgentSessionSummary[] = [first.summary, second.summary];
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({ sessions: catalog, corpusRevision: 1 }));
    const archivePending = deferred<AgentSessionMutationOutcome>();
    sessionWorkspace.archiveAgentSession = vi.fn(async ({ sessionId }) => {
      const summary = catalog.find(item => item.sessionId === sessionId)!;
      const archived = { ...summary, archived: true, revision: summary.revision + 1 };
      catalog = catalog.map(item => item.sessionId === sessionId ? archived : item);
      if (sessionId === second.summary.sessionId) return archivePending.promise;
      return { session: archived, duplicate: false };
    });
    bindAgenticView.mockImplementation(() => agenticViewOperationsForSessions([first, second]));
    const { host, dispose } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll('[role="tab"]').length === 2);
    const secondTab = [...host.querySelectorAll<HTMLElement>('[role="tab"]')]
      .find(tab => tab.textContent?.includes(second.summary.title))!;
    secondTab.click();
    await waitFor(() => secondTab.getAttribute("aria-selected") === "true");
    const press = (repeat = false) => window.dispatchEvent(new KeyboardEvent("keydown", {
      key: "A", metaKey: platform === "MacIntel", ctrlKey: platform !== "MacIntel",
      shiftKey: true, repeat, bubbles: true, cancelable: true,
    }));
    press();
    expect(document.querySelector('.workspace-session-action-dialog')).toBeNull();
    expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledExactlyOnceWith({
      sessionId: second.summary.sessionId, signal: expect.any(AbortSignal),
    });
    press(); // A second deliberate keypress during the command is ignored too.
    press(true);
    expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledTimes(1);
    archivePending.resolve({ session: catalog.find(item => item.sessionId === second.summary.sessionId)!, duplicate: false });
    await waitFor(() => host.querySelectorAll('[role="tab"]').length === 1 &&
      host.querySelector('.workspace-toast')?.textContent?.includes("Session archived."));
    expect(new URL(location.href).searchParams.get("session")).toBe(first.summary.sessionId);
    expect(document.activeElement).toBe(host.querySelector('[role="tab"]'));
    press(true); // Holding the shortcut must not consume the next conversation.
    expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledTimes(1);
    press();
    await waitFor(() => host.querySelectorAll('[role="tab"]').length === 0);
    expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledTimes(2);
    expect(sessionWorkspace.deleteAgentSessionPermanently).not.toHaveBeenCalled();
    expect(sessionWorkspace.createAgentSession).not.toHaveBeenCalled();
    expect(catalog.every(summary => summary.archived)).toBe(true);
    dispose();
    press();
    expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledTimes(2);
  });
});
