import { For, Show, createMemo } from "solid-js";
import type { FunctionToolOption } from "../../../../contracts/functionTools/functionTools";
import { UiKeyValueTable } from "../../../ui/UiPrimitives";
import { providerDisplayName } from "../../../ui/providerLabels";
import { ProfileDisclosure } from "../configuration/ProfileControls";
import type { FunctionToolConnectionLabel } from "./FunctionToolCatalogPicker";
import type { SelectedFunctionTool } from "./FunctionToolSelectionFields";

type ChangeKind = "added" | "removed" | "changed" | "unchanged" | "unknown";
type Change = {
  readonly kind: ChangeKind;
  readonly previous?: FunctionToolOption;
  readonly current?: FunctionToolOption;
  readonly reason?: string;
};
const labels: Record<ChangeKind, string> = {
  added: "Added", removed: "Removed", changed: "Changed", unchanged: "Unchanged", unknown: "Unable to compare",
};
const fields = [
  ["publicName", "Name"], ["publicDescription", "Description"], ["riskClass", "Risk"],
  ["effectClass", "Effect"], ["dataEgressClass", "Data transfer"],
] as const;

function value(option: FunctionToolOption, key: typeof fields[number][0]): string {
  return key === "publicName" || key === "publicDescription" ? option[key] : option[key].replaceAll("_", " ");
}

/** Identity comparisons explain selections; they never establish permission or availability. */
function target(option: FunctionToolOption): string | undefined {
  if (option.sourceClass === "remote_mcp" && (!option.connectionId || !option.remoteToolId)) return;
  if (option.sourceClass === "typed_capability" && !option.projectionId) return;
  return JSON.stringify([option.sourceClass, option.sourceId, option.providerId,
    option.projectionId, option.remoteToolId, option.connectionId]);
}

function compare(saved: readonly FunctionToolOption[], selected: readonly SelectedFunctionTool[], ready: boolean) {
  const groups = new Map<string, { before: number[]; after: number[] }>();
  const changes: Change[] = [];
  const pairs: { before: number; after: number }[] = [];
  function add(option: FunctionToolOption, index: number, side: "before" | "after") {
    const key = target(option);
    if (key === undefined) {
      changes.push({ kind: "unknown", [side === "before" ? "previous" : "current"]: option,
        reason: "The exact connection or tool identity is unavailable." });
      return;
    }
    const group = groups.get(key) ?? { before: [], after: [] };
    group[side].push(index);
    groups.set(key, group);
  }
  saved.forEach((option, index) => add(option, index, "before"));
  selected.forEach((item, index) => add(item.option, index, "after"));
  for (const group of groups.values()) {
    if (group.before.length > 1 || group.after.length > 1) {
      for (const index of group.before) changes.push({ kind: "unknown", previous: saved[index], reason: "Several bindings match this target; no replacement is assumed." });
      for (const index of group.after) changes.push({ kind: "unknown", current: selected[index]!.option, reason: "Several bindings match this target; no replacement is assumed." });
      continue;
    }
    const oldIndex = group.before[0];
    const newIndex = group.after[0];
    const previous = oldIndex === undefined ? undefined : saved[oldIndex];
    const item = newIndex === undefined ? undefined : selected[newIndex];
    if (!item) { changes.push({ kind: "removed", previous }); continue; }
    const current = item.option;
    if (!ready || !item.current) {
      changes.push({ kind: "unknown", previous, current, reason: "Check the current tool selection before comparing it." });
    } else if (!previous) {
      changes.push({ kind: "added", current });
    } else {
      const visibleChange = fields.some(([key]) => previous[key] !== current[key]);
      changes.push({ kind: previous.selectionKey === current.selectionKey &&
        previous.reviewDigest === current.reviewDigest && !visibleChange ? "unchanged" : "changed", previous, current });
      pairs.push({ before: oldIndex!, after: newIndex! });
    }
  }
  const order = pairs.sort((a, b) => a.before - b.before);
  return { changes, reordered: order.some((item, index) => index > 0 && item.after < order[index - 1]!.after) };
}

export function FunctionToolChangeReview(props: {
  readonly saved: readonly FunctionToolOption[];
  readonly selected: readonly SelectedFunctionTool[];
  readonly connectionLabels?: readonly FunctionToolConnectionLabel[];
  readonly comparisonReady: boolean;
}) {
  const review = createMemo(() => compare(props.saved, props.selected, props.comparisonReady));
  const changed = createMemo(() => review().changes.filter(item => item.kind !== "unchanged"));
  const unchanged = createMemo(() => review().changes.filter(item => item.kind === "unchanged"));
  function option(row: Change) { return (row.current ?? row.previous)!; }
  function groupLabel(value: FunctionToolOption): string {
    if (value.sourceClass === "remote_mcp") {
      if (!value.connectionId) return "Connection not identified";
      const matches = props.connectionLabels?.filter(item => item.sourceId === value.sourceId && item.connectionId === value.connectionId) ?? [];
      if (matches.length === 1 && matches[0]!.label.trim()) return matches[0]!.label;
      return `${providerDisplayName(value.providerId, value.providerId)} · Connection`;
    }
    return providerDisplayName(value.providerId, value.providerId);
  }
  function groups(rows: readonly Change[]) {
    const result = new Map<string, Change[]>();
    for (const row of rows) {
      const value = option(row);
      const key = JSON.stringify([value.sourceClass, value.sourceId, value.connectionId,
        value.sourceClass === "typed_capability" ? value.providerId : null]);
      result.set(key, [...(result.get(key) ?? []), row]);
    }
    return [...result.values()];
  }
  const Rows = (rows: { values: readonly Change[] }) => <For each={groups(rows.values)}>{group =>
    <section aria-label={groupLabel(option(group[0]!))}>
      <h6>{groupLabel(option(group[0]!))}</h6>
      <ul class="function-tool-change-review__items"><For each={group}>{row => <li data-tool-change={row.kind}>
        <div>
          <strong>{option(row).publicName}</strong><span> · {labels[row.kind]}</span>
          <Show when={row.reason}><p class="system-muted">{row.reason}</p></Show>
          <Show when={row.kind === "changed"}>
            <Show when={fields.some(([key]) => row.previous![key] !== row.current![key])}
              fallback={<p class="system-muted">Definition or access binding changed. Inspect the details before saving.</p>}>
              <p class="system-muted">Saved → Selected</p>
              <UiKeyValueTable label={`Changes to ${option(row).publicName}`} compact>
                <For each={fields.filter(([key]) => row.previous![key] !== row.current![key])}>{([key, label]) =>
                  <tr><th scope="row">{label}</th><td>{value(row.previous!, key)} → {value(row.current!, key)}</td></tr>
                }</For>
              </UiKeyValueTable>
            </Show>
          </Show>
          <Show when={row.kind !== "unchanged"}>
            <ProfileDisclosure title={`Details for ${option(row).publicName}`}>
              <UiKeyValueTable label={`Tool details for ${option(row).publicName}`} compact>
                <For each={fields}>{([key, label]) => <tr><th scope="row">{label}</th><td>{value(option(row), key)}</td></tr>}</For>
                <tr><th scope="row">Provider</th><td>{option(row).providerId}</td></tr>
                <tr><th scope="row">Definition</th><td>{option(row).projectionId ?? option(row).remoteToolId ?? "Unavailable"}</td></tr>
                <Show when={option(row).sourceClass === "remote_mcp"}><tr><th scope="row">Connection</th><td>{option(row).connectionId ?? "Unavailable"}</td></tr></Show>
              </UiKeyValueTable>
            </ProfileDisclosure>
          </Show>
        </div>
      </li>}</For></ul>
    </section>
  }</For>;
  return <section aria-label="Tool selection changes" class="function-tool-change-review">
    <h5>Tool selection changes</h5>
    <Show when={!props.comparisonReady}><p class="system-muted">Current tool comparisons are not ready.</p></Show>
    <Show when={review().reordered}><p role="status">Selected tool order changed.</p></Show>
    <Rows values={changed()} />
    <Show when={unchanged().length > 0}>
      <ProfileDisclosure title={`Unchanged tools · ${unchanged().length}`}><Rows values={unchanged()} /></ProfileDisclosure>
    </Show>
    <Show when={review().changes.length === 0}><p class="system-muted">No tools selected.</p></Show>
    <p class="system-muted">This compares tool selections. Permissions are reviewed separately for the saved profile.</p>
  </section>;
}
