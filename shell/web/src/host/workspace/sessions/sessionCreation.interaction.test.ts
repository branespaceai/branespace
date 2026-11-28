import { createComponent, createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import type {
  AgentSessionCreateOutcome,
  AgentSessionView,
  AgentSessionWorkspaceOperations,
} from "../../../contracts/agents/agentic";
import {
  activeDisposers,
  agenticHost,
  agenticViewOperationsForSessions,
  bindAgenticView,
  chooseViewType,
  deferred,
  numberedAgentSession,
  renderWorkspace,
  sessionWorkspace,
  setupWorkspaceFixtures,
  spatialAgentSession,
} from "../composition/workspaceFixtures";
import { ShellCompositionWorkspace } from "../composition/ShellCompositionWorkspace";

function emptyConversation(index: number, title: string): AgentSessionView {
  const { summary } = numberedAgentSession(index);
  return {
    summary: {
      ...summary, title, revision: 1, turnCount: 0, latestTurnId: null, latestTurnState: null,
    },
    turns: [], hasMore: false, nextCursor: null,
  };
}

async function openWorkspace() {
  vi.useFakeTimers();
  vi.stubGlobal("scrollTo", vi.fn());
  const original = spatialAgentSession();
  const created = emptyConversation(1, "Requested conversation");
  const unrelated = emptyConversation(2, "Another window’s conversation");
  const next = emptyConversation(3, "Next conversation");
  bindAgenticView.mockImplementation(() =>
    agenticViewOperationsForSessions([original, created, unrelated, next]),
  );
  const read = vi.fn<AgentSessionWorkspaceOperations["readAgentSessionCreationReceipt"]>()
    .mockResolvedValue(null);
  sessionWorkspace.readAgentSessionCreationReceipt = read;
  const create = vi.mocked(sessionWorkspace.createAgentSession);
  const list = vi.mocked(sessionWorkspace.listAgentSessions);
  const { host } = renderWorkspace(agenticHost());
  await vi.advanceTimersByTimeAsync(0);
  const tabs = () => [...host.querySelectorAll<HTMLElement>("[role='tab']")];
  expect(tabs()).toHaveLength(1);
  const selected = () => tabs().find(tab => tab.getAttribute("aria-selected") === "true");
  const chooseConversation = () => chooseViewType(host, "Conversation");
  const toast = () => host.querySelector(".workspace-toast")?.textContent;
  list.mockClear(); // Initial restoration lists the existing conversations.
  return { original, created, unrelated, next, read, create, list, tabs, selected, chooseConversation, toast };
}

describe("Creating a durable conversation from the view menu", () => {
  afterEach(() => vi.useRealTimers());
  setupWorkspaceFixtures();

  test("keeps waiting past three seconds for a successful first request", async () => {
    const { created, read, create, list, tabs, selected, chooseConversation, toast } = await openWorkspace();
    const delayed = deferred<AgentSessionCreateOutcome>();
    create.mockReturnValueOnce(delayed.promise);
    chooseConversation();
    await vi.advanceTimersByTimeAsync(4_000);

    expect(tabs()).toHaveLength(1);
    expect(toast()).toContain("Creating a view");
    expect(create.mock.calls[0]?.[0]?.signal?.aborted).toBe(false);
    expect(read).not.toHaveBeenCalled();
    expect(list).not.toHaveBeenCalled();

    delayed.resolve({ session: created.summary, duplicate: false });
    await vi.advanceTimersByTimeAsync(0);
    expect(tabs()).toHaveLength(2);
    expect(selected()?.textContent).toContain(created.summary.title);
    expect(create).toHaveBeenCalledTimes(1);
    expect(read).not.toHaveBeenCalled();
    expect(list).not.toHaveBeenCalled();
  });

  test.each(["timeout", "lost response"])("recovers the exact conversation by receipt after a %s", async failure => {
    const catalogChange = deferred<Awaited<ReturnType<AgentSessionWorkspaceOperations["waitForAgentSessionCorpusRevision"]>>>();
    vi.mocked(sessionWorkspace.waitForAgentSessionCorpusRevision).mockReturnValueOnce(catalogChange.promise);
    const { original, created, unrelated, read, create, list, tabs, selected, chooseConversation } = await openWorkspace();
    const responseLost = deferred<void>();
    create.mockImplementationOnce(async () => {
      await responseLost.promise;
      throw new ApiClientError("Lost response", "network");
    });
    read.mockResolvedValueOnce(created.summary);

    chooseConversation();
    // Another window commits while our POST is still pending.
    await vi.advanceTimersByTimeAsync(14_000);
    list.mockResolvedValue({ sessions: [unrelated.summary, created.summary, original.summary], corpusRevision: 2 });
    catalogChange.resolve({ revision: 2, changed: true });
    await vi.advanceTimersByTimeAsync(0);
    expect(list).toHaveBeenCalledTimes(1);
    expect(tabs()).toHaveLength(1);
    expect(read).not.toHaveBeenCalled();
    list.mockClear();

    if (failure === "timeout") {
      await vi.advanceTimersByTimeAsync(16_000);
      expect(create.mock.calls[0]?.[0]?.signal?.aborted).toBe(true);
      expect(read).toHaveBeenCalledTimes(1);
    }
    responseLost.resolve();
    await vi.advanceTimersByTimeAsync(0);

    const key = create.mock.calls[0]?.[0]?.idempotencyKey;
    expect(key).toEqual(expect.any(String));
    expect(read).toHaveBeenCalledExactlyOnceWith({ idempotencyKey: key, signal: expect.any(AbortSignal) });
    expect(list).not.toHaveBeenCalled();
    expect(create).toHaveBeenCalledTimes(1);
    expect(tabs()).toHaveLength(2);
    expect(selected()?.textContent).toContain(created.summary.title);
    expect(new URL(window.location.href).searchParams.get("session")).toBe(created.summary.sessionId);
    expect(tabs().some(tab => tab.textContent?.includes(unrelated.summary.title))).toBe(false);
  });

  test.each(["no receipt", "unclassified HTTP 410"])("retries the same request after %s and uses a fresh key after confirmation", async reason => {
    const { created, next, read, create, tabs, selected, chooseConversation, toast } = await openWorkspace();
    if (reason === "unclassified HTTP 410") read.mockRejectedValueOnce(new ApiClientError("Gone", "http", 410));
    create.mockRejectedValueOnce(new ApiClientError("Lost response", "network"))
      .mockResolvedValueOnce({ session: created.summary, duplicate: true })
      .mockResolvedValueOnce({ session: next.summary, duplicate: false });
    chooseConversation();
    await vi.advanceTimersByTimeAsync(0);

    const key = create.mock.calls[0]?.[0]?.idempotencyKey;
    expect(key).toEqual(expect.any(String));
    expect(read).toHaveBeenCalledTimes(1);
    expect(tabs()).toHaveLength(1);
    expect(toast()).toContain("continue the same request");
    await vi.advanceTimersByTimeAsync(5_000);
    expect(create).toHaveBeenCalledTimes(1);

    chooseConversation();
    await vi.advanceTimersByTimeAsync(0);
    expect(read.mock.calls.map(([request]) => request.idempotencyKey)).toEqual([key, key]);
    expect(create.mock.calls.map(([request]) => request?.idempotencyKey)).toEqual([key, key]);
    expect(tabs()).toHaveLength(2);
    expect(selected()?.textContent).toContain(created.summary.title);

    chooseConversation();
    await vi.advanceTimersByTimeAsync(0);
    const newKey = create.mock.calls[2]?.[0]?.idempotencyKey;
    expect(newKey).toEqual(expect.any(String));
    expect(newKey).not.toBe(key);
    expect(create).toHaveBeenCalledTimes(3);
    expect(read).toHaveBeenCalledTimes(2);
    expect(tabs()).toHaveLength(3);
    expect(selected()?.textContent).toContain(next.summary.title);
  });

  test("a definite refusal leaves the original tab selected and skips reconciliation", async () => {
    const { original, read, create, list, tabs, selected, chooseConversation, toast } = await openWorkspace();
    create.mockRejectedValueOnce(new ApiClientError("Forbidden", "http", 403));
    chooseConversation();
    await vi.advanceTimersByTimeAsync(0);

    expect(tabs()).toHaveLength(1);
    expect(selected()?.textContent).toContain(original.summary.title);
    expect(toast()).toContain("declined");
    expect(create).toHaveBeenCalledTimes(1);
    expect(read).not.toHaveBeenCalled();
    expect(list).not.toHaveBeenCalled();
  });

  test("a deleted receipt ends the old request so another click can create a fresh conversation", async () => {
    const { next, read, create, tabs, selected, chooseConversation, toast } = await openWorkspace();
    create.mockRejectedValueOnce(new ApiClientError("Lost response", "network"))
      .mockResolvedValueOnce({ session: next.summary, duplicate: false });
    read.mockRejectedValueOnce(new ApiClientError("Gone", "http", 410, "conversation_creation_deleted"));

    chooseConversation();
    await vi.advanceTimersByTimeAsync(0);
    const oldKey = create.mock.calls[0]?.[0]?.idempotencyKey;
    expect(oldKey).toEqual(expect.any(String));
    expect(read.mock.calls.map(([request]) => request.idempotencyKey)).toEqual([oldKey]);
    expect(tabs()).toHaveLength(1);
    expect(toast()).toContain("since been deleted");

    chooseConversation();
    await vi.advanceTimersByTimeAsync(0);
    expect(create).toHaveBeenCalledTimes(2);
    const newKey = create.mock.calls[1]?.[0]?.idempotencyKey;
    expect(newKey).toEqual(expect.any(String));
    expect(newKey).not.toBe(oldKey);
    expect(read).toHaveBeenCalledTimes(1);
    expect(tabs()).toHaveLength(2);
    expect(selected()?.textContent).toContain(next.summary.title);
  });

  test("reconnecting to an empty catalog preserves an unconfirmed creation for explicit recovery", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("scrollTo", vi.fn());
    const created = emptyConversation(1, "Recovered conversation");
    const create = vi.mocked(sessionWorkspace.createAgentSession)
      .mockRejectedValueOnce(new ApiClientError("Lost response", "network"));
    const list = vi.mocked(sessionWorkspace.listAgentSessions)
      .mockRejectedValueOnce(new ApiClientError("Startup unavailable", "network"))
      .mockResolvedValue({ sessions: [], corpusRevision: 1 });
    const read = vi.fn<AgentSessionWorkspaceOperations["readAgentSessionCreationReceipt"]>()
      .mockResolvedValue(null);
    sessionWorkspace.readAgentSessionCreationReceipt = read;
    bindAgenticView.mockImplementation(() => agenticViewOperationsForSessions([created]));
    const [authority, setAuthority] = createSignal<"active" | "locked">("active");
    const [revision, setRevision] = createSignal(0);
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => createComponent(ShellCompositionWorkspace, {
      agenticHost: agenticHost(),
      get authorityState() { return authority(); },
      get coreConfigurationRevision() { return revision(); },
    }), host);
    activeDisposers.push(dispose);
    await vi.advanceTimersByTimeAsync(0);
    expect(host.querySelector("[role='tab']")).toBeNull();

    chooseViewType(host, "Conversation");
    await vi.advanceTimersByTimeAsync(0);
    const key = create.mock.calls[0]?.[0]?.idempotencyKey;
    expect(key).toEqual(expect.any(String));
    expect(read).toHaveBeenCalledTimes(1);
    setAuthority("locked");
    await vi.advanceTimersByTimeAsync(0);
    list.mockClear();
    setAuthority("active");
    setRevision(1);
    await vi.advanceTimersByTimeAsync(0);

    expect(list).toHaveBeenCalledWith(expect.objectContaining({ includeArchived: true }));
    expect(host.querySelector("[role='tab']")).toBeNull();
    expect(create).toHaveBeenCalledTimes(1);

    read.mockResolvedValue(created.summary);
    chooseViewType(host, "Conversation");
    await vi.advanceTimersByTimeAsync(0);
    expect(read.mock.calls.at(-1)?.[0].idempotencyKey).toBe(key);
    expect(create).toHaveBeenCalledTimes(1);
    expect(host.querySelector("[role='tab'][aria-selected='true']")?.textContent).toContain(created.summary.title);
  });
});
