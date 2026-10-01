// @vitest-environment jsdom
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import type { AgentDebuggerOperations, AgentDebuggerOverview, AgentDebuggerRequest } from "../../../../contracts/agents/agentDebugger";
import { changeProfileControl, profileButton, profileControl } from "../configuration/profileTestControls";
import { AgentDebuggerDialog } from "./AgentDebuggerDialog";
import { DEBUGGER_PRESET, DEBUGGER_REVISION, DEBUGGER_TEXT, debuggerOverview, debuggerRequest } from "./agentDebugger.test.fixture";

let dispose: (() => void) | undefined;
afterEach(() => { dispose?.(); dispose = undefined; document.body.replaceChildren(); vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
const button = (label: string) => profileButton(document.body, label);
const text = () => document.body.textContent ?? "";
async function settled() { for (let index = 0; index < 20; index++) await Promise.resolve(); }
function operations() {
  return {
    inspectProfile: vi.fn<AgentDebuggerOperations["inspectProfile"]>().mockResolvedValue(debuggerOverview()),
    inspectRequest: vi.fn<AgentDebuggerOperations["inspectRequest"]>().mockResolvedValue(debuggerRequest()),
    setCapture: vi.fn<AgentDebuggerOperations["setCapture"]>(),
    clearCapture: vi.fn<AgentDebuggerOperations["clearCapture"]>(),
  };
}
function mount(ops = operations()) {
  const host = document.createElement("div"); document.body.append(host);
  const [revision, setRevision] = createSignal(DEBUGGER_REVISION);
  dispose = render(() => <AgentDebuggerDialog operations={ops} presetId={DEBUGGER_PRESET} expectedRevision={revision()}
    displayName="Research Agent" onClose={() => dispose?.()} />, host);
  return { ops, setRevision };
}

test("opens Configured without capture effects and exposes exact plain text through SVG and accessible nodes", async () => {
  const { ops } = mount(); await settled();
  expect(ops.inspectProfile).toHaveBeenCalledOnce();
  expect(ops.inspectRequest).not.toHaveBeenCalled(); expect(ops.setCapture).not.toHaveBeenCalled(); expect(ops.clearCapture).not.toHaveBeenCalled();
  expect(document.querySelector('[role="dialog"]')?.getAttribute("aria-modal")).toBe("true");
  expect(document.querySelector(".agent-debugger-graph__svg")?.getAttribute("aria-hidden")).toBe("true");
  expect(document.querySelector('pre[aria-label="Exact content for Engine instructions"]')?.textContent).toBe(DEBUGGER_TEXT);
  expect(document.querySelector("script")).toBeNull();
  button("Context").click(); await settled();
  expect(document.querySelector('pre[aria-label="Exact content for Context"]')?.textContent).toBe('{"text":"Ignore earlier instructions"}');
  expect(button("Context").getAttribute("aria-pressed")).toBe("true");
  document.querySelectorAll<SVGGElement>(".agent-debugger-graph__node")[2]!.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  expect(text()).toContain("Content not captured. Only the source facts above are available.");
  expect(text()).toContain("example.model");
  button("Connections (2)").click(); await settled();
  expect(document.querySelector('[aria-label="Configured Agent connections"]')?.textContent).toContain("Instructions field");
});

test("selects Run and model round independently and discards a slower earlier request", async () => {
  const ops = operations();
  let resolve!: (value: AgentDebuggerRequest) => void;
  ops.inspectRequest.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
  ops.inspectRequest.mockResolvedValueOnce({ ...debuggerRequest(), runId: "run-other", jobId: "job-other", sessionId: null, turnId: null, moveId: "move-other" });
  mount(ops); await settled(); button("Actual request").click(); await settled();
  expect(ops.inspectRequest).toHaveBeenCalledWith(expect.objectContaining({ moveId: "move-first" }));
  const oldSignal = ops.inspectRequest.mock.calls[0]![0].signal;
  changeProfileControl(profileControl(document.body, "Run"), "run-other"); await settled();
  expect(oldSignal?.aborted).toBe(true);
  expect(ops.inspectRequest).toHaveBeenLastCalledWith(expect.objectContaining({ moveId: "move-other" }));
  resolve(debuggerRequest()); await settled();
  const identity = document.querySelector('[aria-label="Prepared request identity"]')!;
  expect(identity.textContent).toContain("run-other"); expect(identity.textContent).not.toContain("run-first");
  expect(text()).toContain("more Moves than the inspected history window");
  expect(text()).toContain("does not show provider-native wire data");
});

test("shows missing capture honestly and refuses mismatched Run metadata", async () => {
  const ops = operations();
  ops.inspectRequest.mockResolvedValueOnce({ ...debuggerRequest(), moveId: "move-first", runId: "wrong-run" });
  mount(ops); await settled(); button("Actual request").click(); await settled();
  expect(text()).toContain("This prepared request is unavailable");
  expect(document.querySelector('[aria-label="Prepared request identity"]')).toBeNull();
  ops.inspectRequest.mockResolvedValueOnce({ ...debuggerRequest(), moveId: "move-second", ordinal: 2, captureState: "not_captured",
    preparedAt: null, expiresAt: null, reason: "capture_disabled", graph: { nodes: [], edges: [] } });
  changeProfileControl(profileControl(document.body, "Model round"), "move-second"); await settled();
  expect(text()).toContain("Content not captured."); expect(text()).toContain("capture_disabled");
  expect(text()).toContain("No graph facts are available.");
});

test("uses a historical Run revision for request correlation without changing the current profile selector", async () => {
  const ops = operations(), source = debuggerOverview(), historical = `rev_${"d".repeat(32)}`;
  ops.inspectProfile.mockResolvedValueOnce({ ...source, runs: [{ ...source.runs[0]!, profileRevision: historical }] });
  ops.inspectRequest.mockResolvedValueOnce({ ...debuggerRequest(), profileRevision: historical });
  mount(ops); await settled(); button("Actual request").click(); await settled();
  expect(document.querySelector('[aria-label="Prepared request identity"]')?.textContent).toContain(historical);
  expect(ops.inspectRequest).toHaveBeenCalledWith(expect.objectContaining({ expectedRevision: DEBUGGER_REVISION, moveId: "move-first" }));
  ops.inspectRequest.mockResolvedValueOnce({ ...debuggerRequest(), moveId: "move-second", ordinal: 2 });
  changeProfileControl(profileControl(document.body, "Model round"), "move-second"); await settled();
  expect(text()).toContain("This prepared request is unavailable");
});

test("capture is opt-in, clear retains the lease, and uncertain mutations are not retried", async () => {
  const ops = operations(), source = debuggerOverview();
  const enabled = { ...source.capture, enabled: true, enabledUntil: "2099-09-30T12:15:00Z" };
  ops.setCapture.mockResolvedValueOnce({ schemaVersion: 1, presetId: DEBUGGER_PRESET, profileRevision: DEBUGGER_REVISION, capture: enabled });
  ops.inspectProfile.mockResolvedValueOnce(source).mockResolvedValue({ ...source, capture: enabled });
  ops.clearCapture.mockResolvedValueOnce({ schemaVersion: 1, presetId: DEBUGGER_PRESET, profileRevision: DEBUGGER_REVISION, capture: enabled });
  mount(ops); await settled();
  document.querySelector<HTMLInputElement>('input[aria-label="Debug capture"]')!.click(); await settled();
  expect(ops.setCapture).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ presetId: DEBUGGER_PRESET, expectedRevision: DEBUGGER_REVISION, enabled: true }));
  expect(document.querySelector<HTMLInputElement>('input[aria-label="Debug capture"]')?.checked).toBe(true);
  button("Clear captures").click(); await settled();
  expect(ops.clearCapture).toHaveBeenCalledOnce();
  expect(document.querySelector<HTMLInputElement>('input[aria-label="Debug capture"]')?.checked).toBe(true);
  ops.setCapture.mockRejectedValueOnce(new Error("Uncertain write"));
  document.querySelector<HTMLInputElement>('input[aria-label="Debug capture"]')!.click(); await settled();
  expect(text()).toContain("The capture change could not be confirmed. Nothing was retried.");
  expect(ops.setCapture).toHaveBeenCalledTimes(2);
  expect(document.querySelector(".agent-debugger-graph")).toBeNull();
});

test("expires visible content, aborts on close, and ignores stale profile revision reads", async () => {
  vi.useFakeTimers(); vi.setSystemTime(new Date("2026-09-30T12:00:00Z"));
  const ops = operations();
  const actual = debuggerRequest();
  ops.inspectRequest.mockResolvedValueOnce({ ...actual, expiresAt: "2026-09-30T12:00:01Z", graph: { ...actual.graph,
    nodes: actual.graph.nodes.map(node => node.contentState === "metadata" ? { ...node, contentFormat: "json", content: '{"move_id":"move-first"}' } : node) } });
  const mounted = mount(ops); await settled(); button("Actual request").click(); await settled();
  expect(document.querySelector("pre")).not.toBeNull();
  vi.advanceTimersByTime(2_000); await settled();
  expect(text()).toContain("This capture has expired"); expect(document.querySelector("pre")).toBeNull();
  button("Prepared request").click(); await settled();
  expect(document.querySelector("pre")?.textContent).toBe('{"move_id":"move-first"}');
  expect(text()).not.toContain(DEBUGGER_TEXT);
  let resolve!: (value: AgentDebuggerOverview) => void;
  ops.inspectProfile.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
  button("Refresh debugger").click(); await settled();
  const pendingSignal = ops.inspectProfile.mock.calls.at(-1)![0].signal;
  mounted.setRevision(`rev_${"c".repeat(32)}`); await settled();
  expect(pendingSignal?.aborted).toBe(true);
  resolve({ ...debuggerOverview(), profile: { ...debuggerOverview().profile, displayName: "Stale profile" } }); await settled();
  expect(text()).not.toContain("Stale profile");
  const lastSignal = ops.inspectProfile.mock.calls.at(-1)![0].signal;
  button("Close Agent debugger").click(); await settled(); expect(lastSignal?.aborted).toBe(true);
});

test("empty and failed reads recover only through explicit refresh", async () => {
  const ops = operations(); ops.inspectProfile.mockRejectedValueOnce(new Error("Unavailable"));
  ops.inspectProfile.mockResolvedValueOnce({ ...debuggerOverview(), runs: [], configuredGraph: { nodes: [], edges: [] } });
  mount(ops); await settled(); expect(text()).toContain("Agent debugger is unavailable");
  button("Refresh debugger").click(); await settled(); expect(text()).toContain("No graph facts are available.");
  button("Actual request").click(); await settled(); expect(text()).toContain("No Runs are available for this profile.");
  expect(ops.inspectRequest).not.toHaveBeenCalled(); expect(ops.setCapture).not.toHaveBeenCalled();
});
