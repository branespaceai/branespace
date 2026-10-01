import { Button } from "@brane-uikit";
import { For, Show, createMemo, createSignal, createUniqueId } from "solid-js";
import type { AgentDebuggerGraphData, AgentDebuggerNode } from "../../../../contracts/agents/agentDebugger";
import { UiKeyValueTable } from "../../../ui/UiPrimitives";
import { ProfileDisclosure } from "../configuration/ProfileControls";

/** Topological columns are presentation only; cycles retain their declared edges. */
function layout(graph: AgentDebuggerGraphData) {
  const columns = new Map(graph.nodes.map(node => [node.id, 0]));
  const remaining = new Map(graph.nodes.map(node => [node.id, 0]));
  const outgoing = new Map<string, string[]>();
  for (const edge of graph.edges) {
    remaining.set(edge.target, (remaining.get(edge.target) ?? 0) + 1);
    outgoing.set(edge.source, [...(outgoing.get(edge.source) ?? []), edge.target]);
  }
  const queue = graph.nodes.filter(node => !remaining.get(node.id)).map(node => node.id);
  for (let index = 0; index < queue.length; index += 1) {
    const source = queue[index]!;
    for (const target of outgoing.get(source) ?? []) {
      columns.set(target, Math.max(columns.get(target) ?? 0, (columns.get(source) ?? 0) + 1));
      remaining.set(target, remaining.get(target)! - 1);
      if (!remaining.get(target)) queue.push(target);
    }
  }
  const rows = new Map<number, number>();
  const positions = new Map(graph.nodes.map(node => {
    const column = columns.get(node.id) ?? 0, row = rows.get(column) ?? 0;
    rows.set(column, row + 1);
    return [node.id, { x: 24 + column * 238, y: 24 + row * 92 }];
  }));
  return {
    positions,
    width: Math.max(286, ...[...positions.values()].map(point => point.x + 226)),
    height: Math.max(132, ...[...positions.values()].map(point => point.y + 88)),
  };
}

export function AgentDebuggerGraph(props: { graph: AgentDebuggerGraphData; label: string }) {
  const [selectedId, setSelectedId] = createSignal<string>();
  const selected = createMemo(() => props.graph.nodes.find(node => node.id === selectedId()) ?? props.graph.nodes[0]);
  const geometry = createMemo(() => layout(props.graph));
  const markerId = `debugger-arrow-${createUniqueId()}`;
  const label = (id: string) => props.graph.nodes.find(node => node.id === id)?.label ?? id;
  return <div class="agent-debugger-graph">
    <Show when={props.graph.nodes.length > 0} fallback={<p class="br-caption">No graph facts are available.</p>}>
      <div class="agent-debugger-graph__canvas">
        <svg width={geometry().width} height={geometry().height} viewBox={`0 0 ${geometry().width} ${geometry().height}`}
          aria-hidden="true" class="agent-debugger-graph__svg">
          <defs><marker id={markerId} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M0 0 10 5 0 10Z" />
          </marker></defs>
          <For each={props.graph.edges}>{edge => {
            const source = () => geometry().positions.get(edge.source)!;
            const target = () => geometry().positions.get(edge.target)!;
            return <path class="agent-debugger-graph__edge" marker-end={`url(#${markerId})`}
              d={`M${source().x + 206},${source().y + 31} C${source().x + 226},${source().y + 31} ${target().x - 20},${target().y + 31} ${target().x},${target().y + 31}`}>
              <title>{edge.label}</title>
            </path>;
          }}</For>
          <For each={props.graph.nodes}>{node => {
            const point = () => geometry().positions.get(node.id)!;
            return <g class="agent-debugger-graph__node" data-selected={selected()?.id === node.id ? "" : undefined}
              transform={`translate(${point().x} ${point().y})`} onClick={() => setSelectedId(node.id)}>
              <rect width="206" height="62" rx="8" />
              <text x="12" y="25">{node.label.length > 25 ? `${node.label.slice(0, 24)}…` : node.label}</text>
              <text x="12" y="45" class="agent-debugger-graph__kind">{node.kind.length > 30 ? `${node.kind.slice(0, 29)}…` : node.kind}</text>
              <title>{node.label}</title>
            </g>;
          }}</For>
        </svg>
      </div>
      <div class="agent-debugger-graph__inspection">
        <nav class="agent-debugger-graph__index" aria-label={`${props.label} nodes`}>
          <For each={props.graph.nodes}>{node => <Button variant="quiet" aria-pressed={selected()?.id === node.id}
            onClick={() => setSelectedId(node.id)}>{node.label}</Button>}</For>
        </nav>
        <Show when={selected()}>{node => <NodeDetails node={node()} />}</Show>
      </div>
      <Show when={props.graph.edges.length > 0}>
        <ProfileDisclosure class="agent-debugger-graph__connections" title={`Connections (${props.graph.edges.length})`}>
          <ul aria-label={`${props.label} connections`}><For each={props.graph.edges}>{edge =>
            <li>{label(edge.source)} → {label(edge.target)}<Show when={edge.label}>: {edge.label}</Show></li>
          }</For></ul>
        </ProfileDisclosure>
      </Show>
    </Show>
  </div>;
}

function NodeDetails(props: { node: AgentDebuggerNode }) {
  return <section class="agent-debugger-graph__details" aria-label={`${props.node.label} details`}>
    <h3>{props.node.label}</h3>
    <UiKeyValueTable label="Node source facts" compact>
      <tr><th scope="row">Kind</th><td>{props.node.kind}</td></tr>
      <tr><th scope="row">Owner plugin</th><td>{props.node.ownerPluginId ?? "Not declared"}</td></tr>
      <tr><th scope="row">Source revision</th><td>{props.node.sourceRevision ?? "Not declared"}</td></tr>
      <tr><th scope="row">Content state</th><td>{props.node.contentState.replaceAll("_", " ")}</td></tr>
      <For each={props.node.details}>{fact => <tr><th scope="row">{fact.label}</th><td>{fact.value}</td></tr>}</For>
    </UiKeyValueTable>
    <Show when={props.node.content !== null} fallback={<p class="br-caption">Content not captured. Only the source facts above are available.</p>}>
      <p class="br-caption">Exact {props.node.contentFormat === "json" ? "JSON" : "text"}</p>
      <pre tabIndex={0} aria-label={`Exact content for ${props.node.label}`}>{props.node.content}</pre>
    </Show>
  </section>;
}
