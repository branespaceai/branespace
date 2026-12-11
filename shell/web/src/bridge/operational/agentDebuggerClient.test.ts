// @vitest-environment node
import { describe, expect, test, vi } from "vitest";
import { DEBUGGER_PRESET, DEBUGGER_REVISION, DEBUGGER_TEXT, debuggerOverview, debuggerRequest, debuggerWire } from "../../host/system/profiles/debugger/agentDebugger.test.fixture";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createAgentDebuggerOperations } from "./agentDebuggerClient";

const owner = { presetId: DEBUGGER_PRESET, expectedRevision: DEBUGGER_REVISION };
const base = `/api/v1/agent-debugger/profiles/${DEBUGGER_PRESET}`;
function fixture() {
  const client = { get: vi.fn(), put: vi.fn(), post: vi.fn() };
  let presenter = "presenter-first";
  return { client, changePresenter: () => { presenter = "presenter-second"; },
    operations: createAgentDebuggerOperations(client as unknown as TrustedRouteClient, () => presenter) };
}
function captureResult() {
  return debuggerWire({ schemaVersion: 1, presetId: DEBUGGER_PRESET, profileRevision: DEBUGGER_REVISION, capture: debuggerOverview().capture });
}

describe("Agent debugger bridge", () => {
  test("reads exact profile and request facts through presenter-bound routes without changing capture", async () => {
    const { client, operations } = fixture();
    const unicode = { ...debuggerOverview(), profile: { ...debuggerOverview().profile, displayName: "é".repeat(512) } };
    client.get.mockResolvedValueOnce(debuggerWire(unicode)).mockResolvedValueOnce(debuggerWire(debuggerRequest()));
    await expect(operations.inspectProfile(owner)).resolves.toEqual(unicode);
    const actual = await operations.inspectRequest({ ...owner, moveId: "move-first" });
    expect(actual.graph.nodes[0]?.content).toBe(DEBUGGER_TEXT);
    expect(client.get).toHaveBeenNthCalledWith(1, `${base}?expected_revision=${DEBUGGER_REVISION}`, expect.objectContaining({
      headers: { "Branespace-Presenter-Session-Id": "presenter-first" }, maxResponseBytes: 4_194_304,
    }));
    expect(client.get).toHaveBeenNthCalledWith(2, `${base}/requests/move-first?expected_revision=${DEBUGGER_REVISION}`, expect.any(Object));
    expect(client.put).not.toHaveBeenCalled(); expect(client.post).not.toHaveBeenCalled();
  });

  test("discards reads after presenter replacement or cancellation", async () => {
    const { client, operations, changePresenter } = fixture();
    let resolve!: (value: unknown) => void;
    client.get.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
    const pending = operations.inspectProfile(owner);
    changePresenter(); resolve(debuggerWire(debuggerOverview()));
    await expect(pending).rejects.toThrow();
    const abort = new AbortController();
    client.get.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
    const cancelled = operations.inspectRequest({ ...owner, moveId: "move-first", signal: abort.signal });
    abort.abort(); resolve(debuggerWire(debuggerRequest()));
    await expect(cancelled).rejects.toThrow();
    await expect(operations.inspectProfile({ ...owner, signal: abort.signal })).rejects.toThrow();
    expect(client.get).toHaveBeenCalledTimes(2);
  });

  test("rejects profile substitution, hidden extra fields, oversized history and invalid graph references", async () => {
    const { client, operations } = fixture(), source = debuggerOverview();
    const invalid = [
      { ...source, profile: { ...source.profile, revision: `rev_${"f".repeat(32)}` } },
      { ...source, nativeWire: "forged" },
      { ...source, historyLimit: 21 },
      { ...source, runs: Array(21).fill(source.runs[0]) },
      { ...source, runs: [{ ...source.runs[0], profileRevision: "other" }] },
      { ...source, configuredGraph: { ...source.configuredGraph, nodes: [...source.configuredGraph.nodes, source.configuredGraph.nodes[0]] } },
      { ...source, configuredGraph: { ...source.configuredGraph, edges: [{ source: "absent", target: "request", label: "forged" }] } },
      { ...source, capture: { ...source.capture, enabled: true } },
      { ...source, capture: { ...source.capture, capturedRequests: 65 } },
    ];
    for (const value of invalid) {
      client.get.mockResolvedValueOnce(debuggerWire(value));
      await expect(operations.inspectProfile(owner)).rejects.toThrow();
    }
    expect(client.put).not.toHaveBeenCalled(); expect(client.post).not.toHaveBeenCalled();
  });

  test("rejects substituted requests and content claimed available without capture", async () => {
    const { client, operations } = fixture(), source = debuggerRequest();
    for (const value of [
      { ...source, moveId: "move-other" },
      { ...source, presetId: `preset_${"f".repeat(32)}` },
      { ...source, profileRevision: "invalid-revision" },
      { ...source, captureState: "not_captured" },
      { ...source, captureState: "omitted" },
      { ...source, expiresAt: null },
      { ...source, graph: { nodes: [{ ...source.graph.nodes[0], content: null, contentFormat: "none" }], edges: [] } },
      { ...source, graph: { ...source.graph, nodes: [{ ...source.graph.nodes[0], content: "é".repeat(524_289) }] } },
      { ...source, graph: { ...source.graph, nodes: [{ ...source.graph.nodes[0], content: "\ud800" }] } },
    ]) {
      client.get.mockResolvedValueOnce(debuggerWire(value));
      await expect(operations.inspectRequest({ ...owner, moveId: "move-first" })).rejects.toThrow();
    }
    const unavailable = { ...source, preparedAt: null, expiresAt: null, captureState: "not_captured", reason: "capture_disabled",
      graph: { nodes: [{ ...source.graph.nodes[2], contentState: "metadata", contentFormat: "json", content: '{"move_id":"move-first"}' }], edges: [] } };
    client.get.mockResolvedValueOnce(debuggerWire(unavailable));
    await expect(operations.inspectRequest({ ...owner, moveId: "move-first" })).resolves.toMatchObject({ captureState: "not_captured", reason: "capture_disabled" });
  });

  test("retains historical profile revisions while fencing the current profile selector", async () => {
    const { client, operations } = fixture(), source = debuggerOverview(), historical = `rev_${"d".repeat(32)}`;
    client.get.mockResolvedValueOnce(debuggerWire({ ...source, runs: [{ ...source.runs[0], profileRevision: historical }] }));
    await expect(operations.inspectProfile(owner)).resolves.toMatchObject({ runs: [{ profileRevision: historical }] });
    client.get.mockResolvedValueOnce(debuggerWire({ ...debuggerRequest(), profileRevision: historical }));
    await expect(operations.inspectRequest({ ...owner, moveId: "move-first" })).resolves.toMatchObject({ profileRevision: historical });
    expect(client.get.mock.calls[1]![0]).toContain(`expected_revision=${DEBUGGER_REVISION}`);
  });

  test("capture writes are explicit, revision-fenced and never replay uncertain outcomes", async () => {
    const { client, operations } = fixture();
    client.put.mockResolvedValueOnce(captureResult()); client.post.mockResolvedValueOnce(captureResult());
    await operations.setCapture({ ...owner, enabled: false });
    await operations.clearCapture(owner);
    expect(client.put).toHaveBeenCalledWith(`${base}/capture`, expect.objectContaining({
      body: { expected_revision: DEBUGGER_REVISION, enabled: false }, headers: { "Branespace-Presenter-Session-Id": "presenter-first" },
    }));
    expect(client.post).toHaveBeenCalledWith(`${base}/clear`, expect.objectContaining({ body: { expected_revision: DEBUGGER_REVISION } }));
    client.put.mockRejectedValueOnce(new Error("Connection lost"));
    await expect(operations.setCapture({ ...owner, enabled: true })).rejects.toThrow("outcome is unknown");
    expect(client.put).toHaveBeenCalledTimes(2); expect(client.get).not.toHaveBeenCalled();
    client.post.mockResolvedValueOnce({ ...(captureResult() as object), profile_revision: "other" });
    await expect(operations.clearCapture(owner)).rejects.toThrow("outcome is unknown");
    expect(client.post).toHaveBeenCalledTimes(2);
  });

  test("validates commands before dispatch and fences mutation response authority", async () => {
    const { client, operations, changePresenter } = fixture();
    await expect(operations.inspectProfile({ ...owner, presetId: "../../another" })).rejects.toThrow();
    await expect(operations.setCapture({ ...owner, enabled: "yes" as never })).rejects.toThrow();
    expect(client.get).not.toHaveBeenCalled(); expect(client.put).not.toHaveBeenCalled();
    client.put.mockImplementationOnce(async () => { changePresenter(); return captureResult(); });
    await expect(operations.setCapture({ ...owner, enabled: true })).rejects.toThrow("outcome is unknown");
    expect(client.put).toHaveBeenCalledOnce();
  });
});
