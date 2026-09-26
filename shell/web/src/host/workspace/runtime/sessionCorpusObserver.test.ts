import {
  afterEach,
  beforeEach,
  describe,
  expect,
  test,
  vi,
} from "vitest";

import type {
  AgentSessionCatalog,
  AgentSessionCorpusRevisionObservation,
} from "../../../contracts/agents/agentic";
import { createSessionCorpusObserver } from "./sessionCorpusObserver";
import { SpatialCandidateCorpusMonitor } from "./spatialCandidateCorpus";

const observers: ReturnType<typeof createSessionCorpusObserver>[] = [];

describe("workspace session corpus observation", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    for (const observer of observers.splice(0)) observer.dispose();
    vi.clearAllTimers();
    vi.useRealTimers();
  });

  test("a canonical feedback-only change refreshes rankings without reloading the session catalog", async () => {
    const feedback = deferred<AgentSessionCorpusRevisionObservation>();
    const mixed = deferred<AgentSessionCorpusRevisionObservation>();
    const workspace = operations();
    workspace.waitForAgentSessionCorpusRevision.mockReset()
      .mockResolvedValueOnce({ revision: 4, changed: true })
      .mockReturnValueOnce(feedback.promise)
      .mockReturnValueOnce(mixed.promise)
      .mockReturnValue(new Promise(() => {}));
    const monitor = new SpatialCandidateCorpusMonitor();
    const observed = vi.fn();
    monitor.subscribe(observed);
    const observer = createSessionCorpusObserver({ workspace: () => workspace, monitor, onCatalog: vi.fn() });
    observers.push(observer);
    observer.start(workspace);
    await vi.advanceTimersByTimeAsync(5);
    expect(workspace.listAgentSessions).toHaveBeenCalledOnce();
    feedback.resolve({ revision: 5, changed: true, feedbackOnly: true });
    await vi.advanceTimersByTimeAsync(5);
    expect(observed.mock.calls).toEqual([["feedback_changed"]]);
    expect(workspace.listAgentSessions).toHaveBeenCalledOnce();
    expect(workspace.waitForAgentSessionCorpusRevision.mock.calls.at(-1)?.[0]?.afterRevision).toBe(5);
    mixed.resolve({ revision: 7, changed: true, feedbackOnly: false });
    await vi.advanceTimersByTimeAsync(5);
    expect(observed.mock.calls).toEqual([["feedback_changed"], ["changed"]]);
    expect(workspace.listAgentSessions).toHaveBeenCalledTimes(2);
  });

  test("requires the catalog fence before recovering an unavailable projection", async () => {
    const catalog = deferred<AgentSessionCatalog>();
    const workspace = operations();
    workspace.listAgentSessions.mockReturnValueOnce(catalog.promise);
    const monitor = new SpatialCandidateCorpusMonitor();
    const observed = vi.fn();
    monitor.subscribe(observed);
    monitor.markUnavailable();
    const onCatalog = vi.fn();
    const observer = createSessionCorpusObserver({
      workspace: () => workspace,
      monitor,
      onCatalog,
    });
    observers.push(observer);

    observer.start(workspace);
    await vi.advanceTimersByTimeAsync(0);
    expect(workspace.listAgentSessions).toHaveBeenCalledWith({
      limit: 100,
      signal: expect.any(AbortSignal),
    });
    expect(observed.mock.calls).toEqual([["unavailable"]]);
    expect(onCatalog).not.toHaveBeenCalled();

    catalog.resolve({ sessions: [] });
    await vi.advanceTimersByTimeAsync(0);
    expect(onCatalog).toHaveBeenCalledWith([]);
    expect(observed.mock.calls).toEqual([["unavailable"], ["recovered"]]);
  });

  test("disposal aborts a pending observation and ignores its late completion", async () => {
    const revision = deferred<AgentSessionCorpusRevisionObservation>();
    const workspace = operations();
    workspace.waitForAgentSessionCorpusRevision.mockReset().mockReturnValue(revision.promise);
    const onCatalog = vi.fn();
    const observer = createSessionCorpusObserver({
      workspace: () => workspace,
      monitor: new SpatialCandidateCorpusMonitor(),
      onCatalog,
    });
    observers.push(observer);
    observer.start(workspace);
    await vi.advanceTimersByTimeAsync(0);
    const signal = workspace.waitForAgentSessionCorpusRevision.mock.calls[0][0]?.signal;

    observer.dispose();
    expect(signal?.aborted).toBe(true);
    revision.resolve({
      revision: 8,
      changed: true,
    });
    await vi.advanceTimersByTimeAsync(20_000);
    expect(workspace.waitForAgentSessionCorpusRevision).toHaveBeenCalledTimes(1);
    expect(workspace.listAgentSessions).not.toHaveBeenCalled();
    expect(onCatalog).not.toHaveBeenCalled();
  });

  test("replacing the workspace rejects the old delayed catalog", async () => {
    const oldCatalog = deferred<AgentSessionCatalog>();
    const oldWorkspace = operations();
    oldWorkspace.listAgentSessions.mockReturnValueOnce(oldCatalog.promise);
    const nextWorkspace = operations();
    let current = oldWorkspace;
    const onCatalog = vi.fn();
    const observer = createSessionCorpusObserver({
      workspace: () => current,
      monitor: new SpatialCandidateCorpusMonitor(),
      onCatalog,
    });
    observers.push(observer);
    observer.start(oldWorkspace);
    await vi.advanceTimersByTimeAsync(0);
    const oldSignal = oldWorkspace.listAgentSessions.mock.calls[0][0]?.signal;

    observer.stop();
    current = nextWorkspace;
    observer.start(nextWorkspace);
    await vi.advanceTimersByTimeAsync(0);
    expect(oldSignal?.aborted).toBe(true);
    expect(onCatalog).toHaveBeenCalledTimes(1);
    oldCatalog.resolve({ sessions: [] });
    await vi.advanceTimersByTimeAsync(0);
    expect(onCatalog).toHaveBeenCalledTimes(1);
    expect(nextWorkspace.listAgentSessions).toHaveBeenCalledTimes(1);
  });
});

function operations() {
  const pending = deferred<AgentSessionCorpusRevisionObservation>();
  return {
    waitForAgentSessionCorpusRevision: vi.fn<(
      options: {
        afterRevision: number;
        waitMilliseconds: number;
        signal?: AbortSignal;
      },
    ) => Promise<AgentSessionCorpusRevisionObservation>>()
      .mockReturnValue(pending.promise)
      .mockResolvedValueOnce({
        revision: 4,
        changed: true,
      }),
    listAgentSessions: vi.fn<(
      options?: {
        limit?: number;
        includeArchived?: boolean;
        signal?: AbortSignal;
      },
    ) => Promise<AgentSessionCatalog>>()
      .mockResolvedValue({ sessions: [] }),
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((complete) => {
    resolve = complete;
  });
  return {
    promise,
    resolve,
  };
}
