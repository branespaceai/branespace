import { Button, DialogWindow, Icon, Switch, Tabs } from "@brane-uikit";
import { Show, createEffect, createMemo, createSignal, onCleanup } from "solid-js";
import type { AgentDebuggerOperations, AgentDebuggerOverview, AgentDebuggerRequest } from "../../../../contracts/agents/agentDebugger";
import { UiAlert, UiKeyValueTable, UiTooltip } from "../../../ui/UiPrimitives";
import { ProfileSelect } from "../configuration/ProfileControls";
import { AgentDebuggerGraph } from "./AgentDebuggerGraph";
import "./agent-debugger.css";

export function AgentDebuggerDialog(props: {
  operations: AgentDebuggerOperations;
  presetId: string;
  expectedRevision: string;
  displayName: string;
  onClose(): void;
}) {
  const [overview, setOverview] = createSignal<AgentDebuggerOverview>();
  const [request, setRequest] = createSignal<AgentDebuggerRequest>();
  const [view, setView] = createSignal("configure");
  const [runId, setRunId] = createSignal("");
  const [moveId, setMoveId] = createSignal("");
  const [loading, setLoading] = createSignal(false);
  const [requestLoading, setRequestLoading] = createSignal(false);
  const [mutating, setMutating] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [requestError, setRequestError] = createSignal<string>();
  const [now, setNow] = createSignal(Date.now());
  const lifetime = new AbortController();
  let overviewRead: AbortController | undefined, roundRead: AbortController | undefined;
  let overviewGeneration = 0, roundGeneration = 0;
  const timer = setInterval(() => setNow(Date.now()), 1_000);
  const coordinates = () => ({ presetId: props.presetId, expectedRevision: props.expectedRevision });
  const selectedRun = createMemo(() => overview()?.runs.find(run => run.runId === runId()));
  const selectedRound = createMemo(() => selectedRun()?.rounds.find(round => round.moveId === moveId()));
  const captureEnabled = () => !!overview()?.capture.enabled && Date.parse(overview()!.capture.enabledUntil ?? "") > now();
  const captureExpired = () => request()?.expiresAt !== null && request()?.expiresAt !== undefined && Date.parse(request()!.expiresAt!) <= now();

  onCleanup(() => { lifetime.abort(); overviewRead?.abort(); roundRead?.abort(); clearInterval(timer); setRequest(undefined); });
  createEffect(() => { props.presetId; props.expectedRevision; void refresh(); });
  createEffect(() => {
    const run = selectedRun();
    if (!run?.rounds.some(round => round.moveId === moveId())) setMoveId(run?.rounds[0]?.moveId ?? "");
  });
  createEffect(() => {
    const move = selectedRound();
    if (view() === "actual" && move) void inspect(move.moveId);
    else { roundGeneration += 1; roundRead?.abort(); setRequest(undefined); setRequestError(undefined); setRequestLoading(false); }
  });
  createEffect(() => {
    const actual = request();
    if (actual && captureExpired() && actual.graph.nodes.some(node => node.contentState === "captured" && node.content !== null))
      setRequest({ ...actual, graph: { ...actual.graph, nodes: actual.graph.nodes.map(node => node.contentState === "captured" ? ({
        ...node, content: null, contentFormat: "none" as const, contentState: "not_captured" as const,
      }) : node) } });
  });

  async function refresh() {
    const owner = coordinates(), generation = ++overviewGeneration;
    overviewRead?.abort(); overviewRead = new AbortController();
    const signal = overviewRead.signal;
    setLoading(true); setError(undefined); setOverview(undefined); setRequest(undefined);
    try {
      const result = await props.operations.inspectProfile({ ...owner, signal });
      if (signal.aborted || lifetime.signal.aborted || generation !== overviewGeneration) return;
      setOverview(result);
      if (!result.runs.some(run => run.runId === runId())) setRunId(result.runs[0]?.runId ?? "");
    } catch {
      if (!signal.aborted && !lifetime.signal.aborted && generation === overviewGeneration)
        setError("Agent debugger is unavailable. Refresh to read the current profile revision.");
    } finally {
      if (generation === overviewGeneration && !lifetime.signal.aborted) setLoading(false);
    }
  }

  async function inspect(id: string) {
    const owner = coordinates(), run = selectedRun(), round = selectedRound(), generation = ++roundGeneration;
    roundRead?.abort(); roundRead = new AbortController();
    const signal = roundRead.signal;
    setRequest(undefined); setRequestError(undefined); setRequestLoading(true);
    try {
      const result = await props.operations.inspectRequest({ ...owner, moveId: id, signal });
      if (signal.aborted || lifetime.signal.aborted || generation !== roundGeneration) return;
      if (!run || !round || result.runId !== run.runId || result.jobId !== run.jobId ||
        result.sessionId !== run.sessionId || result.turnId !== run.turnId || result.ordinal !== round.ordinal ||
        result.profileRevision !== run.profileRevision)
        throw new Error("Request correlation changed.");
      setRequest(result);
    } catch {
      if (!signal.aborted && !lifetime.signal.aborted && generation === roundGeneration)
        setRequestError("This prepared request is unavailable. Refresh to inspect current capture metadata.");
    } finally {
      if (generation === roundGeneration && !lifetime.signal.aborted) setRequestLoading(false);
    }
  }

  async function changeCapture(action: "toggle" | "clear", enabled = false) {
    if (mutating() || !overview()) return;
    const owner = coordinates();
    setMutating(true); setError(undefined); setRequest(undefined);
    roundGeneration += 1; roundRead?.abort();
    try {
      const result = action === "clear"
        ? await props.operations.clearCapture({ ...owner, signal: lifetime.signal })
        : await props.operations.setCapture({ ...owner, enabled, signal: lifetime.signal });
      if (lifetime.signal.aborted || owner.presetId !== props.presetId || owner.expectedRevision !== props.expectedRevision) return;
      setOverview(previous => previous ? { ...previous, capture: result.capture } : previous);
      await refresh();
    } catch {
      if (!lifetime.signal.aborted) {
        setOverview(undefined);
        setError("The capture change could not be confirmed. Nothing was retried. Refresh to inspect its state.");
      }
    } finally { if (!lifetime.signal.aborted) setMutating(false); }
  }

  return <DialogWindow title={`Agent debugger · ${props.displayName}`} closeLabel="Close Agent debugger"
    size="wide" fill class="agent-debugger" onClose={props.onClose}
    headerActions={<UiTooltip label="Refresh debugger facts">{descriptionId => <Button variant="quiet" class="br-icon-button"
      aria-label="Refresh debugger" aria-describedby={descriptionId} disabled={loading() || mutating()} onClick={() => void refresh()}><Icon name="reset" /></Button>}</UiTooltip>}>
    <Show when={error()}>{message => <UiAlert severity="warning" role="alert">{message()}</UiAlert>}</Show>
    <Show when={loading()}><p role="status">Reading debugger facts…</p></Show>
    <Show when={overview()}>{data => <>
      <div class="agent-debugger__capture">
        <Switch class="br-switch-row" checked={captureEnabled()} disabled={mutating() || loading()}
          onChange={enabled => void changeCapture("toggle", enabled)}>
          <Switch.Label>Debug capture</Switch.Label><Switch.Input aria-label="Debug capture" />
          <Switch.Control class="br-switch"><Switch.Thumb class="br-switch__thumb" /></Switch.Control>
        </Switch>
        <span class="br-caption">{captureEnabled() ? `Enabled until ${data().capture.enabledUntil}` : "Off"} · {data().capture.capturedRequests} captured requests</span>
        <Button variant="secondary" size="small" disabled={mutating() || loading()} onClick={() => void changeCapture("clear")}>Clear captures</Button>
      </div>
      <p class="br-caption agent-debugger__capture-note">Opt in to keep future prepared model requests for this profile revision in this Core process for up to 15 minutes.
        Requests can contain private conversation, context, and tool text. Restart, expiry, or disabling capture clears them.
        At most 64 requests, 1 MiB each and 16 MiB total; older requests may be evicted. Clear removes this profile's captures and keeps capture enabled.</p>
      <Tabs class="br-tabs" value={view()} onChange={setView}>
        <Tabs.List class="br-tab-list" aria-label="Agent debugger views">
          <Tabs.Trigger class="br-tab" value="configure">Configured</Tabs.Trigger>
          <Tabs.Trigger class="br-tab" value="actual">Actual request</Tabs.Trigger>
          <Tabs.Indicator class="br-tab-indicator" />
        </Tabs.List>
        <Tabs.Content class="br-tab-panel" value="configure">
          <p class="br-caption">Current saved configuration · revision {data().profile.revision}. These declarations do not prove what a Run used.</p>
          <AgentDebuggerGraph graph={data().configuredGraph} label="Configured Agent" />
        </Tabs.Content>
        <Tabs.Content class="br-tab-panel" value="actual">
          <p class="br-caption">Prepared requests at the model contract boundary. This view does not show provider-native wire data or prove that a request was sent.</p>
          <Show when={data().runs.length > 0} fallback={<p role="status">No Runs are available for this profile.</p>}>
            <div class="agent-debugger__selection">
              <ProfileSelect label="Run" value={runId()} options={data().runs.map(run => ({ value: run.runId, label: `${run.createdAt} · ${run.runId}` }))}
                onChange={setRunId} />
              <ProfileSelect label="Model round" value={moveId()} disabled={!selectedRun()?.rounds.length}
                options={(selectedRun()?.rounds ?? []).map(round => ({ value: round.moveId, label: `${round.ordinal} · ${round.createdAt} · ${round.captureState.replaceAll("_", " ")}` }))}
                onChange={setMoveId} />
            </div>
            <p class="br-caption">Up to {data().historyLimit} recent Runs are shown.<Show when={selectedRun()?.roundsLimited}> This Run has more Moves than the inspected history window.</Show></p>
            <Show when={selectedRun() && !selectedRun()!.rounds.length}><p role="status">No model rounds are available in this Run's inspected history.</p></Show>
          </Show>
          <Show when={requestLoading()}><p role="status">Reading prepared request…</p></Show>
          <Show when={requestError()}>{message => <UiAlert severity="warning" role="alert">{message()}</UiAlert>}</Show>
          <Show when={request()}>{actual => <>
            <UiKeyValueTable label="Prepared request identity" compact>
              <tr><th scope="row">Run</th><td>{actual().runId}</td></tr>
              <tr><th scope="row">Move</th><td>{actual().moveId}</td></tr>
              <tr><th scope="row">Profile revision</th><td>{actual().profileRevision}</td></tr>
              <tr><th scope="row">Prepared at</th><td>{actual().preparedAt ?? "Not captured"}</td></tr>
              <tr><th scope="row">Expires at</th><td>{actual().expiresAt ?? "Not captured"}</td></tr>
            </UiKeyValueTable>
            <Show when={captureExpired()}><p role="status">This capture has expired. Only metadata remains available.</p></Show>
            <Show when={actual().captureState !== "captured"}><UiAlert severity="info">Content {actual().captureState.replaceAll("_", " ")}.
              <Show when={actual().reason}> {actual().reason}</Show> Available metadata is shown below.</UiAlert></Show>
            <AgentDebuggerGraph graph={actual().graph} label="Prepared request" />
          </>}</Show>
        </Tabs.Content>
      </Tabs>
    </>}</Show>
  </DialogWindow>;
}
